"""Módulo puro de cálculo fiscal SENIAT (DPN-99025 / DPJ-99026), evaluación de umbrales SPE
(SNAT/2026/00099) y detección preventiva de pagos de terceros (LOCDOFT / UNIF / SUDEBAN).

Referencia normativa vigente (Nov 2026):
- Unidad Tributaria (UT): Bs. 43,00 (Providencia SNAT/2025/000048, G.O. N° 43.140).
- LISLR Art. 50 (Tarifa N° 1 - Personas Naturales) y Art. 52 (Tarifa N° 2 - Personas Jurídicas).
- Providencia SNAT/2026/00099 (G.O. N° 43.485): Sujetos Pasivos Especiales medidos en TCMV.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal
from difflib import SequenceMatcher
from typing import Any, Literal

UT_VES_DEFAULT = 43.0
SINGLE_DEDUCTION_UT = 774.0
PERSONAL_REBATE_UT = 10.0
ISLR_PN_NET_THRESHOLD_UT = 1000.0
ISLR_PN_GROSS_THRESHOLD_UT = 1500.0

SPE_INTERIOR_ANNUAL_TCMV = 600_000.0
SPE_INTERIOR_MONTHLY_TCMV = 50_000.0
SPE_CAPITAL_ANNUAL_TCMV = 3_000_000.0
SPE_CAPITAL_MONTHLY_TCMV = 250_000.0

SENIAT_WORKPAPER_DISCLAIMER = (
    "Papel de trabajo contable e insumo para Declaración ISLR (Forma DPN-99025 PN / DPJ-99026 PJ). "
    "No sustituye la declaración oficial ante el SENIAT ni el dictamen de un Contador Público Colegiado (CPC)."
)

# Tablas oficiales LISLR: (techo_en_UT, alícuota, sustraendo_en_UT)
_TARIFF_1_BRACKETS: tuple[tuple[Decimal, Decimal, Decimal], ...] = (
    (Decimal(1000), Decimal("0.06"), Decimal(0)),
    (Decimal(1500), Decimal("0.09"), Decimal(30)),
    (Decimal(2000), Decimal("0.12"), Decimal(75)),
    (Decimal(2500), Decimal("0.16"), Decimal(155)),
    (Decimal(3000), Decimal("0.20"), Decimal(255)),
    (Decimal(4000), Decimal("0.24"), Decimal(375)),
    (Decimal(6000), Decimal("0.29"), Decimal(575)),
    (Decimal("Infinity"), Decimal("0.34"), Decimal(875)),
)

_TARIFF_2_BRACKETS: tuple[tuple[Decimal, Decimal, Decimal], ...] = (
    (Decimal(2000), Decimal("0.15"), Decimal(0)),
    (Decimal(3000), Decimal("0.22"), Decimal(140)),
    (Decimal("Infinity"), Decimal("0.34"), Decimal(500)),
)

_IGNORED_NAME_TOKENS = {
    "DE", "LA", "LAS", "EL", "LOS", "DEL", "Y", "CON", "PARA", "POR",
    "CA", "SA", "SRL", "FP", "C.A", "S.A", "USER", "TRADER", "BINANCE",
    "P2P", "CRYPTO", "USDT", "BTC", "CAMBIO", "EXCHANGE", "COMERCIO",
    "INVERSIONES", "COMERCIALIZADORA", "IMPORTADORA", "PAGO", "MOVIL",
    "PAGOMOVIL", "TPAGO", "TRANSF", "TRANSFERENCIA", "TERCERO", "TERCEROS",
    "BANESCO", "MERCANTIL", "VENEZUELA", "BNC", "BANCAMIGA", "PROVINCIAL",
    "CUENTA", "CTA", "REF", "NRO", "SR", "SRA",
}


@dataclass(frozen=True)
class ISLRCalculationResult:
    taxpayer_type: Literal["NATURAL", "JURIDICA"]
    form_code: Literal["DPN-99025", "DPJ-99026"]
    ut_value_ves: float
    gross_revenue_ves: float
    cost_of_sales_ves: float
    deductible_expenses_ves: float
    net_income_ves: float
    single_deduction_ves: float
    taxable_income_ves: float
    taxable_income_ut: float
    bracket_rate: float
    subtrahend_ut: float
    subtrahend_ves: float
    personal_rebate_ves: float
    gross_tax_ves: float
    determined_tax_ves: float


@dataclass(frozen=True)
class SeniatThresholdStatus:
    form_code: Literal["DPN-99025", "DPJ-99026"]
    taxpayer_type: Literal["NATURAL", "JURIDICA"]
    ut_value_ves: float
    tcmv_rate_ves: float
    gross_revenue_ves: float
    net_income_ves: float
    bank_rotated_volume_ves: float
    islr_pn_mandatory: bool
    islr_pn_gross_limit_ves: float
    islr_pn_net_limit_ves: float
    spe_interior_monthly_limit_ves: float
    spe_interior_annual_limit_ves: float
    spe_capital_monthly_limit_ves: float
    spe_capital_annual_limit_ves: float
    spe_interior_exceeded: bool
    spe_capital_exceeded: bool
    spe_interior_monthly_pct: float
    spe_capital_monthly_pct: float
    bank_volume_distinction_note: str


@dataclass(frozen=True)
class SeniatCasillaRow:
    section: str
    box: str
    item: str
    concept: str
    amount_ves: float
    note: str = ""


def classify_taxpayer_from_rif(
    tax_id: str | None,
) -> tuple[Literal["NATURAL", "JURIDICA"], Literal["DPN-99025", "DPJ-99026"]]:
    """Determina si el contribuyente es Persona Natural (DPN-99025) o Jurídica (DPJ-99026) según C.I./RIF."""
    clean = (tax_id or "").strip().upper()
    if clean.startswith(("J", "G")):
        return "JURIDICA", "DPJ-99026"
    return "NATURAL", "DPN-99025"


def _d2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_DOWN)


def compute_islr_estimation(
    gross_revenue_ves: float,
    cost_of_sales_ves: float,
    deductible_expenses_ves: float,
    tax_id: str | None = None,
    ut_value_ves: float = UT_VES_DEFAULT,
    apply_single_deduction: bool = True,
    family_loads: int = 0,
) -> ISLRCalculationResult:
    """Calcula el ISLR referencial aplicando Tarifa N° 1 (Art. 50) o Tarifa N° 2 (Art. 52)."""
    taxpayer_type, form_code = classify_taxpayer_from_rif(tax_id)
    ut_dec = Decimal(str(max(0.01, float(ut_value_ves or UT_VES_DEFAULT))))
    gross_dec = _d2(Decimal(str(max(0.0, float(gross_revenue_ves or 0.0)))))
    cost_dec = _d2(Decimal(str(max(0.0, float(cost_of_sales_ves or 0.0)))))
    exp_dec = _d2(Decimal(str(max(0.0, float(deductible_expenses_ves or 0.0)))))

    net_dec = gross_dec - cost_dec - exp_dec
    if net_dec <= Decimal("0.00"):
        return ISLRCalculationResult(
            taxpayer_type=taxpayer_type,
            form_code=form_code,
            ut_value_ves=float(ut_dec),
            gross_revenue_ves=float(gross_dec),
            cost_of_sales_ves=float(cost_dec),
            deductible_expenses_ves=float(exp_dec),
            net_income_ves=float(net_dec),
            single_deduction_ves=0.0,
            taxable_income_ves=0.0,
            taxable_income_ut=0.0,
            bracket_rate=0.0,
            subtrahend_ut=0.0,
            subtrahend_ves=0.0,
            personal_rebate_ves=0.0,
            gross_tax_ves=0.0,
            determined_tax_ves=0.0,
        )

    if taxpayer_type == "NATURAL":
        ded_dec = (
            _d2(Decimal(str(SINGLE_DEDUCTION_UT)) * ut_dec)
            if apply_single_deduction
            else Decimal("0.00")
        )
        taxable_dec = max(Decimal("0.00"), net_dec - ded_dec)
        brackets = _TARIFF_1_BRACKETS
        rebate_units = Decimal(str(PERSONAL_REBATE_UT)) * Decimal(str(1 + max(0, family_loads)))
        rebate_dec = _d2(rebate_units * ut_dec) if taxable_dec > Decimal("0.00") else Decimal("0.00")
    else:
        ded_dec = Decimal("0.00")
        taxable_dec = net_dec
        brackets = _TARIFF_2_BRACKETS
        rebate_dec = Decimal("0.00")

    taxable_ut_dec = taxable_dec / ut_dec
    chosen_rate = Decimal(0)
    chosen_sub_ut = Decimal(0)
    for ceiling, rate, sub_ut in brackets:
        if taxable_ut_dec <= ceiling:
            chosen_rate = rate
            chosen_sub_ut = sub_ut
            break

    sub_ves_dec = _d2(chosen_sub_ut * ut_dec)
    gross_tax_dec = max(Decimal("0.00"), _d2((taxable_dec * chosen_rate) - sub_ves_dec))
    determined_dec = max(Decimal("0.00"), gross_tax_dec - rebate_dec)

    return ISLRCalculationResult(
        taxpayer_type=taxpayer_type,
        form_code=form_code,
        ut_value_ves=float(ut_dec),
        gross_revenue_ves=float(gross_dec),
        cost_of_sales_ves=float(cost_dec),
        deductible_expenses_ves=float(exp_dec),
        net_income_ves=float(net_dec),
        single_deduction_ves=float(ded_dec),
        taxable_income_ves=float(taxable_dec),
        taxable_income_ut=round(float(taxable_ut_dec), 2),
        bracket_rate=float(chosen_rate),
        subtrahend_ut=float(chosen_sub_ut),
        subtrahend_ves=float(sub_ves_dec),
        personal_rebate_ves=float(rebate_dec),
        gross_tax_ves=float(gross_tax_dec),
        determined_tax_ves=float(_d2(determined_dec)),
    )


def evaluate_seniat_thresholds(
    gross_revenue_ves: float,
    net_income_ves: float,
    bank_rotated_volume_ves: float,
    tcmv_rate_ves: float,
    tax_id: str | None = None,
    ut_value_ves: float = UT_VES_DEFAULT,
) -> SeniatThresholdStatus:
    """Evalúa umbrales obligatorios de ISLR (PN) y calificación SPE (SNAT/2026/00099) sobre ingreso real."""
    taxpayer_type, form_code = classify_taxpayer_from_rif(tax_id)
    ut_val = float(ut_value_ves or UT_VES_DEFAULT)
    tcmv = max(0.0, float(tcmv_rate_ves or 0.0))
    gross = max(0.0, float(gross_revenue_ves or 0.0))
    net = float(net_income_ves or 0.0)
    rotated = max(0.0, float(bank_rotated_volume_ves or 0.0))

    pn_gross_lim = round(ISLR_PN_GROSS_THRESHOLD_UT * ut_val, 2)
    pn_net_lim = round(ISLR_PN_NET_THRESHOLD_UT * ut_val, 2)
    islr_mandatory = gross > pn_gross_lim or net > pn_net_lim

    int_monthly_lim = round(SPE_INTERIOR_MONTHLY_TCMV * tcmv, 2) if tcmv > 0 else 0.0
    int_annual_lim = round(SPE_INTERIOR_ANNUAL_TCMV * tcmv, 2) if tcmv > 0 else 0.0
    cap_monthly_lim = round(SPE_CAPITAL_MONTHLY_TCMV * tcmv, 2) if tcmv > 0 else 0.0
    cap_annual_lim = round(SPE_CAPITAL_ANNUAL_TCMV * tcmv, 2) if tcmv > 0 else 0.0

    int_pct = round((gross / int_monthly_lim) * 100.0, 2) if int_monthly_lim > 0 else 0.0
    cap_pct = round((gross / cap_monthly_lim) * 100.0, 2) if cap_monthly_lim > 0 else 0.0

    note = (
        f"Volumen bancario rotado (Bs. {rotated:,.2f}) corresponde a capital de trabajo en cuentas nacionales (1.1.01) "
        "y no constituye ingreso bruto ni base imponible ISLR/SPE."
    )

    return SeniatThresholdStatus(
        form_code=form_code,
        taxpayer_type=taxpayer_type,
        ut_value_ves=ut_val,
        tcmv_rate_ves=tcmv,
        gross_revenue_ves=round(gross, 2),
        net_income_ves=round(net, 2),
        bank_rotated_volume_ves=round(rotated, 2),
        islr_pn_mandatory=islr_mandatory,
        islr_pn_gross_limit_ves=pn_gross_lim,
        islr_pn_net_limit_ves=pn_net_lim,
        spe_interior_monthly_limit_ves=int_monthly_lim,
        spe_interior_annual_limit_ves=int_annual_lim,
        spe_capital_monthly_limit_ves=cap_monthly_lim,
        spe_capital_annual_limit_ves=cap_annual_lim,
        spe_interior_exceeded=int_monthly_lim > 0 and gross > int_monthly_lim,
        spe_capital_exceeded=cap_monthly_lim > 0 and gross > cap_monthly_lim,
        spe_interior_monthly_pct=int_pct,
        spe_capital_monthly_pct=cap_pct,
        bank_volume_distinction_note=note,
    )


def build_seniat_casillas(
    islr: ISLRCalculationResult,
    initial_inventory_ves: float,
    purchases_ves: float,
    final_inventory_ves: float,
    exchange_fees_ves: float,
    bank_fees_ves: float,
    net_wallet_transfers_ves: float = 0.0,
    sell_crypto_fees_ves: float = 0.0,
) -> list[SeniatCasillaRow]:
    """Construye la tabla exacta de casillas e ítems SENIAT DPN-99025 o DPJ-99026."""
    init_inv = round(max(0.0, float(initial_inventory_ves or 0.0)), 2)
    p2p_purchases = round(max(0.0, float(purchases_ves or 0.0)), 2)
    wallet_net = round(float(net_wallet_transfers_ves or 0.0), 2)
    sell_fee_adj = round(max(0.0, float(sell_crypto_fees_ves or 0.0)), 2)
    total_net_adj = round(wallet_net - sell_fee_adj, 2)
    init_note = ""
    purchases_note = ""
    if p2p_purchases + total_net_adj >= 0.0:
        purchases = round(p2p_purchases + total_net_adj, 2)
        notes_parts: list[str] = []
        if abs(wallet_net) >= 0.01:
            notes_parts.append(f"Mov. billetera netos Bs. {wallet_net:+,.2f} (sin efecto gravable)")
        if sell_fee_adj >= 0.01:
            notes_parts.append(f"− Comisiones retención USDT en venta Bs. {sell_fee_adj:,.2f} (imputadas a 5.1.02)")
        if notes_parts:
            purchases_note = f"Compras P2P Bs. {p2p_purchases:,.2f} | " + " | ".join(notes_parts)
    else:
        net_deficit = round(p2p_purchases + total_net_adj, 2)
        init_inv = round(max(0.0, init_inv + net_deficit), 2)
        purchases = 0.0
        init_note = f"Ajustado por salidas/retenciones fuera de P2P (Bs. {net_deficit:,.2f})"
        purchases_note = f"Compras P2P Bs. {p2p_purchases:,.2f} absorbidas por ajustes de inventario"

    available = round(init_inv + purchases, 2)
    final_inv = round(max(0.0, float(final_inventory_ves or 0.0)), 2)
    cogs = round(islr.cost_of_sales_ves, 2)
    exch_fees = round(max(0.0, float(exchange_fees_ves or 0.0)), 2)
    bco_fees = round(max(0.0, float(bank_fees_ves or 0.0)), 2)
    total_exp = round(islr.deductible_expenses_ves, 2)

    if islr.form_code == "DPJ-99026":
        rows = [
            SeniatCasillaRow("Secc. E", "Cas. 3 / 22", "703 / 711", "Ingresos Netos Sector Privado (Ventas P2P)", islr.gross_revenue_ves),
            SeniatCasillaRow("Secc. E", "Cas. 23", "712", "Inventario Inicial de Mercancías (USDT al costo)", init_inv, init_note),
            SeniatCasillaRow("Secc. E", "Cas. 24 / 26", "713 / 715", "Compras Netas Nacionales (Compras P2P)", purchases, purchases_note),
            SeniatCasillaRow("Secc. E", "Cas. 27", "716", "Total Mercancía Disponible para la Venta", available),
            SeniatCasillaRow("Secc. E", "Cas. 28", "717", "Menos: Inventario Final (USDT remanente)", final_inv),
            SeniatCasillaRow("Secc. E", "Cas. 29 / 51", "718 / 734", "Total Costo de Ventas", cogs),
            SeniatCasillaRow("Secc. E", "Cas. 70", "774", "Comisiones Varias (Exchange / Binance P2P)", exch_fees),
            SeniatCasillaRow("Secc. E", "Cas. 82", "742", "Otros Gastos Deducibles (Comisiones Bancarias 5.2.01)", bco_fees),
            SeniatCasillaRow("Secc. E", "Cas. 83", "743", "Total Gastos Operativos Deducibles", total_exp),
            SeniatCasillaRow("Secc. E", "Cas. 86 / 109", "744 / 763", "Enriquecimiento Neto o Pérdida Fiscal Territorial", islr.net_income_ves, "Traslada a Ítem 137"),
            SeniatCasillaRow("Secc. C", "Cas. 1 / 7", "137 / 431", "Enriquecimiento Neto Gravable (Tarifa N° 2)", max(0.0, islr.taxable_income_ves)),
            SeniatCasillaRow("Secc. C", "Cas. 8 / 54", "185 / 90", f"ISLR Estimado Tarifa N° 2 ({islr.bracket_rate * 100:.0f}% − {islr.subtrahend_ut:.0f} UT)", islr.determined_tax_ves, f"UT = Bs. {islr.ut_value_ves:.2f}"),
        ]
    else:
        rows = [
            SeniatCasillaRow("Secc. E", "Cas. 3 / 15", "703 / 711", "Ventas Brutas / Total Ingresos Netos (Ventas P2P)", islr.gross_revenue_ves),
            SeniatCasillaRow("Secc. E", "Cas. 16", "712", "Inventario Inicial de Mercancías (USDT al costo)", init_inv, init_note),
            SeniatCasillaRow("Secc. E", "Cas. 17 / 19", "713 / 715", "Compras Netas Nacionales (Compras P2P)", purchases, purchases_note),
            SeniatCasillaRow("Secc. E", "Cas. 20", "716", "Total Mercancía Disponible para la Venta", available),
            SeniatCasillaRow("Secc. E", "Cas. 21", "717", "Menos: Inventario Final (USDT remanente)", final_inv),
            SeniatCasillaRow("Secc. E", "Cas. 22 / 39", "718 / 734", "Total Costo de Ventas", cogs),
            SeniatCasillaRow("Secc. E", "Cas. 50 / 52", "742 / 743", "Otros Gastos / Total Gastos (Binance + Bancarios)", total_exp, f"Exchange Bs. {exch_fees:,.2f} + Bco Bs. {bco_fees:,.2f}"),
            SeniatCasillaRow("Secc. E", "Cas. 53 / 74", "744 / 763", "Enriquecimiento Neto o Pérdida Fiscal Territorial", islr.net_income_ves, "Traslada a Ítem 135"),
            SeniatCasillaRow("Secc. C", "Cas. 1", "135", "Enriquecimiento Neto (Tarifa N° 1 Persona Natural)", max(0.0, islr.net_income_ves)),
            SeniatCasillaRow("Secc. G", "Cas. 6 -> C.3", "851 / 163", "Desgravamen Único (774 UT Persona Residente)", islr.single_deduction_ves, "Bs. 33.282,00 con UT Bs. 43"),
            SeniatCasillaRow("Secc. C", "Cas. 4 / 10", "175 / 431", "Enriquecimiento Gravable / Renta Neta", islr.taxable_income_ves, f"{islr.taxable_income_ut:,.2f} UT"),
            SeniatCasillaRow("Rebajas", "Cas. 29", "202", "Rebaja Personal (10 UT Residente)", islr.personal_rebate_ves),
            SeniatCasillaRow("Secc. C", "Cas. 54", "185 / 90", f"ISLR Estimado Tarifa N° 1 ({islr.bracket_rate * 100:.0f}% − {islr.subtrahend_ut:.0f} UT)", islr.determined_tax_ves, "Papel de trabajo referencial"),
        ]
    return rows


def _extract_meaningful_name_tokens(raw_name: str | None) -> list[str]:
    if not raw_name or "*" in raw_name:
        return []
    cleaned = re.sub(r"[^A-Za-zÁÉÍÓÚÑÜáéíóúñü\s]", " ", raw_name).upper()
    out: list[str] = []
    for tok in cleaned.split():
        if len(tok) >= 3 and tok not in _IGNORED_NAME_TOKENS:
            out.append(tok)
    return out


def is_third_party_counterparty_mismatch(
    bank_party: str | None,
    binance_party: str | None,
    bank_sender_id: str | None = None,
) -> tuple[bool, str | None]:
    """Detecta de forma conservadora posibles pagos de terceros (LOCDOFT / UNIF / SUDEBAN).

    Solo alerta cuando ambas partes identifican nombres reales completos (>=2 palabras no genéricas)
    que no comparten términos ni similitud mínima, o si existen cédulas explícitas distintas.
    """
    if bank_sender_id and binance_party:
        b_digits = re.sub(r"\D", "", bank_sender_id)
        o_digits_match = re.search(r"\b(\d{6,10})\b", binance_party)
        if len(b_digits) >= 6 and o_digits_match and b_digits != o_digits_match.group(1):
            return (
                True,
                f"Posible pago de tercero: Cédula bancaria ({bank_sender_id}) difiere de registro Binance ({o_digits_match.group(1)}).",
            )

    bank_tokens = _extract_meaningful_name_tokens(bank_party)
    binance_tokens = _extract_meaningful_name_tokens(binance_party)

    if len(bank_tokens) < 2 or len(binance_tokens) < 2:
        return False, None

    if set(bank_tokens) & set(binance_tokens):
        return False, None

    sim = SequenceMatcher(None, " ".join(bank_tokens), " ".join(binance_tokens)).ratio()
    if sim >= 0.55:
        return False, None

    return (
        True,
        f"Posible pago de tercero: Titular bancario ({' '.join(bank_tokens[:3])}) ≠ Contraparte Binance ({' '.join(binance_tokens[:3])}).",
    )


@dataclass(frozen=True)
class SpeBiweeklyMetrics:
    """Resumen quincenal VET para Sujetos Pasivos Especiales (Anticipo ISLR 1% e IGTF 3% informativo)."""

    year: int
    month: int
    q1_gross_revenue_ves: float
    q1_advance_1pct_ves: float
    q1_sell_orders_count: int
    q2_gross_revenue_ves: float
    q2_advance_1pct_ves: float
    q2_sell_orders_count: int
    total_gross_revenue_ves: float
    total_advance_1pct_ves: float
    igtf_taxable_usdt: float
    igtf_3pct_estimated_ves: float
    bank_volume_excluded_note: str
    taxpayer_type: Literal["NATURAL", "JURIDICA"] = "NATURAL"
    spe_advance_applicable: bool = False
    effective_q1_advance_1pct_ves: float = 0.0
    effective_q2_advance_1pct_ves: float = 0.0
    net_margin_pct: float = 0.0
    spe_advance_exceeds_margin: bool = False
    spe_regime_warning: str = ""
    igtf_unvalued_count: int = 0


WALLET_DEPOSIT_CATEGORIES: tuple[str, ...] = ("OWN_TRANSFER", "CAPITAL_CONTRIBUTION", "DIRECT_INCOME")
WALLET_WITHDRAWAL_CATEGORIES: tuple[str, ...] = (
    "OWN_TRANSFER",
    "BUSINESS_EXPENSE",
    "THIRD_PARTY_PAYMENT",
    "OWNER_DRAW",
    "NON_DEDUCTIBLE_PENALTY",
)
WALLET_ALL_CATEGORIES: tuple[str, ...] = tuple(
    dict.fromkeys([*WALLET_DEPOSIT_CATEGORIES, *WALLET_WITHDRAWAL_CATEGORIES])
)


def is_user_spe_qualified(tax_id: str | None = None, spe_qualified: bool | None = None) -> bool:
    """Determina si el contribuyente califica como Sujeto Pasivo Especial (SPE) o Contribuyente Ordinario."""
    if spe_qualified is not None:
        return bool(spe_qualified)
    taxpayer_type, _ = classify_taxpayer_from_rif(tax_id)
    return taxpayer_type == "JURIDICA"


def is_wallet_movement_pending(movement: Any) -> bool:
    """Retorna True si el movimiento sincronizado aún está pendiente por clasificación fiscal."""
    return str(getattr(movement, "classification_status", "") or "CLASSIFIED").strip().upper() == "PENDING"


def is_non_p2p_convert_deposit(movement: Any) -> bool:
    """Retorna True si la pata de entrada (:IN) de Binance Convert fue marcada fuera de operación P2P."""
    if str(getattr(movement, "network", "") or "").strip().upper() != "BINANCE_CONVERT":
        return False
    if str(getattr(movement, "movement_type", "") or "").strip().upper() != "DEPOSIT":
        return False
    return str(getattr(movement, "fiscal_category", "") or "").strip().upper() in (
        "OWNER_DRAW",
        "BUSINESS_EXPENSE",
    )


def enforce_wallet_igtf_rule(
    fiscal_category: str,
    requested_igtf: bool | None,
    *,
    is_spe: bool,
) -> bool:
    """Aplica regla IGTF 3% server-side: 0% forzoso para Ordinarios y movimientos propios o retiros personales."""
    if not is_spe:
        return False
    cat = (fiscal_category or "").strip().upper()
    if cat in ("OWN_TRANSFER", "CAPITAL_CONTRIBUTION", "OWNER_DRAW"):
        return False
    if cat in ("THIRD_PARTY_PAYMENT", "BUSINESS_EXPENSE", "NON_DEDUCTIBLE_PENALTY"):
        return True if requested_igtf is None else bool(requested_igtf)
    if cat == "DIRECT_INCOME":
        return bool(requested_igtf) if requested_igtf is not None else False
    return False


def resolve_wallet_igtf_taxable(
    movement: Any,
    *,
    spe_advance_applicable: bool | None = None,
) -> bool:
    """Determina si un movimiento USDT confirmado integra base gravable IGTF 3% (Decreto 4.972)."""
    if is_wallet_movement_pending(movement):
        return False
    status_val = str(getattr(movement, "status", "COMPLETED") or "COMPLETED").strip().upper()
    if status_val not in ("COMPLETED", "SUCCESS"):
        return False
    if spe_advance_applicable is False:
        return False
    fiscal_cat = str(getattr(movement, "fiscal_category", "") or "").strip().upper()
    if fiscal_cat:
        if fiscal_cat in ("OWN_TRANSFER", "CAPITAL_CONTRIBUTION", "OWNER_DRAW"):
            return False
        return bool(getattr(movement, "igtf_applicable", False))
    if bool(getattr(movement, "igtf_applicable", False)):
        return True
    return extract_wallet_transfer_scope(getattr(movement, "note", None)) == "THIRD_PARTY_PAYMENT"


def extract_wallet_transfer_scope(note: str | None) -> str:
    """Identifica si un movimiento no-P2P está etiquetado como traspaso propio o pago a tercero (IGTF 3%)."""
    text = (note or "").upper()
    if "[THIRD_PARTY_PAYMENT]" in text or "THIRD_PARTY_PAYMENT" in text:
        return "THIRD_PARTY_PAYMENT"
    if "[SELF_TRANSFER]" in text or "SELF_TRANSFER" in text:
        return "SELF_TRANSFER"
    if "[TERCERO" in text or "IGTF 3%" in text or "IGTF3%" in text:
        return "THIRD_PARTY_PAYMENT"
    if "[PROPIO" in text or "EXENTO IGTF" in text:
        return "SELF_TRANSFER"
    return "UNCLASSIFIED"


_COST_VES_TAG_RE = re.compile(r"\[COST_VES:\s*([0-9]+(?:\.[0-9]+)?)\s*\]", re.IGNORECASE)
_SCOPE_TAG_RE = re.compile(
    r"\[(?:THIRD_PARTY_PAYMENT|SELF_TRANSFER|Tercero(?:\s*·\s*IGTF\s*3%)?|Propio(?:\s*·\s*Exento\s*IGTF)?|Retiro\s+Personal\s+3\.1\.02|Ingreso\s+Directo\s+4\.1\.01|Gasto\s+Negocio\s*·\s*0%\s*IGTF|Pago\s+Tercero\s+Exento)\]",
    re.IGNORECASE,
)


def extract_wallet_unit_cost_ves(note: str | None) -> float | None:
    """Extrae el costo unitario real en VES/USDT etiquetado en un movimiento no-P2P (`[COST_VES:...]`)."""
    if not note:
        return None
    m = _COST_VES_TAG_RE.search(note)
    if not m:
        return None
    try:
        val = float(m.group(1))
        return val if val > 0.0 else None
    except ValueError:
        return None


def build_wallet_movement_note(
    raw_note: str | None,
    transfer_scope: str = "UNCLASSIFIED",
    unit_cost_ves: float | None = None,
    fiscal_category: str | None = None,
    igtf_applicable: bool | None = None,
) -> str | None:
    """Compone la nota persistida preservando prefijo IGTF/categoría y costo unitario real para traspasos propios."""
    cleaned = _COST_VES_TAG_RE.sub("", raw_note or "")
    cleaned = _SCOPE_TAG_RE.sub("", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    tags: list[str] = []
    cat_norm = (fiscal_category or "").strip().upper()
    if cat_norm:
        if igtf_applicable:
            tags.append("[Tercero · IGTF 3%]")
        elif cat_norm in ("OWN_TRANSFER", "CAPITAL_CONTRIBUTION"):
            tags.append("[Propio · Exento IGTF]")
        elif cat_norm == "OWNER_DRAW":
            tags.append("[Retiro Personal 3.1.02]")
        elif cat_norm == "DIRECT_INCOME":
            tags.append("[Ingreso Directo 4.1.01]")
        elif cat_norm == "BUSINESS_EXPENSE":
            tags.append("[Gasto Negocio · 0% IGTF]")
        elif cat_norm == "NON_DEDUCTIBLE_PENALTY":
            tags.append("[Multa No Deducible 5.2.05]")
        elif cat_norm == "THIRD_PARTY_PAYMENT":
            tags.append("[Pago Tercero Exento]")
    elif transfer_scope == "THIRD_PARTY_PAYMENT":
        if igtf_applicable is False:
            tags.append("[Pago Tercero Exento]")
        else:
            tags.append("[Tercero · IGTF 3%]")
    elif transfer_scope == "SELF_TRANSFER":
        tags.append("[Propio · Exento IGTF]")
    if unit_cost_ves is not None and float(unit_cost_ves) > 0.0:
        unit_dec = Decimal(str(unit_cost_ves)).quantize(Decimal("0.00000001"))
        unit_str = f"{unit_dec:.8f}".rstrip("0").rstrip(".")
        tags.append(f"[COST_VES:{unit_str}]")
    prefix = " ".join(tags)
    combined = f"{prefix} {cleaned}".strip() if (prefix and cleaned) else (prefix or cleaned)
    return combined[:255] or None


def compute_spe_biweekly_metrics(
    orders: list[Any],
    wallet_movements: list[Any] | None = None,
    year: int | None = None,
    month: int | None = None,
    bcv_rate: float = 0.0,
    tax_id: str | None = None,
    net_profit_ves: float | None = None,
    bcv_rate_by_date: dict[date, float] | None = None,
    spe_qualified: bool | None = None,
) -> SpeBiweeklyMetrics:
    """Calcula anticipo quincenal de ISLR SPE (1% sobre ingreso bruto de ventas P2P, días 1-15 vs 16-fin VET) e IGTF 3%."""
    vet_tz = timezone(timedelta(hours=-4))
    q1_gross = Decimal("0.00")
    q2_gross = Decimal("0.00")
    q1_cnt = 0
    q2_cnt = 0
    eff_year = year or datetime.now(vet_tz).year
    eff_month = month or datetime.now(vet_tz).month

    for o in orders or []:
        if str(getattr(o, "order_status", "COMPLETED") or "").upper() != "COMPLETED":
            continue
        if str(getattr(o, "trade_type", "") or "").upper() != "SELL":
            continue
        asset_val = str(getattr(o, "asset", "USDT") or "USDT").upper()
        if asset_val != "USDT":
            continue
        raw_dt = getattr(o, "created_at", None)
        if raw_dt is None:
            continue
        aware = raw_dt.replace(tzinfo=UTC) if getattr(raw_dt, "tzinfo", None) is None else raw_dt
        dt_vet = aware.astimezone(vet_tz)
        if (year is not None and dt_vet.year != year) or (month is not None and dt_vet.month != month):
            continue
        amt = Decimal(str(float(getattr(o, "fiat_amount", 0.0) or 0.0)))
        if dt_vet.day <= 15:
            q1_gross += amt
            q1_cnt += 1
        else:
            q2_gross += amt
            q2_cnt += 1

    q1_gross_q = _d2(q1_gross)
    q2_gross_q = _d2(q2_gross)
    q1_adv = _d2(q1_gross_q * Decimal("0.01"))
    q2_adv = _d2(q2_gross_q * Decimal("0.01"))

    taxpayer_type, form_code = classify_taxpayer_from_rif(tax_id)
    spe_advance_applicable = (taxpayer_type == "JURIDICA") if spe_qualified is None else spe_qualified

    bcv_dec = Decimal(str(max(0.0, float(bcv_rate or 0.0))))
    igtf_usdt = Decimal("0.0000")
    igtf_ves_accum = Decimal("0.00")
    unvalued_igtf_cnt = 0
    for m in wallet_movements or []:
        if str(getattr(m, "asset", "") or "").upper() != "USDT":
            continue
        if not resolve_wallet_igtf_taxable(m, spe_advance_applicable=spe_advance_applicable):
            continue
        amt_u = Decimal(str(float(getattr(m, "amount", 0.0) or 0.0)))
        igtf_usdt += amt_u
        mov_dt = getattr(m, "timestamp", None) or getattr(m, "created_at", None)
        rate_for_mov = Decimal(0)
        if mov_dt is not None and bcv_rate_by_date:
            aware_m = mov_dt.replace(tzinfo=UTC) if getattr(mov_dt, "tzinfo", None) is None else mov_dt
            vet_d = aware_m.astimezone(vet_tz).date()
            day_r = float(bcv_rate_by_date.get(vet_d, 0.0) or 0.0)
            if day_r > 0.0:
                rate_for_mov = Decimal(str(day_r))
        if rate_for_mov <= 0:
            mov_r = float(getattr(m, "bcv_rate", 0.0) or 0.0)
            if mov_r > 0.0:
                rate_for_mov = Decimal(str(mov_r))
        if rate_for_mov <= 0 and bcv_dec > 0:
            rate_for_mov = bcv_dec
        if rate_for_mov > 0:
            igtf_ves_accum += amt_u * rate_for_mov * Decimal("0.03")
        elif amt_u > 0:
            unvalued_igtf_cnt += 1

    igtf_ves = _d2(igtf_ves_accum)

    eff_q1 = float(q1_adv) if spe_advance_applicable else 0.0
    eff_q2 = float(q2_adv) if spe_advance_applicable else 0.0
    eff_adv_total = float(_d2(Decimal(str(eff_q1)) + Decimal(str(eff_q2))))

    total_gross_f = float(_d2(q1_gross_q + q2_gross_q))
    total_adv_f = float(_d2(q1_adv + q2_adv))
    net_margin_pct = 0.0
    exceeds_margin = False
    if net_profit_ves is not None and total_gross_f > 0.0:
        net_margin_pct = round((float(net_profit_ves) / total_gross_f) * 100.0, 4)
        if spe_advance_applicable and eff_adv_total > 0.0 and float(net_profit_ves) < eff_adv_total:
            exceeds_margin = True

    warnings_parts: list[str] = []
    if spe_qualified is False:
        warnings_parts.append(
            f"Referencial: contribuyente ({form_code}) sin calificación SPE activa; no entera anticipo quincenal SPE 1% (anticipo efectivo Bs. 0,00)."
        )
    elif not spe_advance_applicable:
        warnings_parts.append(
            f"Referencial: Persona Natural ({form_code}) tributa anual y no entera anticipo quincenal SPE 1% "
            "salvo calificación expresa del SENIAT."
        )
    else:
        taxpayer_label = "Persona Jurídica" if taxpayer_type == "JURIDICA" else "Persona Natural"
        qual_note = " (sujeto a calificación SPE)" if spe_qualified is None else ""
        warnings_parts.append(
            f"Contribuyente {taxpayer_label} SPE ({form_code}){qual_note}: sujeto a declaración/enteramiento quincenal del 1% "
            "sobre ventas brutas."
        )
    if exceeds_margin and total_gross_f > 0.0:
        warnings_parts.append(
            f"Alerta de flujo de caja: el anticipo 1% bruto (Bs. {eff_adv_total:,.2f}) supera la utilidad neta del "
            f"período (margen {net_margin_pct:.2f}%), absorbiendo >100% del resultado y acumulando crédito fiscal ISLR."
        )
    if unvalued_igtf_cnt > 0:
        warnings_parts.append(
            f"IGTF 3%: {unvalued_igtf_cnt} pago(s) a terceros carecen de tasa BCV histórica para valoración en VES."
        )

    return SpeBiweeklyMetrics(
        year=eff_year,
        month=eff_month,
        q1_gross_revenue_ves=float(q1_gross_q),
        q1_advance_1pct_ves=float(q1_adv),
        q1_sell_orders_count=q1_cnt,
        q2_gross_revenue_ves=float(q2_gross_q),
        q2_advance_1pct_ves=float(q2_adv),
        q2_sell_orders_count=q2_cnt,
        total_gross_revenue_ves=total_gross_f,
        total_advance_1pct_ves=total_adv_f,
        igtf_taxable_usdt=round(float(igtf_usdt), 4),
        igtf_3pct_estimated_ves=float(igtf_ves),
        bank_volume_excluded_note=(
            "Anticipo 1% SPE calculado estrictamente sobre ventas brutas P2P VET (excluye compras y capital rotado 1.1.01)."
        ),
        taxpayer_type=taxpayer_type,
        spe_advance_applicable=spe_advance_applicable,
        effective_q1_advance_1pct_ves=eff_q1,
        effective_q2_advance_1pct_ves=eff_q2,
        net_margin_pct=net_margin_pct,
        spe_advance_exceeds_margin=exceeds_margin,
        spe_regime_warning=" ".join(warnings_parts),
        igtf_unvalued_count=unvalued_igtf_cnt,
    )

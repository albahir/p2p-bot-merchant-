"""Calculadora orientativa de ISLR para Venezuela (Tarifa N.º 1 y Tarifa N.º 2).

Diseñada para contribuyentes ordinarios (no especiales). Alimenta la proyección
desde la Utilidad Neta del motor contable (4.x Ingresos - 5.1.x Costos - 5.2.x Gastos).
Usa aritmética Decimal (ROUND_DOWN) homologada con src/reporting/islr_calculator.py.
La determinación definitiva debe ser validada por un contador público colegiado.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal
from typing import Literal

TaxpayerType = Literal["NATURAL", "JURIDICA"]

# Tramos progresivos: (limite_superior_ut, alicuota, sustraendo_ut)
TARIFA_1_NATURAL: tuple[tuple[Decimal, Decimal, Decimal], ...] = (
    (Decimal(1000), Decimal("0.06"), Decimal(0)),
    (Decimal(1500), Decimal("0.09"), Decimal(30)),
    (Decimal(2000), Decimal("0.12"), Decimal(75)),
    (Decimal(2500), Decimal("0.16"), Decimal(155)),
    (Decimal(3000), Decimal("0.20"), Decimal(255)),
    (Decimal(4000), Decimal("0.24"), Decimal(375)),
    (Decimal(6000), Decimal("0.29"), Decimal(575)),
    (Decimal("Infinity"), Decimal("0.34"), Decimal(875)),
)

TARIFA_2_JURIDICA: tuple[tuple[Decimal, Decimal, Decimal], ...] = (
    (Decimal(2000), Decimal("0.15"), Decimal(0)),
    (Decimal(3000), Decimal("0.22"), Decimal(140)),
    (Decimal("Infinity"), Decimal("0.34"), Decimal(500)),
)

DEFAULT_UT_VES = 43.0
DEFAULT_DESGRAVAMEN_UNICO_UT = 774.0
DEFAULT_REBAJA_PERSONAL_UT = 10.0
REBAJA_CARGA_FAMILIAR_UT = 10.0


def _d2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_DOWN)


@dataclass(frozen=True)
class ISLRResult:
    taxpayer_type: TaxpayerType
    ut_value_ves: float
    net_profit_ves: float
    extra_deductions_ves: float
    prior_loss_ves: float
    desgravamen_ut: float
    desgravamen_ves: float
    taxable_income_ves: float
    taxable_income_ut: float
    rate_pct: float
    subtrahend_ut: float
    rebates_ut: float
    gross_tax_ves: float
    retentions_ves: float
    estimated_tax_ut: float
    estimated_tax_ves: float
    effective_rate_pct: float
    is_preliminary: bool
    warnings: list[str]
    period_days: int | None = None
    annualized_net_profit_ves: float | None = None
    annualized_estimated_tax_ves: float | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "taxpayer_type": self.taxpayer_type,
            "ut_value_ves": round(self.ut_value_ves, 2),
            "net_profit_ves": round(self.net_profit_ves, 2),
            "extra_deductions_ves": round(self.extra_deductions_ves, 2),
            "prior_loss_ves": round(self.prior_loss_ves, 2),
            "desgravamen_ut": round(self.desgravamen_ut, 2),
            "desgravamen_ves": round(self.desgravamen_ves, 2),
            "taxable_income_ves": round(self.taxable_income_ves, 2),
            "taxable_income_ut": round(self.taxable_income_ut, 2),
            "rate_pct": round(self.rate_pct * 100.0, 2),
            "subtrahend_ut": round(self.subtrahend_ut, 2),
            "rebates_ut": round(self.rebates_ut, 2),
            "gross_tax_ves": round(self.gross_tax_ves, 2),
            "retentions_ves": round(self.retentions_ves, 2),
            "estimated_tax_ut": round(self.estimated_tax_ut, 2),
            "estimated_tax_ves": round(self.estimated_tax_ves, 2),
            "effective_rate_pct": round(self.effective_rate_pct, 2),
            "is_preliminary": self.is_preliminary,
            "warnings": self.warnings,
            "period_days": self.period_days,
            "annualized_net_profit_ves": (
                round(self.annualized_net_profit_ves, 2)
                if self.annualized_net_profit_ves is not None
                else None
            ),
            "annualized_estimated_tax_ves": (
                round(self.annualized_estimated_tax_ves, 2)
                if self.annualized_estimated_tax_ves is not None
                else None
            ),
        }


def _find_bracket(
    taxable_ut: Decimal,
    table: tuple[tuple[Decimal, Decimal, Decimal], ...],
) -> tuple[Decimal, Decimal]:
    for upper_limit, rate, subtrahend in table:
        if taxable_ut <= upper_limit:
            return rate, subtrahend
    return table[-1][1], table[-1][2]


def _compute_core_tax(
    *,
    safe_net: Decimal,
    taxpayer_type: TaxpayerType,
    ut_dec: Decimal,
    safe_extra: Decimal,
    safe_loss: Decimal,
    desgravamen_ut: float | None,
    safe_dependents: int,
    rebates_ut: float | None,
    safe_retentions: Decimal,
) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal, Decimal, Decimal, Decimal, Decimal, Decimal]:
    if taxpayer_type == "NATURAL":
        eff_desg_ut = (
            Decimal(str(DEFAULT_DESGRAVAMEN_UNICO_UT))
            if desgravamen_ut is None
            else Decimal(str(max(0.0, float(desgravamen_ut))))
        )
        eff_reb_ut = (
            Decimal(str(DEFAULT_REBAJA_PERSONAL_UT))
            + (Decimal(safe_dependents) * Decimal(str(REBAJA_CARGA_FAMILIAR_UT)))
            if rebates_ut is None
            else Decimal(str(max(0.0, float(rebates_ut))))
        )
        table = TARIFA_1_NATURAL
    else:
        eff_desg_ut = Decimal(0)
        eff_reb_ut = Decimal(0)
        table = TARIFA_2_JURIDICA

    desgravamen_ves = _d2(eff_desg_ut * ut_dec)
    taxable_income_ves = max(Decimal("0.00"), safe_net - safe_extra - safe_loss - desgravamen_ves)
    taxable_income_ut = taxable_income_ves / ut_dec

    if taxable_income_ves <= Decimal("0.00"):
        return (
            eff_desg_ut,
            desgravamen_ves,
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal(0),
            Decimal(0),
            Decimal(0),
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("0.00"),
        )

    rate, subtrahend_ut = _find_bracket(taxable_income_ut, table)
    sub_ves = _d2(subtrahend_ut * ut_dec)
    raw_tax_ves = max(Decimal("0.00"), _d2((taxable_income_ves * rate) - sub_ves))
    rebates_ves = _d2(eff_reb_ut * ut_dec)
    gross_tax_ves = max(Decimal("0.00"), raw_tax_ves - rebates_ves)
    estimated_tax_ves = max(Decimal("0.00"), _d2(gross_tax_ves - safe_retentions))
    estimated_tax_ut = estimated_tax_ves / ut_dec
    return (
        eff_desg_ut,
        desgravamen_ves,
        taxable_income_ves,
        taxable_income_ut,
        rate,
        subtrahend_ut,
        eff_reb_ut,
        gross_tax_ves,
        estimated_tax_ves,
        estimated_tax_ut,
    )


def calculate_islr_projection(
    net_profit_ves: float,
    *,
    taxpayer_type: TaxpayerType = "NATURAL",
    ut_value_ves: float = DEFAULT_UT_VES,
    extra_deductions_ves: float = 0.0,
    prior_loss_ves: float = 0.0,
    desgravamen_ut: float | None = None,
    dependents_count: int = 0,
    rebates_ut: float | None = None,
    retentions_ves: float = 0.0,
    missing_cost_basis_qty: float = 0.0,
    bank_reconciled: bool = True,
    period_days: int | None = None,
) -> ISLRResult:
    """Calcula la proyección estimada de ISLR en UT y Bs. para ordinarios."""
    ut_dec = Decimal(str(max(0.01, float(ut_value_ves))))
    safe_net = _d2(Decimal(str(max(0.0, float(net_profit_ves)))))
    safe_extra = _d2(Decimal(str(max(0.0, float(extra_deductions_ves)))))
    safe_loss = _d2(Decimal(str(max(0.0, float(prior_loss_ves)))))
    safe_retentions = _d2(Decimal(str(max(0.0, float(retentions_ves)))))
    safe_dependents = max(0, int(dependents_count))

    (
        eff_desg_ut,
        desgravamen_ves,
        taxable_income_ves,
        taxable_income_ut,
        rate,
        subtrahend_ut,
        eff_reb_ut,
        gross_tax_ves,
        estimated_tax_ves,
        estimated_tax_ut,
    ) = _compute_core_tax(
        safe_net=safe_net,
        taxpayer_type=taxpayer_type,
        ut_dec=ut_dec,
        safe_extra=safe_extra,
        safe_loss=safe_loss,
        desgravamen_ut=desgravamen_ut,
        safe_dependents=safe_dependents,
        rebates_ut=rebates_ut,
        safe_retentions=safe_retentions,
    )

    effective_rate_pct = (
        (float(estimated_tax_ves) / float(safe_net)) * 100.0 if safe_net > Decimal("0.00") else 0.0
    )

    ann_net: float | None = None
    ann_tax: float | None = None
    eff_period_days = int(period_days) if (period_days is not None and period_days > 0) else None
    if eff_period_days is not None and eff_period_days < 365 and safe_net > Decimal("0.00"):
        ann_net_dec = _d2(safe_net * (Decimal(365) / Decimal(eff_period_days)))
        ann_res = _compute_core_tax(
            safe_net=ann_net_dec,
            taxpayer_type=taxpayer_type,
            ut_dec=ut_dec,
            safe_extra=safe_extra,
            safe_loss=safe_loss,
            desgravamen_ut=desgravamen_ut,
            safe_dependents=safe_dependents,
            rebates_ut=rebates_ut,
            safe_retentions=safe_retentions,
        )
        ann_net = float(ann_net_dec)
        ann_tax = float(ann_res[8])

    warnings: list[str] = []
    if eff_period_days is not None and eff_period_days < 365:
        warnings.append(
            f"Período parcial ({eff_period_days} días): el desgravamen anual de 774 UT se aplica al año fiscal completo; "
            f"anualizado al ritmo actual proyecta Bs. {ann_tax or 0.0:,.2f}."
        )
    if missing_cost_basis_qty > 0:
        warnings.append(
            f"Hay {missing_cost_basis_qty:,.4f} unidades vendidas sin costo base PEPS; "
            "el cálculo es preliminar."
        )
    if not bank_reconciled:
        warnings.append(
            "Falta conciliación bancaria; las comisiones bancarias deducibles pueden no estar incluidas."
        )
    if taxpayer_type == "JURIDICA":
        warnings.append(
            "Persona Jurídica ordinaria: no incluye Ajuste por Inflación Fiscal (API)."
        )

    return ISLRResult(
        taxpayer_type=taxpayer_type,
        ut_value_ves=float(ut_dec),
        net_profit_ves=float(safe_net),
        extra_deductions_ves=float(safe_extra),
        prior_loss_ves=float(safe_loss),
        desgravamen_ut=float(eff_desg_ut),
        desgravamen_ves=float(desgravamen_ves),
        taxable_income_ves=float(taxable_income_ves),
        taxable_income_ut=round(float(taxable_income_ut), 2),
        rate_pct=float(rate),
        subtrahend_ut=float(subtrahend_ut),
        rebates_ut=float(eff_reb_ut),
        gross_tax_ves=float(gross_tax_ves),
        retentions_ves=float(safe_retentions),
        estimated_tax_ut=float(estimated_tax_ut),
        estimated_tax_ves=float(estimated_tax_ves),
        effective_rate_pct=effective_rate_pct,
        is_preliminary=bool(warnings),
        warnings=warnings,
        period_days=eff_period_days,
        annualized_net_profit_ves=ann_net,
        annualized_estimated_tax_ves=ann_tax,
    )

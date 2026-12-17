"""Calculadora orientativa de ISLR para Venezuela (Tarifa N.º 1 y Tarifa N.º 2).

Diseñada para contribuyentes ordinarios (no especiales). Alimenta la proyección
desde la Utilidad Neta del motor contable (4.x Ingresos - 5.1.x Costos - 5.2.x Gastos).
La determinación definitiva debe ser validada por un contador público colegiado.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

TaxpayerType = Literal["NATURAL", "JURIDICA"]

# Tramos progresivos: (limite_superior_ut, alicuota, sustraendo_ut)
TARIFA_1_NATURAL: tuple[tuple[float, float, float], ...] = (
    (1000.0, 0.06, 0.0),
    (1500.0, 0.09, 30.0),
    (2000.0, 0.12, 75.0),
    (2500.0, 0.16, 155.0),
    (3000.0, 0.20, 255.0),
    (4000.0, 0.24, 375.0),
    (6000.0, 0.29, 575.0),
    (float("inf"), 0.34, 875.0),
)

TARIFA_2_JURIDICA: tuple[tuple[float, float, float], ...] = (
    (2000.0, 0.15, 0.0),
    (3000.0, 0.22, 140.0),
    (float("inf"), 0.34, 500.0),
)

DEFAULT_UT_VES = 43.0
DEFAULT_DESGRAVAMEN_UNICO_UT = 774.0
DEFAULT_REBAJA_PERSONAL_UT = 10.0
REBAJA_CARGA_FAMILIAR_UT = 10.0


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
        }


def _find_bracket(
    taxable_ut: float,
    table: tuple[tuple[float, float, float], ...],
) -> tuple[float, float]:
    for upper_limit, rate, subtrahend in table:
        if taxable_ut <= upper_limit:
            return rate, subtrahend
    return table[-1][1], table[-1][2]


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
) -> ISLRResult:
    """Calcula la proyección estimada de ISLR en UT y Bs. para ordinarios."""
    safe_ut = max(0.01, float(ut_value_ves))
    safe_net = max(0.0, float(net_profit_ves))
    safe_extra = max(0.0, float(extra_deductions_ves))
    safe_loss = max(0.0, float(prior_loss_ves))
    safe_retentions = max(0.0, float(retentions_ves))
    safe_dependents = max(0, int(dependents_count))

    if taxpayer_type == "NATURAL":
        eff_desgravamen_ut = (
            DEFAULT_DESGRAVAMEN_UNICO_UT
            if desgravamen_ut is None
            else max(0.0, float(desgravamen_ut))
        )
        eff_rebates_ut = (
            DEFAULT_REBAJA_PERSONAL_UT + (safe_dependents * REBAJA_CARGA_FAMILIAR_UT)
            if rebates_ut is None
            else max(0.0, float(rebates_ut))
        )
        table = TARIFA_1_NATURAL
    else:
        eff_desgravamen_ut = 0.0
        eff_rebates_ut = 0.0
        table = TARIFA_2_JURIDICA

    desgravamen_ves = eff_desgravamen_ut * safe_ut
    taxable_income_ves = max(0.0, safe_net - safe_extra - safe_loss - desgravamen_ves)
    taxable_income_ut = taxable_income_ves / safe_ut

    rate, subtrahend_ut = _find_bracket(taxable_income_ut, table)
    raw_tax_ut = max(0.0, (taxable_income_ut * rate) - subtrahend_ut)
    tax_after_rebates_ut = max(0.0, raw_tax_ut - eff_rebates_ut)
    gross_tax_ves = tax_after_rebates_ut * safe_ut

    estimated_tax_ves = max(0.0, gross_tax_ves - safe_retentions)
    estimated_tax_ut = estimated_tax_ves / safe_ut

    effective_rate_pct = (
        (estimated_tax_ves / safe_net) * 100.0 if safe_net > 0 else 0.0
    )

    warnings: list[str] = []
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
        ut_value_ves=safe_ut,
        net_profit_ves=safe_net,
        extra_deductions_ves=safe_extra,
        prior_loss_ves=safe_loss,
        desgravamen_ut=eff_desgravamen_ut,
        desgravamen_ves=desgravamen_ves,
        taxable_income_ves=taxable_income_ves,
        taxable_income_ut=taxable_income_ut,
        rate_pct=rate,
        subtrahend_ut=subtrahend_ut,
        rebates_ut=eff_rebates_ut,
        gross_tax_ves=gross_tax_ves,
        retentions_ves=safe_retentions,
        estimated_tax_ut=estimated_tax_ut,
        estimated_tax_ves=estimated_tax_ves,
        effective_rate_pct=effective_rate_pct,
        is_preliminary=bool(warnings),
        warnings=warnings,
    )

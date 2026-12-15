"""Tests unitarios para el motor fiscal (FIFO vs Costo Promedio y generación de informe Excel)."""

import os
from datetime import UTC, datetime

import openpyxl
import pytest

from src.data.models import Order
from src.reporting.excel_reporter import ExcelReporter
from src.reporting.tax_engine import (
    FIFOCostMethod,
    WeightedAverageCostMethod,
    calculate_peps_summary,
)


def test_fifo_vs_average_cost_calculations():
    orders = [
        Order(order_number="BUY_1", trade_type="BUY", asset="USDT", fiat="VES", fiat_amount=3500.0, crypto_amount=100.0, unit_price=35.0, fee_fiat=10.0, bcv_rate=35.0, order_status="COMPLETED", created_at=datetime.now(UTC)),
        Order(order_number="BUY_2", trade_type="BUY", asset="USDT", fiat="VES", fiat_amount=4000.0, crypto_amount=100.0, unit_price=40.0, fee_fiat=10.0, bcv_rate=40.0, order_status="COMPLETED", created_at=datetime.now(UTC)),
        Order(order_number="SELL_1", trade_type="SELL", asset="USDT", fiat="VES", fiat_amount=6750.0, crypto_amount=150.0, unit_price=45.0, fee_fiat=15.0, bcv_rate=40.0, order_status="COMPLETED", created_at=datetime.now(UTC)),
    ]

    fifo = FIFOCostMethod()
    fifo_results = fifo.process_orders(orders)
    assert len(fifo_results) == 1
    assert fifo_results[0].acquisition_cost_fiat == 5515.0
    assert fifo_results[0].net_profit_fiat == 1220.0

    avg = WeightedAverageCostMethod()
    avg_results = avg.process_orders(orders)
    assert len(avg_results) == 1
    assert avg_results[0].acquisition_cost_fiat == 5640.0
    assert avg_results[0].net_profit_fiat == 1095.0

    assert fifo_results[0].created_at is not None
    assert avg_results[0].created_at is not None
    assert fifo_results[0].net_profit_fiat != avg_results[0].net_profit_fiat

def test_excel_report_generation(tmp_path):
    fixed_time = datetime(2026, 10, 15, 14, 30, 0, tzinfo=UTC)
    orders = [
        Order(order_number="BUY_1", trade_type="BUY", asset="USDT", fiat="VES", fiat_amount=3500.0, crypto_amount=100.0, unit_price=35.0, fee_fiat=0.0, bcv_rate=35.0, order_status="COMPLETED", created_at=fixed_time),
        Order(order_number="SELL_1", trade_type="SELL", asset="USDT", fiat="VES", fiat_amount=3700.0, crypto_amount=100.0, unit_price=37.0, fee_fiat=0.0, bcv_rate=35.0, order_status="COMPLETED", created_at=fixed_time),
    ]
    fifo = FIFOCostMethod()
    results = fifo.process_orders(orders)

    output_file = str(tmp_path / "test_tax_report.xlsx")
    ExcelReporter.generate_tax_report(results, output_file)

    assert os.path.exists(output_file)
    wb = openpyxl.load_workbook(output_file)
    assert "Detalle" in wb.sheetnames
    assert "Resumen" in wb.sheetnames
    ws_detalle = wb["Detalle"]
    assert ws_detalle.cell(row=1, column=1).value == "Fecha y Hora (UTC)"
    assert ws_detalle.cell(row=2, column=1).value == "2026-10-15 14:30:00"


def test_peps_buy_only_returns_strict_zero_gross_profit_and_separates_deductibles():
    """(a) Solo compras (0 ventas): gross_peps_profit_ves == 0.00 y net_profit_ves = -deductibles_ves."""
    dt = datetime(2026, 12, 10, 14, 0, tzinfo=UTC)
    buys = [
        Order(
            order_number=f"BUY-ONLY-{i}",
            trade_type="BUY",
            asset="USDT",
            fiat="VES",
            fiat_amount=13_190.0,
            crypto_amount=13.19,
            unit_price=1_000.0,
            fee_crypto=0.06,
            fee_fiat=60.0,
            bcv_rate=900.0,
            order_status="COMPLETED",
            created_at=dt,
        )
        for i in range(1, 4)
    ]

    summary = calculate_peps_summary(
        buys,
        bank_fees_ves=6_043.57,
        fallback_bcv_rate=900.0,
        reference_usdt_rate=1_000.0,
    )
    assert summary.gross_peps_profit_ves == 0.0
    assert summary.binance_fees_ves == 0.0
    assert summary.bank_fees_ves == pytest.approx(6_043.57, abs=0.01)
    assert summary.deductibles_ves == pytest.approx(6_043.57, abs=0.01)
    assert summary.net_profit_ves == pytest.approx(-6_043.57, abs=0.01)
    assert summary.net_profit_usd == pytest.approx(-6_043.57 / 900.0, abs=0.01)
    assert summary.uncovered_usdt == 0.0
    assert summary.has_missing_cost_basis is False
    assert summary.gross_operating_profit_usdt == 0.0
    assert summary.net_operating_profit_usdt == pytest.approx(-6.04357, abs=1e-4)


def test_peps_orphan_and_partial_sell_never_assumes_zero_cost_and_supports_initial_dict():
    """(b) Venta huérfana sin lotes no infla ganancia contra costo 0; venta parcial solo cuenta proporción cubierta."""
    dt = datetime(2026, 12, 10, 16, 0, tzinfo=UTC)
    orphan_sell = Order(
        order_number="ORPHAN-SELL-1",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=55_000.0,
        crypto_amount=50.0,
        unit_price=1_100.0,
        fee_crypto=0.06,
        fee_fiat=66.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=dt,
    )

    fifo_empty = FIFOCostMethod()
    res_empty = fifo_empty.process_orders([orphan_sell])
    summary_empty = fifo_empty.build_summary()
    assert res_empty[0].gross_peps_profit_fiat == 0.0
    assert res_empty[0].uncovered_usdt == pytest.approx(50.06, abs=1e-6)
    assert res_empty[0].has_missing_cost_basis is True
    assert summary_empty.gross_peps_profit_ves == 0.0
    assert summary_empty.uncovered_usdt == pytest.approx(50.06, abs=1e-6)
    assert summary_empty.has_missing_cost_basis is True
    assert summary_empty.gross_operating_profit_usdt == 0.0

    # Parcial con initial_inventory como dict {usdt, avg_cost_ves}: 40 USDT de 80 USDT totales (50%)
    partial_sell = Order(
        order_number="PARTIAL-SELL-1",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=87_934.0,
        crypto_amount=79.94,
        unit_price=1_100.0,
        fee_crypto=0.06,
        fee_fiat=66.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=dt,
    )
    fifo_partial = FIFOCostMethod(initial_inventory={"usdt": 40.0, "avg_cost_ves": 1_000.0})
    fifo_partial.process_orders([partial_sell])
    summary_partial = fifo_partial.build_summary()

    # Proporción cubierta = 40 / 80 = 0.50 -> ingreso_cubierto = 43,967 - costo 40,000 = 3,967.00 Bs
    assert summary_partial.gross_peps_profit_ves == pytest.approx(3_967.00, abs=0.01)
    assert summary_partial.uncovered_usdt == pytest.approx(40.0, abs=1e-6)
    assert summary_partial.has_missing_cost_basis is True
    assert summary_partial.gross_operating_profit_usdt == pytest.approx(3_967.00 / 1_100.0, abs=1e-4)


def test_peps_full_cycle_with_commissions_and_operating_profit_usdt():
    """(c) Ciclo compra+venta con comisión Binance y banco cuadra gross_peps_profit_ves y net_operating_profit_usdt."""
    orders = [
        Order(
            order_number="CYC-BUY",
            trade_type="BUY",
            asset="USDT",
            fiat="VES",
            fiat_amount=100_000.0,
            crypto_amount=100.0,
            unit_price=1_000.0,
            fee_crypto=0.25,
            fee_fiat=250.0,
            bcv_rate=900.0,
            order_status="COMPLETED",
            created_at=datetime(2026, 12, 5, 14, 0, tzinfo=UTC),
        ),
        Order(
            order_number="CYC-SELL",
            trade_type="SELL",
            asset="USDT",
            fiat="VES",
            fiat_amount=109_450.0,
            crypto_amount=99.50,
            unit_price=1_100.0,
            fee_crypto=0.25,
            fee_fiat=275.0,
            bcv_rate=900.0,
            order_status="COMPLETED",
            created_at=datetime(2026, 12, 10, 14, 0, tzinfo=UTC),
        ),
    ]

    summary = calculate_peps_summary(orders, bank_fees_ves=300.00)
    assert summary.gross_peps_profit_ves == pytest.approx(9_700.63, abs=0.01)
    assert summary.deductibles_ves == pytest.approx(550.63, abs=0.01)
    assert summary.net_profit_ves == pytest.approx(9_150.00, abs=0.01)
    assert summary.net_profit_usd == pytest.approx(9_150.00 / 900.0, abs=0.01)
    assert summary.uncovered_usdt == 0.0
    assert summary.has_missing_cost_basis is False
    expected_gross_usdt = (109_450.00 - (100_000.0 * (99.50 / 99.75))) / 1_100.0
    expected_net_usdt = expected_gross_usdt - (0.25 + (300.00 / 1_100.0))
    assert summary.gross_operating_profit_usdt == pytest.approx(expected_gross_usdt, abs=1e-4)
    assert summary.net_operating_profit_usdt == pytest.approx(expected_net_usdt, abs=1e-4)


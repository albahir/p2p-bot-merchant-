# Tasks 028: Refactorización Motor PEPS (`gross_peps_profit_ves`, `uncovered_usdt`, `net_operating_profit_usdt`)

- [x] T-028.1 Escribir pruebas unitarias e integración en rojo (TDD) cubriendo solo compras, venta huérfana sin costo base, inventario inicial `{usdt, avg_cost_ves}`, ciclo completo en USDT/VES y endpoint `/api/fiscal/summary` (`tests/unit/test_tax_engine.py`, `tests/unit/test_orders_30d_180d_bank_parity.py`)
- [x] T-028.2 Refactorizar `FIFOCostMethod`, `WeightedAverageCostMethod`, `TradeResult` y añadir `PEPSSummary` + `_coerce_initial_inventory` en `src/reporting/tax_engine.py`
- [x] T-028.3 Exponer `gross_peps_profit_ves`, `deductibles_ves`, `uncovered_usdt`, `has_missing_cost_basis`, `gross_operating_profit_usdt`, `net_operating_profit_usdt` y `binance_fees_usdt` en `src/reporting/fiscal_reconciler.py` y `src/api/routes/fiscal.py`
- [x] T-028.4 Actualizar tipos en `frontend/src/lib/api.ts` y la tarjeta de ganancias + aviso de costo base faltante en `frontend/src/app/orders/page.tsx` (más prueba frontend en `frontend/tests/`)
- [x] T-028.5 Verificar no regresión (`accounting_engine.py` intacto), ejecutar suite completa de pruebas Python + Frontend + linters + `mypy` + `next build` y auditorías `venezuela-tax-cpa` / `security-review`
- [x] T-028.6 Actualizar `MEMORY.md` y marcar tareas en `tasks.md`

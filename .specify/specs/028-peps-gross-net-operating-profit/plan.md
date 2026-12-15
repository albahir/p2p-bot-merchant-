# Plan 028: Refactorización del Motor PEPS y Vista `/orders`

## 1. Arquitectura de Cambios

1. **`src/reporting/tax_engine.py`**
   - Añadir dataclass `PEPSSummary` con:
     - `gross_peps_profit_ves: float`
     - `binance_fees_ves: float`
     - `binance_fees_usdt: float`
     - `bank_fees_ves: float`
     - `deductibles_ves: float`
     - `net_profit_ves: float`
     - `net_profit_usd: float`
     - `uncovered_usdt: float`
     - `has_missing_cost_basis: bool`
     - `gross_operating_profit_usdt: float`
     - `net_operating_profit_usdt: float`
     - `open_crypto_total: float`
     - `open_cost_total_ves: float`
   - Ampliar `TradeResult` (con defaults retrocompatibles) con:
     - `covered_revenue_fiat: float = 0.0`
     - `gross_peps_profit_fiat: float = 0.0`
     - `uncovered_usdt: float = 0.0`
     - `has_missing_cost_basis: bool = False`
     - `gross_operating_profit_usdt: float = 0.0`
     - `sell_binance_fee_usdt: float = 0.0`
   - Añadir `_coerce_initial_inventory(...)` en `tax_engine.py` para aceptar `list[TaxLot]`, `TaxLot`, `dict` (`{"usdt", "avg_cost_ves"}`), tupla `(usdt, avg_cost_ves)` u objeto con `.usdt` / `.avg_cost_ves`.
   - En `FIFOCostMethod.process_orders` y `WeightedAverageCostMethod.process_orders`:
     - Calcular `total_usdt_salida = sell_amount + fee_crypto`, `por_descontar = remaining_sell + rem_fee`, `usdt_cubierto = max(0.0, total_usdt_salida - por_descontar)`, `proporcion_cubierta = usdt_cubierto / total_usdt_salida` (si `total_usdt_salida > 1e-12`).
     - `covered_revenue = revenue * proporcion_cubierta`
     - `gross_peps_profit_fiat = covered_revenue - matched_cost_fiat`
     - `net_profit = gross_peps_profit_fiat - fee_cost_fiat`
     - `gross_operating_profit_usdt = gross_peps_profit_fiat / sell_price_fiat` (si `sell_price_fiat > 0`)
     - `sell_binance_fee_usdt = fee_crypto` si `fee_crypto > 0` else `(fee_cost_fiat / sell_price_fiat si sell_price_fiat > 0 else 0.0)`
   - Añadir método `build_summary(bank_fees_ves=0.0, reference_usdt_rate=None, fallback_bcv_rate=None) -> PEPSSummary` en `CostMethod` (heredado por `FIFOCostMethod` y `WeightedAverageCostMethod`) + helper público `calculate_peps_summary(...)`.

2. **`src/reporting/fiscal_reconciler.py` y `src/api/routes/fiscal.py`**
   - En `FiscalReconciliationResult` y `FiscalReconciliationResponse`, exponer:
     - `gross_peps_profit_ves`
     - `deductibles_ves`
     - `uncovered_usdt`
     - `has_missing_cost_basis`
     - `gross_operating_profit_usdt`
     - `net_operating_profit_usdt`
     - `binance_fees_usdt`
   - En `FiscalReconciler.reconcile_period`:
     - Calcular `gross_peps_profit_ves = sum(r.gross_peps_profit_fiat for r in trade_results)` (`0.00` si no hay ventas).
     - `deductibles_ves = round(sell_exchange_fees_ves + bank_vouchers_fees, 2)`.
     - `net_profit_ves = round(gross_peps_profit_ves - deductibles_ves, 2)`.
     - Calcular `tasa_usdt_referencia` (precio promedio ponderado de las ventas cubiertas, o `avg_unit_price` del período si no hay ventas) para obtener `net_operating_profit_usdt`.

3. **`frontend/src/lib/api.ts` y `frontend/src/app/orders/page.tsx`**
   - Extender interfaz `FiscalSummary` en `api.ts`.
   - Actualizar tarjeta principal en `/orders` para mostrar **Ganancia Bruta (PEPS / Prom.)**, **Utilidad Neta** y **Ganancia Operativa Real (USDT)**.
   - Actualizar banner de advertencia cuando `has_missing_cost_basis === true`, mostrando `uncovered_usdt` exactos y sugiriendo CSV histórico (`365d+`) o saldo inicial.

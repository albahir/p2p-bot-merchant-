# Spec 028: Refactorización del Motor PEPS (Utilidad Bruta vs Neta, Ventas Huérfanas y Ganancia Real en USDT)

**Estado:** EN PROGRESO (SDD + TDD)  
**Dependencias:** `SPEC-005`, `SPEC-026`, `constitution.md`

---

## QUÉ

Refactorizar el motor PEPS/Promedio en `src/reporting/tax_engine.py` y su exposición en `src/reporting/fiscal_reconciler.py`, `src/api/routes/fiscal.py` y `frontend/src/app/orders/page.tsx` para eliminar tres distorsiones detectadas en el análisis financiero de comerciantes P2P en Venezuela, preservando intacta la contabilidad de partida doble y la cadena `append-only` SHA-256 de `src/reporting/accounting_engine.py`.

---

## Requisitos Funcionales

- **RF-01 — Separación estricta entre Utilidad Bruta PEPS y Utilidad Neta:**
  - `gross_peps_profit_ves`: suma de `(ingreso_cubierto_ves - costo_fifo_ves)` únicamente sobre ventas `COMPLETED` cubiertas por lotes FIFO/Promedio. Cuando hay `0` ventas completadas (por ejemplo, solo órdenes `BUY`), debe ser estrictamente `0.00`.
  - `deductibles_ves`: suma de comisiones Binance de venta (`5.1.02`) + comisiones bancarias conciliadas (`5.2.01`).
  - `net_profit_ves`: `gross_peps_profit_ves - deductibles_ves`.
  - `net_profit_usd`: contravalor fiscal oficial BCV (`net_profit_ves / bcv_rate` sin fallbacks ficticios).
- **RF-02 — Aislamiento de ventas huérfanas (`uncovered_usdt`) e inventario inicial flexible:**
  - Si una orden `SELL` supera la cola disponible de lotes de compra/depósito, el motor **no** debe imputar costo `0` sobre el faltante para inflar la ganancia.
  - Acumular el faltante en `uncovered_usdt` (`usdt_sin_costo_base`), calcular `gross_peps_profit_ves` únicamente sobre `proporcion_cubierta = usdt_cubierto / total_usdt_salida`, y exponer `has_missing_cost_basis = uncovered_usdt > 1e-8`.
  - Soportar `initial_inventory` tanto como lista de `TaxLot` como especificación `{usdt, avg_cost_ves}` (o tupla/objeto equivalente) para inyectar el lote de apertura en la cola antes de procesar órdenes.
- **RF-03 — Ganancia Operativa Real en USDT (poder de reposición):**
  - Acumular `gross_operating_profit_usdt += (ingreso_cubierto_ves - costo_fifo_ves) / precio_unitario_venta_ves` por cada venta cubierta.
  - Calcular `net_operating_profit_usdt` descontando `binance_fees_usdt` (comisiones de venta en USDT sin duplicar comisiones de compra ya absorbidas en el costo unitario del lote) + `bank_fees_ves / tasa_usdt_referencia`.
  - Exponer `gross_peps_profit_ves`, `deductibles_ves`, `uncovered_usdt`, `has_missing_cost_basis`, `gross_operating_profit_usdt`, `net_operating_profit_usdt` y `binance_fees_usdt` en el JSON de `GET /api/fiscal/summary` (y `POST /api/fiscal/reconcile`).
- **RF-04 — Visibilidad en `/orders`:**
  - La tarjeta principal de ganancias en `/orders` debe mostrar **Ganancia Bruta (PEPS/Prom.)** (`gross_peps_profit_ves`), junto a métricas diferenciadas de **Utilidad Neta** (`net_profit_ves`) y **Ganancia Operativa Real** (`net_operating_profit_usdt`).
  - Cuando `has_missing_cost_basis === true`, mostrar un aviso claro indicando cuántos `uncovered_usdt` quedaron sin costo base e invitando a importar histórico CSV (`365d+`) o configurar saldo inicial.

---

## Requisitos No Funcionales

- **RNF-01 (No regresión contable):** Prohibido modificar la lógica `append-only` o el encadenamiento SHA-256 de `src/reporting/accounting_engine.py`.
- **RNF-02 (Compatibilidad retroactiva):** Mantener las firmas existentes de `FIFOCostMethod.process_orders(...) -> list[TradeResult]` y `WeightedAverageCostMethod.process_orders(...) -> list[TradeResult]`, sin romper los reportes SENIAT/Excel/PDF existentes.
- **RNF-03 (Fail-closed):** Si `bcv_rate <= 0`, `net_profit_usd = 0.0`; si no hay tasa USDT de referencia (> 0) para convertir comisiones bancarias a USDT, no dividir por cero.

---

## Criterios de Aceptación

- [x] Escenario (a): solo compras (`0` ventas) → `gross_peps_profit_ves == 0.00` y `net_profit_ves == -deductibles_ves`.
- [x] Escenario (b): venta huérfana sin inventario previo (y venta parcialmente cubierta) → `has_missing_cost_basis is True`, `uncovered_usdt > 0`, y no infla `gross_peps_profit_ves` contra costo `0`.
- [x] Escenario (c): ciclo compra + venta con comisiones Binance y bancarias → cuadre exacto de `gross_peps_profit_ves`, `deductibles_ves`, `net_profit_ves`, `gross_operating_profit_usdt` y `net_operating_profit_usdt`.
- [x] Escenario (d): soporte de `initial_inventory` con `(usdt, avg_cost_ves)` / `{"usdt", "avg_cost_ves"}` cubre ventas iniciales sin falsos faltantes.
- [x] La UI `/orders` compila, pasa `tsc`, `eslint`, `vitest`, `next build` y muestra las tres métricas + aviso de `uncovered_usdt`.

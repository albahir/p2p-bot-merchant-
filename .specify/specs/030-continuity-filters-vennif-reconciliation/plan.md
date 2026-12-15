# Plan 030: Continuidad Contable, Filtros Operativos, Nomenclatura VEN-NIF y Conciliación Multi-Banco / N-a-1

## 1. Esquema de Datos y Migración Segura (`src/data/models.py`, `src/data/database.py`, `src/data/repositories.py`)
1. Añadir a `AccountingPeriodBalance`:
   - `is_manual_opening = Column(Boolean, nullable=False, default=False)`
   - `carried_from_period = Column(String(16), nullable=True)`
   - En `init_db()`: migración idempotente `ALTER TABLE` + backfill inteligente (`is_manual_opening = True` para registros legacy con `initial_usdt > 0` o `initial_banks` con suma `> 0`, `False` para los vacíos en `0`).
2. Actualizar `OrderRepository._build_filtered_query` / `list_paginated` / `get_completed_aggregates` y `GET /api/orders` para aceptar `bank_reconciliation: Literal["ALL", "RECONCILED", "UNRECONCILED"]` mediante subquery `EXISTS`/`NOT EXISTS` sobre `BankVoucher(verification_status="MATCHED", associated_order_number=Order.order_number)`.
3. Actualizar `JournalEntryRepository.list_entries` (opcionalmente con filtro SQL/python seguro de búsqueda y cuenta múltiple).

## 2. Continuidad Contable y Anti-Doble Conteo PEPS (`src/reporting/period_continuity.py`, `accounting_engine.py`, `fiscal_reconciler.py`, `accounting.py`, `fiscal.py`)
1. Crear módulo puro `src/reporting/period_continuity.py`:
   - `resolve_period_continuity(db, user, year, month, cost_method="FIFO", _visited=None) -> PeriodContinuityState`:
     - Determina el punto de arranque (`origin_period`) recorriendo hacia atrás (hasta un máximo acotado de 36 meses o el mes más antiguo con actividad/`AccountingPeriodBalance`) hasta encontrar un mes con `is_manual_opening == True` (o sin actividad anterior).
     - Si el mes consultado tiene `is_manual_opening == True`, retorna sus valores guardados y lote inicial único.
     - Si no tiene apertura manual (`row is None` o `not row.is_manual_opening` y saldos iniciales `0`), calcula recursivamente el mes anterior `prev_period`:
       - Si `prev_row` está cerrado (`is_closed=True`) y tiene `actual_final_usdt`/`actual_final_banks`, usa esos valores como cierre del mes $N$; si está abierto, calcula su cierre teórico con `AccountingEngine.get_live_theoretical_balance(...)`.
       - Para lotes FIFO/AVG, corre `FIFOCostMethod`/`WeightedAverageCostMethod` continuo desde `origin_start_utc` hasta `prev_end_utc` inyectando el lote inicial del `origin_period` **una sola vez**, extrayendo `carried_open_lots: list[TaxLot]` reales y su costo histórico `carried_usdt_cost_ves = round(sum(l.total_cost_fiat for l in carried_open_lots), 2)`.
2. Integrar `resolve_period_continuity` en:
   - `GET /api/accounting/period-config`: si hay saldo arrastrable, retornar `source="carried_over"`, `carried_from=prev_period`, `initial_usdt`, `initial_usdt_cost_ves`, `initial_banks`, `carried_open_lots`.
   - `PUT /api/accounting/period-config`: aceptar `is_manual_opening: bool | None = None`; cuando el usuario fija/edita manualmente saldos iniciales o marca explícitamente corte manual, persistir `is_manual_opening=True`; cuando ejecuta `mark_closed=True` en mes $N$, propagar automáticamente `actual_final_usdt`, costo FIFO remanente y `actual_final_banks` hacia el mes $N+1$ si $N+1$ no existe o está abierto con `not is_manual_opening`.
   - `AccountingEngine._load_period_fifo_inputs`: usar `carried_open_lots` del mes anterior cuando el período es `carried_over` (jamás duplicar lotes ni re-inyectar `initial_usdt` sintético sobre lotes ya contados).
   - `AccountingEngine.get_monthly_ledger_report` / `GET /api/accounting/ledger` y `GET /api/accounting/balances/live`: aplicar el saldo inicial resuelto automáticamente en `1.1.01` y `1.1.05` (y desglose por banco).
   - `FiscalReconciler.reconcile_period` & `GET /api/fiscal/summary`: cuando recibe `carried_open_lots` (o resuelve continuidad mensual), pasar los `open_lots` reales del mes anterior como `initial_lots` sin volver a sumar el historial previo (`history_start_dt = eff_start_dt`) -> **cero doble conteo**.

## 3. Nomenclatura VEN-NIF / SENIAT (`src/reporting/accounting_engine.py`, `excel_reporter.py`, `pdf_reporter.py`)
1. Fijar `1.1.01` consolidado en `calculate_ledger_for_account` y `get_monthly_ledger_report` como `"Bancos Nacionales (VES)"` (y en `pdf_reporter.py` / `excel_reporter.py`). Mantener detalle por banco en asientos individuales y `live-balance`.
2. Helper `_resolve_capital_account_name(eff_uid)` en `AccountingEngine`: consulta `User.tax_id`; si es jurídico (`J`/`G`), `"Capital Social / Aportes de Accionistas"`; si es natural (`V`/`E`/`P`/vacío), `"Patrimonio / Cuenta Capital del Comerciante"`. Usarlo tanto en asientos nuevos de `3.1.01` como en `calculate_ledger_for_account` para `3.1.01`.
3. Actualizar `ACCOUNT_UNMATCHED_DEBIT = "1.1.09"` (`"Egresos Bancarios por Conciliar"`) y conservar `LEGACY_ACCOUNT_UNMATCHED_DEBIT = "5.2.02"`:
   - `record_unmatched_voucher` emite `DEBIT` contra `"1.1.09"`.
   - `record_p2p_trade` detecta asientos provisionales tanto en `"1.1.09"` como en `"5.2.02"` y acredita el código exacto usado por ese voucher (`1.1.09` o `5.2.02`).
   - `excel_reporter.py` y `pdf_reporter.py` reconocen `"1.1.09"` (y `"5.2.02"` histórico).

## 4. Detección de Traspasos Multi-Banco y Conciliación N-a-1 (`statement_importer.py`, `accounting_engine.py`, `accounting.py`, UI)
1. **Detección automática de traspasos (`±24h`, monto `<= 0,05 Bs.`, bancos distintos del usuario):**
   - Añadir campos opcionales a `ParsedStatementRow` / `StatementPreviewRowResponse`: `matched_transfer_bank: str | None = None`, `matched_transfer_voucher_id: int | None = None`, `transfer_badge: str | None = None`.
   - En `BankStatementImporter.preview_from_bytes` y método `detect_interbank_transfers_in_batch`: buscar contrapartida en `existing_vouchers` (de otro banco del mismo usuario no conciliado con P2P) o entre filas de extractos distintos en el mismo lote con sentido opuesto, monto `<= Bs. 0,05` y distancia temporal `<= 24 horas` VET.
   - Marcar `suggested_action = "INTERNAL_TRANSFER"`, `bank_fee_ves = 0.0`, `notes = "Traspaso propio detectado (Banco A -> Banco B)"`.
   - Al confirmar en `commit_rows` (si `matched_transfer_voucher_id` pertenece a un `BankVoucher` `UNMATCHED` del usuario), emitir asiento append-only de reclasificación `1.1.09`/`2.1.09` -> `3.1.01` sobre ese voucher espejo o marcarlo `MATCHED` sin afectar `4.1.01`/`6.1.01`/SPE.
   - Soportar también `POST /api/accounting/statements/preview-multi` (o carga multi-extracto en modal) para detectar al vuelo pares `BDV <-> Mercantil <-> Banesco` antes de commitear.
2. **Cruce bancario N-a-1 (Pagos fraccionados):**
   - En `AccountingEngine.record_p2p_trade`: verificar si `order.order_number` ya tiene asientos previos `ACCOUNT_COGS_P2P` (`6.1.01`) o `ACCOUNT_BINANCE_FEE` (`5.1.02`) en el Libro Diario del usuario; si ya existen, no volver a emitirlos en pagos fraccionados subsecuentes (`2.º`, `3.º` voucher de la misma orden), asentando solo el flujo bancario (`1.1.01`), ingreso (`4.1.01`) / costo inventario parcial (`1.1.05` para BUY) y eventual comisión bancaria `5.2.01` de ese comprobante.
   - En `StatementImportModal` (`frontend/src/components/statement-import-modal.tsx`) + `preview_from_bytes`: mantener accesibles órdenes completadas (y permitir selección múltiple de 2+ filas con suma contra 1 orden P2P en tolerancia `<= max(1.0, fiat * 0.005)` con botón `"Vincular N filas a 1 orden P2P"`).

## 5. Filtros Operativos y Paginación Frontend (`accounting/page.tsx`, `orders/page.tsx`, `statement-import-modal.tsx`, `lib/`)
1. Crear `frontend/src/lib/accounting-filters.ts` (puro y testable con Node `--test`):
   - `filterJournalEntries`, `paginateJournalGroups` (paginación de `50` asientos completos `entry_number` sin partir asientos Debe/Haber), `summarizeJournalEntries`, y `filterWalletMovements` (estado `PENDING`/`CLASSIFIED`, sentido `+`/`-`, canal `Binance Pay`/`On-chain`/`Manual`, texto).
2. Integrar en `frontend/src/app/accounting/page.tsx`: barra de filtros y paginación en **Libro Diario**, filtros en **Movimientos USDT**, y etiqueta `"Arrastrado de {Mes anterior}"` en tarjetas, Cuadre mensual y Libro Mayor.
3. Extender `frontend/src/lib/statement-filters.ts` y `statement-import-modal.tsx`: pestaña/estado `INTERNAL_TRANSFER` (`Traspasos propios`), filtro de **Banco**, búsqueda mejorada por monto exacto/referencia, badge de traspaso detectado y selección N-a-1.
4. Extender `frontend/src/app/orders/page.tsx` y `frontend/src/lib/api.ts`: selector de **Conciliación bancaria** (`Todas`, `Conciliadas con banco`, `Sin conciliar con banco`) sincronizado con `GET /api/orders`.

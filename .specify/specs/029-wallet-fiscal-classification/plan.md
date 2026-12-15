# Plan 029: Bandeja de Clasificación Fiscal (`PENDING` → `CLASSIFIED`)

## 1. Modelo de Datos y Migraciones (`src/data/models.py`, `src/data/database.py`, `src/data/repositories.py`)
1. Añadir a `WalletMovement`:
   - `classification_status = Column(String(20), nullable=False, default="CLASSIFIED")`
   - `fiscal_category = Column(String(40), nullable=True)`
   - `igtf_applicable = Column(Boolean, nullable=False, default=False)`
   - `unit_cost_ves = Column(Numeric(18, 8), nullable=True)`
2. Añadir a `User`:
   - `spe_qualified = Column(Boolean, nullable=True, default=None)`
3. Añadir migraciones no destructivas en `init_db()` (`ALTER TABLE` + backfill `WHERE classification_status IS NULL` / `WHERE igtf_applicable IS NULL`).
4. Actualizar `WalletMovementRepository.list_completed` para excluir `classification_status == "PENDING"` y añadir `count_pending_in_period(...)`.

## 2. Reglas Tributarias, FIFO/AVG y Motor Contable (`islr_calculator.py`, `tax_engine.py`, `accounting_engine.py`, `fiscal_reconciler.py`, Reporters)
1. En `src/reporting/islr_calculator.py`:
   - Definir constantes `WALLET_DEPOSIT_CATEGORIES`, `WALLET_WITHDRAWAL_CATEGORIES`, y helpers `is_user_spe_qualified`, `is_wallet_movement_pending`, `resolve_wallet_igtf_taxable`, `resolve_effective_wallet_unit_cost_ves`.
   - Mantener intactos `extract_wallet_transfer_scope` y `build_wallet_movement_note`.
   - Actualizar `compute_spe_biweekly_metrics` para omitir movimientos `PENDING` y respetar `igtf_applicable` + `spe_qualified`.
2. En `src/reporting/tax_engine.py`:
   - Omitir movimientos `PENDING` en `_build_unified_timeline`.
   - Asegurar que `unit_cost_ves` (`Decimal`) funcione limpiamente en `_lookup_movement_bcv_rate`.
3. En `src/reporting/accounting_engine.py`:
   - Omitir movimientos `PENDING` en `_load_period_fifo_inputs`, `get_live_theoretical_balance`, `record_wallet_movement` y `reconcile_retroactive_sell_adjustments`.
   - Mapear cuentas por `fiscal_category`:
     - `DEPOSIT`: `OWN_TRANSFER` / `CAPITAL_CONTRIBUTION` → `3.1.01`, `DIRECT_INCOME` → `4.1.01`.
     - `WITHDRAWAL`: `OWN_TRANSFER` → `3.1.01`, `BUSINESS_EXPENSE` → `5.2.03`, `THIRD_PARTY_PAYMENT` → `5.2.04`, `OWNER_DRAW` → `3.1.02` (manteniendo fallback `"3.1.01"` para registros legacy sin `fiscal_category`).
   - Actualizar `reverse_wallet_movement_entries` y `reconcile_retroactive_sell_adjustments` para usar la contrapartida real registrada (`3.1.01`/`3.1.02`/`4.1.01`/`5.2.03`/`5.2.04`).
   - Añadir `"3.1.02"`, `"5.2.03"`, `"5.2.04"` a `default_names` en `calculate_ledger_for_account`.
4. En `src/reporting/fiscal_reconciler.py`, `src/api/routes/fiscal.py`, `excel_reporter.py`, `pdf_reporter.py`, `sheets_exporter.py`:
   - Excluir `PENDING` de Kardex/IGTF y exponer `pending_classification_count` + advertencia si `> 0`.
   - Integrar `DIRECT_INCOME` (`4.1.01`) y `BUSINESS_EXPENSE` (`5.2.03`) en ISLR/Estado de Resultados sin distorsionar `gross_peps_profit_ves` P2P ni `OWNER_DRAW` (`3.1.02`).

## 3. Endpoints API (`src/api/routes/accounting.py`, `src/api/schemas/auth.py`, `src/api/routes/auth.py`)
1. `UserPublicResponse` & `RecoveryProfileUpdateRequest`: exponer/editar `spe_qualified` y `is_special_taxpayer`.
2. `sync_binance_pay_movements`: insertar como `PENDING`, eliminar llamada a `AccountingEngine`, devolver `pending_classification_count`.
3. `PATCH /api/accounting/wallet-movements/{movement_id}/classify`: clasificar `PENDING` → `CLASSIFIED` con validaciones Fail-Closed (`404`, `409`, `422`), regla SPE/Ordinario server-side, `unit_cost_ves`, y asiento `record_wallet_movement` + ajuste retroactivo.
4. `POST /api/accounting/wallet-movements`: soportar `fiscal_category` + regla SPE/Ordinario manteniendo retrocompatibilidad con `+ Manual Pay`.
5. `PUT /api/accounting/period-config`: bloquear con `HTTP 409 Conflict` cuando `mark_closed == True` y `pending_classification_count > 0`.

## 4. Frontend (`frontend/src/lib/api.ts`, `frontend/src/app/accounting/page.tsx`, `frontend/src/app/settings/page.tsx`)
1. Actualizar interfaces y cliente API (`classifyWalletMovement`, `spe_qualified`, `pending_classification_count`).
2. Añadir alertas/badges de `PENDING`, botón `Clasificar`, modal de clasificación, visibilidad condicional de IGTF (`Contribuyente Ordinario · IGTF 0%` vs selector SPE) en ambos modales USDT, y candado en modal **Cerrar mes**.
3. Añadir selector de perfil SPE vs Ordinario en `/settings`.

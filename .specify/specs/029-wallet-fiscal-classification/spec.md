# Spec 029: Bandeja de Clasificación Fiscal para Movimientos Cripto (`PENDING` → `CLASSIFIED`)

**Estado:** EN PROGRESO (SDD + TDD)  
**Dependencias:** `SPEC-017`, `SPEC-026`, `SPEC-028`, `constitution.md`

---

## QUÉ

Agregar una bandeja explícita de clasificación fiscal (`PENDING` → `CLASSIFIED`) para los movimientos cripto no-P2P sincronizados desde Binance (`Pay`, depósitos y retiros on-chain), desacoplando la descarga desde Binance API de su asentamiento definitivo en el Libro Diario inmutable (`SHA-256`) y en el Kardex (`FIFO`/`Promedio`). Además, diferenciar estrictamente el perfil tributario del operador (**Contribuyente Ordinario** vs. **Sujeto Pasivo Especial / SPE**) respecto al **3% de IGTF** (Decreto N° 4.972) y agregar un candado Fail-Closed en **Cerrar mes** mientras existan movimientos pendientes.

---

## Requisitos Funcionales

- **RF-01 — Columnas explícitas en `WalletMovement` y perfil SPE en `User`:**
  - `WalletMovement` añade:
    - `classification_status`: `"PENDING"` | `"CLASSIFIED"` (default `"CLASSIFIED"` en BD y migración para no alterar registros históricos ya asentados).
    - `fiscal_category`:
      - Entradas (`DEPOSIT`): `"OWN_TRANSFER"`, `"CAPITAL_CONTRIBUTION"`, `"DIRECT_INCOME"`.
      - Salidas (`WITHDRAWAL`): `"OWN_TRANSFER"`, `"BUSINESS_EXPENSE"`, `"THIRD_PARTY_PAYMENT"`, `"OWNER_DRAW"`.
      - `None` mientras esté `"PENDING"`.
    - `igtf_applicable`: `bool` (`False` por defecto).
    - `unit_cost_ves`: `Decimal | None` (`NUMERIC(18, 8)`) opcional para entradas; cuando es `None`, usa tasa oficial BCV del día VET.
  - `User` añade `spe_qualified` (`Boolean`, nullable `None` = auto por RIF `J`/`G` vs `V`/`E`; explícito `True`/`False` permite configurar SPE u Ordinario independientemente del tipo de persona).
  - Mantener compatibilidad retroactiva con `extract_wallet_transfer_scope` y `build_wallet_movement_note`.

- **RF-02 — Regla Tributaria Contribuyente Ordinario vs. SPE (`IGTF 3%`):**
  - Evaluar `is_user_spe(user)` desde backend en cada operación:
    - **No SPE (Ordinario):** Forzar siempre `igtf_applicable = False` (`0% IGTF`) incluso cuando se clasifique `"BUSINESS_EXPENSE"` o `"THIRD_PARTY_PAYMENT"`. La clasificación sigue determinando ISLR, costo PEPS y separación patrimonio/socio (`3.1.02` vs `5.2.03` vs `3.1.01`).
    - **SPE:** Habilitar `igtf_applicable = True` (`3% IGTF` Decreto N° 4.972) al clasificar `"THIRD_PARTY_PAYMENT"` o `"BUSINESS_EXPENSE"` (y opcional en `"DIRECT_INCOME"`), manteniendo siempre `False` (`0%`) en `"OWN_TRANSFER"`, `"CAPITAL_CONTRIBUTION"` y `"OWNER_DRAW"`.

- **RF-03 — Desacoplamiento en `sync_binance_pay_movements` y exclusión de `PENDING`:**
  - `POST /api/accounting/wallet-movements/sync-binance-pay` inserta nuevos movimientos con `classification_status = "PENDING"`, `fiscal_category = None`, `igtf_applicable = False`, `unit_cost_ves = None`.
  - Prohibido llamar `eng.record_wallet_movement(...)` o `reconcile_retroactive_sell_adjustments(...)` durante el sync.
  - Exponer `pending_classification_count` del período en `SyncBinancePayResponse`, `PeriodConfigResponse` y `FiscalReconciliationResponse`.
  - `+ Manual Pay` (`POST /api/accounting/wallet-movements`) sigue naciendo `"CLASSIFIED"` y asentándose de inmediato porque el usuario ya definió su naturaleza fiscal al crearlo.
  - `tax_engine.py`, `accounting_engine.py`, `fiscal_reconciler.py`, `islr_calculator.py`, `excel_reporter.py`, `pdf_reporter.py` y `sheets_exporter.py` excluyen todo movimiento `"PENDING"` de lotes FIFO/AVG, Libro Diario, saldos teóricos e IGTF definitivo hasta su confirmación.

- **RF-04 — Clasificación inmutable (`PATCH /api/accounting/wallet-movements/{movement_id}/classify`):**
  - Valida propiedad por usuario (`OWASP A01` → `404`), período abierto (`409` si cerrado), estado `"PENDING"` (`409 Conflict` si ya es `"CLASSIFIED"`) y coherencia de `fiscal_category` respecto a `DEPOSIT` / `WITHDRAWAL` (`422`).
  - Persiste `classification_status = "CLASSIFIED"`, `fiscal_category`, `igtf_applicable` (validado según perfil SPE en backend), `unit_cost_ves` y `note`, y ejecuta inmediatamente `eng.record_wallet_movement(...)` + `reconcile_retroactive_sell_adjustments(...)` con cuentas exactas:
    - `DEPOSIT`: `OWN_TRANSFER` / `CAPITAL_CONTRIBUTION` → `1.1.05` / `3.1.01`; `DIRECT_INCOME` → `1.1.05` / `4.1.01`.
    - `WITHDRAWAL`: `OWN_TRANSFER` → `3.1.01` / `1.1.05`; `BUSINESS_EXPENSE` → `5.2.03` / `1.1.05`; `THIRD_PARTY_PAYMENT` → `5.2.04` / `1.1.05`; `OWNER_DRAW` → `3.1.02` / `1.1.05`.

- **RF-05 — Candado Fiscal en «Cerrar mes» (`PUT /api/accounting/period-config`):**
  - Al recibir `mark_closed = True`, verificar si existen `wallet_movements` en el período (VET) con `classification_status == "PENDING"`.
  - Si existe `>= 1` pendiente, bloquear con `HTTP 409 Conflict` indicando el número exacto de movimientos sin clasificar.

- **RF-06 — Interfaz `/accounting` y `/settings`:**
  - En resumen superior y pestaña **USDT** de `/accounting`: badge/alerta con `pending_classification_count`, botón **"Clasificar"** en filas `PENDING`, modal de clasificación por sentido con categoría, costo unitario real (con sugerencia BCV) y nota.
  - **Visibilidad IGTF (manual y clasificación):** Si el perfil **no es SPE**, ocultar selector `3% IGTF` y mostrar solo `"Contribuyente Ordinario · IGTF 0%"`. Solo mostrar selector `0% vs 3% IGTF` cuando el perfil es SPE.
  - En modal **Cerrar mes**: si `pending_classification_count > 0`, mostrar advertencia y deshabilitar **Confirmar Sello Contable**.
  - En `/settings`: selector para calificación tributaria (Auto por RIF / Ordinario / SPE).

---

## Requisitos No Funcionales

- **RNF-01 (Inmutabilidad SHA-256):** Prohibido mutar asientos históricos del Libro Diario; toda reclasificación directa tras `CLASSIFIED` se bloquea con `409 Conflict`, y eliminaciones/retroactivos solo emiten asientos append-only balanceados.
- **RNF-02 (Seguridad OWASP & Aislamiento Multi-Tenant):** Queries siempre filtradas por `user_id`; validación de rol `TRADER` y cálculo de `spe_qualified` / `igtf_applicable` estrictamente server-side.
- **RNF-03 (Rigor Tributario Venezuela):** `OWNER_DRAW` (`3.1.02`) y `OWN_TRANSFER` (`3.1.01`) nunca contaminan gastos deducibles ni margen P2P; `DIRECT_INCOME` (`4.1.01`) y `BUSINESS_EXPENSE` (`5.2.03`) se contabilizan sin alterar la utilidad bruta P2P PEPS ni las comisiones P2P; hora VET (`UTC-4`) y tasa BCV oficial en todo el ciclo.

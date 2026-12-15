# Spec 030: Continuidad Contable Mensual, Filtros Operativos, Nomenclatura VEN-NIF y Conciliación Multi-Banco / N-a-1

**Estado:** EN PROGRESO (SDD + TDD)  
**Dependencias:** `SPEC-024`, `SPEC-026`, `SPEC-028`, `SPEC-029`, `constitution.md`

---

## QUÉ

Completar la continuidad contable automática entre períodos mensuales (sin doble conteo PEPS/FIFO), dotar al Libro Diario, Movimientos USDT, previsualización de Extractos Bancarios y Órdenes de filtros operativos rápidos con paginación para alto volumen, pulir la nomenclatura del Libro Mayor y cuentas transitorias bajo normas VEN-NIF / SENIAT, y acelerar la conciliación bancaria multi-banco (`BDV <-> Mercantil <-> Banesco`) con detección automática de traspasos propios y soporte de pagos fraccionados **N-a-1**, preservando al 100% la inmutabilidad del encadenamiento `append-only` SHA-256 en [`accounting_engine.py`](../../../src/reporting/accounting_engine.py).

---

## Requisitos Funcionales

- **RF-01 — Continuidad contable automática entre meses (USDT y Bancos VES):**
  - El saldo final del mes $N$ (cierre real `actual_final_usdt` / `actual_final_banks` si $N$ está cerrado, o saldo final teórico acumulado si $N$ sigue en curso) pasa **automáticamente** como saldo inicial del mes $N+1$ para `1.1.05` (USDT) y `1.1.01` (desglosado por cada banco: `Banco de Venezuela`, `Mercantil`, `Banesco`, etc.).
  - Añadir bandera explícita `is_manual_opening: bool` (y `carried_from_period: str | None`) en `AccountingPeriodBalance`. Si el mes $N+1$ no tiene fila guardada o tiene una fila sin override manual (`is_manual_opening == False` y saldos iniciales en `0`), al consultar `GET /api/accounting/period-config`, `GET /api/accounting/balances/live`, `GET /api/accounting/ledger` y `GET /api/fiscal/summary` se resuelve y aplica en cadena (acotada al primer período / corte del usuario) el saldo arrastrado desde $N$.
  - Al ejecutar **Cerrar mes** (`PUT /api/accounting/period-config` con `mark_closed=True`) en el mes $N$, propagar/persistir automáticamente `actual_final_usdt` (con su costo histórico FIFO) y `actual_final_banks` en el mes $N+1$ si éste sigue abierto y sin apertura manual (`not is_manual_opening`).
  - Mostrar en `/accounting` la etiqueta discreta `"Arrastrado de {Mes anterior}"` sobre tarjetas superiores, **Cuadre mensual** (`1. SALDO INICIAL DECLARADO (USDT)`) y **Libro Mayor** (`SALDO INICIAL` de `1.1.01`, `1.1.05`), manteniendo edición explícita si el comerciante decide fijar un corte manual.

- **RF-02 — Blindaje anti-doble conteo PEPS (FIFO / Costo Promedio):**
  - En `tax_engine.py`, `accounting_engine.py` y `fiscal_reconciler.py`: el arrastre automático de `initial_usdt` hacia el mes $N+1$ **jamás** duplica lotes FIFO ni re-inyecta un lote sintético encima del historial continuo.
  - Únicamente el período origen (primer período o corte explícito manual más reciente) inyecta el lote de apertura inicial si `initial_usdt > 0`; los meses sucesivos heredan directamente los `open_lots` reales remanentes al cierre del mes $N$ con su costo unitario histórico en VES, conservando exactitud contable tanto en `1.1.05` (Libro Mayor) como en ventas del mes $N+1$.

- **RF-03 — Filtros operativos, búsqueda y paginación en Libro Diario y vistas de alto volumen:**
  - **Libro Diario (`/accounting`):** Barra de filtros + soporte de paginación (`50` asientos completos por página con `Anterior / Siguiente`):
    1. Buscador por texto (`#entry_number`, referencia bancaria/Binance `Ref:`/`u1:PAY:`, concepto o titular).
    2. Selector de Cuenta Contable: `Todas las cuentas`, `1.1.01 Bancos`, `1.1.05 USDT`, `4.1.01 Ventas P2P`, `6.1.01 Costo PEPS`, `5.1.02 Comisiones Binance`, `5.2.01 Comisiones Bancarias`, `5.2.03 / 5.2.04 Gastos/Pagos Cripto`, `3.1.01 / 3.1.02 Patrimonio` y atajo rápido **"Partidas por identificar (`2.1.09` / `1.1.09` / `5.2.02`)"**.
    3. Selector de Banco (`Todos los bancos`, `Banco de Venezuela`, `Mercantil`, `Banesco`).
    4. Rango de fechas VET (`Desde` / `Hasta` `YYYY-MM-DD` dentro del mes).
    5. Botón `Limpiar filtros` + resumen filtrado (`N líneas / M asientos`, suma `Debe` y `Haber` filtrados).
  - **Movimientos USDT (`/accounting`):** Filtros por **Estado** (`Todos`, `Pendientes por clasificar`, `Clasificados`), **Sentido** (`Todos`, `Entradas +`, `Salidas -`), **Canal** (`Todos`, `Binance Pay`, `On-chain TRC20/BSC`, `Manual`) y buscador por contraparte/detalle/txid.
  - **Conciliación Bancaria (`StatementImportModal`):** Filtros por **Estado de cruce** (`Todos`, `Conciliados P2P`, `Sin orden / Por identificar`, `Comisiones banco`, `Traspasos propios`), **Tipo** (`Todos`, `Abonos / Créditos`, `Cargos / Débitos`), **Banco** y búsqueda por referencia o monto exacto (`Bs.`).
  - **Órdenes y ganancias (`/orders` + `GET /api/orders`):** Selector y parámetro `bank_reconciliation` (`ALL` / `RECONCILED` / `UNRECONCILED` -> `Todas`, `Conciliadas con banco`, `Sin conciliar con banco`).

- **RF-04 — Nomenclatura contable VEN-NIF / SENIAT:**
  - **Cuenta `1.1.01` en Libro Mayor:** Nombre consolidado fijo `"Bancos Nacionales (VES)"` (sin heredar el nombre del primer banco que generó asiento), manteniendo el desglose individual en `balances/live` y en cada asiento del Libro Diario.
  - **Cuenta `3.1.01` dinámica según perfil fiscal:**
    - Persona Natural (`DPN-99025`, RIF `V/E/P` o no jurídico): `"Patrimonio / Cuenta Capital del Comerciante"`.
    - Persona Jurídica (`DPJ-99026`, RIF `J/G`): `"Capital Social / Aportes de Accionistas"`.
  - **Cuenta transitoria débito por identificar (`5.2.02 -> 1.1.09`):** Nuevos asientos `P2P_UNMATCHED` de tipo `DEBIT` se registran en `"1.1.09 Egresos Bancarios por Conciliar"` (simétrica con `"2.1.09 Pasivos / Créditos Bancarios por Conciliar"`). Reclasificaciones posteriores acreditan `1.1.09` si el asiento provisional usó `1.1.09`, o `5.2.02` si corresponde a asientos históricos `5.2.02` (retrocompatibilidad total en filtros, reclasificación y reportes).

- **RF-05 — Detección automática de traspasos entre bancos propios (`BDV <-> Mercantil <-> Banesco`):**
  - Detectar automáticamente pares de movimientos entre bancos distintos del mismo usuario con monto idéntico (`abs(diff) <= Bs. 0,05`), sentido opuesto (`DEBIT` en Banco A y `CREDIT` en Banco B) y ventana `±24 horas` VET (tanto contra `BankVoucher` existentes en BD de otros bancos como entre múltiples extractos cargados/previsualizados).
  - Sugerir acción `INTERNAL_TRANSFER` (`3.1.01`, `bank_fee_ves = 0.0`) con badge `"Traspaso propio detectado (Banco A -> Banco B)"` confirmable en 1 clic sin afectar `4.1.01`, `6.1.01` ni umbral SPE.

- **RF-06 — Cruce bancario N-a-1 (Pagos fraccionados contra 1 orden P2P):**
  - Permitir seleccionar `2` o más filas del extracto bancario (`DEBIT` o `CREDIT` homogéneos) cuya suma coincida dentro de tolerancia con el `fiat_amount` de una sola orden P2P `COMPLETED` y vincularlas en bloque (`P2P_MATCH`).
  - `AccountingEngine.record_p2p_trade` asienta el flujo bancario (`1.1.01`) e ingreso parcial (`4.1.01`) o ingreso de costo compra (`1.1.05`) por cada comprobante sin duplicar jamás `6.1.01` (Costo PEPS) ni `5.1.02` (Comisión Binance P2P) cuando múltiples comprobantes apuntan al mismo `order_number`.

---

## Requisitos No Funcionales

- **RNF-01 (Inmutabilidad SHA-256):** Sin modificaciones al algoritmo `_compute_hash` ni a la política `append-only` de `journal_entries`.
- **RNF-02 (Seguridad OWASP & Aislamiento Multi-Tenant):** Todas las consultas de continuidad, filtros, traspasos propios y cruces N-a-1 estrictamente filtradas por `user_id` (`require_trader` / `require_authenticated`). Sin exposición de secretos ni riesgo XSS.
- **RNF-03 (Cumplimiento VEN-NIF / SENIAT):** Hora VET (`UTC-4`), tasa BCV oficial USD, partida doble `Debe == Haber` por `entry_number`, y separación estricta de cuentas transitorias (`1.1.09` / `2.1.09`) frente a gastos reales (`5.2.01`, `5.2.03`).

# MEMORY.md — Memoria Persistente del Proyecto P2P Bot

## 📊 Estado del Proyecto por Paquetes y Tareas

### ✅ Entorno y Verificación Local (ACTIVO)
- **Telegram Configurado**: Chat ID y Allowed User ID configurados como `6326947793`, sesión persistente con connection pooling.
- **Entorno Virtual**: `.venv` configurado y verificado con Python 3.13.
- **Base de Datos**: `p2p_bot.db` (SQLite local) activo y poblado.
- **Punto de Entrada Central**: `src/main.py` (`P2PBotEngine`).
- **Agentes del Sistema (`.github/agents/`)**:
  - `pm.md`: Product Manager.
  - `architect.md`: Arquitecto de Software.
  - `backend.md`: Desarrollador Backend.
  - `frontend.md`: Desarrollador Frontend y UI/UX (Next.js 14, Tailwind CSS, DESIGN.md, Playwright/DevTools).
  - `security.md`: Ingeniero de Ciberseguridad y Auditor Criptográfico (equipado con `security-review`, `jwt-decode`, `jwt-encode`, `jwt-validate`, `Browser DevTools / Playwright MCP` y `Cloudflare MCP`).
  - `qa.md`: QA Tester.
  - `devops.md`: DevOps y Pipelines CI/CD.
  - `researcher.md`: Investigador Técnico & Especialista en Documentación (APIs, benchmarking y cloud).

### 📋 Paquetes en Especificación y Diseño Arquitectónico (PENDIENTE DE IMPLEMENTACIÓN)
- [ ] **Paquete 023 (Sistema de Inteligencia Macroeconómica y Predicción de Mercado USDT con IA — SPEC-023 · 0/26 tareas completadas, solo en especificación)**:
  - **Especificación SDD Formalizada** ([`.specify/specs/023-ai-market-predictor/`](file:///c:/p2p-bot-merchant/.specify/specs/023-ai-market-predictor/)): Creados los artefactos canónicos `spec.md`, `plan.md` y `tasks.md` (26 tareas atómicas ordenadas).
  - **Taxonomía Canónica Macroeconómica** ([`docs/macro_usdt_taxonomy.md`](file:///c:/p2p-bot-merchant/docs/macro_usdt_taxonomy.md)): Documentados los 14 eventos clave de la economía venezolana (intervenciones BCV, liquidez M2, nóminas públicas, bonos Patria, brecha cambiaria), con pesos de impacto, matriz de rezagos temporales (lags) y catálogo de fuentes públicas oficiales y financieras.
  - **Pipeline Desacoplado de 3 Roles Especializados**:
    1. *Buscador / Recopilador*: Gemini 2.0/2.5 Flash / Groq Llama 3.3 70B para ingesta, extracción estructurada JSON y filtrado anti-ruido.
    2. *Analista / Predictor*: DeepSeek-R1 / Gemini 2.5 Flash Thinking para deducción causal monetaria, ponderación de fuerzas alcistas vs bajistas y cálculo de confiabilidad calibrada ($0-100\%$).
    3. *Revisor / Auditor*: Claude 3.5 Sonnet / OpenAI GPT-4o-mini con verificación cruzada entre familias de modelos (*Cross-Family Model Verification*) para veto de alucinaciones y enforcement Fail-Closed.
  - **Motor de Inferencia Round-Robin Multi-Proveedor**: Extensión `MultiProviderAIEngine` con rotación equitativa multi-clave, Circuit Breaker (CLOSED/OPEN/HALF-OPEN), reintentos con backoff exponencial y tolerancia a fallos multi-proveedor (Gemini ➔ Groq ➔ DeepSeek ➔ OpenAI).
  - **Seguridad, Persistencia y Trazabilidad**: Cero Secretos en prompts/logs (`sanitize_message`), persistencia en base de datos (`macro_predictions`) con encadenamiento criptográfico SHA-256 (`prev_hash` ➔ `prediction_hash`) e integraciones con Telegram (`/prediccion`), Dashboard Streamlit y API REST FastAPI.

### ✅ Paquetes Completados
- [x] **Fase 2 WebSocket Multi-Panel + Jerarquía Visual Oficial Binance (`ElMuSa30`), Tolerancia `.005`, Vista Limpia y 2 Filas**:
  - **WebSocket Deduplicado ([`websockets.py`](src/api/routes/websockets.py), [`p2p-panels.ts`](frontend/src/lib/p2p-panels.ts), [`p2p-watch-board.tsx`](frontend/src/components/p2p-watch-board.tsx))**: Añadida suscripción `subscribe_panels` por `/ws/live` con difusión deduplicada (`broadcast_subscribed_panels_once`) cada `2.0s` sin consumir `x-mbx-used-weight` privado; el cliente usa WebSocket primario con respaldo automático del bucle HTTP `2s`.
  - **Insignias `userGrade` y Precisión `.005` ([`spread_monitor.py`](src/core/spread_monitor.py), [`market_analytics.py`](src/core/market_analytics.py), [`schemas/spreads.py`](src/api/schemas/spreads.py), [`api.ts`](frontend/src/lib/api.ts), [`p2p-panels.ts`](frontend/src/lib/p2p-panels.ts))**: Expuestos `user_grade` y `merchant_tier` (`BRONZE`/`SILVER`/`GOLD`) en anuncios; preservados hasta 3 decimales exactos (`_round_ad_price_3` con `ROUND_HALF_UP` y `formatP2PRate`) sin truncar milésimas `.005`, y ajustada tolerancia anti-señuelo a `0.005` (`0,5%`).
  - **Tarjetas Binance, Scrollbars, Vista Limpia, 2 Filas y Limpieza de Matriz ([`globals.css`](frontend/src/app/globals.css), [`p2p-watch-board.tsx`](frontend/src/components/p2p-watch-board.tsx), [`page.tsx`](frontend/src/app/page.tsx))**: Retirados badges `#1`/`#2`, ocultado scrollbar vertical por panel (sin `scrollbar-gutter: stable`) conservando barra horizontal + paneo 2 dedos (`touch-action: pan-x pan-y`), reordenadas tarjetas según Binance (`Nick + Medalla + Verificado` → `Métricas` → `Precio blanco neutro` → `Disponible` → `Límite` → `Bancos + Botón sólido`), pestañas `Comprar | Vender` siempre con color sólido Taker, toggle **`1 fila` / `2 filas`**, botón **`Vista limpia`** (oculta barra superior `Libro de anuncios` + filtros de panel al mismo tiempo con restauración `Esc`) y eliminada la barra de filtros antiguos en `Matriz de Bancos` conservando `Mis bancos`.
  - **Pruebas**: [`test_websocket_panel_stream.py`](tests/unit/test_websocket_panel_stream.py), [`test_p2p_multi_panels.py`](tests/unit/test_p2p_multi_panels.py), [`p2p-panels.test.ts`](frontend/tests/p2p-panels.test.ts) y [`ui-layout-and-copy.test.ts`](frontend/tests/ui-layout-and-copy.test.ts).
- [x] **Fase 1 de Escalado Multi-Usuario en Matriz (Singleflight, Keep-Alive, Circuit Breaker 429 y Jitter)**:
  - **Backend ([`spread_monitor.py`](src/core/spread_monitor.py))**:
    - Añadida coalescencia en vuelo **Singleflight** (`_InFlightPanelCall` + `_PANEL_INFLIGHT` + `_PANEL_CACHE_LOCK`) en `_fetch_raw_panel_upstream` para que solicitudes simultáneas de múltiples usuarios al mismo libro disparen **1 sola** consulta a Binance.
    - Ajustado `PANEL_CACHE_TTL_SECONDS = 1.8`s con expulsión de expirados y límite acotado (`MAX_PANEL_CACHE_ENTRIES = 256`).
    - Añadido cliente Keep-Alive persistente `_get_shared_public_binance_client()` (y `reset_panel_runtime_state()` registrado en `atexit`) reutilizado entre `fetch_multi_panels`, `fetch_filtered_orderbook` y `fetch_live_quotes`.
    - Añadido Circuit Breaker BAPI (`BAPI_RATE_LIMIT_COOLDOWN_SECONDS = 12.0`) ante `HTTP 418/429` (`BinanceWeightExceededError` / `HTTPStatusError`) cortando tormentas de reintentos sin caer en `500`.
  - **Frontend ([`p2p-panels.ts`](frontend/src/lib/p2p-panels.ts), [`p2p-watch-board.tsx`](frontend/src/components/p2p-watch-board.tsx))**:
    - Exportado `computeNextPollDelayMs` con jitter suave (`-10%` a `+20%`) en ciclos saludables para desfasar navegadores y backoff exponencial ante fallos o `>= 50%` de paneles en `error_fallback`.
    - Fijada la cadencia automática en `2s` (`DEFAULT_P2P_REFRESH_MS = 2000`, normalizando cualquier valor legado positivo en `localStorage` a `2000` y preservando `0` para pausa): eliminado el selector desplegable de tasa variable (`1s..20s`) en favor de un botón único accesible `Pausar (2s)` / `Reanudar (2s)` (`aria-pressed`) junto al indicador `En vivo · 2s` / `Pausado`, y retirado el botón `Base 7` de restablecimiento a predeterminados para proteger las configuraciones personalizadas de paneles.
  - **Pruebas**: [`test_p2p_multi_panels.py`](tests/unit/test_p2p_multi_panels.py) (concurrencia `10 -> 1` Singleflight, apertura/recuperación Circuit Breaker `429` y cliente Keep-Alive compartido) + [`p2p-panels.test.ts`](frontend/tests/p2p-panels.test.ts) + [`ui-layout-and-copy.test.ts`](frontend/tests/ui-layout-and-copy.test.ts).
- [x] **Resiliencia en Vivo y Eliminación de Falsos Abort / HTTP 500 en Matriz (`/`)**:
  - **Backend ([`spread_monitor.py`](src/core/spread_monitor.py), [`routes/spreads.py`](src/api/routes/spreads.py), [`binance_schemas.py`](src/core/binance_schemas.py))**:
    - Capturadas excepciones upstream de Binance que antes escapaban al manejador global HTTP 500 (`"Ha ocurrido un error interno en el servidor. La operación fue abortada de forma segura."`): `httpx.HTTPStatusError` (5xx/proxy), `BinanceWeightExceededError` (418/429), `BinanceAuthError` (401/403/451), `BinanceTransientError` (`-1021`) y `RetryError`, degradando limpiamente a `error_fallback`.
    - Evitados bloqueos de ~36s en consultas públicas en vivo (`_search_ads_fast` con `BaseRetrying` + `stop_after_attempt(1)`), acotada la concurrencia a `max_workers=min(4, ...)`, garantizado `client.close()` en `finally:` para evitar fuga de sockets y protegido `_resolve_bcv_with_db_history` con `db.rollback()` + respaldo en vivo/caché ante `SQLAlchemyError`.
  - **Frontend ([`p2p-watch-board.tsx`](frontend/src/components/p2p-watch-board.tsx))**:
    - Postergado el arranque del bucle de refresco hasta completar la hidratación desde `localStorage` (`isHydrated`), eliminando la doble consulta con `abort()` inmediato al montar; normalizado `isAbortLikeError` y añadido aviso no bloqueante cuando algún panel entra en `error_fallback`.
  - **Pruebas**: [`test_p2p_multi_panels.py`](tests/unit/test_p2p_multi_panels.py) (`HTTP 503`, `429`, `403`, `-1021` y `OperationalError` en BCV) y [`ui-layout-and-copy.test.ts`](frontend/tests/ui-layout-and-copy.test.ts).
- [x] **Homologación Global `Compra (Izquierda / Verde)` → `Venta (Derecha / Rojo)` + Filtro Anti-Señuelos y Margen Neto Maker**:
  - **Backend Anti-Señuelo y Limpieza Orgánica en Orderbook/VWAP/Bancos** ([`spread_monitor.py`](src/core/spread_monitor.py), [`market_analytics.py`](src/core/market_analytics.py), [`routes/market.py`](src/api/routes/market.py)):
    - Añadido `SpreadMonitor.select_organic_orderbook_ads` para priorizar anuncios orgánicos sobre `is_promoted` y filtrar el primer señuelo `[0]` con tasa `<85%` y brecha `>0.4%` (`len >= 3`), unificando criterio entre `fetch_live_quotes`, `fetch_filtered_orderbook`, `compute_vwap_for_ticket` y `aggregate_bank_snapshot`.
  - **Matriz y Tablero Multi-Panel P2P** ([`p2p-panels.ts`](frontend/src/lib/p2p-panels.ts), [`p2p-watch-board.tsx`](frontend/src/components/p2p-watch-board.tsx), [`page.tsx`](frontend/src/app/page.tsx)):
    - Homologados `PanelActionDescriptor` (`tone: "emerald" | "rose"`), KPIs `Tu compra` (izquierda, verde `emerald-400`) vs `Tu venta` (derecha, rojo `rose-400`), barra **Flujo en Banco** (unificada sin duplicado, verde Compra izquierda / rojo Venta derecha), tabla/tarjetas **Tasas por banco**, **Ruta óptima** y **Mejores 3 rutas** con convención Compra verde → Venta rojo.
  - **Velas P2P (`/market`)** ([`market/page.tsx`](frontend/src/app/market/page.tsx)):
    - Reordenados de izquierda/arriba hacia derecha/abajo: **Tu Compra (Maker)** (`emerald`, default inicial) antes de **Tu Venta (Maker)** (`rose`) en botones de modo, KPI 1, **Competencia Real** (VWAP), KPI 4 (`C: ... / V: ...`) y **Tasas por banco (1h)** móvil/escritorio.
    - Corregida la lectura de presión en **Tu Competencia de Anuncios** mediante `computeBookFlowSummary(..., isMaker)` para eliminar la inversión respecto a las tarjetas superiores, y añadido **Margen neto (`VIP Tier`)** en KPI 1 usando `calculateP2PCycle` con el nivel/tarifa Maker guardado en `localStorage`.
  - **Calculadora (`/calculator`)** ([`calculator/page.tsx`](frontend/src/app/calculator/page.tsx)):
    - Fijada la tarjeta de **Compra / Recompra USDT** siempre primero (arriba, verde) y **Venta USDT** debajo (rojo) eliminando `order-last`, con etiqueta dinámica `Tasa Recompra (Bs/USDT)` en ciclo `USDT → Bs → USDT` y `Paso 3 • Venta P2P` en ciclo `Bs → USDT → Bs`.
  - **Pruebas**: [`test_spread_monitor.py`](tests/unit/test_spread_monitor.py), [`test_market_analytics.py`](tests/unit/test_market_analytics.py), [`p2p-panels.test.ts`](frontend/tests/p2p-panels.test.ts) y [`ui-layout-and-copy.test.ts`](frontend/tests/ui-layout-and-copy.test.ts).
- [x] **Convención Cromática de Comerciante P2P (Venta = Rojo / Compra y Recompra = Verde) en Velas P2P y Calculadora**:
  - En [`market/page.tsx`](frontend/src/app/market/page.tsx) y [`trading-candles-chart.tsx`](frontend/src/components/trading-candles-chart.tsx): homologados KPIs (`Tu Venta` rojo `rose-400` / `Tu Compra` verde `emerald-400`), botones selectores de modo, tarjetas **Competencia Real**, **Tu Competencia de Anuncios** (cuadros y barra proporcional), tabla **Dinero en el Libro** (`Comp. Compra` verde / `Comp. Venta` rojo), tabla/tarjetas **Tasas por banco (1h)** y curvas de gráfico `Línea`/`Área` manteniendo velas OHLC alcistas/bajistas estándar y accesibilidad WCAG (`>= 4.5:1` en modos `dark` Obsidian Deep y `dim` Slate Dimmed + indicadores iconográficos).
  - En [`calculator/page.tsx`](frontend/src/app/calculator/page.tsx): diferenciadas las piernas comerciales con borde, ícono direccional y tipografía (**Venta USDT** en rojo `rose-400` y **Compra / Recompra USDT** en verde `emerald-400`) en **Parámetros**, **Resumen del ciclo** (`USDT → Bs → USDT` y `Bs → USDT → Bs`), **KPI 2** y **Tasa objetivo** (`Publica recompra` verde / `Publica venta` rojo), manteniendo neutros dorado/acero para controles VIP/Maker/Taker.
- [x] **Tablero Multi-Panel Independiente Binance P2P (7 Paneles por Defecto, Tiempo por Panel, Tasa 1s+, Pantalla Completa y Menú Lateral Retraíble)**:
  - **Backend Batch Multi-Panel, Filtro de Tiempo y Keep-Alive Thread-Safe** ([`binance_schemas.py`](src/core/binance_schemas.py), [`binance_client.py`](src/core/binance_client.py), [`binance_mock.py`](src/core/binance_mock.py), [`spread_monitor.py`](src/core/spread_monitor.py), [`schemas/spreads.py`](src/api/schemas/spreads.py), [`routes/spreads.py`](src/api/routes/spreads.py)):
    - Eliminado el falso positivo donde `monthOrderCount >= 300` marcaba `is_merchant = True` en usuarios no verificados (`userType = "user"`); `_serialize_orderbook_ad` evalúa estrictamente `userType` / `userIdentity` / `classify`, exponiendo `is_pro_merchant`, `is_promoted` (`privilegeDesc`/`privilegeType`), `positive_rate_pct`, `pay_time_limit_min`, `avg_release_min`, `avg_pay_min`, `effective_time_min` y `active_seconds_ago`.
    - Añadido `POST /api/spreads/panels` (`BatchPanelsRequest` de `1..16` paneles con `max_time_min` individual `1..180` min) y `SpreadMonitor.fetch_multi_panels` con deduplicación upstream, pool HTTP Keep-Alive thread-safe (`_http_lock`, 24 conexiones), caché ultra corta `_PANEL_ADS_CACHE` (`PANEL_CACHE_TTL_SECONDS = 0.85s`) para soportar refrescos de `1s`, y métricas (`total_ads`, `best_price`, `vwap_price`, `visible_liquidity_crypto`, `verified_count`, `unverified_count`, `min_available_time_min`).
  - **Tablero Frontend con Contenedores Estéticos, Tasa por Segundo y Pantalla Completa** ([`p2p-panels.ts`](frontend/src/lib/p2p-panels.ts), [`p2p-watch-board.tsx`](frontend/src/components/p2p-watch-board.tsx), [`page.tsx`](frontend/src/app/page.tsx), [`api.ts`](frontend/src/lib/api.ts), [`globals.css`](frontend/src/app/globals.css)):
    - Reemplazados los 2 cuadros fijos anteriores en `/` por `P2PWatchBoard` con **7 paneles independientes por defecto** (`DEFAULT_P2P_PANEL_COUNT = 7`), presets (`2`, `4`, `7`), ampliación dinámica hasta `16` paneles y cada anuncio contenido en su propio card con borde (`.p2p-ad-card`) y barra de acción dedicada sin recorte de botones.
    - Cada panel incluye filtros independientes (`Comprar`/`Vender`, `USDT`/`USDC`, importe exacto en `VES`, banco, tiempo máximo `≤ 3..60 min`, ordenamiento por `Precio`/`Órdenes`/`% Compl.`, `Verif.` y `Sin promo`), persistidos en `localStorage` (`p2p_watch_panels_v1`).
    - Bucle de refresco secuencial no-solapado con `AbortController`, pausa en pestaña oculta y backoff ante error, con tasa fija seleccionable (`1s`, `2s`, `3s`, `5s`, `10s`, `20s`, `Pausa`) en `p2p_panels_refresh_ms`.
    - Botón **`Pantalla completa`** (`createPortal` en `document.body` `fixed inset-0 z-[100]` + botón `Monitor` F11 y cierre con `Escape`) que expande los 7+ paneles a todo el alto y ancho del monitor, y selector táctil en móvil (`390px`).
  - **Menú Lateral Retraíble en Escritorio** ([`app-shell.tsx`](frontend/src/components/app-shell.tsx)): Modo compacto `lg:w-[72px]` / `lg:pl-[72px]` persistido en `p2p_sidebar_collapsed` con traspaso de foco por teclado.
  - **TDD & Auditoría `security-review`**: Suites [`test_p2p_multi_panels.py`](tests/unit/test_p2p_multi_panels.py) y [`p2p-panels.test.ts`](frontend/tests/p2p-panels.test.ts) + [`ui-layout-and-copy.test.ts`](frontend/tests/ui-layout-and-copy.test.ts) (`41/41` tests frontend, `26/26` tests P2P backend, `ruff check .` limpio, `mypy src/ scripts/` en `89` archivos, `next build` `19/19` rutas y `0` secretos/sinks inseguros en código y `.next/static`).
- [x] **Certificación CPA de 5 Casos Borde y Protocolo de Invariantes de 4 Pasos (`tests/unit/test_cpa_certification_5_edge_cases.py`)**:
  - **Caso Borde 1 (Costo real arrastrado en `DEPOSIT SELF_TRANSFER` y partida `1.1.05 ↔ 3.1.01`)**: [`islr_calculator.py`](src/reporting/islr_calculator.py), [`tax_engine.py`](src/reporting/tax_engine.py), [`routes/accounting.py`](src/api/routes/accounting.py) y [`accounting/page.tsx`](frontend/src/app/accounting/page.tsx) permiten registrar costo unitario real (`unit_cost_ves`, persistido vía etiqueta `[COST_VES:...]` sin migración) en traspasos propios evitando ~14,5% de ganancia cambiaria ficticia contra BCV; [`accounting_engine.py`](src/reporting/accounting_engine.py) registra `1.1.05 ↔ 3.1.01` en entradas/salidas USDT (incluyendo `sync_binance_pay_movements`) y reversos append-only al eliminar para mantener `Libro Mayor 1.1.05 == open_cost_total_ves`.
  - **Caso Borde 2 (Identidad SENIAT `712 + 713/715 - 717 = 718/734` al céntimo `< Bs. 0,01`)**: `FIFOCostMethod`, `WeightedAverageCostMethod` y el helper compartido `compute_kardex_wallet_and_inventory_costs` en [`tax_engine.py`](src/reporting/tax_engine.py) acumulan `deposit_cost_total_ves` y `withdrawal_cost_total_ves` al costo histórico exacto descargado, homologando [`excel_reporter.py`](src/reporting/excel_reporter.py), [`pdf_reporter.py`](src/reporting/pdf_reporter.py), [`sheets_exporter.py`](src/reporting/sheets_exporter.py) y [`fiscal_reconciler.py`](src/reporting/fiscal_reconciler.py).
  - **Caso Borde 3 (Desglose `deductible_fees_ves` vs. `informative_cost_fees_ves`)**: [`fiscal_reconciler.py`](src/reporting/fiscal_reconciler.py), [`routes/fiscal.py`](src/api/routes/fiscal.py), [`excel_reporter.py`](src/reporting/excel_reporter.py) (`FEE-POL`), [`api.ts`](frontend/src/lib/api.ts) y [`orders/page.tsx`](frontend/src/app/orders/page.tsx) distinguen comisiones deducidas en resultados (`5.1.02 + 5.2.01`) de las incorporadas al costo/red (`BUY fee_crypto * BCV + retiro fee * BCV`).
  - **Caso Borde 4 (Bloqueo PEPS en UI + Ajuste Retroactivo Idempotente SHA-256)**: En [`accounting/page.tsx`](frontend/src/app/accounting/page.tsx), `hasSealedJournal` (`!isJournalVerifiedForSelection || rawJournalEntries.length > 0`) bloquea el selector a `PEPS (FIFO)` (`Art. 177 RLISLR`) mientras la consulta contextualizada de Libro Diario (`currentJournalScopeKey`) está pendiente, fallida o no vacía (distinguiendo diario confirmado vacío), y expone `ledger_drift_warning` + botón `Ajustar costos retroactivos`; [`accounting_engine.py`](src/reporting/accounting_engine.py) ejecuta `reconcile_retroactive_sell_adjustments` (asientos diferenciales append-only con `reference = order_number` y descripción `"Ajuste retroactivo PEPS..."` en `6.1.01/1.1.05` y `5.1.02/1.1.05` o `2.1.09`) tras sincronizaciones en [`routes/orders.py`](src/api/routes/orders.py), [`routes/accounting.py`](src/api/routes/accounting.py) y `POST /api/accounting/adjust-retroactive-costs`.
  - **Caso Borde 5 (`MonthlyFiscalCloser` VET y línea unificada)**: [`monthly_closer.py`](src/reporting/monthly_closer.py) migra sus límites mensuales de `UTC` a `VET (UTC-4)`, y [`fiscal_reconciler.py`](src/reporting/fiscal_reconciler.py) ejecuta siempre la serie temporal unificada órdenes + billetera (`BUY + SELL + DEPOSIT + WITHDRAWAL`).
  - **Certificación de 4 Pasos**: Verificada en [`test_cpa_certification_5_edge_cases.py`](tests/unit/test_cpa_certification_5_edge_cases.py) y alineada con [`test_full_accounting_simulation.py`](tests/e2e/test_full_accounting_simulation.py) (`1.1.05 == 40,668.00 == Casilla 717` y `6.1.01 == 129,655.00 == Casilla 718/734`).
- [x] **Auditoría de 5 Riesgos Fiscales/Contables, 3 Inconsistencias y Prueba de Oro + 4 Escenarios de Estrés (`tests/test_fiscal_audit.py`)**:
  - **Riesgo 1 (Cero doble deducción en compras) y Prueba de Oro al Céntimo**: Certificado extremo a extremo (`BCV = 900.00`, apertura `1.1.01 = 150,000.00`, `1.1.05 = 0.00`, BUY `100 @ 1,000` c/ `0.25` Binance + `300.00` Pago Móvil, SELL `99.50 @ 1,100` c/ `0.25` Binance + `0.00` banco): `1.1.01 = 159,150.00`, `USDT físico = 0.00`, `FIFO 1.1.05 = 0.00 / 0.00`, `4.1.01 = 109,450.00`, `6.1.01 = 99,749.37`, `5.1.02 = 250.63`, `5.2.01 = 300.00`, `Ganancia Neta = 9,150.00` (nunca `8,925.00`), `3.2.02 = 0.00`, `/orders = 199.50 USDT / Bs. 209,450.00 / Bs. 1,049.87` y `SPE Q1 = 1,094.50 / Q2 = 0.00`.
  - **Riesgo 2 (`WalletMovement` no-P2P en colas PEPS/AVG)**: [`tax_engine.py`](src/reporting/tax_engine.py) incorpora cronológicamente depósitos (valorados a tasa BCV) y retiros (`_build_unified_timeline`), eliminando falsos `inventory_shortfall_crypto` y lotes fantasma; [`fiscal_reconciler.py`](src/reporting/fiscal_reconciler.py) respalda automáticamente faltantes P2P con depósitos históricos a tasa BCV preservando la base P2P pura cuando hay cobertura.
  - **Riesgo 3 (Desacople Libro Diario vs `AVG` / compras retroactivas)**: [`fiscal_reconciler.py`](src/reporting/fiscal_reconciler.py), [`routes/fiscal.py`](src/api/routes/fiscal.py), [`excel_reporter.py`](src/reporting/excel_reporter.py) y [`accounting/page.tsx`](frontend/src/app/accounting/page.tsx) exponen `ledger_cost_drift_ves` y `ledger_drift_warning` sin mutar el historial append-only SHA-256.
  - **Riesgo 4 (Comprobantes `UNMATCHED` y paridad de filtros `/orders`)**: [`fiscal_reconciler.py`](src/reporting/fiscal_reconciler.py) solo deduce en `5.2.01` comprobantes conciliados (`verification_status == "MATCHED"`) acotados al slice de órdenes filtrado; [`routes/fiscal.py`](src/api/routes/fiscal.py), [`api.ts`](frontend/src/lib/api.ts) y [`orders/page.tsx`](frontend/src/app/orders/page.tsx) sincronizan `min_amount`, `max_amount`, `search` y `order_status` entre las 4 tarjetas KPI y la tabla; además [`statement_importer.py`](src/integrations/statement_importer.py) refuerza `_is_fee_already_covered_by_existing_voucher` también dentro de `commit_rows`.
  - **Riesgo 5 (PN `DPN-99025` vs PJ SPE `DPJ-99026` y margen `< 1%`)**: [`islr_calculator.py`](src/reporting/islr_calculator.py) distingue `spe_advance_applicable` por RIF, calcula `net_margin_pct`, detecta `spe_advance_exceeds_margin` y emite alerta de crédito fiscal cuando el anticipo `1%` sobre bruto supera la utilidad neta.
  - **3 Inconsistencias UI/Spread**: Eliminada referencia obsoleta `0.35%` en [`telegram_notifier.py`](src/integrations/telegram_notifier.py), corregido texto bancario `"solo al comprar"` en [`arbitrage_matrix.py`](src/reporting/dashboard/components/arbitrage_matrix.py), unificado cálculo móvil y escritorio con `resolveBestExitRoute` + `calculateP2PCycle` en [`page.tsx`](frontend/src/app/page.tsx) y removidas constantes legadas `820.0` / `"+4.5%"` en [`app.py`](src/reporting/dashboard/app.py).
  - **Validación**: [`test_fiscal_audit.py`](tests/test_fiscal_audit.py) (`10/10`), suite offline backend (`448 passed` excluyendo 7 archivos `TestClient`/`google_oauth` previos en sandbox), `ruff check` limpio, `mypy` (9 módulos modificados) limpio, `npm --prefix frontend test` (`34/34`), `next lint` (`0` errores), `tsc --noEmit` (`0` errores) y `next build` (`19/19` rutas).
- [x] **Auditoría CPA de Invariantes Fiscales, Partida Doble y Cumplimiento SPE Venezuela**:
  - **Física de Inventario PEPS/AVG y Caja (`BUY` / `SELL` sin doble deducción `5.1.02`)**: En [`tax_engine.py`](src/reporting/tax_engine.py), `BUY` con `fee_crypto > 0` capitaliza los USDT físicos netos (`crypto - fee_crypto`) al costo exacto pagado en banco (`fiat_amount`, preservando `fiat + fee_fiat` solo cuando `fee_crypto == 0`), y `SELL` consume del inventario FIFO/AVG tanto la venta como `fee_crypto` a su costo histórico (`open_lots == Kardex == LiveBalance == FiscalReconciler`, garantizando `(Efectivo Final + Inv. Final) - Efectivo Inicial == Utilidad Neta`).
  - **Partida Doble Formal `4.1.01` / `6.1.01` sin parches `3.2.02`**: En [`accounting_engine.py`](src/reporting/accounting_engine.py), las compras (`BUY`) omiten el débito duplicado a `5.1.02`, y las ventas (`SELL`) reconocen `1.1.01` (o reclasifican `2.1.09`) contra `4.1.01 Ingresos Brutos P2P`, `6.1.01 Costo de Ventas P2P` contra `1.1.05`, y `5.1.02` contra `1.1.05`, eliminando saldos negativos en `1.1.05` y diferencias en [`excel_reporter.py`](src/reporting/excel_reporter.py) / [`pdf_reporter.py`](src/reporting/pdf_reporter.py) / [`sheets_exporter.py`](src/reporting/sheets_exporter.py).
  - **Política Cambiaria BCV vs Histórico, `SpreadMonitor` y Sincronización KPI `/orders`**: En [`fiscal_reconciler.py`](src/reporting/fiscal_reconciler.py) y [`islr_calculator.py`](src/reporting/islr_calculator.py), comisiones deducibles `SELL` usan costo histórico PEPS/AVG mientras `total_fees_ves` homologa compras P2P (`fee_crypto`) y retiros a BCV oficial; [`spread_monitor.py`](src/core/spread_monitor.py) elimina la comisión bancaria ficticia al recibir Bs. (`bank_fee_sell_ves = 0.0`, Maker `0.25%`); [`repositories.py`](src/data/repositories.py), [`routes/orders.py`](src/api/routes/orders.py), [`routes/fiscal.py`](src/api/routes/fiscal.py), [`api.ts`](frontend/src/lib/api.ts) y [`orders/page.tsx`](frontend/src/app/orders/page.tsx) unifican filtros de período/banco/tipo y cálculo completo del servidor (`filtered_avg_unit_price`).
  - **Cobertura SPE (`SNAT/2026/00099`) e IGTF 3% (`Decreto 4.972`)**: Calculador quincenal VET (`Q1` días 1–15 / `Q2` 16–fin al `1%` estricto sobre ventas P2P en [`islr_calculator.py`](src/reporting/islr_calculator.py), reportes y tab `FISCAL_6`) más selector de alcance `SELF_TRANSFER` (0%) vs `THIRD_PARTY_PAYMENT` (3% IGTF) en [`routes/accounting.py`](src/api/routes/accounting.py) y [`accounting/page.tsx`](frontend/src/app/accounting/page.tsx), verificado con pruebas de invariantes en [`test_cpa_invariants_audit.py`](tests/unit/test_cpa_invariants_audit.py).
- [x] **Auditoría Integral Contable, Comisiones Binance P2P, Pay In/Out, Google Sheets y Simulación E2E**:
  - **Comisiones C2C, Partida Doble y Kardex/SENIAT**: Alcance por rol (`MAKER` vs `TAKER`) en [`binance_schemas.py`](src/core/binance_schemas.py), [`binance_history_syncer.py`](src/core/binance_history_syncer.py), [`history_ingestor.py`](src/core/history_ingestor.py), [`file_parser.py`](src/core/file_parser.py), [`binance_mock.py`](src/core/binance_mock.py) y [`spread_monitor.py`](src/core/spread_monitor.py) + paridad de rutas óptimas con `calculateP2PCycle` en [`page.tsx`](frontend/src/app/page.tsx); registro automático `5.1.02 / 1.1.05` (y reclasificación de provisionales `2.1.09`/`5.2.02` sin duplicar `1.1.01`) en [`accounting_engine.py`](src/reporting/accounting_engine.py); unificación de `p2p_crypto_fees`, filtro `USDT` + `COMPLETED/SUCCESS` (`repositories.py`), tasa BCV histórica por retiro ([`fiscal_reconciler.py`](src/reporting/fiscal_reconciler.py)) e identidad SENIAT `712 + 713/715 - 717 = 718/734` cuando existen flujos de billetera ([`islr_calculator.py`](src/reporting/islr_calculator.py), [`excel_reporter.py`](src/reporting/excel_reporter.py), [`pdf_reporter.py`](src/reporting/pdf_reporter.py)).
  - **Libro Diario, Período VET (UTC-4) y Conciliación**: Corrección de detección de período y fechas VET (`DD/MM/YYYY`, `YYYY-MM-DD HH:MM`, noche `21:30 VET`) con validación Fail-closed HTTP `422` en [`statement_importer.py`](src/integrations/statement_importer.py) y [`receipt_ocr.py`](src/integrations/receipt_ocr.py); lectura de apertura persistida (`AccountingPeriodBalance`) y cuentas `3.1.01`/`5.2.02`/`2.1.09` en [`routes/accounting.py`](src/api/routes/accounting.py) y [`routes/fiscal.py`](src/api/routes/fiscal.py); cambio automático al `periods_affected` importado y tarjetas bancarias adicionales + normalización `BFC` en [`bank-names.ts`](frontend/src/lib/bank-names.ts) y [`accounting/page.tsx`](frontend/src/app/accounting/page.tsx).
  - **Binance Pay Entradas + Salidas y Retiros**: `sync_time()` previo, `@retry` sobre `-1021`, paginación completa (`startTime`/`offset`) y extracción de tramos `fundsDetail` USDT en [`binance_client.py`](src/core/binance_client.py), contadores explícitos (`pay_in_count`/`pay_out_count`) y visibilidad de advertencias (`"warning"`), junto con botones claros `+ Manual Pay` / `Sync Pay / Retiros` en [`accounting/page.tsx`](frontend/src/app/accounting/page.tsx) y [`api.ts`](frontend/src/lib/api.ts).
  - **Google Sheets por Período, Embellecimiento y Seguridad CWE-1236**: Exportación mensual multi-pestaña (8 hojas con `Detalle P2P`, `Kardex USDT`, `Depósitos y Retiros`, `Conciliación Bancaria`), auto-detección de mes activo, un solo `batch_update` (`es_VE`, `America/Caracas`, encabezados `#0F172A`, fila congelada, filtros, anchos, formato `@` en IDs, fórmulas `=SUM(...)` y sanitización `_safe_cell_text`) en [`sheets_exporter.py`](src/reporting/sheets_exporter.py), [`schemas/settings.py`](src/api/schemas/settings.py), [`routes/settings.py`](src/api/routes/settings.py), [`sheets/page.tsx`](frontend/src/app/sheets/page.tsx) y acceso directo `Sheets` en `/accounting`.
  - **Simulación E2E y Validación**: Simulación completa en [`test_full_accounting_simulation.py`](tests/e2e/test_full_accounting_simulation.py) + suites unitarias (`test_audit_fees_and_parity.py`, `test_block1_period_ocr_ledger_banks.py`, `test_pay_sync_audit.py`, `test_sheets_sync_and_beautify.py`); `433 passed` en pytest sin `TestClient` bloqueado por sandbox (excluyendo 6 archivos `TestClient` y 1 untracked previo), `ruff check` limpio, `mypy src/ scripts/` (`89` archivos) limpio, `npm --prefix frontend test` (`33/33`), `next lint` (`0` errores), `tsc --noEmit` (`0` errores) y `next build` (`19/19` rutas).
- [x] **Filtros Avanzados y Vistas Móvil vs Laptop en Movimientos (`StatementImportModal` y `/accounting`)**:
  - [`statement-filters.ts`](frontend/src/lib/statement-filters.ts): módulo puro TDD con filtrado compuesto en una sola pasada (`tab`, búsqueda insensible a tildes/mayúsculas multi-token sobre ref/concepto/monto/método/orden/terceros, `Ingresos`/`Egresos`, método de pago dinámico formateado en español, clasificación `StatementAction`, rango de fechas VET `YYYY-MM-DD`, rango de monto `Mín`/`Máx Bs.`, filtro `⚠ Terceros` LOCDOFT/SUDEBAN y ordenamiento `ORIGINAL`/`DATE_DESC`/`DATE_ASC`/`AMOUNT_DESC`/`AMOUNT_ASC`), totales agregados por subconjunto (`summarizeStatementRows`) y clasificación en lote sobre filas filtradas (`applyActionToFilteredStatementRows`, preservando `DUPLICATE_EXISTING` por defecto).
  - [`statement-import-modal.tsx`](frontend/src/components/statement-import-modal.tsx): tarjetas apiladas dedicadas en teléfono (`md:hidden`) con tipo, monto `Bs.`, saldo, método, concepto completo y selectores táctiles de clasificación/orden (`renderActionSelect`, `renderOrderOrNoteControl`) sin scroll horizontal; modal ampliado en laptop/escritorio (`max-w-6xl xl:max-w-7xl`) con tabla `hidden md:block` ajustada para mostrar todas las columnas (`1280px` y `1440px`) sin recorte derecho; barra de filtros inline en escritorio y plegable `Filtros (N)` en móvil; envío íntegro de todas las filas (`rows`) en `handleConfirmCommit`.
  - [`accounting/page.tsx`](frontend/src/app/accounting/page.tsx): añadidas tarjetas compactas móviles (`md:hidden`) para **Libro Diario**, **Libro Mayor** y **Movimientos USDT** (con mapa compartido `WALLET_CHANNEL_LABELS`), manteniendo las tablas densas `hidden md:block` en laptop/escritorio.
  - **Validación**: `npm --prefix frontend test` (`32/32`), `next lint` (`0` errores), `tsc --noEmit` (`0` errores), `npm --prefix frontend run build` (`18/18` rutas) y verificación visual Playwright (`390x844`, `1280x800`, `1440x900`).
- [x] **Correcciones de CodeRabbit (PR #35)**:
  - [`accounting/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/accounting/page.tsx): ajuste responsive en tarjetas superiores (`col-span-2 lg:col-span-6 xl:col-span-4` en Bancos y USDT, `lg:col-span-12 xl:col-span-4` con `lg:grid-cols-4 xl:grid-cols-2` en Conciliar pagos) + `sm:flex-wrap` y `text-base sm:text-lg xl:text-xl` en `Saldo USDT` para evitar solapamiento y truncamiento incluso con `1000000.00 USDT` en `1024px` y `1440px`; barra de pestañas con `flex-wrap` para garantizar acceso y cero recortes en `390px` con contadores de 4+ dígitos (`Diario (1000)`, `Mayor (1500)`, `USDT (1000)`).
  - [`register/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/register/page.tsx): ajustado `aria-valuemin={0}` en la barra de progreso para alinear el porcentaje accesible con `step / 3`.
  - [`matrix-utils.ts`](file:///c:/p2p-bot-merchant/frontend/src/lib/matrix-utils.ts) y [`page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/page.tsx): cuando `totalAds === 0`, devuelve `0%` para ambos lados, muestra `—` explícito junto a `Sin anuncios activos` y oculta la barra proporcional (sin proporciones ficticias `50.0%`).
  - **Validación**: `npm --prefix frontend test` (`20/20`), `next lint` (`0` errores), `tsc --noEmit` (`0` errores), `next build` (`18/18` rutas) y verificación visual Playwright (`390x844`, `1024x900`, `1440x900`).
- [x] **Pulido UI/Copy & Responsive 390px — Bloque 4 (`/calculator`, `/market`, `/orders`, `/sheets`, `/settings`)**:
  - **Simplificación de títulos, subtítulos, badges y ruido visual**:
    - [`calculator/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/calculator/page.tsx): eliminado badge duplicado `MODO MAKER`/`MODO TAKER` junto a `PerspectiveToggle` (conservando solo `MODO HÍBRIDO` cuando aplica), acortados subtítulos y etiquetas (`Matriz`, `Total en Bs`, `Saldo en banco`, `Billetera Binance`, `Tasa objetivo`, `Niveles VIP Binance (0,25% base)`, `Proyección lineal`), eliminado el recuadro redundante de `0% com. bancaria` por indicador inline, quitado `Manual...` en móvil (`Manual`), columna compacta `Gan.` en `< sm`, y `.animate-panel-enter` en alertas de estado.
    - [`market/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/market/page.tsx): título acortado a `Velas USDT/VES`, eliminado badge redundante `MODO MAKER · ANUNCIANTE`/`MODO TAKER · DIRECTO`, badge compacto `VWAP` con tooltip eliminando párrafo explicativo lateral, y encabezado `Tasas por banco (1h)` sin subtítulo instructivo.
    - [`orders/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/orders/page.tsx): removido badge redundante en header y capitalización normalizada (`Órdenes y ganancias`), resumida la guía de API a 1 línea (`Máx. 180 días por API...`), ajustado `Ganancia (PEPS)` y `Ventana API:` para evitar recorte en `180d` y KPIs a `390px`, y encapsulados filtros secundarios bajo botón colapsable `Filtros` (`showFilters` + `animate-panel-enter`) en `< md`.
    - [`sheets/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/sheets/page.tsx): acortada etiqueta a `Enlace o ID de hoja`, reemplazadas subtarjetas anidadas de `Pestañas sincronizadas` por lista plana `divide-y divide-[#1e2430]`, añadido `animate-panel-enter` en credenciales API y preservado el aviso legal de Google `Limited Use`.
    - [`settings/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/settings/page.tsx): eliminada cuádruple duplicación de estados en `Recuperación de cuenta` (píldoras superiores repetidas, subtítulo e insignias `SENIAT`/`Bot Activo`/`Protegido`/`Protegida` dentro/junto a los inputs), normalizado *Sentence case* (`Nombre completo`, `Correo de respaldo`), corregido ancho en móvil de `[Guardar] [Nueva llave maestra]` y aplicado `animate-panel-enter` al editar llaves Binance manteniendo intactas las protecciones AES-256-GCM y RBAC.
  - **Cero `transition-all` y Verificación**: Reemplazados todos los `transition-all` en las 5 rutas; `npm --prefix frontend test` (`20/20` pasando en [`ui-layout-and-copy.test.ts`](file:///c:/p2p-bot-merchant/frontend/tests/ui-layout-and-copy.test.ts)), `next lint` (`0` errores), `next build` (`18/18` rutas estáticas) e inspección visual Playwright (`390x844` y `1440x900`) sin desbordamiento ni recorte.
- [x] **Pulido UI/Copy & Responsive 390px — Bloque 3 (`/accounting` y `AppShell`)**:
  - Navegación inferior móvil en `frontend/src/components/app-shell.tsx`: corregida etiqueta `Pagos` (`verified`) a `Contabilidad` (`menu_book`) para alinearla con el sidebar, y reemplazado `transition-all` por transiciones específicas.
  - Reducción de ruido visual y responsive 390px/1440px en `frontend/src/app/accounting/page.tsx`:
    - Encabezado de período simplificado (`EN CURSO` / `HISTÓRICO`, botón `Sincronizar (N órd.)`, pasos de flujo planos en una sola franja sin tarjetas anidadas).
    - Tarjetas superiores equilibradas (`lg:col-span-4` x 3 en desktop): `Saldo bancos (VES)`, `Saldo USDT` sin truncamiento (`whitespace-nowrap` en el monto y botones en una sola línea), y `Conciliar pagos` compacto sin subtítulo redundante ni badges `IN`/`OUT`.
    - Barra de 4 pestañas adaptativa (`flex items-center justify-between sm:justify-start` sin recorte en `390px`: `Diario (N)` | `Mayor (N)` | `Cuadre` | `USDT (N)` en móvil y títulos completos en `sm+`), además de `animate-panel-enter` en los 3 modales (`showWalletModal`, `showManualModal`, `showCloseModal`) manteniendo intactas las divulgaciones fiscales `venezuela-tax-cpa`.
  - Verificación tras edición final: `npm --prefix frontend test` (`15/15` ok), `npm --prefix frontend run lint` (`0` errores), `npm --prefix frontend run build` (`18/18` rutas estáticas), e inspección visual Playwright (`390x844` y `1440x900`) sin desbordamiento ni recorte de texto.
- [x] **Pulido UI/Copy & Responsive 390px — Bloque 2 (`/` Matriz de Bancos)**:
  - **Corrección de Bugs Móvil y Consistencia Matemática**:
    - Extraídas funciones puras [`computeBookFlowSummary`](file:///c:/p2p-bot-merchant/frontend/src/lib/matrix-utils.ts) y [`dedupeCanonicalBanks`](file:///c:/p2p-bot-merchant/frontend/src/lib/matrix-utils.ts) (junto con [`bank-names.ts`](file:///c:/p2p-bot-merchant/frontend/src/lib/bank-names.ts), añadiendo normalización de `BancoDeVenezuela`), eliminando la inversión de porcentajes del badge de equilibrio en modo Maker y deduplicando alias duplicados (`BBVA` + `BBVA Provincial`) en anuncios del libro.
    - Cambiada la grilla de `Mejores 3 rutas` en [`page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/page.tsx) a `grid-cols-1 lg:grid-cols-3` y reorganizadas las tarjetas móviles de `Tasas por banco` para que nombres y precios no se corten en `390 px`.
  - **Reducción de Ruido y Compactación Móvil**: Integrada la 5ª KPI huérfana en `Mejor retorno` (4 KPIs simétricas `2×2`), eliminado el badge redundante `MODO MAKER` y subtítulos largos, encapsulados los filtros secundarios bajo el botón `Filtros (N)` en móvil con `grid-cols-5` para presets `50–1000`, ocultado `★ Tu banco` cuando `Mis bancos` ya está activo y abreviados encabezados de columnas (`Tu compra`, `Tu venta`, `Margen Maker`, `Ref. Taker`, `Compra · Competencia`, `Venta · Competencia`, `Compras en` / `Vendes en`).
  - **TDD & Verificación**: Añadida suite [`matrix-utils.test.ts`](file:///c:/p2p-bot-merchant/frontend/tests/matrix-utils.test.ts) + aserciones en [`ui-layout-and-copy.test.ts`](file:///c:/p2p-bot-merchant/frontend/tests/ui-layout-and-copy.test.ts) (`13/13` tests en verde), `next lint` y `next build` (`18/18` rutas) limpios, e inspección visual en `390x844` y `1440x900` con Playwright MCP.
- [x] **Pulido UI/Copy & Responsive 390px — Bloque 1 (`/login` y `/register`)**:
  - **Corrección Responsive Móvil (`390x844`) y Marca Unificada**: Corregido `flex-col` en `<main>` de [`login/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/login/page.tsx) (eliminando el desplazamiento lateral donde el `<footer>` empujaba la tarjeta fuera de pantalla en móvil), añadido `data-userpic="false"` + `max-w-full` al widget de Telegram, acortados placeholders para evitar recorte en `390px`, ajustado stepper vertical móvil (`flex-col sm:flex-row`) y barra de progreso en [`register/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/register/page.tsx) (sin truncado de `Identidad`/`Seguridad`), y unificada la marca a `Comerciante P2P`.
  - **Simplificación de Etiquetas y Transiciones GPU (`150ms`)**: Eliminado el subtítulo redundante del login, normalizado *Sentence case* y labels cortos de recuperación y registro, y añadido `.animate-panel-enter` con desaceleración `cubic-bezier(0.16, 1, 0.3, 1)` respetando `prefers-reduced-motion: reduce` en [`globals.css`](file:///c:/p2p-bot-merchant/frontend/src/app/globals.css).
  - **TDD & Verificación**: Añadida suite [`frontend/tests/ui-layout-and-copy.test.ts`](file:///c:/p2p-bot-merchant/frontend/tests/ui-layout-and-copy.test.ts) (`9/9` tests pasando), `next lint` limpio, `next build` (`18/18` rutas), y captura visual con Playwright MCP en `390x844` y `1440x900` verificando cero desbordamiento horizontal (`scrollWidth <= innerWidth`).
- [x] **Paquete 027 (`027-velas-p2p-reales-y-hardening-operativo`) — Velas P2P Reales (3 Tickets, Cero Datos Inventados), Hardening Multi-Usuario y NVMe**:
  - **Cero Datos Inventados ni Fallbacks Silenciosos**: Eliminados precios simulados/hardcodeados (`1005.0`, `820.0`, fallback Sandbox cuando `use_sandbox=False`) en [`spread_monitor.py`](file:///c:/p2p-bot-merchant/src/core/spread_monitor.py), [`rate_alert_service.py`](file:///c:/p2p-bot-merchant/src/core/rate_alert_service.py) y [`telegram_notifier.py`](file:///c:/p2p-bot-merchant/src/integrations/telegram_notifier.py). Corregidos alias `BBVA Provincial` / `BNC` en `resolve_binance_pay_types` y `DEFAULT_BANK_OPTIONS`.
  - **Velas P2P Reales por Banco y 3 Tickets (`250K`, `1M`, `5M` Bs)**: Eliminado el fallback silencioso al mercado global `*` en [`routes/market.py`](file:///c:/p2p-bot-merchant/src/api/routes/market.py) cuando falta un banco; implementado muestreo real multi-ticket (`TRACKED_TICKET_BUCKETS_VES = (250_000, 1_000_000, 5_000_000)`) en `depth_json["tickets"]` / `bank_matrix_json["tickets"]` dentro de [`market_analytics.py`](file:///c:/p2p-bot-merchant/src/core/market_analytics.py) y `collect_missing_banks=True` en [`main.py`](file:///c:/p2p-bot-merchant/src/api/main.py).
  - **Limpieza UI, Multi-Usuario y Tráfico `45s`**: Removida la tarjeta `Rango Histórico Esperado (0/20 días)` en [`market/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/market/page.tsx) (reemplazada por `Presión Compra / Venta` y `Liquidez Top 20 y Banco Líder`), ocultos `EMA`/`RSI` bajo el toggle `Modo técnico (EMA / RSI)` y botón `Capturar ahora` protegido tras sesión autenticada (`Depends(require_authenticated)` en `POST /api/market/collect`). Removido el sondeo cada `45s` de `warmAuthenticatedSession()` en [`telemetry-context.tsx`](file:///c:/p2p-bot-merchant/frontend/src/lib/telemetry-context.tsx) y reforzada la limpieza total de `localStorage` por usuario en [`api.ts`](file:///c:/p2p-bot-merchant/frontend/src/lib/api.ts).
  - **Protección Disco NVMe (`100 GB`) y Documentación**: Agregado `MarketDataRepository.prune_old_snapshots(days_keep=30)` en [`repositories.py`](file:///c:/p2p-bot-merchant/src/data/repositories.py) (preservando `MarketHourlyRollup`), rotación de logs Docker (`json-file`, `max-size: "10m"`, `max-file: "3"`) en [`docker-compose.yml`](file:///c:/p2p-bot-merchant/docker/docker-compose.yml), `docker image prune -f` en [`deploy_vps.sh`](file:///c:/p2p-bot-merchant/scripts/deploy_vps.sh), alineada [`025-p2p-candles-trading-view/spec.md`](file:///c:/p2p-bot-merchant/.specify/specs/025-p2p-candles-trading-view/spec.md) a `20 días` y marcado `SPEC-023` como pendiente (`0/26`).
  - **Hardening en Cloudflare Producción (`sistemap2pmerchant.com`)**: Aplicado vía MCP oficial de Cloudflare sobre zona `740fbeac610cf101f917705a6f4f47bc`: `always_use_https: "on"`, `min_tls_version: "1.2"`, HSTS `max-age=15552000` (`include_subdomains: false`, `nosniff: true`), Cache Rules (`http_request_cache_settings`: bypass explícito en `/api/*`, `/ws/*`, `/health`; caché `30d` en `/_next/static/*`), Rate Limiting (`http_ratelimit`: máx. `20 POST / 10s` por IP en `/api/auth/login` y `/api/auth/register`), CNAME `www` + redirección `301` hacia `https://sistemap2pmerchant.com`, y restricción del Worker `p2p-telegram-proxy` a rutas `/bot*` y `/file/bot*` (`403` al resto).
  - **Validación**: `410 passed` (offline en sandbox, [`test_spec027_velas_and_hardening.py`](file:///c:/p2p-bot-merchant/tests/unit/test_spec027_velas_and_hardening.py) + resto de suite) + `21 passed` (`TestClient` API fuera de sandbox), `ruff check src tests` limpio, `mypy src` limpio (`82` archivos), `npm run build` (`18/18` rutas) exitoso, verificación live con Playwright MCP (`/login`, `/market` con `BBVA Provincial` y buckets `250K`/`1M`/`5M`, `/accounting` y limpieza de sesión al cerrar sesión), y verificación en vivo de producción sobre `sistemap2pmerchant.com` y `p2p-telegram-proxy.m17m5franc.workers.dev`.
- [x] **Paquete 026 (`026-motor-fiscal-cierre-caja`) — Mejora Visual Pay/Otros + Salidas Binance, Motor ISLR (DPN-99025 / DPJ-99026), Umbrales SPE y Exportación Completa**:
  - **Cálculo Fiscal y Contable Puro**: Creado `src/reporting/islr_calculator.py` (`compute_islr_estimation` con Tarifa 1 Art. 50 y Tarifa 2 Art. 52 en `Decimal` `ROUND_DOWN`, `UT_VES_DEFAULT = 43.0`, desgravamen único `774 UT`, rebaja personal `10 UT`, `evaluate_seniat_thresholds` para Prov. `SNAT/2026/00099` distinguiendo rotación bancaria `1.1.01` de ingreso bruto, `build_seniat_casillas` y detección conservadora de terceros `is_third_party_counterparty_mismatch`).
  - **Integridad de Motores y Conciliación**: Eliminado fallback silencioso `bcv_rate = 1.0` en `tax_engine.py` y `fiscal_reconciler.py`, unificadas comisiones bancarias (`5.2.01`) + cripto (`5.1.02`) en `FiscalReconciler` y `AccountingEngine.get_live_theoretical_balance`, exposición de inventario insuficiente (`inventory_shortfall_crypto`), límite horario VET (UTC-4) en `/api/accounting/journal`, recalibrado OCR + alerta `third_party_alert` en `reconciliation_engine.py` / `statement_importer.py` y soporte `cost_method` (`FIFO` / `AVG`) en exportaciones.
  - **Sincronización Unificada Binance y Seguridad Exportación**: Agregados `get_deposit_history` y `get_withdraw_history` en `BinanceP2PClient` (con chequeo `x-mbx-used-weight` y degradación fail-safe en `/wallet-movements/sync-binance-pay` si faltan permisos Spot), sanitización anti-inyección de fórmulas (CWE-1236) en `BinanceHistorySyncer.generate_orders_df`, hora VET + columna `Banco / Método de Pago` y filtros en `/api/orders/export`.
  - **Exportaciones SENIAT y UI Obsidian Bento**: Nueva pestaña `Resumen Ejecutivo SENIAT` en `ExcelReporter`, bloque DPN-99025 / DPJ-99026 + nota IGTF `0%` (Decreto `4.972`) en `PDFReporter`, hora VET y limpieza técnica en `SheetsExporter`, y mejoras UI en `accounting/page.tsx` (`Pay / Dep.` vs `Salidas Binance` sin recortes, modal Entrada/Salida, selector `FIFO`/`AVG`, alertas discretas en cierre y modal bancario, filtros en `orders/page.tsx`).
  - **Validación**: `403 passed` en pruebas backend compatibles sin sockets bloqueados en sandbox Windows (`pytest`, excluyendo 6 archivos `TestClient` bloqueados por sockets en sandbox), `ruff check src tests` limpio, `mypy src` limpio en 82 archivos, `npm run build` (`18/18` rutas) exitoso.
- [x] **Actualización Skill `venezuela-tax-cpa` (Normativa Nov 2026) y Auditoría Integral de Cálculos, Exportes y Flujo "Cierre de Caja"**:
  - Actualizados [`SKILL.md`](file:///c:/p2p-bot-merchant/.agents/skills/venezuela-tax-cpa/SKILL.md) y [`normativa-venezuela.md`](file:///c:/p2p-bot-merchant/.agents/skills/venezuela-tax-cpa/references/normativa-venezuela.md) con normativa venezolana verificada a noviembre 2026: **UT Bs. 43,00** (`SNAT/2025/000048`, G.O. 43.140), umbrales ISLR PN (`1.000 UT` neto / `1.500 UT` bruto / `774 UT` desgravamen único), formularios electrónicos `DPN-99025` (PN) / `DPJ-99026` (PJ) / `AR-C`, baremos SPE exactos de `SNAT/2026/00099` (G.O. 43.485: `600.000/50.000 TCMV` interior y `3.000.000/250.000 TCMV` Región Capital + exclusiones RNE 3 años / `< 1 año`), `Decreto 4.972` IGTF (`0%` VES vs `3%` divisas/cripto SPE), `Res. SUDEBAN 377.07` + convenio SENIAT–SUDEBAN, evolución de facturación digital (`SNAT/2024/000102`, `SNAT/2026/00084` derogando `000121`, `SNAT/2026/00093`) y descarte explícito de mitos (sin impuesto especial P2P ni tope legal de 40 USDT).
  - Documentados hallazgos de auditoría sobre `tax_engine.py`, `fiscal_reconciler.py`, `reconciliation_engine.py`, `accounting_engine.py`, `excel_reporter.py`, `pdf_reporter.py`, `sheets_exporter.py` y simplificación UX de `/accounting` hacia un modelo de **Cierre de Caja** sin saturar la vista del comerciante.
- [x] **Mejora UX/Operativa (Iconos VIP estilo Binance en `/calculator`, Filtros Avanzados + Modo En Vivo en `/orders` y Flujo de Órdenes Compra/Venta por Banco)**:
  - **Iconos de Niveles Comerciante estilo Binance** ([`binance-tier-badge.tsx`](file:///c:/p2p-bot-merchant/frontend/src/components/binance-tier-badge.tsx), [`calculator/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/calculator/page.tsx)): Escudos diamante SVG estilo insignia verificada de Binance P2P para Estándar, Bronce, Plata, Oro y Manual en el selector y la tabla comparativa.
  - **Filtros Avanzados y Modo En Vivo (30s) en `/orders`** ([`repositories.py`](file:///c:/p2p-bot-merchant/src/data/repositories.py), [`routes/orders.py`](file:///c:/p2p-bot-merchant/src/api/routes/orders.py), [`schemas/orders.py`](file:///c:/p2p-bot-merchant/src/api/schemas/orders.py), [`orders/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/orders/page.tsx)): Filtros combinables por banco/método de pago (`payment_method`), rango de fechas en hora **VET (`UTC-4`)** con atajos (`Hoy / 7d / 30d / Mes`), rango de monto USDT (`min_amount`/`max_amount`), ordenamiento (`date/amount/price`), botón `Limpiar filtros` y toggle **En vivo (30s)** con sondeo ligero de 24h (peso API mínimo `2/5,000`), pausa automática en pestañas ocultas y parada **Fail-Closed** ante errores de autenticación/API.
  - **Conteo de Órdenes Compra vs Venta por Banco** ([`spread_monitor.py`](file:///c:/p2p-bot-merchant/src/core/spread_monitor.py), [`routes/spreads.py`](file:///c:/p2p-bot-merchant/src/api/routes/spreads.py), [`market_analytics.py`](file:///c:/p2p-bot-merchant/src/core/market_analytics.py), [`routes/market.py`](file:///c:/p2p-bot-merchant/src/api/routes/market.py), [`page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/page.tsx), [`market/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/market/page.tsx)): Exposición del conteo total real de anuncios activos de Compra vs Venta (`total_buy_ads` / `total_sell_ads`), participación porcentual, comerciantes verificados, órdenes mensuales acumuladas y etiqueta de presión de mercado por banco seleccionado.
  - **Verificación TDD**: Nueva suite [`test_orders_filters_and_bank_flow.py`](file:///c:/p2p-bot-merchant/tests/unit/test_orders_filters_and_bank_flow.py) verificando filtros VET UTC-4, montos, ordenamiento y métricas de flujo bancario.
- [x] **Mejora Calculadora P2P (Niveles VIP de Comerciante Binance: Estándar / Bronce / Plata / Oro / Personalizado)**:
  - Extraído motor matemático puro y testeado en [`frontend/src/lib/p2p-calculator.ts`](file:///c:/p2p-bot-merchant/frontend/src/lib/p2p-calculator.ts) con suite TDD [`frontend/tests/p2p-calculator.test.ts`](file:///c:/p2p-bot-merchant/frontend/tests/p2p-calculator.test.ts).
  - Corregido el esquema de comisiones Binance P2P en [`frontend/src/app/calculator/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/calculator/page.tsx): **Taker (Directo) = `0%`** y **Maker (Anuncio)** sobre tarifa base oficial VES **`0.25%`** (con conmutador rápido `0.35%` o modo `Manual`) aplicando descuentos VIP oficiales (**Estándar `0%` → `0.25%`**, **Bronce `-20%` → `0.20%`**, **Plata `-30%` → `0.175%`**, **Oro `-50%` → `0.125%`**), cálculo de ahorro VIP por ciclo/mes, tabla comparativa interactiva por nivel y persistencia en `localStorage`.
  - Alineados los niveles Maker VES en el componente legado [`src/reporting/dashboard/components/arbitrage_matrix.py`](file:///c:/p2p-bot-merchant/src/reporting/dashboard/components/arbitrage_matrix.py).
- [x] **Mejora Operativa y Fiscal (Resiliencia de Sincronización Binance C2C 180d, Auto-Conciliación y Blindaje contra Órdenes Canceladas)**:
  - **Resiliencia y Velocidad en `BinanceP2PClient` / `BinanceHistorySyncer`** ([`binance_client.py`](file:///c:/p2p-bot-merchant/src/core/binance_client.py), [`binance_history_syncer.py`](file:///c:/p2p-bot-merchant/src/core/binance_history_syncer.py), [`binance_schemas.py`](file:///c:/p2p-bot-merchant/src/core/binance_schemas.py)):
    - Límite real de API Binance C2C (6 meses / 180 días) con ajuste seguro (`days_clamped`, `warnings`) y guía directa a importación `.csv/.xlsx` para 365+ días.
    - Iteración de ventanas de 30 días en orden **más reciente → más antiguo** con persistencia en lote (1 `commit` por ventana, `page_size=100`, sesión `httpx.Client` Keep-Alive, `@retry` ante fallos transitorios/5xx/`-1021`, `sync_time()` previo y tolerancia en ventanas antiguas rechazadas para conservar lo ya descargado).
    - Flexibilización del esquema `BinanceOrderMatchItem` (soporte a `advNo` nulo, estados nuevos/expirados, `payMethodName` persistido en `Order.payment_method`) y supresión de exportación Excel/CSV redundante en `POST /api/orders/sync` (`include_exports=False`).
    - Auto-conciliación automática de comprobantes bancarios huérfanos tras sincronizar por API (con filtro estricto de dirección de flujo `DEBIT→BUY` / `CREDIT→SELL`) y actualización de estado cuando órdenes `PENDING` pasan a `COMPLETED`/`CANCELLED`.
  - **Diagnóstico Real de Credenciales Binance** ([`routes/settings.py`](file:///c:/p2p-bot-merchant/src/api/routes/settings.py), [`routes/orders.py`](file:///c:/p2p-bot-merchant/src/api/routes/orders.py)):
    - `POST /api/settings/binance/verify` valida ahora una petición autenticada real a `listUserOrderHistory` (detectando firma inválida `-1022`, IP/permisos `-2015`, HTTP 401/403/451) y `POST /api/orders/sync` responde HTTP 400 claro si faltan credenciales.
  - **Blindaje Integral contra Órdenes Canceladas (`venezuela-tax-cpa`)**:
    - Corregida falla crítica en `import_orders_file` que marcaba toda fila importada como `"COMPLETED"`: ahora respeta la columna real `Order Status / Estado`, extrae método de pago y comisiones, y omite canceladas por defecto (`only_completed=True`) tanto en `/api/orders/sync` como en `/api/orders/upload`.
    - Guardas defensivas Fail-Closed `order_status == "COMPLETED"` en `FIFOCostMethod`, `WeightedAverageCostMethod`, `P2PReconciliationEngine` y endpoints manuales `/api/accounting/vouchers/{id}/match` y `/vouchers/manual`.
    - En UI [`/orders`](file:///c:/p2p-bot-merchant/frontend/src/app/orders/page.tsx): selector API ajustado a `7d / 30d / 90d / 180d` con aviso para 365d vía `.csv/.xlsx`, filtro de estado (`COMPLETADAS` por defecto | `TODOS` | `CANCELADAS`), KPIs (`Precio promedio` y conteo de órdenes) calculados exclusivamente sobre órdenes completadas.
  - **Verificación TDD**: Nueva suite [`test_sync_resilience_and_cancelled_guards.py`](file:///c:/p2p-bot-merchant/tests/unit/test_sync_resilience_and_cancelled_guards.py) (11 tests) + regresión (51/51 tests en verde), `ruff`, `mypy` y compilación `next build` limpios.
- [x] **Paquete 024 (Importador Universal de Estados de Cuenta Bancarios Multi-Banco — SPEC-024)**:
  - Motor agnóstico multi-formato ([`src/integrations/statement_importer.py`](file:///c:/p2p-bot-merchant/src/integrations/statement_importer.py)) compatible con PDF nativo (`pypdf` layout + coordenadas X/Y), respaldo IA multimodal Gemini para PDFs escaneados, y archivos tabulares `.xlsx`/`.xls`/`.csv`/`.txt` con mapeo automático y manual de columnas.
  - Ampliación de [`normalize_bank_name`](file:///c:/p2p-bot-merchant/src/reporting/normalizers.py) y creación de `detect_bank_from_text` cubriendo 20+ entidades financieras venezolanas y códigos SUDEBAN (`0102`-`0191`) más bancos internacionales.
  - Verificación matemática **Fail-Closed** del saldo acumulado (`Saldo Anterior + Crédito - Débito == Saldo Siguiente`), detección automática de orden ascendente/descendente, deduplicación contra comprobantes previos, cruce horario **VET (`UTC-4`)**, endpoints REST (`/api/accounting/statements/preview` y `/commit`) y modal interactivo de revisión previa en [`accounting/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/accounting/page.tsx) / [`statement-import-modal.tsx`](file:///c:/p2p-bot-merchant/frontend/src/components/statement-import-modal.tsx).
- [x] **Paquete 021 (Simulación Integral de Usuario E2E, Corrección Contable/Fiscal y Hardening de Seguridad — SPEC-021)**:
  - **Suite E2E de Simulación Real de Usuario** ([`tests/e2e/test_user_simulation_audit.py`](file:///c:/p2p-bot-merchant/tests/e2e/test_user_simulation_audit.py)): Recorrido completo como operador humano en las 8 pantallas de P2P Merchant OS y los 3 roles del Bot de Telegram (`INVITADO`, `TRADER`, `ADMIN`), verificando cálculos financieros, cadena SHA-256, exportaciones autenticadas y persistencia SQLAlchemy compatible con SQLite y Neon PostgreSQL.
  - **Hardening Crítico de Seguridad (`security-review`)**:
    - Eliminada filtración de `debug_code` OTP en texto plano en `POST /api/auth/recover-password` ([`src/api/routes/auth.py`](file:///c:/p2p-bot-merchant/src/api/routes/auth.py)), añadida comparación en tiempo constante (`secrets.compare_digest`), límite anti-fuerza bruta de 5 intentos, soporte de recuperación por `telegram_id` numérico, y alineada la prueba unitaria [`test_password_recovery_and_reset_flow`](file:///c:/p2p-bot-merchant/tests/unit/test_api_auth_routes.py) para capturar el OTP desde la alerta enviada a Telegram en lugar de esperar exposición en JSON.
    - Erradicadas todas las contraseñas predecibles (`sso_`, `tma_`, `env_`, `p2p_`) en cuentas SSO/Telegram/Seed reemplazándolas por entropía criptográfica (`secrets.token_urlsafe(32)`).
    - Corregida vulnerabilidad en [`sanitize_message`](file:///c:/p2p-bot-merchant/src/integrations/telegram_notifier.py) que exponía claves hexadecimales de 64 caracteres (`\1: [REDACTED]`), añadiendo además enmascaramiento automático de DSN PostgreSQL y tokens de Bot.
    - Reemplazados todos los enlaces `<a href="...?token=...">` (que fallaban con HTTP 401 y exponían el JWT en URLs) por descarga autenticada mediante cabecera `Authorization: Bearer` y `Blob` en [`frontend/src/lib/api.ts`](file:///c:/p2p-bot-merchant/frontend/src/lib/api.ts), [`/orders`](file:///c:/p2p-bot-merchant/frontend/src/app/orders/page.tsx) y [`/accounting`](file:///c:/p2p-bot-merchant/frontend/src/app/accounting/page.tsx).
  - **Correcciones Contables, Fiscales y de Persistencia**:
    - Poblada `bcv_rate` oficial real al sincronizar o importar órdenes CSV/XLSX en [`BinanceHistorySyncer`](file:///c:/p2p-bot-merchant/src/core/binance_history_syncer.py) (corrigiendo distorsión donde `bcv_rate=0` inflaba la utilidad USD).
    - Conectado selector real `FIFO / Costo Promedio` (`AVG`) extremo a extremo en [`FiscalReconciler`](file:///c:/p2p-bot-merchant/src/reporting/fiscal_reconciler.py), [`/api/fiscal/summary`](file:///c:/p2p-bot-merchant/src/api/routes/fiscal.py) y [`/orders`](file:///c:/p2p-bot-merchant/frontend/src/app/orders/page.tsx), diferenciando unidades `USDT` vs `Bs.`.
    - Corregida bifurcación de cadena SHA-256 en asientos multi-línea ordenando [`JournalEntryRepository.get_last_entry`](file:///c:/p2p-bot-merchant/src/data/repositories.py) por `(entry_number DESC, id DESC)`, añadida idempotencia en [`AccountingEngine.record_p2p_trade`](file:///c:/p2p-bot-merchant/src/reporting/accounting_engine.py) y desglose real multi-banco en `get_live_theoretical_balance`.
    - Aplicado comportamiento **Fail-closed** en [`BankReceiptOCR.process_and_save_voucher`](file:///c:/p2p-bot-merchant/src/integrations/receipt_ocr.py) ante imágenes inválidas o montos `<= 0` (HTTP 400 sin contaminar BD) y truncado seguro de longitudes `VARCHAR` para Neon PostgreSQL.
    - Persistido el sello `CERRAR-MES` en BD (`FiscalPeriodSnapshot`) vía `POST /api/fiscal/reconcile` + `GET /api/fiscal/snapshot`, incluyendo comisiones cripto P2P en las 6 piezas.
    - Escalado `best_arbitrage.net_profit_ves` según `amount_usdt` en [`/api/spreads/matrix`](file:///c:/p2p-bot-merchant/src/api/routes/spreads.py) y eliminada tormenta de reconexión infinita en [`useWebSocket.ts`](file:///c:/p2p-bot-merchant/frontend/src/lib/useWebSocket.ts).
  - **Correcciones del Bot de Telegram y Despliegue Unificado**:
    - Habilitado `/estado` para Traders/Admins, ocultados botones `/pause` y `/resume` en teclados de Traders, enrutado el Excel de `/cierre` al `chat_id` del Trader solicitante, asentada partida doble contable al subir comprobante OCR por Telegram, limpiada comisión bancaria al reclasificar `/vtype:<id>:CREDIT` y soportado `/revocar` sobre IDs desconocidos.
    - Sincronizado estado persistente de pausa (`system_state.bot_is_paused`) entre Telegram, API Web (`/api/bot/*`) y `P2PBotEngine.run_cycle()`, y montada FastAPI vía Uvicorn dentro de [`src/main.py`](file:///c:/p2p-bot-merchant/src/main.py) con migraciones `init_db()` limpias por `inspect(engine)`.

- [x] **Paquete 020 (Migración Integral a Interfaz Institucional "P2P Merchant OS" de 8 Pantallas — SPEC-020)**:
  - Removida por completo la interfaz Next.js anterior (`ARBITEX` Blanco Perla / componentes obsoletos `terminal-header.tsx`, `telegram-mini-app-bar.tsx`, `binance-settings-card.tsx`) e implantado el sistema de diseño **Institutional Arbitrage Engine** (`#0a0e13` Obsidian / `#131922` Atenuado, `#f59e0b` Amber Gold, `#10b981` Emerald, `#4cd7f6` Cyan, `Inter` + `JetBrains Mono` con `tabular-nums`).
  - Shell unificado en [`frontend/src/components/app-shell.tsx`](file:///c:/p2p-bot-merchant/frontend/src/components/app-shell.tsx) con las 6 rutas operativas, telemetría en tiempo real (`BCV`, `USDT/VES`, `x-mbx-used-weight`, `Motor Activo / Pausa Fail-Closed`), selector `[OSCURO | ATENUADO]` y badges reales RBAC (`ADMIN`, `TRADER`, `INVITADO`).
  - Implementadas y conectadas al backend FastAPI las **8 pantallas corregidas**:
    1. [`/login`](file:///c:/p2p-bot-merchant/frontend/src/app/login/page.tsx): Login Obsidian con alerta condicional de error, recuperación vía OTP Telegram y SSO Telegram Mini App / Login Widget.
    2. [`/register`](file:///c:/p2p-bot-merchant/frontend/src/app/register/page.tsx): Registro de operador con medidor criptográfico de 4 niveles, validación numérica de Telegram ID y vinculación opcional de `Google Sheet ID`.
    3. [`/`](file:///c:/p2p-bot-merchant/frontend/src/app/page.tsx): Matriz de Spreads & Bancos con toggle `[USD Paralelo Real | USD Legal BCV]`, chips bancarios, deducción interbancaria `0.3%` Pago Móvil y Top 3 rutas cruzadas enlazadas al simulador.
    4. [`/calculator`](file:///c:/p2p-bot-merchant/frontend/src/app/calculator/page.tsx): Calculadora Instantánea de Ciclos P2P exclusivamente sobre Binance P2P (sin Bybit ni IGTF), con toggle `0% Mismo Banco` vs `0.3% Pago Móvil`, `Maker 0%` vs `Taker 0.1%`, punto de equilibrio (`Break-Even`) y proyección multiciclo (`1/3/5/8 Ciclos`).
    5. [`/orders`](file:///c:/p2p-bot-merchant/frontend/src/app/orders/page.tsx): Ganancias Reales & Órdenes con exportación única CSV/Excel, sincronización API (`7d-365d`) con barra de progreso condicional, importación manual `.csv/.xlsx`, buscador y selector `FIFO / Costo Promedio`.
    6. [`/accounting`](file:///c:/p2p-bot-merchant/frontend/src/app/accounting/page.tsx): Contabilidad SENIAT con desglose bancario real (`getLiveBalance`), OCR de recibos (`uploadVoucherFile`), `Auto-Conciliar` (`reconcileOrphanVouchers`), pestañas Libro Diario / Libro Mayor / Conciliación 6 Piezas y sello `CERRAR-MES`.
    7. [`/sheets`](file:///c:/p2p-bot-merchant/frontend/src/app/sheets/page.tsx): Sincronización Google Sheets multi-usuario con correo `service_account_email` copiable, guardado de URL/ID y sincronización manual (`POST /api/settings/sheets/sync`).
    8. [`/settings`](file:///c:/p2p-bot-merchant/frontend/src/app/settings/page.tsx): Configuración API, Seguridad Fail-Closed & Operadores RBAC cumpliendo **Cero Secretos en UI** (llaves Binance write-only en AES-256-GCM y tokens enmascarados), alerta de prueba Telegram y tabla RBAC con origen `.env` vs Base de Datos.
  - Endpoints de soporte TDD verificados en [`tests/unit/test_stitch_ui_backend_endpoints.py`](file:///c:/p2p-bot-merchant/tests/unit/test_stitch_ui_backend_endpoints.py) y compilación `npm run build` limpia (13/13 páginas estáticas generadas con 0 errores).

- [x] **Paquete 019 (Preservación de Roles de Traders y Persistencia Inmune a Reinicios)**:
  - Implementado soporte para `TELEGRAM_TRADER_USERS` en [`Settings`](file:///c:/p2p-bot-merchant/config/settings.py).
  - En [`TelegramNotifier.get_user_role`](file:///c:/p2p-bot-merchant/src/integrations/telegram_notifier.py), los operadores configurados en esta lista estática mantienen permanentemente el rol `TRADER`, incluso si la base de datos se regenera tras un commit o reinicio de contenedor.
  - En [`src/api/routes/auth.py`](file:///c:/p2p-bot-merchant/src/api/routes/auth.py), los registros y logins SSO/WebApp promueven automáticamente a los operadores incluidos en `TELEGRAM_TRADER_USERS` al rol `TRADER`.
  - Configurado volumen persistente `/app/data` en [`Dockerfile`](file:///c:/p2p-bot-merchant/Dockerfile) y `botdata:/app/data` en [`docker/docker-compose.yml`](file:///c:/p2p-bot-merchant/docker/docker-compose.yml).
  - Suite de 4 pruebas unitarias pasando al 100% en [`tests/unit/test_telegram_trader_users_fallback.py`](file:///c:/p2p-bot-merchant/tests/unit/test_telegram_trader_users_fallback.py).

- [x] **Paquete 001 (Fundación de Seguridad)**: Cifrado AES-256-GCM, auditoría append-only SHA-256, permisos de IP y tests completos (9/9).
- [x] **Paquete 002 (Conector Binance P2P)**: Cliente Ed25519, monitor de weight, límite de 30 días, anuncios e ingesta (10/10).
- [x] **Paquete 005 (Motor Fiscal e Historial)**: FIFO y Promedio ponderado, tasa BCV, exportador Excel de dos pestañas (9/9).
- [x] **Paquete 006 (Notificaciones Telegram)**: Alertas sanitizadas y comandos `/status`, `/pause`, `/resume`, `/report` (6/6).
- [x] **Paquete 007 (Dashboard y Reportes)**: Dashboard Streamlit base con métricas, órdenes y auditoría (6/6).
- [x] **Paquete 008 (CI/CD e Infraestructura)**: Pipelines GitHub Actions, Dockerfiles y Docker Compose (7/7).
- [x] **Paquete 009 (Panel de Control y UI de Operaciones - Mission Control)**: Implementada UI completa en Streamlit para operar tareas sin comandos de consola (7/7).
- [x] **Paquete 010 (Seguridad Avanzada de API, Concurrencia y Resiliencia)**:
  - Modelos Pydantic fuertemente tipados para todas las respuestas de Binance C2C (`src/core/binance_schemas.py`).
  - Sincronización de hora del servidor (`/api/v3/time`) y compensación automática de clock drift para evitar error `-1021`.
  - Gestor de concurrencia e idempotencia (`src/core/concurrency.py`) para evitar llamadas duplicadas.
  - Validador estricto de formato PEM Ed25519/RSA (`src/security/key_validator.py`).
  - Detección y bloqueo fail-closed inmediato ante errores 401/403/WAF para proteger la IP de bloqueos.
  - Simulador de Sandbox realista (`src/core/binance_mock.py`) con libros de órdenes activos en VES/USDT, anunciantes venezolanos, spreads comerciales reales y discriminación de órdenes COMPLETED vs CANCELLED.
  - Ingesta bidireccional (`trade_type="ALL"`) en `HistoryIngestor` para registrar simultáneamente compras y ventas.
  - Prueba de integración y E2E completa (`tests/e2e/test_sandbox_metrics.py`) verificando realismo, idempotencia, población de tasas BCV, cálculo fiscal FIFO / Promedio Ponderado y actualización dinámica de métricas ante nuevos trades.
- [x] **Paquete 011 (Resiliencia de Telegram y Operación Continua con Sandbox)**:
  - Diagnóstico de red profundo: identificación de filtrado TCP puerto 443 por parte de operadoras/ISP hacia `api.telegram.org` (ping responde 151 ms pero TCP SYN es descartado).
  - Soporte de configuración de red resiliente: parámetros `TELEGRAM_PROXY_URL` (SOCKS5/HTTP) y `TELEGRAM_API_BASE_URL` (reverse proxies / Cloudflare Workers).
  - Fallback automático a texto plano (`parse_mode=None`) ante respuestas HTTP 400 por sintaxis Markdown.
  - Manejo estricto de Rate Limiting HTTP 429 con lectura de `retry_after` y backoff exponencial.
  - Cola de despacho en segundo plano (`TelegramQueueDispatcher`) con hilo daemon para envíos no bloqueantes.
  - Escucha de comandos en tiempo real vía long-polling (`TelegramCommandPoller`) respondiendo `/status`, `/pause`, `/resume`, `/report`, `/ayuda`.
  - Operación continua de `P2PBotEngine` en modo Sandbox activo cuando no hay claves reales configuradas.
  - Notificaciones automáticas a Telegram en sincronización de órdenes y simulación de ciclos en el Dashboard.
  - Suite completa de 27 tests pasando al 100%.

- [x] **Paquete 012 (Asistente de IA para Consultas Naturales en Telegram)**:
  - Implementado `src/integrations/ai_assistant.py` (`TelegramAIAgent` y `AIAssistantTools`) con Function Calling (Tools) de solo lectura conectado a `OrderRepository`, `TaxEngine` y `BCVService`.
  - Enrutamiento híbrido en `TelegramCommandPoller`: Comandos deterministas (`/status`, etc.) + lenguaje natural libre vía Google Gemini API.
  - Catálogo de herramientas seguras: `obtener_metricas_fiscales`, `consultar_ordenes_recientes`, `consultar_tasa_bcv`, `consultar_estado_sistema`.
  - Sanitización estricta anti-filtración de secretos en todas las salidas del modelo.
  - Suite completa de 31 tests pasando al 100%.

- [x] **Paquete 014 (Reconstrucción Fiscal P2P de 6 Piezas, Parser Inteligente Binance y OCR Bancario Multimodal)**:
  - Persistencia en SQLAlchemy con modelos `WalletMovement`, `BankVoucher` y `FiscalPeriodSnapshot` y repositorios con inserción idempotente.
  - `BinanceFileParser`: procesa Órdenes C2C, Depósitos y Retiros (.csv y .xlsx), saltando automáticamente metadatos en Excel y reconociendo encabezados en español e inglés.
  - `BankReceiptOCR`: Extracción inteligente multimodal con Gemini Vision aprovechando `AIKeyPool` (3 claves API con rotación round-robin) y auto-matching con órdenes P2P ($\pm 24\text{ h}$, tolerancia $\pm 0.05\text{ VES}$).
  - `FiscalReconciler`: ejecuta la ecuación patrimonial de 6 piezas ($\text{Saldo Inicial} + \text{Entradas} - \text{Salidas} - \text{Comisiones} = \text{Saldo Final Teórico}$), detecta mermas/discrepancias e integra `FIFOCostMethod` extendido con inventario inicial valorado a tasa BCV.
  - Exportación multi-pestaña auditada en `ExcelReporter` y `SheetsExporter`: genera las 4 pestañas *Resumen Fiscal*, *Detalle P2P*, *Depósitos y Retiros*, y *Conciliación Bancaria*.

- [x] **Paquete 017 (Sistema Contable P2P: Libro Diario, Libro Mayor, Conciliación Multi-Factorial y Régimen Histórico BCV)**:
  - Capa de Normalización y Sanitización de Datos (`src/reporting/normalizers.py`): Limpieza robusta de texto sucio, bancos venezolanos, cédulas/RIFs, teléfonos, números de referencia y análisis monetario tolerante a comas/puntos decimales.
  - Modelos y Repositorios Contables (`src/data/models.py`, `src/data/repositories.py`): Enriquecimiento de `BankVoucher` (concepto, teléfono, comisiones bancarias, tipo de movimiento, score), `Order` (`completed_at`, `payment_method`), nuevo `BCVRateHistory` y `JournalEntry` con hash encadenado SHA-256 inmutable.
  - Motor de Tasas BCV con Fecha Valor y Backfill Histórico (`src/reporting/bcv_history_service.py`): Control estricto de hora local venezolana (UTC-4), tasa de fin de semana al viernes previo, bloqueo de activación de la tasa vespertina del día siguiente antes de las 00:00:00, y auto-backfill masivo para historiales de 6 meses de Binance donde la tasa viene vacía.
  - OCR Adaptativo Multimodal (`src/integrations/receipt_ocr.py`): Clasificación automática de Pago Móvil vs Transferencia bancaria, extracción de concepto y teléfono, y auto-cálculo de comisión bancaria (0% mismo banco, 0.30% interbancario emitido en compras, 0% recibido en ventas).
  - Motor de Conciliación Multi-Factorial P2P (`src/reporting/reconciliation_engine.py`): Filtros duros de flujo (`DEBIT == BUY`, `CREDIT == SELL`) y ventanas horarias (30 min Pago Móvil, 48 h Transferencias), matriz de scoring 0-100% (monto exacto + céntimos, banco, referencia en chat, contraparte) y clasificación semáforo (Verde $\ge 90\%$, Amarillo $60-89\%$, Gris $<60\%$).
  - Motor Contable de Partida Doble (`src/reporting/accounting_engine.py`): Generación de asientos contables cronológicos donde `Total DEBE == Total HABER`, hash criptográfico SHA-256 encadenado y consolidación mensual de Libro Mayor con Saldo Inicial y Final para Banco Nacional VES (`1.1.01`), Activos USDT (`1.1.05`) y Comisiones (`5.2.01`).
  - Exportadores Contables (`src/reporting/excel_reporter.py`, `src/reporting/pdf_reporter.py`, `src/reporting/sheets_exporter.py`): Generación de Excel multi-pestaña (Libro Diario, Libro Mayor, Conciliación Bancaria, Liquidación SENIAT), PDF formal 1.4 con membrete fiscal SENIAT sin librerías externas, y sincronización en vivo con Google Sheets.
  - API REST FastAPI (`src/api/routes/accounting.py`, `src/api/main.py`): Rutas `GET /journal`, `GET /ledger`, `GET /export/excel`, `GET /export/pdf`, `POST /vouchers/{id}/match`, `POST /vouchers/upload`.
  - Frontend Next.js 14 (`frontend/src/app/accounting/page.tsx`): Vista interactiva con selector de mes, tarjetas de saldos, tabla de Libro Diario con filtros y verificación de balance, visor de Libro Mayor, zona de arrastre (Dropzone) de comprobantes y enlaces de exportación.
  - Suite de pruebas unitarias e integración (31 tests en verde, 100% cobertura de SPEC-017, 0 errores de TypeScript, 0 errores de Ruff y Mypy).
  - Panel interactivo en Streamlit (`fiscal_reconstruction_view.py`) con subida drag-and-drop de archivos de Binance y fotos de comprobantes bancarios, tarjetas de 6 piezas, liquidación ISLR y descarga directa.
  - Integración con Telegram: comando `/conciliacion` y soporte para fotos de comprobantes bancarios vía OCR en tiempo real.
  - Suite completa de 84 tests pasando al 100% (64 previos + 20 nuevos).

- [x] **Paquete 015 (Control de Acceso RBAC, Aislamiento de Invitados y Búsqueda Criptográfica MetaP2P)**:
  - Modelo de datos `User` y `UserRepository` en SQLAlchemy para control de usuarios, roles (`ADMIN`, `TRADER`, `INVITADO`), contraseñas cifradas y asociación con IDs de Telegram.
  - `AuthService` con algoritmo PBKDF2-HMAC-SHA256 (100,000 iteraciones), salting criptográfico, verificación en tiempo constante, tokens de sesión firmados con HMAC-SHA256 y auto-creación del Administrador principal.
  - Conector `MetaP2PClient` (`https://api.metap2p.io/api`): autenticación con `POST /api/login`, almacenamiento volátil de JWT Bearer en memoria, auto-renovación ante expiración (HTTP 401) y consulta de DNI con formato normalizado.
  - Integración en `IdentityService` como fallback prioritario antes de SENIAT y CNE.
  - Aislamiento estricto de roles en Telegram:
    - `INVITADO`: Menú móvil y teclado persistente reducido a 3 botones (`📈 Spreads P2P`, `🏛️ Tasa BCV`, `❓ Ayuda`). Bloqueo de comandos sensibles (`/cedula`, `/conciliacion`, `/cierre`, `/sheets`, etc.) con respuesta Fail-closed.
    - `TRADER`: Acceso operativo y de auditoría (órdenes, conciliación, comprobantes OCR, búsqueda de cédulas), con prohibición estricta de pausar/reanudar el bot o modificar usuarios.
    - `ADMIN`: Comandos de gestión de accesos `/usuarios`, `/autorizar`, `/revocar`, control de bot y aprobación interactiva de nuevos solicitantes con botones táctiles.
  - Vista de Login Glassmorphism en Streamlit (`src/reporting/dashboard/views/login_view.py`) y renderizado condicional de pestañas en `app.py` según el rol (`INVITADO` solo visualiza Spreads y Mercado P2P).
  - Suite de pruebas expandida a **119/119 tests pasando al 100%**.

### ⏸️ Paquetes Pausados
- ⏸️ **Paquete 003 (Motor de Estrategias)**: Pausado temporalmente por el usuario.
- ⏸️ **Paquete 004 (Verificación Bancaria)**: Pausado temporalmente por el usuario.

---

## 📐 Decisiones Clave de Arquitectura (ADRs)

1. **Investigación de Esquemas Oficiales Binance C2C**: Se integraron todos los campos oficiales devueltos por `listUserOrderHistory` (`orderNumber`, `advNo`, `tradeType`, `asset`, `fiat`, `fiatSymbol`, `amount`, `totalPrice`, `unitPrice`, `orderStatus`, `createTime`, `advertisementRole`, `takerCommission`, `commission`).
2. **Validación Previa Criptográfica (Spec 010)**: Antes de cifrar con AES-256-GCM, la clave privada se valida sintácticamente con `cryptography` para asegurar que cumple con el estándar PEM Ed25519/RSA.
3. **Control de Concurrencia (Mutex Singleton)**: `SyncLockManager` asegura que solo una tarea de red opere con Binance a la vez, liberando bloqueos huérfanos tras 30-60 segundos.
4. **Compensación de Clock Drift**: El bot consulta `/api/v3/time` y calcula el desfase horario en milisegundos para evitar el fallo de `recvWindow` ante desajustes del reloj del sistema operativo.
5. **No-Retry ante Fallos de Autenticación**: Respuestas 401, 403, `-2014` y `-2015` detienen inmediatamente las peticiones para no saturar el WAF de Binance ni arriesgar baneo de IP (HTTP 418).
6. **Simulación Realista de Arbitraje P2P**: El mock de Binance emula compras y ventas con spread comerciante (~2.5% a 3.0%), comisiones maker/taker y conversión oficial BCV. La ingesta es estrictamente idempotente.
7. **Interactividad del Sandbox y Ordenación en UI**: La tabla de transacciones de la UI se ordena por `Order.id.desc()` para que los registros recién insertados aparezcan siempre en la primera fila. Se añadieron controles para generar ciclos comerciales en vivo (`➕ Simular Nuevo Ciclo`) y limpiar historial (`🗑️ Limpiar Historial de Prueba`).
8. **Erradicación de Blind Exceptions (BLE001)**: Sustitución de cláusulas genéricas `except Exception` por excepciones acotadas de base de datos (`SQLAlchemyError`), red (`httpx.RequestError`), criptografía (`InvalidTag`, `UnsupportedAlgorithm`), y validación de tipos (`ValueError`, `TypeError`, `OSError`), garantizando observabilidad y pasando el linter estático de CI en verde.
9. **Sincronización Total del Entorno Virtual (`.venv`)**: Se generó [`requirements.txt`](file:///c:/p2p-bot-merchant/requirements.txt) y se instalaron todas las dependencias en `.venv` junto al paquete local en modo editable (`pip install -e .`), garantizando resolución inmediata de rutas `src` y `config` en VS Code y PyCharm.
10. **Tipado Estático Riguroso (Mypy 0 Errores en CI)**: Corrección integral de los 52 errores de tipado reportados por `mypy src/` en 8 módulos:
    - [`src/reporting/tax_engine.py`](file:///c:/p2p-bot-merchant/src/reporting/tax_engine.py): Conversiones explícitas `float()` y `str()` de campos de columnas ORM SQLAlchemy hacia dataclasses (`TaxLot`, `TradeResult`), eliminando incompatibilidades `Column[Any]` vs primitivos.
    - [`src/core/concurrency.py`](file:///c:/p2p-bot-merchant/src/core/concurrency.py): Anotaciones explícitas de clase para `_is_locked`, `_lock_timestamp` y `_current_task` en el singleton `SyncLockManager`.
    - [`src/core/binance_client.py`](file:///c:/p2p-bot-merchant/src/core/binance_client.py): Casteo tipado `cast(dict[str, Any], response.json())` y anotación estricta de parámetros en `get_order_history`.
    - [`src/core/history_ingestor.py`](file:///c:/p2p-bot-merchant/src/core/history_ingestor.py): Bifurcación tipada (`isinstance(item, dict)` vs modelo `BinanceOrderMatchItem`) para evitar llamadas `get()` sobre esquemas Pydantic.
    - [`src/reporting/sheets_exporter.py`](file:///c:/p2p-bot-merchant/src/reporting/sheets_exporter.py): Construcción tipada de matrices `data_to_write: list[list[Any]]` para `worksheet.append_rows()`.
    - [`src/data/repositories.py`](file:///c:/p2p-bot-merchant/src/data/repositories.py): Filtros y asignaciones tipadas de modelos SQLAlchemy compatibles con Ruff (`B010`) y Mypy.
    - [`pyproject.toml`](file:///c:/p2p-bot-merchant/pyproject.toml): Activación de `ignore_missing_imports = true` para dependencias de terceros sin stubs empaquetados.
11. **Resiliencia Multicapa en Mensajería Telegram y Desacoplamiento Asíncrono (Spec 011)**:
    - Arquitectura asíncrona de envío (`TelegramQueueDispatcher`) para evitar bloqueos del hilo principal o de la interfaz Streamlit ante latencias de red.
    - Fallback de degradación suave: ante error HTTP 400 (entidades Markdown corruptas o no escapadas), reintento transparente en texto plano para asegurar entrega del 100% de los mensajes.
    - Cumplimiento de límites de velocidad (HTTP 429) respetando parámetros de `retry_after`.
    - Soporte nativo para proxies (SOCKS5/HTTP) y endpoints alternativos (`TELEGRAM_PROXY_URL`, `TELEGRAM_API_BASE_URL`) para sortear el bloqueo de puertos TCP 443 ejercido por operadoras locales.
    - Polling continuo (`TelegramCommandPoller`) para interacción bidireccional desde la app móvil.
12. **Asistente Conversacional Híbrido con Function Calling Seguro (Spec 012)**:
    - Desacoplamiento entre comandos rápidos deterministas (`/status`, etc.) y consultas analíticas en lenguaje natural.
    - Implementación de Function Calling (Tools) exclusivo de solo lectura (`AIAssistantTools`) que consulta datos reales de SQLite y del motor fiscal sin riesgo de alucinaciones.
    - Guardrail estricto de seguridad: el LLM nunca recibe claves privadas ni API keys, y sus respuestas se filtran obligatoriamente con `sanitize_message()`.
13. **Despliegue Cloud Continuo 24/7 y Health Checks Multi-Puerto (ADR 013)**:
    - `Dockerfile` multi-stage para despliegues ligeros con usuario no root (`appuser`) y permisos de escritura sobre `/app/p2p_bot.db`.
    - Servidor HTTP ligero integrado en `src/main.py` respondiendo tanto a métodos `HEAD` como `GET` (HTTP 200 OK) para superar los scanners de salud de Render, Koyeb y Docker.
    - Enlace a puertos dinámicos (`PORT`, `8000`, `10000`) para garantizar compatibilidad con cualquier enrutador de nube sin requerir configuración manual.
    - Etiquetado de instancia `[hostname | pid]` en las alertas de inicio y cierre de Telegram para distinguir el cese de contenedores antiguos durante rolling updates de caídas efectivas.
14. **Auto-Autorización y Resiliencia de Permisos en Telegram (ADR 014)**:
    - Soporte dual de variables de entorno mediante `AliasChoices("TELEGRAM_ALLOWED_USER_IDS", "TELEGRAM_ALLOWED_USERS")`.
    - Reconocimiento automático del dueño: si la lista explícita está vacía, se autoriza por defecto al remitente cuyo `user_id` coincide con `TELEGRAM_ALERT_CHAT_ID` en chats privados.
    - Mensajes diagnósticos con el ID exacto del remitente para facilitar la configuración sin depender de bots externos.
15. **Estandarización de Modelo Gemini de Alto Rendimiento y Fallback Automático (ADR 015)**:
    - Verificación directa contra la API de Google en vivo: la serie `gemini-1.5` fue retirada por Google devolviendo HTTP 404 en favor de `gemini-flash-lite-latest` y `gemini-3.5-flash-lite`, los cuales responden con HTTP 200 OK y ejecutan Function Calling en menos de 1 segundo.
    - Implementación de cascada de modelos de respaldo ante errores HTTP 404/503 y rotación de claves ante errores 400/403/429.
16. **Pool Dinámico de Claves API y Rotación Silenciosa ante Límites de Tasa (ADR 016)**:
    - Implementación de `AIKeyPool` en `src/integrations/ai_assistant.py`: soporte multi-clave mediante `AI_API_KEY` o `AI_API_KEYS` con separación por coma o punto y coma.
    - Detección automática de errores HTTP 429/403: la clave saturada entra en cooldown (60s) y el sistema rota de inmediato y silenciosamente a la siguiente clave de respaldo disponible.
    - Reintento transparente sin fricción para el usuario en Telegram, garantizando alta disponibilidad continua incluso bajo uso intensivo.
    - Enmascaramiento estricto (`AIzaSy...7GBE`) en logs para cumplir la Constitución de Cero Secretos.
17. **Telemetría en Tiempo Real de Claves de IA y Automatización Render (ADR 017)**:
    - Exposición de telemetría viva de cada slot de clave API mediante comando `/keys`, `/claves`, `/ai_status` y Function Calling (`consultar_estado_claves_ia`).
    - Métricas en tiempo real: clave activa, peticiones atendidas por clave, contador de saturación, estado de enfriamiento con segundos exactos para restablecimiento y timestamp de última reactivación.
    - Integración con Deploy Hooks de Render para automatización de despliegues post-commit.
18. **Balanceo Proactivo Round-Robin y Failover Resiliente ante 503/500/Red en AIKeyPool (ADR 018)**:
    - Diagnóstico de Causa Raíz: La Clave #1 atendía el 100% de las peticiones mientras las demás permanecían inactivas porque el selector operaba en modo activo-pasivo. Ante un pico de carga de Google (HTTP 503), un `break` prematuro interrumpía el ciclo de intentos sin marcar la clave en cooldown ni probar las claves de respaldo #2 y #3.
    - Balanceo Proactivo Round-Robin: Cada llamada al modelo (incluyendo el envío del prompt y la resolución de Function Calling) avanza el puntero de forma equitativa entre todas las claves activas (1 -> 2 -> 3 -> 1), multiplicando por 3 la capacidad de cuota (45 RPM) y evitando el sobrecalentamiento de una sola clave.
    - Failover Resiliente en Vuelo: Ante cualquier respuesta 503 (servidor saturado), 500/502/504, 429/403 o timeout de red, la clave se pone en enfriamiento y el bot rota inmediatamente a la siguiente clave disponible para responder al usuario sin devolver mensajes de error.
    - Suite de pruebas expandida: 37/37 tests pasando al 100%.
19. **Integridad Criptográfica de Firmas Binance (Ed25519, RSA, HMAC-SHA256) y Preparación para Claves Reales (ADR 019)**:
    - Diagnóstico de Auditoría: Se detectó que `BinanceP2PClient` no calculaba ni anexaba el parámetro obligatorio `signature` en las peticiones autenticadas (`get_order_history`, `create_ad`, `update_ad`), lo que provocaría el rechazo inmediato `-1102` por parte de Binance. Además, el validador restringía las entradas exclusivamente a formato PEM, bloqueando las API Secret Keys HMAC estándar generadas por la interfaz de Binance.
    - Motor Universal de Firma (`sign_params`): Implementado cálculo criptográfico estricto sobre query strings urlencoded con soporte automático para:
      - Claves asimétricas Ed25519 (formato PEM PKCS8, firma Base64).
      - Claves asimétricas RSA (formato PEM PKCS8/PKCS1, padding PKCS1v15 + SHA256, firma Base64).
      - Claves simétricas HMAC-SHA256 (64 caracteres hex, firma Hex).
    - Flexibilización Segura del Gestor de Credenciales: `KeyValidator.validate_secret_key()` y la UI del Dashboard aceptan tanto bloques PEM como API Secrets HMAC sin degradar la regla de Fail-closed.
    - Orquestación Inteligente en `src/main.py`: Si existen credenciales reales en la base de datos cifrada y `USE_SANDBOX` no está forzado a True, el motor arranca directamente en Modo Producción con el cliente oficial de Binance P2P.
    - Suite de pruebas expandida: **41/41 tests pasando al 100%**.
20. **Mecanismo Anti-Suspensión KeepAlivePinger en Nube Gratuita y Evaluación de Servidores MCP (ADR 020)**:
    - Diagnóstico de Infraestructura: Render suspende los contenedores Web gratuitos tras 15 minutos sin tráfico HTTP entrante, lo que congelaba el bot y detenía la escucha de comandos de Telegram.
    - KeepAlivePinger Autónomo: Se implementó un hilo daemon que detecta la variable inyectada por Render (`RENDER_EXTERNAL_URL` o `KEEP_ALIVE_URL`) y realiza una solicitud HTTP GET ligera cada 10 minutos (600s), manteniendo despierto el servicio 24/7 sin exceder las 750 horas gratuitas mensuales.
    - Ecosistema MCP (Model Context Protocol): Evaluación y catalogación de servidores MCP útiles para el proyecto (`@modelcontextprotocol/server-sqlite` para auditoría directa de BD, `github-mcp` para CI/CD, `fetch/puppeteer-mcp` para scraping BCV y `binance-mcp` para market data).
    - Suite de pruebas expandida: **43/43 tests pasando al 100%**.
21. **Scraping Directo del Portal Oficial BCV y Servidores MCP (ADR 021)**:
    - Diagnóstico de Fuente de Tasas: La API de terceros previa (`pydolarvenezuela-api.vercel.app`) quedó inoperativa devolviendo HTTP 404 permanente, bloqueando la conversión fiscal fidedigna.
    - Extracción HTML Oficial BCV: Se implementó `_scrape_bcv_official()` y `_parse_bcv_html()` en `BCVService` apuntando directamente a `https://www.bcv.org.ve`. Extrae la tasa del dólar oficial (`<div id="dolar">...<strong class="strong-tb">880,11590000</strong>`), euro, yuan, rublo, lira y fecha valor oficial.
    - Resiliencia SSL Gubernamental: Manejo seguro de certificados locales del BCV (`verify=False` en HTTPX con User-Agent estándar de navegador), fallback en cascada a endpoints secundarios y memoria caché local en caso de caídas del portal.
    - Servidores MCP Configurados: Configuración global en `~/.gemini/config/mcp_config.json` para Puppeteer, Filesystem y GitHub MCP via Stdio `npx`.
    - Suite de pruebas expandida: **46/46 tests pasando al 100%**.
22. **Inyección de Dependencias en Ingestor, Aislamiento Determinista de CI y Node.js Portable (ADR 022)**:
    - Diagnóstico de Causa Raíz en CI: En GitHub Actions, `BCVService` consultó el portal oficial en vivo obteniendo 880.1159 VES/USD. El dataset de prueba en sandbox maneja operaciones a ~36.5-38.0 VES/USDT con ganancia de 317.38 VES. Al dividir 317.38 / 880.1159 = 0.3606 USD, la prueba falló la aserción estática `> 5.0` (la cual asumía una tasa antigua de 36.5 VES/USD).
    - Inyección de BCVService en HistoryIngestor: Se refactorizó `HistoryIngestor` para aceptar `bcv_service: Any = None` como parámetro inyectable, evitando consultas externas durante pruebas y eliminando instanciaciones repetitivas en bucles de ingesta.
    - Determinismo en Pruebas E2E: En `test_sandbox_metrics.py` se desacopla la prueba del scraping en vivo inyectando una tasa controlada (36.50 VES/USD) y se verifica la coherencia matemática de conversión fiat a USD mediante `pytest.approx()`.
    - Node.js LTS Portable: Descargado e instalado Node.js v20.18.0 LTS y npx 10.8.2 en `c:\p2p-bot-merchant\.bin\nodejs`, incorporado al PATH de usuario y referenciado en `mcp_config.json`.
23. **Estrategia de IP Estática y Hoja de Ruta para Despliegue en VPS (ADR 023)**:
    - Diagnóstico de Red en Render: Render opera con IPs de salida dinámicas y compartidas que cambian en cada reinicio o deploy. La Regla #1 de la Constitución y la API oficial de Binance exigen IP Whitelist estricta para operar P2P en producción con claves reales.
    - Solución Primaria (VPS Dedicada): Migración del stack completo vía Docker Compose (`docker/docker-compose.yml`) a una VPS con IPv4 fija garantizada (ej. Hetzner, DigitalOcean, AWS Lightsail), asegurando operación 24/7 sin suspensiones y con IP fija permanente para Binance.
    - Solución Alternativa (Egress Proxy Estático): Canalización de peticiones salientes a Binance a través de proxy con IP fija (`BINANCE_PROXY_URL`) mientras el bot permanezca en Render.
    - Detección de IP Pública en Startup: Notificación automática en Telegram con la IP saliente detectada al arrancar el motor.
24. **Conexión de Alta Fidelidad con Google Sheets y Comando /sheets (ADR 024)**:
    - Exportador Multi-Pestaña (`SheetsExporter`): Implementada sincronización en dos pestañas estructuradas:
      1. `Detalle Fiscal`: Órdenes individuales con precio venta, ingreso, costo FIFO, comisiones, tasa oficial BCV y ganancia neta en VES y USD.
      2. `Resumen Ejecutivo`: Métricas agregadas (volumen USDT, ingreso total, costos, comisiones, ganancia neta consolidada, margen % y timestamp de sincronización).
    - Soporte Flexible de Credenciales: Compatibilidad dual con `GOOGLE_SERVICE_ACCOUNT_JSON` (string JSON en variable de entorno para entornos Cloud como Render) y `config/google_credentials.json` (archivo en disco).
    - Interfaz Streamlit & Bot de Telegram: Añadido botón de sincronización de 1-clic y enlace al documento en la pestaña fiscal del Dashboard. Incorporado comando `/sheets` y `/sync_sheets` en `TelegramNotifier` para consultar el enlace directo y disparar la exportación remota.
    - Suite de Pruebas: Ampliada a **51/51 tests pasando al 100%**.
25. **Diagnóstico Detallado de Permisos en Google Sheets y Hoja de Ruta SPEC-013 (ADR 025)**:
    - Diagnóstico de Causa Raíz: Al interactuar con `/sheets` y sincronizar, si la cuenta de servicio de Google no tiene permisos de edición sobre la hoja o falta el archivo de credenciales, el error era genérico y no indicaba la cuenta exacta que requería acceso.
    - Extracción y Exposición de `client_email`: `SheetsExporter` inspecciona las credenciales configuradas (`GOOGLE_SERVICE_ACCOUNT_JSON` o `google_credentials.json`), extrae el correo de la cuenta de servicio (`client_email`) y tipifica los fallos de Google Drive/Sheets API:
      - HTTP 403 (Permiso Denegado): Informa el correo exacto (ej. `bot-p2p@...iam.gserviceaccount.com`) al que se le debe compartir la hoja como "Editor".
      - HTTP 404 (Hoja No Encontrada): Informa que el `sheet_id` configurado no existe o no es accesible.
      - Credenciales Faltantes: Notifica claramente la ausencia de `GOOGLE_SERVICE_ACCOUNT_JSON` o del archivo en disco.
    - Notificación en UI y Telegram: Tanto la respuesta a `/sheets` / `/sync_sheets` como el botón de sincronización en el Dashboard muestran de forma transparente `exporter.last_error`.
    - Formalización de SPEC-013: Creada especificación exhaustiva en `.specify/specs/013-sheets-vps-stitch-enhancements/` abarcando Google Sheets, despliegue VPS para IP Whitelist fija en Binance, modernización con Google Stitch UI (MCP) y monitor de spread P2P vs BCV.
    - Suite de Pruebas: Ampliada a **52/52 tests pasando al 100%**.
26. **Resiliencia de Carga de Configuración en Telegram y Fixture Global CI (ADR 026)**:
    - Diagnóstico de Causa Raíz en CI: Al invocar `/sheets` en entornos sin `config/.env` ni `MASTER_ENCRYPTION_KEY` explícita (como runners efímeros de GitHub Actions), la instanciación de `Settings()` fallaba con `ValueError` por validación de clave maestra, retornando un error genérico ("No se pudo cargar la configuración") en lugar del mensaje específico "Google Sheets no está configurado".
    - Resiliencia y Fallback Suave en `_handle_sheets_sync`: Si `Settings()` falla su validación de arranque, `TelegramNotifier` degrada suavemente a lectura directa de variables de entorno (`os.getenv("GOOGLE_SHEET_ID")`). Si la variable no está presente, devuelve limpiamente el mensaje explicativo para el usuario.
    - Fixture Global en `tests/conftest.py`: Creado fixture autouse que inyecta una clave maestra de prueba cuando no existe en el entorno, protegiendo todos los tests unitarios ejecutados en CI.
    - Suite de Pruebas: Ampliada a **53/53 tests pasando al 100%**.
27. **Fecha/Hora en Detalle Fiscal, Cierre Mensual a Telegram y Verificación de Cédula (ADR 027)**:
    - Inclusión de Fecha y Hora en Detalle Fiscal: `TradeResult` propaga `created_at` desde el modelo `Order` hacia `ExcelReporter` y `SheetsExporter`. Se agregó la columna "Fecha y Hora (UTC)" como primer campo del Detalle Fiscal.
    - Cierre Fiscal Mensual Automatizado (`MonthlyFiscalCloser`): Genera el libro contable de ventas de cualquier mes calendario, calcula métricas acumuladas (órdenes, volumen USDT, ingresos brutos, costos de adquisición FIFO, comisiones, ganancia neta en VES y USD, y margen operativo %).
    - Envío de Documentos Binarios en Telegram: Implementado `send_document()` en `TelegramNotifier` con `multipart/form-data`, reintentos, rate limit (429) y sanitización estricta del caption. Permite al bot despachar el archivo `.xlsx` directamente al chat privado vía comando `/cierre [YYYY-MM]`.
    - Servicio de Identidad con Triple Fallback (`IdentityService`):
      1. Caché Local SQLite (`identities`): Consulta instantánea a 0 ms.
      2. SENIAT XML API (`/getContribuyente/getrif`): Obtención de nombre oficial y RIF.
      3. CNE Scraping (`/web/registro_electoral/ce.php`): Extracción de nombres y apellidos oficiales del registro electoral.
      - Extracción de cédula desde métodos de pago P2P (`extract_cedula_from_payment_details`) con normalización de puntos.
      - Integrado en Telegram (`/cedula V12345678`) y en las herramientas del Asistente de IA de Google Gemini (`consultar_titular_cedula`).
    - Suite de Pruebas: Ampliada a **61/61 tests pasando al 100%**.
28. **Endurecimiento de Pipelines CI/CD, Smoke Testing Operacional y Cumplimiento Legal KYC con Verifik y Didit (ADR 028)**:
    - Rama de Trabajo Dedicada: Creada y conmutada la rama `feature/ci-security-hardening` para aislar los cambios de infraestructura y pipelines.
    - Endurecimiento de `ci.yml`:
      - Permisos de menor privilegio declarados (`permissions: contents: read`).
      - Control de concurrencia (`concurrency: cancel-in-progress: true`) para ahorrar minutos de cómputo en pushes sucesivos.
      - Caché de pip optimizada en todos los jobs (`cache: "pip"`).
      - Exportación de reporte estructurado JUnit XML (`--junitxml=test-results/junit.xml`) y subida automática como artefacto.
    - Endurecimiento Constitucional de `security.yml`:
      - Principio Fail-Closed estricto: Eliminado `continue-on-error: true` de Gitleaks; cualquier secreto detectado bloquea inmediatamente el pipeline.
      - Integrado escaneo SAST semántico oficial de GitHub (**CodeQL**) para Python.
      - `pip-audit` configurado para exportar reporte JSON y fallar la integración si detecta vulnerabilidades con severidad `HIGH` o `CRITICAL`.
      - Permiso explícito `security-events: write` para publicar alertas en la pestaña *Security* de GitHub.
    - Endurecimiento de `cd.yml`:
      - Erradicados los comandos falsos `echo`.
      - Construcción de imágenes Docker con Buildx y escaneo de vulnerabilidades en contenedores con **Aquasecurity Trivy**.
      - Ejecución de Smoke Tests reales mediante `scripts/smoke_test.py` en staging y producción.
      - Reglas de protección de entorno (`environment: production`) con aprobación humana obligatoria (*Manual Approval Gate*).
    - Script de Smoke Testing Autónomo (`scripts/smoke_test.py`):
      - Valida en caliente las primitivas criptográficas (AES-256-GCM y Ed25519).
      - Comprueba la importación limpia del grafo de módulos (`src.core`, `src.security`, `src.reporting`, `src.integrations`).
      - Inicializa esquemas de Base de Datos.
      - Verifica la sincronización horaria contra la API de Binance para prevenir el rechazo `-1021 INVALID_TIMESTAMP`.
      - Verifica el endpoint de salud de Streamlit (`/_stcore/health`).
    - Automatización Preventiva:
      - Creado `.github/dependabot.yml` para actualizaciones semanales automáticas de `github-actions` y dependencias `pip`.
      - Creado `.pre-commit-config.yaml` para validar formato y secretos localmente antes de hacer commit.
    - Cumplimiento Legal y Regulación KYC/AML en `IdentityService`:
      - Descartado y eliminado el enfoque de volcados de padrón electoral (`padron.db`, `scripts/import_padron.py`) por inviabilidad e infracción de leyes de protección de datos (Habeas Data).
      - Integrados proveedores autorizados y regulados de verificación de identidad: **Verifik** (`api.verifik.co`) y **Didit** (`api.didit.me`).
      - Arquitectura en cascada ética y legal: 1) Caché local de contrapartes legítimas, 2) Verifik KYC API, 3) Didit KYC API, 4) SENIAT Oficial RIF, 5) CNE Consulta Ciudadana.
    - Suite de Pruebas: Ampliada y actualizada a **64/64 tests pasando al 100%**.
29. **Reglas Contables y Fiscales para Declaración P2P en Venezuela y Mapeo API Oficial Binance (ADR 029)**:
    - Formalización de Reglas Contables en [`.agents/rules/p2p-fiscal-rules.md`](file:///c:/p2p-bot-merchant/.agents/rules/p2p-fiscal-rules.md):
      - Definidos los 3 reportes base requeridos por Binance My Tax Hub / SUMM: Transaction History, Deposit History y Withdrawal History.
      - Definidas las 6 piezas clave de reconstrucción contable para comerciantes P2P: Saldo inicial, Entradas cripto, Salidas cripto, Volumen operado, Comisiones y Saldo final (verificado mediante la ecuación $\text{Saldo Inicial} + \text{Entradas} - \text{Salidas} = \text{Saldo Final Esperado}$).
      - Definida la conciliación obligatoria con la capa bancaria externa en Venezuela (comprobantes de transferencias y Pago Móvil en VES, tasa oficial diaria del BCV y control de gastos operativos/IGTF).
    - Mapeo oficial contra la Documentación de Desarrolladores de Binance ([developers.binance.com/en/docs/introduction](https://developers.binance.com/en/docs/introduction) y [developers.binance.com/en/docs/catalog](https://developers.binance.com/en/docs/catalog)):
      - Historial de órdenes P2P/C2C: `GET /sapi/v1/c2c/orderMatch/listUserOrderHistory` (Signed `USER_DATA`, paginación en ventanas de 30 días).
      - Historial de depósitos cripto: `GET /sapi/v1/capital/deposit/hisrec` (Signed `USER_DATA`, Weight: 1).
      - Historial de retiros cripto: `GET /sapi/v1/capital/withdraw/history` (Signed `USER_DATA`, Weight: 1).
      - Historial de conversiones spot directas: `GET /sapi/v1/convert/tradeFlow`.
      - Historial de airdrops/recompensas: `GET /sapi/v1/asset/assetDividend`.
      - Balance consolidado de billeteras: `GET /sapi/v1/asset/wallet/balance`.
    - Actualización de reglas globales en [`.agents/rules/global-rules.md`](file:///c:/p2p-bot-merchant/.agents/rules/global-rules.md) y skill [`.agents/skills/binance-p2p/SKILL.md`](file:///c:/p2p-bot-merchant/.agents/skills/binance-p2p/SKILL.md).
30. **Arquitectura de Reconstrucción Fiscal P2P de 6 Piezas, Parser Binance y OCR Bancario Multimodal con Gemini Vision (SPEC-014 / ADR 030)**:
    - Formalización de SDD: Creados los artefactos de especificación [`.specify/specs/014-p2p-fiscal-reconstruction-and-ocr/spec.md`](file:///c:/p2p-bot-merchant/.specify/specs/014-p2p-fiscal-reconstruction-and-ocr/spec.md), [`plan.md`](file:///c:/p2p-bot-merchant/.specify/specs/014-p2p-fiscal-reconstruction-and-ocr/plan.md) y [`tasks.md`](file:///c:/p2p-bot-merchant/.specify/specs/014-p2p-fiscal-reconstruction-and-ocr/tasks.md) estructurados en 6 fases y 18 tareas atómicas TDD.
    - Consenso de Agentes del Sistema:
      - **PM**: Resuelve la conciliación fiscal y la dificultad operativa de procesar comprobantes bancarios en bolívares.
      - **Architect**: Diseña el aislamiento de la ingesta de archivos (`src/core/file_parser.py`), el servicio OCR (`src/integrations/receipt_ocr.py`) y el motor de 6 piezas (`src/reporting/fiscal_reconciler.py`).
      - **Security**: Prohíbe almacenamiento inseguro de comprobantes bancarios y procesa Base64 exclusivamente en búfer de memoria volátil.
      - **Backend**: Establece pruebas unitarias e idempotencia estricta en tablas `wallet_movements`, `bank_vouchers` y `fiscal_period_snapshots`.
      - **Frontend**: Diseña el panel visual de 6 piezas con semáforo de balance y uploader drag-and-drop.
      - **QA**: Valida fixtures basados en los archivos reales exportados de Binance en español.
    - Evaluación de Capacidad de Gemini Vision: Las 3 API keys configuradas en `AIKeyPool` con balanceo round-robin proporcionan 45 peticiones/minuto y 4,500 peticiones/día, superando con creces la carga requerida para el volumen de comprobantes P2P.
31. **Implementación y Cierre de Reconstrucción Fiscal P2P de 6 Piezas, Parser Binance y OCR Multimodal (ADR 031)**:
    - **Ecuación de Consistencia Patrimonial**: Ejecutada en `FiscalReconciler` (`src/reporting/fiscal_reconciler.py`) bajo la fórmula contable estricta: $\text{Saldo Inicial} + \text{Depósitos} + \text{Compras P2P} - \text{Retiros} - \text{Ventas P2P} - \text{Comisiones Cripto} = \text{Saldo Final Esperado}$.
    - **Apertura de Inventario FIFO**: Extensión de `FIFOCostMethod` (`src/reporting/tax_engine.py`) para admitir inventario inicial valorado al tipo de cambio oficial del BCV al primer día del mes, garantizando liquidaciones de costo de adquisición fidedignas ante el SENIAT.
    - **OCR Resiliente con Gemini Vision**: `BankReceiptOCR` (`src/integrations/receipt_ocr.py`) rota automáticamente en fallback (`gemini-2.0-flash`, `gemini-1.5-flash`, `gemini-flash-lite-latest`) y auto-vincula comprobantes de Pago Móvil / Transferencias bancarias con órdenes P2P dentro de una ventana de $\pm 24\text{ h}$ y tolerancia de $\pm 0.05\text{ VES}$.
    - **Exportación Integral de 4 Pestañas**: `ExcelReporter` y `SheetsExporter` sincronizan las 4 hojas de auditoría fiscal (*Resumen Fiscal*, *Detalle P2P*, *Depósitos y Retiros*, y *Conciliación Bancaria*).
    - **Control Visual y Conversacional**: Implementada pestaña interactiva en Streamlit (`fiscal_reconstruction_view.py`) y comando `/conciliacion` junto a procesamiento automático de fotos de comprobantes en Telegram (`TelegramCommandPoller`).
    - **Modernización de Base Declarativa ORM**: Migrado `Base = declarative_base()` a `class Base(DeclarativeBase): pass` en `src/data/database.py`, eliminando falsos positivos en Mypy para todas las clases entidad.
32. **Alineación de Agentes y Arquitectura de Terminal P2P con Tokens de Google Stitch y MCP (ADR 032)**:
    - **Revisión Interdisciplinaria de Fase 3 (SPEC-013)**: Participación activa de `PM`, `Architect`, `Frontend`, `Researcher`, `Security` y `QA` para diseñar la modernización visual y operativa del Dashboard sin comprometer la Constitución Fail-closed.
    - **Expansión de Perfiles de Agente**:
      - `frontend.md`: Especializado en Streamlit 2026 (`width="stretch"`, `st.container(border=True)`, Material Symbols), tokens de diseño Glassmorphism de Google Stitch y arquitectura modular de componentes.
      - `researcher.md`: Especializado en especificaciones de servidores MCP (`mcp_config.json`), protocolos stdio/SSE y documentación técnica de Stitch.
      - `architect.md`: Incorpora gobernanza de sistemas de diseño (`theme.py`), contratos de componentes modulares y desacoplamiento de capas UI/Servicios.
      - `security.md`: Auditoría de sanitización CSS/HTML (`st.html`), control memory-only para subida de comprobantes en UI y prevención de inyección en llamadas de herramientas MCP.
    - **Plan Atómico de Tareas**: Desglose detallado de la Fase 3 en `tasks.md` abarcando configuración de MCP (`T10`), guía de integración (`T11`), theme engine (`T12a`), componentes modulares (`T12b` a `T12e`), refactorización e integración (`T12f`) y cobertura de pruebas unitarias (`T12g`).
33. **Ejecución de Fase 3 (SPEC-013) y Conciliación P2P ante Anonimato de Binance (ADR 033)**:
    - **Diagnóstico de Privacidad en Binance**: Se confirmó que Binance jamás expone la Cédula de Identidad en su API o exportaciones C2C. Para superar esto sin degradar la precisión contable, se implementó un motor de coincidencia multi-criterio:
      1. *Identificador Primario por Monto*: Coincidencia del monto exacto en bolívares (`fiat_amount == amount_ves` con tolerancia $\pm 0.05\text{ VES}$), el cual es altamente específico en operaciones P2P.
      2. *Captura de Contraparte*: Añadida columna `counterparty_name` a `Order` en `src/data/models.py` y parseo en `BinanceFileParser`.
      3. *Desempate Inteligente*: En caso de colisión de montos, el algoritmo compara las palabras clave del nombre y apellido extraídos del comprobante bancario (`sender_name`) contra `counterparty_name` de Binance.
      4. *Blindaje Anti-Terceros*: Cruce con `IdentityService` (SENIAT/CNE) para auditar que la cuenta bancaria pertenezca a la misma persona física.
    - **Cierre de Fase 3 (Terminal P2P Stitch)**:
      - Servidor MCP registrado en `C:\Users\jonan\.gemini\config\mcp_config.json` y documentación en `docs/stitch_mcp_setup.md`.
      - Tema Glassmorphism Obsidian Fintech implementado en `src/reporting/dashboard/theme.py`.
      - Componentes modulares desacoplados: `terminal_header.py`, `kpi_cards.py`, `receipt_center.py` y `ai_telemetry.py`.
      - `app.py` actualizado cumpliendo al 100% los estándares Streamlit 2026.
34. **Rentabilidad Real P2P, Matriz de Arbitraje Interbancario y Compliance Bancario (ADR 034)**:
    - **Fórmula de Rentabilidad Neta Real**: Integrado el cálculo matemático exacto que deduce comisiones invisibles: comisiones de anuncio Binance Maker (0.35% usuario normal hasta 0.15% PRO) y comisiones bancarias interbancarias (0.30% Pago Móvil en compra y venta).
    - **Regla del Spread Mínimo Viable (0.80% en VES)**: Detección proactiva de márgenes deficitarios. Si el spread bruto es menor al 0.80%, el sistema clasifica la operación como `CRITICAL_MARGIN` o `LOSS`.
    - **Servicio `SpreadMonitor` (`src/core/spread_monitor.py`)**:
      - Generación de matriz comparativa por banco en tiempo real (BDV, Banesco, Mercantil, Bancamiga, Pago Móvil, Banco Activo).
      - Algoritmo de arbitraje cruzado óptimo (`find_best_cross_arbitrage`): identifica la combinación más rentable (comprar en banco más barato y vender en el más caro).
      - Cálculo de la brecha cambiaria respecto a la tasa oficial del Banco Central de Venezuela (BCV).
    - **Componentes Visuales en Dashboard (`arbitrage_matrix.py`)**:
      - Incorporada pestaña `:material/candlestick_chart: Monitor & Arbitraje P2P` en `src/reporting/dashboard/app.py`.
      - Matriz interactiva de cotizaciones bancarias con badges semánticos de rentabilidad.
      - Calculadora interactiva de ciclos Maker con desglose al centavo de costos, ROI porcentual y diagnósticos de seguridad.
    - **Dossier Institucional de Compliance Bancario (`ExcelReporter.generate_compliance_report`)**:
      - Generación de informe en Excel con 4 hojas institucionales (*Certificación Institucional*, *Entradas (Ventas P2P)*, *Salidas (Compras P2P)* y *Traza de Conciliación 1 a 1*) diseñado para sustentar fondos ante departamentos de prevención de legitimación de capitales (Compliance) en la banca venezolana.
      - Botón de descarga directa integrado en la pestaña fiscal de la interfaz Streamlit.
    - **Comando `/spread` en Telegram**:
      - Despacho inmediato del resumen de cotizaciones bancarias, arbitraje cruzado y brecha BCV con formato Markdown protegido contra filtraciones.
    - **Calidad y Verificación**: Suite expandida a **99/99 tests pasando al 100%**, Mypy limpio (0 errores en 43 archivos) y Ruff limpio.
35. **Automatización Interactiva de Telegram, Alertas Proactivas BCV/Spread y Compliance en Google Sheets (ADR 035)**:
    - **Google Sheets Compliance Exporter (`SheetsExporter.export_compliance_report`)**:
      - Sincronización completa de las 4 pestañas de auditoría institucional: *Certificación Institucional*, *Entradas*, *Salidas* y *Traza de Conciliación*.
      - Comando `/sheets_compliance` añadido en Telegram para sincronización bajo demanda y diagnóstico de permisos.
    - **Interactividad Enriquecida en Telegram Bot API**:
      - `InlineKeyboardMarkup` con callbacks táctiles en tiempo real para ejecución inmediata de acciones (`/spread`, `/bcv`, `/status`, `/cierre`, `/conciliacion`, `/sheets`, etc.).
      - Manejo de `callback_query` en `TelegramCommandPoller.poll_once()` con llamada a `answerCallbackQuery` para detener el spinner en la app móvil.
      - Teclado persistente `ReplyKeyboardMarkup` para accesibilidad rápida desde dispositivos móviles sin necesidad de escribir comandos de texto.
      - Menú nativo de comandos registrado mediante `set_bot_commands()` (`/setMyCommands`) con descripciones claras.
    - **Monitoreo Proactivo de Tasa BCV y Alertas de Arbitraje (`RateAlertService`)**:
      - Detección inmediata de fluctuaciones en la tasa oficial del Banco Central de Venezuela (`check_bcv_rate_change`) con cálculo de variación absoluta y porcentual.
      - Monitoreo continuo de oportunidades de arbitraje interbancario (`check_spread_opportunities`) con cooldown configurable para evitar spam.
      - Integración directa en el ciclo de ejecución de `P2PBotEngine` (`src/main.py`), despachando alertas prioritarias en background a través de `TelegramQueueDispatcher`.
    - **Calidad y Verificación**:
      - Suite expandida y verificada con **105/105 tests pasando al 100%** (`pytest`).
      - Tipado estricto `mypy src/` limpio (**0 errores en 44 archivos fuente**).
      - Linter estático `ruff check .` (**0 errores de estilo e importaciones**).
36. **Control de Acceso Basado en Roles (RBAC), Aislamiento Visual Estricto y Búsqueda MetaP2P (ADR 036)**:
    - **Aislamiento Multicapa para Invitados**:
      - Los usuarios con rol `INVITADO` tienen acceso restringido única y exclusivamente a cotizaciones públicas y utilitarias: `/spread` y `/bcv`.
      - Prohibición total de acceso a saldos, ganancias netas, órdenes Binance, comprobantes bancarios y consultas de Cédula de Identidad, tanto en Telegram como en el Dashboard Streamlit.
      - Menú persistente en Telegram (`ReplyKeyboardMarkup`) y botones táctiles (`InlineKeyboardMarkup`) adaptados dinámicamente según el rol (solo 3 botones para invitados).
    - **Gestión Dinámica de Acceso y Aprobación Interactiva**:
      - Cuando un usuario no registrado interactúa con el bot, recibe un mensaje de bienvenida informando que su solicitud fue enviada al Administrador.
      - El Administrador recibe de inmediato una notificación con botones táctiles interactivos: `[👁️ Aprobar Invitado]`, `[💼 Aprobar Trader]`, `[⛔ Bloquear]`, permitiendo delegar permisos sin salir de Telegram.
      - Comandos de administración `/usuarios`, `/autorizar` y `/revocar` exclusivos para el rol `ADMIN`.
    - **Conector REST de MetaP2P sin Web Scraping**:
      - El análisis de la arquitectura reveló que MetaP2P opera como una Single Page Application (SPA) sobre la API REST `https://api.metap2p.io/api`.
      - No se requiere emulación con navegadores headless: la autenticación (`POST /api/login`) y la búsqueda de DNI (`GET /api/dni/search`) se ejecutan de manera ultra-rápida y ligera mediante peticiones JSON nativas con `httpx`.
      - Almacenamiento volátil del token de acceso (`access_token`) en memoria RAM y re-autenticación automática ante códigos de error HTTP 401.
    - **Autenticación Web Segura en Streamlit (Obsidian Glassmorphism)**:
      - Implementado `login_view.py` integrado armónicamente con los tokens de diseño Stitch Obsidian Fintech.
      - Protección Fail-closed: si la sesión no está autenticada, `st.stop()` detiene inmediatamente la ejecución de cualquier vista o componente.
      - Renderizado condicional de pestañas según el rol: `INVITADO` únicamente accede a `📈 Monitor & Arbitraje P2P`.
37. **Deduplicación Anti-Spam de Alertas, Arbitraje Cruzado Interbancario Estricto y Directorio Permanente de Cédulas (ADR 037)**:
    - **Deduplicación Inteligente Anti-Spam (`RateAlertService`)**:
      - Se erradicó el reenvío redundante de alertas idénticas cada 10 minutos cuando el mercado no ha cambiado.
      - Ahora se memorizan los últimos precios y spread (`last_arbitrage_buy_rate`, `last_arbitrage_sell_rate`, `last_arbitrage_spread_pct`).
      - La alerta solo vuelve a dispararse si cambia el par de bancos o si, transcurrido el cooldown, las tasas varían al menos $\pm 0.50\text{ VES}$ o el spread porcentual $\ge 0.20\%$.
    - **Arbitraje Interbancario Cruzado Garantizado (`SpreadMonitor`)**:
      - Se corrigió la discrepancia donde un mismo banco con precios extremos (como Banco Activo) se emparejaba consigo mismo ("Comprar en Banco Activo ➔ Vender en Banco Activo").
      - `find_best_cross_arbitrage` evalúa exhaustivamente todas las combinaciones `(q_buy, q_sell)` forzando la condición `q_buy.bank_name != q_sell.bank_name`.
    - **Persistencia Permanente y Directorio de Cédulas en Base de Datos con Trazabilidad (`IdentityRepository`)**:
      - Se implementó `IdentityRepository` para gestionar de forma centralizada, idempotente y permanente la tabla `identities` (`IdentityCache`).
      - Toda consulta a MetaP2P, comprobantes OCR o portales públicos queda resguardada de forma indefinida en la base de datos local para debida diligencia.
      - **Atribución y Trazabilidad de Usuario (`queried_by`)**: Se añade el campo `queried_by` a cada registro para identificar qué usuario o Telegram ID realizó la consulta o registro de la cédula.
      - **Notificación Proactiva al Autorizar/Promover**: Al aprobar o promover a un usuario (como `INVITADO` o `TRADER`) con `/autorizar`, el bot envía automáticamente un mensaje directo de bienvenida con sus opciones habilitadas y teclado interactivo.
      - En Telegram: Nuevo comando `/cedulas` para listar el directorio permanente con indicación de qué usuario guardó cada registro (restringido a `TRADER` y `ADMIN`).
      - En Streamlit: Nueva pestaña `"👤 Directorio Cédulas"` con columna *Consultado Por* y vinculación con la sesión activa del operador.
      - **Navegación Lateral Limpia y Gestión de Perfil en Sidebar**:
        - Se reubicó la lista horizontal de pestañas en un selector vertical limpio en la barra lateral izquierda, justo debajo del perfil activo y el botón de cerrar sesión.
        - Se integró el formulario interactivo **"🔒 Cambiar mi Contraseña"** para cualquier operador autenticado.
        - Se integró el formulario **"👤 Registrar Nuevo Trader"** (exclusivo para `ADMIN`) y la pestaña pública **"📝 Registro de Trader"** en la pantalla inicial de login.
    - **Calidad y Verificación Rigurosa**:
      - **123/123 pruebas unitarias y de integración pasando al 100%** (`pytest`).
      - Tipado estricto `mypy src/` limpio (**0 errores en 48 archivos fuente**).
      - Linter estático `ruff check .` (**0 errores de estilo e importaciones**).

38. **Conexión de Precios en Vivo Binance P2P e Interfaz con Filtros Estilo Binance (ADR 038)**:
    - **Esquemas Tipados Enriquecidos (`binance_schemas.py`)**:
      - Incorporación de `BinanceTradeMethod` para tipar con Pydantic los métodos de pago bancarios (`payType`, `tradeMethodName`, `payId`).
      - Actualización de `BinanceAdDetail` con la lista de `tradeMethods` y propiedad `bank_names` en `BinanceSearchOrderItem` para extracción limpia y sin duplicados de los bancos que acepta cada anuncio.
    - **Conector Universal de Búsqueda P2P (`BinanceP2PClient` y `MockBinanceP2PClient`)**:
      - Firma estandarizada de `search_p2p_ads(asset, fiat, trade_type, pay_types, trans_amount, merchant_check, use_public_bapi)`.
      - Soporte para consulta pública BAPI (`https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search`) y SAPI privada sin consumir peso de API Key para visualización de orderbook.
      - Enriquecimiento de `MockBinanceP2PClient` con bancos reales venezolanos (Banesco, BDV, Pago Móvil, Mercantil, Bancamiga, Provincial, BNC, Banco Activo) y filtrado dinámico por monto y comercios verificados.
    - **Cotizaciones en Vivo en `SpreadMonitor` (`fetch_live_quotes`)**:
      - `SpreadMonitor.fetch_live_quotes()` consulta simultáneamente anuncios BUY y SELL de Binance P2P, extrae la mejor cotización para cada entidad bancaria venezolana y actualiza los diferenciales en tiempo real.
      - Resiliencia Fail-closed: Si la red hacia Binance falla o la conexión es inestable, conmuta de inmediato a las cotizaciones calibradas de respaldo sin detener el sistema.
    - **Interfaz Binance P2P con Filtros en Streamlit (`binance_p2p_book.py`)**:
      - Selector de operación nativo: `Comprar USDT` / `Vender USDT` con `st.segmented_control`.
      - Barra de filtros idéntica a Binance P2P: Criptomoneda (`USDT`, `BTC`, `ETH`, etc.), Moneda Fíat (`VES`, `USD`, `EUR`, `COP`), Monto en Fíat con filtro de límites, Selector de Banco / Método de Pago, y Toggle para Comerciantes Verificados.
      - Renderizado de anuncios estilo Binance con Nickname, % de finalización, precio en grande, límites mínimo/máximo, badges de bancos y simulador de operación integrado con cálculo de comisiones (Binance 0.35% + Bancaria 0.30% Pago Móvil).
      - Integración armónica en la pestaña `📈 Monitor & Arbitraje P2P` mediante navegación interna con `st.segmented_control` entre el Libro de Órdenes, la Matriz de Spreads y la Calculadora Maker.
    - **Calidad y Verificación Rigurosa**:
      - **128/128 pruebas unitarias y de integración pasando al 100%** (`pytest`).
      - Tipado estricto `mypy src/` limpio (**0 errores en 49 archivos fuente**).
      - Linter estático `ruff check .` (**0 errores de estilo e importaciones**).

39. **Resolución de Datos Reales en Vivo Binance P2P vs Simulación en Streamlit (ADR 039)**:
    - **Diagnóstico del Estado Previo**:
      - Al iniciar el Dashboard Streamlit, las cotizaciones y el libro de órdenes se mostraban en modo simulación/calibrado debido a que `USE_SANDBOX=True` estaba fijado en `config/.env` y existía una discrepancia en la importación de `ApiKeyManager` que provocaba un fallback silencioso hacia `MockBinanceP2PClient`.
    - **Conexión Directa a la BAPI Pública Oficial de Binance P2P**:
      - La visualización de anuncios y el análisis del libro de órdenes no requiere permisos privados de trading ni arriesga fondos. Se conectó la BAPI pública (`https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search`) mediante `BinanceP2PClient(..., use_public_bapi=True)`.
      - Se hizo opcional la API Key en `BinanceP2PClient.__init__` para permitir consultas públicas directas.
      - Se corrigió la importación canónica `from src.security.api_key_manager import ApiKeyManager`.
    - **Selectores y Toggles Transparentes en la UI**:
      - **En Libro de Órdenes**: Toggle interactivo `🟢 Mercado Real (Binance P2P)` con selector de anuncios, bancos y simulación. Si la conexión de red falla o se apaga el toggle, conmuta limpiamente a `🧪 Simulación (Sandbox)`.
      - **En Matriz de Spreads & Arbitraje**: Toggle `🟢 Cotizaciones en Vivo (Binance P2P)` que ejecuta `SpreadMonitor.fetch_live_quotes(use_public_bapi=True)` para calcular los spreads, el retorno neto y la mejor oportunidad de arbitraje interbancario con los precios reales de los bancos en Venezuela en ese instante.
    - **Modularización del Entrypoint de Streamlit**:
      - Se aisló la ejecución principal de `src/reporting/dashboard/app.py` dentro de `run_dashboard()` protegido con `if __name__ == "__main__" or st.runtime.exists():`, permitiendo importar funciones de autenticación (`get_visible_tabs_for_role`) en tests sin disparar el runner de UI en modo bare.
    - **Calidad y Verificación**:
      - **128/128 pruebas pasando al 100%**.
      - `mypy src/` limpio (0 errores en 49 archivos).
      - `ruff check .` limpio (0 errores de linting).

40. **Corrección de Método BCV y Conexión de la Matriz de Spreads con Telegram (ADR 040)**:
    - **Corrección de `BCVService`**:
      - Se añadió el método alias `get_official_rate()` en `BCVService` apuntando a `fetch_current_rate()`, erradicando el error `AttributeError` al consultar la tasa oficial en la Matriz de Spreads.
    - **Conexión Directa de la Matriz con Telegram**:
      - **Botón en Streamlit**: En la pestaña *Matriz de Spreads & Arbitraje*, se incorporó la acción interactiva **`📤 Enviar Matriz a Telegram`**, que formatea las cotizaciones actuales de los bancos venezolanos, la brecha cambiaria con el BCV y la mejor oportunidad de arbitraje interbancario, despachándola al instante al chat/canal de Telegram.
      - **Comando `/matriz` en Telegram**: Se agregó el comando `/matriz` (y `/matriz_spreads`), permitiendo a usuarios autorizados (`INVITADO`, `TRADER` y `ADMIN`) recibir el reporte detallado de arbitraje en tiempo real desde Telegram.
      - **Formateador Unificado**: Se implementó `TelegramNotifier.format_arbitrage_matrix_report()` como estándar centralizado de formato para notificaciones web y móviles.
      - **Instanciación Resiliente**: `TelegramNotifier.__init__` ahora cuenta con parámetros por defecto y fallback automático a `Settings()`, facilitando su uso en cualquier componente.
41. **Integración Multifuente de Spreads Bancarios P2P (PitbullChain, Yadio, CriptoYa, Binance P2P BAPI) (ADR 041)**:
    - **Descubrimiento y Arquitectura Multinivel (Failover en Cascada)**:
      - **Nivel 1 (PitbullChain Aggregator API)**: Se integró el consumo directo del endpoint público de PitbullChain (`https://pitbullchain.com/api/p2p/banks?exchange={exchange}`) que mapea en tiempo real los 21 métodos de pago oficiales de Binance P2P en Venezuela (`binanceMethods`), extrayendo cantidad de anuncios activos (`totalAds`), precios promedios de compra/venta, spreads, liquidez de mercado (`liquidityPct`) y puntuación de viabilidad (`score` 0-100).
      - **Nivel 2 (Binance P2P BAPI / SAPI Directo)**: Fallback directo a la API de Binance P2P para consultas por banco individual (`payTypes: [...]`).
      - **Nivel 3 (Ancla Macro Yadio / CriptoYa)**: Consumo de `https://api.yadio.io/rate/VES` y `https://criptoya.com/api/binancep2p/USDT/VES/1` para anclaje de precios de mercado libre y validación cruzada de spreads Maker/Taker.
      - **Nivel 4 (Offline / Fail-closed)**: Cotizaciones calibradas de contingencia.
    - **Enriquecimiento del Dominio de Spreads**:
      - `BankRateQuote` extendido con `total_ads`, `score`, `liquidity_pct`, `binance_code`, `exchanges` y `source`.
      - Mapeo institucional y normalización de nombres bancarios venezolanos (`Banco de Venezuela`, `BNC`, `Banesco`, `Pago Móvil`, `Provincial`, etc.).
    - **Rediseño UI Estilo PitbullChain Pro en Streamlit**:
      - Selector de Exchange (Binance P2P, Bybit P2P, Todos los Exchanges).
      - Filtro interactivo por entidad bancaria.
      - Tabla enriquecida con Ranking, Código Binance, Anuncios detectados, Precios Maker compra/venta, Spread en Bs y %, Score de rentabilidad (0-100), Liquidez (%) y Etiquetas de Exchanges.
      - Indicador visual dinámico de la fuente de datos (`PitbullChain Live`, `Binance Direct`, `Yadio Macro`, `Calibrado`).
    - **Verificación en Vivo y Calidad**:
      - Se ejecutaron consultas en vivo a cada una de las 4 fuentes (PitbullChain, Yadio, CriptoYa, Binance P2P BAPI), verificando respuesta HTTP 200 y extracción de datos reales.
      - **133/133 pruebas pasando al 100%** (`pytest`).
      - `mypy src/` limpio (0 errores en 49 archivos fuente).
      - `ruff check .` limpio (0 errores de linting).

42. **Protección Anti-Flapping en Tasa BCV, Filtro Cronológico y Sanitización de Telegram (ADR 042)**:
    - **Diagnóstico del Comportamiento Anómalo (Efecto Péndulo BCV)**:
      - Entre las 4:48 PM y 4:57 PM VET, el BCV comienza la publicación de la tasa del día hábil siguiente (Martes 20 a 881.88 Bs vs Lunes 19 a 881.07 Bs).
      - Debido a que la infraestructura de CANTV/BCV utiliza balanceo de carga round-robin y cachés CDN desincronizadas, peticiones consecutivas alternaban entre servidores con la tasa del martes y servidores rezagados con la tasa del lunes (o la API de fallback).
      - `RateAlertService` carecía de cooldown y filtro cronológico, disparando alertas repetitivas de subida y bajada cada minuto.
    - **Solución Implementada**:
      - **Filtro Cronológico de Fecha Valor (`parse_fecha_valor`)**: Una vez detectada y registrada una tasa para una fecha calendario superior (ej. Martes 20 Octubre), cualquier respuesta con fecha anterior (ej. Lunes 19 Octubre) es automáticamente descartada como residuo de caché desactualizada.
      - **Ventana Anti-Flapping de 30 Minutos**: Se registra el historial de tasas alertadas. Si la tasa oscila hacia un valor ya alertado en los últimos 30 minutos, se suprime la alerta.
      - **Cooldown Respetado (`bcv_cooldown_seconds`)**: Se impone un intervalo mínimo de 5 minutos entre alertas consecutivas de BCV (salvo variaciones bruscas > 5%).
      - **Caché en `BCVService`**: Si una consulta previa obtuvo las tasas oficiales completas con fecha valor futura, un fallo o timeout temporal mantiene la última tasa oficial válida en lugar de degradar a APIs secundarias rezagadas.
      - **Sanitización de Formato en Telegram**: Se eliminó el prefijo redundante `+` en valores negativos (`+-1,521.15 Bs` -> `-1,521.15 Bs`), se deduplicaron entidades bancarias homónimas en el reporte (`unique_quotes`) y se acotó a las 10 entidades principales.
    - **Calidad y Verificación**:
      - **136/136 pruebas pasando al 100%** (`pytest`).
      - `mypy src/` limpio (0 errores en 49 archivos).
      - `ruff check .` limpio (0 errores de linting).

43. **Notificación de Aprobación/Promoción de Usuarios, Unificación de Comandos y Filtro Anti-Oportunidades Falsas (ADR 043)**:
    - **Notificación Directa al Usuario en Aprobación / Promoción**:
      - En `TelegramNotifier._handle_admin_authorize_user`: Cuando un Administrador aprueba a un nuevo usuario (`/autorizar`, `/aprobar`) o cambia su rol (`/promover`, `/promote`, `/rol`, `/role`), el bot envía un mensaje inmediato al Telegram del usuario notificándole de su nuevo rol y activándole el menú persistente de botones correspondiente.
      - En `TelegramNotifier._handle_admin_revoke_user`: Si se revoca el acceso (`/revocar`, `/bloquear`), se notifica al usuario que su cuenta ha sido suspendida.
      - En `src/reporting/dashboard/app.py`: Tanto en el formulario de creación de traders (`sidebar_create_trader_form`) como en el gestor de usuarios RBAC (`form_update_user_role`), al crear o promover usuarios se despacha la alerta de bienvenida/actualización a Telegram automáticamente.
    - **Unificación de Comandos Nativos de Spreads**:
      - Se retiró la entrada redundante `"matriz"` de `set_bot_commands()`, manteniendo únicamente `/spread` en el menú interactivo de Telegram para evitar que aparezcan 2 comandos duplicados. El comando `/matriz` se mantiene como alias transparente en el despachador.
    - **Filtro Anti-Oportunidades Falsas en Arbitraje Cruzado y Corrección de Formato**:
      - Se identificó que la alerta `⚡ ¡OPORTUNIDAD DE ARBITRAJE INTERBANCARIO DETECTADA! (Spread: ++2.02%) Bancamiga a 1,000.80 Bs y Banco Activo a 1,021.00 Bs` se disparaba porque `RateAlertService.poll_and_check()` llamaba a `get_market_quotes()` con valores de fallback en sandbox invertidos donde el precio de venta superaba al de compra.
      - **Blindaje Estricto**: `check_spread_opportunities()` descarta automáticamente cualquier lista de cotizaciones que contenga fuentes simuladas (`source in ("calibrated", "mock", "fallback")`). NUNCA se enviarán alertas de oportunidades comerciales a Telegram basadas en datos simulados o sin viabilidad operativa (`is_viable == True`).
      - En `poll_and_check()`, se sustituyó la consulta a datos estáticos por `fetch_live_quotes(use_public_bapi=True)`.
      - Se calibraron los datos de fallback estático en `get_market_quotes()` a precios reales de mercado venezolano (Taker Buy 1,012 - 1,014 y Taker Sell 1,006 - 1,008).
      - Se corrigieron los doble signos (`++2.02%` -> `+2.02%`, `++20.20 Bs` -> `+20.20 Bs` y `net_profit` con `{val:+,.2f} Bs`).
    - **Calidad y Verificación**:
      - **138/138 pruebas unitarias pasando al 100%** (`pytest`).
      - `mypy src/` limpio (0 errores en 49 archivos).
      - `ruff check .` limpio (0 errores de linting).

44. **Extracción Automatizada de Histórico P2P vía API de Binance y Exportación Directa a CSV (ADR 044)**:
    - **Servicio de Sincronización Histórica (`BinanceHistorySyncer`)**:
      - Ubicación: `src/core/binance_history_syncer.py`.
      - Consulta directamente el endpoint oficial firmado `GET /sapi/v1/c2c/orderMatch/listUserOrderHistory` paginando automáticamente compras y ventas en ventanas de hasta 30 días continuos.
      - Mapea las entidades de respuesta `BinanceOrderMatchItem` a modelos `Order` relacionales.
      - Ingesta de forma estrictamente idempotente en la base de datos fiscal (`OrderRepository`) reportando órdenes nuevas insertadas vs ya existentes.
      - Genera en memoria el archivo CSV con codificación UTF-8-SIG y encabezados completos en español.
    - **Integración Visual en el Dashboard Streamlit**:
      - Ubicación: `src/reporting/dashboard/components/fiscal_reconstruction_view.py`.
      - Pestaña **Reconstrucción Fiscal**: añadido panel expandible `Extraer Histórico de Órdenes P2P vía API de Binance (CSV)`.
      - Selector de ventana de consulta (1 a 30 días) y filtro de tipo de operación (Ambas, Solo BUY, Solo SELL).
      - Botón de ejecución con telemetría en tiempo real: tarjetas KPI con volumen USDT, total de órdenes y botón interactivo `📥 Descargar Histórico Extraído en CSV`.
      - Valida en caliente que existan credenciales cifradas en `ApiKeyManager` antes de consultar.
    - **Script de Línea de Comandos (CLI)**:
      - Creado `scripts/export_binance_orders.py` para exportar órdenes históricas directamente a disco (`data/exports/binance_p2p_orders_YYYYMMDD_HHMMSS.csv`) sin interfaz gráfica.
    - **Calidad y Verificación**:
      - **142/142 pruebas unitarias pasando al 100%** (`pytest`).
      - `mypy src/` limpio (0 errores en 50 archivos fuente).
      - `ruff check .` limpio (0 errores de linting).

---

45. **Fase 1: API REST & WebSockets Multi-Usuario con FastAPI, JWT y Telegram SSO (ADR 045)**:
    - **Módulo Criptográfico y Seguridad API (`src/api/security.py`)**:
      - Generación y decodificación de tokens de acceso JWT (`HS256`, expiración configurable).
      - Validación oficial de firma HMAC-SHA256 para el Widget de Telegram Login (SSO) y para Telegram Mini App (`initData`).
      - Principio Fail-closed: rechazo de tokens manipulados o expirados y datos de Telegram fuera de la ventana de tiempo permitida.
    - **Enrutadores Modulares y Control de Acceso (`src/api/routes/`)**:
      - `auth.py`: Inicio de sesión estándar (`/api/auth/login`), SSO de Telegram (`/api/auth/telegram`, `/api/auth/telegram-webapp`), perfil (`/api/auth/me`), refresco (`/api/auth/refresh`). Auto-registro con asignación de rol (`ADMIN` si está en `telegram_allowed_users`, de lo contrario `INVITADO`).
      - `spreads.py`: Cotizaciones oficiales BCV (`/api/spreads/bcv`), matriz completa de arbitraje interbancario (`/api/spreads/matrix`) y catálogo de métodos bancarios (`/api/spreads/banks`).
      - `orders.py`: Listado paginado de órdenes (`/api/orders`), sincronización directa desde Binance P2P (`/api/orders/sync`) y descarga de exportaciones en Excel `.xlsx`, CSV con punto y coma `;` y CSV internacional `,` (`/api/orders/export`).
      - `users.py`: Gestión administrativa de usuarios (`/api/users`), actualización de rol RBAC con notificación automática al usuario por Telegram y activación/suspensión de cuentas.
      - `bot.py`: Monitoreo de estado operativo (`/api/bot/status`), parada de emergencia (`/api/bot/pause`) y reanudación (`/api/bot/resume`) sincronizados con `TelegramNotifier`.
      - `websockets.py`: Canal en tiempo real (`/ws/live`) con `ConnectionManager` para emisión de eventos, alertas de mercado y actualizaciones de tasas.
    - **Servidor y Ciclo de Vida (`src/api/main.py`)**:
      - Inicialización automática de BD y usuario administrador inicial en el `lifespan`.
      - CORS middleware configurado para permitir Next.js local (`http://localhost:3000`), Vercel y Cloudflare Tunnel.
      - Manejador global de excepciones sanitizado que previene la fuga de secretos o stack traces internos.
      - Comando añadido a `Makefile`: `make api`.
    - **Calidad y Verificación**:
      - **161/161 pruebas automatizadas pasando al 100%** (`pytest`).
      - 19 nuevas pruebas unitarias dedicadas a seguridad JWT, firmas Telegram y endpoints REST.
      - `mypy src/` limpio (0 errores en 66 archivos fuente).
      - `ruff check .` limpio (0 errores de linting en todo el repositorio).

46. **Eliminación Total de Valores por Defecto y Blindaje Fail-Closed en BCV y Spreads (ADR 046)**:
    - **Remoción de Constante BCV por Defecto (`BCVService`)**:
      - Se eliminó `DEFAULT_FALLBACK_RATE = 36.50` de `src/reporting/bcv_service.py`.
      - Ante la indisponibilidad total de scraping directo, API de respaldo y caché en memoria, el servicio no inventa tasas y retorna `0.0`.
      - En la API REST (`/api/spreads/bcv`), si la tasa es `<= 0`, se devuelve un error HTTP `503 Service Unavailable` indicando que el BCV oficial no está disponible, impidiendo cálculos financieros con datos fabricados.
    - **Eliminación de Spreads Sintéticos / Calibrados (`SpreadMonitor`)**:
      - Se eliminó la generación de cotizaciones sintéticas basadas en anclas macro (Yadio/CriptoYa) en `SpreadMonitor.fetch_live_quotes()`.
      - Se retiró el fallback a cotizaciones calibradas (`get_market_quotes()`) ante caídas de red o timeouts.
      - Ante ausencia de datos de los libros reales P2P (PitbullChain o Binance API), `fetch_live_quotes()` retorna lista vacía `[]` (Fail-closed estricto).
      - En `/api/spreads/matrix`, si no hay cotizaciones en vivo, se retorna matriz vacía y `best_arbitrage: None`, evitando falsos arbitrajes.
    - **Calidad y Verificación**:
      - **161/161 pruebas automatizadas pasando al 100%** (`pytest`).
      - Actualizadas pruebas unitarias en `test_bcv_service.py` y `test_spread_monitor.py` para validar el comportamiento fail-closed ante errores de red.
      - `mypy src/` limpio (0 errores en 66 archivos).
      - `ruff check .` limpio (0 errores).

47. **Frontend Moderno con Next.js 14, Diseño Ergonómico en Español y Google Stitch MCP (ADR 047)**:
    - **Reemplazo de Streamlit por Next.js 14**:
      - Creado subdirectorio `frontend/` con Next.js 14 (App Router), Tailwind CSS y TypeScript.
      - Compilación y empaquetado de producción (`npm run build`) verificado con **0 errores** en todas las rutas estáticas (`/`, `/orders`, `/admin`, `/login`).
    - **Diseño Visual Ergonómico Anti-Fatiga**:
      - Tono general oscuro y mate (Dark Obsidian `#090d16`, superficies `#0e1524`, tarjetas `#131c2e`), eliminando neones saturados que fatigan la visión en sesiones extensas de trading.
      - Acentos suaves en esmeralda mate (`#10b981`), cian calmado (`#06b6d4`), rubí suave (`#f43f5e`) y ámbar (`#f59e0b`).
      - Componentes con bordes suaves y tarjetas redondeadas (`rounded-2xl`) inspiradas en la referencia de app cripto móvil enviada por el usuario.
    - **100% en Español Nativo**:
      - Traducción total de términos financieros, tablas de cotizaciones, filtros rápidos, libros de órdenes, administración de usuarios y navegación móvil.
    - **Navegación Móvil & Telegram Mini App (TMA)**:
      - Barra inferior flotante (`TelegramMiniAppBar`) con iconos de acceso rápido a Arbitraje, Órdenes, Gestión RBAC y Estado de Sesión.
      - Soporte para auto-expansión e inicio de sesión automático vía `window.Telegram.WebApp.initData`.
    - **Integración con Google Stitch vía MCP**:
      - Servidor remoto conectado en `https://stitch.googleapis.com/mcp` con API Key persistente.
      - Proyecto creado (`projects/9103204688335004581`), generando pantallas de referencia para terminal de escritorio y app móvil.
    - **Arquitectura de Despliegue Sin VPS (Costo $0)**:
      - Frontend alojable en Vercel o Cloudflare Pages con CDN global y HTTPS nativo gratuito.
      - Conexión al backend local mediante Cloudflare Tunnel (`cloudflared`), sin requerir apertura de puertos ni IP pública fija.

48. **Solución a Inicialización en CI y Resiliencia de Configuración durante la Recolección de Pytest (ADR 048)**:
    - **Causa Raíz Identificada**:
      - `src/api/main.py` ejecutaba `app = create_app()` a nivel de módulo al ser importado.
      - En entornos de CI (GitHub Actions), antes de que se ejecuten los fixtures de pytest, la fase de recolección (`pytest collection`) importa los módulos de test. Al no existir `.env` en el runner, `Settings()` lanzaba `ValidationError: FAIL-CLOSED: MASTER_ENCRYPTION_KEY debe tener al menos 32 caracteres`.
    - **Solución Defensiva Multicapa**:
      - `tests/conftest.py`: Establecidas variables de entorno seguras con `os.environ.setdefault()` inmediatamente al cargar el módulo, garantizando su disponibilidad antes de que cualquier archivo de prueba sea importado.
      - `src/api/main.py`: `create_app(skip_lifespan, settings)` implementa captura de excepciones con inicialización segura de configuración de prueba si no existe `.env`, y la asignación `app = create_app()` a nivel de módulo está protegida contra fallos.
      - `.github/workflows/ci.yml`: Añadido bloque `env:` en el paso de pruebas de GitHub Actions con valores de prueba válidos para `MASTER_ENCRYPTION_KEY`, `JWT_SECRET_KEY`, `TELEGRAM_BOT_TOKEN` y `DATABASE_URL`.

49. **Interfaz Híbrida Adaptativa (Escritorio Multicolumna + Móvil Nativo TMA) e Integración Fiscal Completa (ADR 049)**:
    - **Diseño Responsivo Híbrido**:
      - En **Escritorio (PC, pantallas $\ge 1024\text{ px}$)**: Vista amplia con barra de telemetría de nodo, navegación superior a todos los módulos (`/`, `/orders`, `/fiscal`, `/admin`), 4 KPIs financieros, y cuadrícula de 12 columnas (8 cols para Matriz de Spreads y Profundidad Interbancaria + 4 cols para Panel de Ejecución de Arbitraje y accesos rápidos).
      - En **Móvil / Telegram Mini App (pantallas $< 1024\text{ px}$)**: Formato compacto nativo con cabecera curvada en rojo carmesí (`rounded-b-[2.5rem]`), avatar, saldo dinámico en USDT, y barra inferior fija de 5 pestañas (*Mercado*, *Arbitraje*, *Órdenes*, *Fiscal*, *Ajustes*).
    - **Nueva Vista de Reconstrucción Fiscal de 6 Piezas (`/fiscal`)**:
      - Implementado endpoint REST `GET /api/fiscal/summary` y `POST /api/fiscal/reconcile` en `src/api/routes/fiscal.py` respaldado por `FiscalReconciler`.
      - Página completa [`frontend/src/app/fiscal/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/fiscal/page.tsx): selector de período mensual (`YYYY-MM`), tarjetas de las 6 piezas patrimoniales, delta/discrepancia patrimonial, valoración a tasa oficial BCV y cálculo de renta gravable ISLR para el SENIAT.
    - **Calidad y Verificación**:
      - **163/163 pruebas unitarias y de integración pasando al 100%** en `pytest`.
      - `mypy src/` limpio (**0 errores en 67 archivos fuente**).
      - `ruff check .` limpio (**All checks passed!**).
      - `npm run build` en Next.js genera las **8 rutas estáticas sin errores**.

50. **Gestión Cifrada de API Keys de Binance, Diagnóstico en Caliente y Módulo de Autenticación Completo (Login, Registro y OTP) (ADR 050)**:
    - **Módulo de Autenticación y Registro Multi-Usuario**:
      - `POST /api/auth/register`: Registro de nuevas cuentas con hash PBKDF2-HMAC-SHA256 (100k iteraciones), asignación automática de rol `INVITADO` (o `ADMIN` si el Telegram ID figura en la whitelist de administradores) y despacho de alerta automática al bot de Telegram.
      - `POST /api/auth/recover-password`: Generación de código OTP numérico de 6 dígitos con expiración de 15 minutos, enviado de forma privada al chat del usuario en Telegram.
      - `POST /api/auth/reset-password`: Validación en tiempo constante del OTP y actualización segura de contraseña.
      - Interfaz de Login renovada en `frontend/src/app/login/page.tsx`: Selector de pestañas reactivas `[Iniciar Sesión]` y `[Crear Cuenta]` alineado con las maquetas del diseño Stitch, modal interactivo de recuperación de contraseña con Telegram OTP, y soporte transparente para Telegram SSO y Telegram Mini Apps (`initData`).
    - **Gestión Segura de API Keys de Binance & Diagnóstico en Caliente**:
      - Rutas REST en `src/api/routes/settings.py` (`/api/settings/binance`):
        - `GET /api/settings/binance`: Consulta enmascarada del estado de credenciales (`vm4P••••Xk9b`) sin exponer secretos.
        - `POST /api/settings/binance`: Almacenamiento cifrado con `AES-256-GCM` en reposo a través de `ApiKeyManager`. Soporte para firmas HMAC-SHA256 y Ed25519/RSA PEM.
        - `POST /api/settings/binance/verify`: Diagnóstico en caliente contra el servidor oficial de Binance (`/api/v3/time`). Mide latencia de red (Ping en ms), deriva horaria (Clock Drift) para prevenir el error -1021, y monitoreo del consumo de cuota API (`x-mbx-used-weight-1m` < 5000) bajo el principio constitucional Fail-Closed.
      - Componente Frontend React `frontend/src/components/binance-settings-card.tsx`:
        - Integrado tanto en la vista amplia de PC (columna derecha de escritorio) como en la app móvil (pestaña *Ajustes*).
        - Botón "Verificar en Vivo" que consulta el estado real en tiempo real con tarjetas de telemetría y alertas reactivas.
        - Formulario desplegable para ingresar o actualizar llaves con encriptación inmediata.
    - **Garantía de Calidad y Verificación Integral**:
      - **167/167 pruebas automatizadas pasando al 100%** en `pytest` (incluyendo `test_api_auth_routes.py`, `test_api_settings.py` y `test_api_fiscal.py`).
      - `mypy src/` limpio (**0 errores en 69 archivos fuente analizados**).
      - `ruff check .` limpio (**All checks passed!**).
      - `npm run build` en Next.js genera las **8 rutas estáticas sin errores ni advertencias de tipo**.

51. **Arquitectura de Despliegue 24/7 Sin Servidor Local, Corrección de Posicionamiento de Claves Binance y Erradicación de Estética IA (ADR 051)**:
    - **Arquitectura de Despliegue en la Nube 24/7 (Cero Dependencia de Laptop)**:
      - **Frontend (Edge CDN)**: Alojable en Vercel o Cloudflare Pages (100% gratuito), con renderizado híbrido Next.js 14, compilación estática global y SSL TLS 1.3 nativo.
      - **Backend API & Engine (Región Frankfurt / Europa Obligatoria)**:
        - *Restricción Geográfica Crítica de Binance*: Los servidores ubicados en EE.UU. son bloqueados por Binance con códigos HTTP 451 / 403. Por tanto, el backend debe desplegarse obligatoriamente en Europa (Frankfurt, Alemania o Ámsterdam).
        - *Opciones Evaluadas*:
          1. **Render.com** (Web Service, Frankfurt EU, $7/mes en Starter para 24/7 continuo).
          2. **Railway.app** (Template Docker, Ámsterdam EU, $5/mes de crédito inicial).
          3. **Hetzner Cloud VPS (CX22)** (€3.49/mes en Falkenstein/Frankfurt, con IP dedicada fija e ilimitada operación 24/7 con Docker Compose y systemd).
      - **Base de Datos Gestionada**: Neon.tech Serverless PostgreSQL (región `eu-central-1` Frankfurt, 0.5 GB gratuitos para >500,000 órdenes) o Render Postgres.
      - **Capa DNS & Protección**: Cloudflare Proxy WAF gestionando dominios `app.tudominio.com` y `api.tudominio.com` con enmascaramiento total de IPs y mitigación DDoS.
    - **Reubicación de Claves Binance & Corrección de Desbordamiento de Interfaz**:
      - Se retiró la tarjeta `BinanceSettingsCard` de la columna lateral estrecha (`lg:col-span-4`), resolviendo el colapso horizontal, solapamiento de textos (*"LatenciaSin / Ping: verificar"*) y botones comprimidos reportados en la captura de pantalla del usuario.
      - Se implementó un disparador dedicado en la barra de navegación superior: **`[ 🔑 Claves Binance ]`**, que abre un diálogo modal espacioso (`max-w-2xl`) con diseño ergonómico para configurar credenciales, diagnosticar en caliente latencia y clock drift, y monitorear cuota API (`x-mbx-used-weight / 5000`).
      - Accesible asimismo en móviles mediante el menú inferior flotante y en la sección de Ajustes.
    - **Erradicación de Estética IA y Paleta Institucional Dual (Blanco Perla & Negro Azabache)**:
      - Se eliminaron todos los colores saturados fluorescentes (rosa/magenta neón, cian hipereléctrico), sombras de color proyectadas (`shadow-rose-600/30`) y curvas falsas de ondas aleatorias.
      - Se diseñó un gráfico de **Profundidad de Mercado y Spread Real** con cuadrícula discontinua sobria y marcas de precio institucionales (estilo terminal Bloomberg / TradingView).
      - Se implementó `ThemeProvider` con persistencia en `localStorage` y selector rápido en la barra superior:
        - **Modo Blanco Perla (`light`)**: Fondo `#F8F9FA`, tarjetas `#FFFFFF`, bordes `#E2E8F0`, textos `#0F172A`.
        - **Modo Negro Azabache (`dark`)**: Fondo `#07090E`, tarjetas `#0E121A`, bordes `#1E2638`, textos `#F1F5F9`.
      - Todas las páginas (`/`, `/orders`, `/fiscal`, `/admin`, `/login`) actualizadas con clases reactivas duales.
    - **Verificación de Calidad y Compilación**:
      - `npm run build` en Next.js: **8 rutas generadas con 0 errores** de sintaxis, tipos o estilos.
      - `pytest`: **167/167 tests pasando al 100%**.
      - `mypy src/`: **0 errores en 69 archivos**.
      - `ruff check .`: **0 advertencias**.

52. **Sistema Contable P2P: Libro Diario, Libro Mayor, Conciliación Probatoria y Régimen de Fecha Valor BCV (ADR 052 / SPEC-017)**:
    - **Contexto**:
      - En Venezuela, Binance P2P opera con seudónimos comerciales y no proporciona la cédula de identidad, el RIF ni el nombre legal de las contrapartes. Además, en los extractos de 6 meses exportados desde Binance, la columna de tasa oficial del BCV viene vacía.
      - En las instituciones bancarias y ante el SENIAT, el comprobante bancario (capture de Pago Móvil o Transferencia) es el soporte probatorio legal primario.
      - Los comprobantes bancarios tienen naturalezas distintas: **Pago Móvil** incluye cédula y teléfono, mientras que las **Transferencias** entre bancos no reflejan cédula ni teléfono, requiriendo conciliación por referencia, céntimos impares y ventana horaria.
      - La publicación vespertina de tasas del BCV (3:00 PM a 6:00 PM UTC-4) tiene *Fecha Valor* del día hábil siguiente; aplicarla antes de la medianoche altera indebidamente los costos y márgenes de las operaciones del día en curso.
    - **Decisiones de Arquitectura**:
      1. **Capa de Normalización Inmutable (`src/reporting/normalizers.py`)**: Sanitización estricta de nombres bancarios oficiales, cédulas con prefijo oficial (`V-`, `E-`, `J-`, o `S/C`), teléfonos venezolanos (`04XX-XXXXXXX` o `N/A`), y extracción numérica de montos monetarios tolerante a comas y puntos.
      2. **Régimen Estricto de Fecha Valor BCV & Backfill Histórico (`src/reporting/bcv_history_service.py`)**: Conversión a hora local venezolana (UTC-4), asignación estricta de tasa según la fecha valor efectiva (fines de semana al viernes previo, y bloqueo de activación de la tasa vespertina del día siguiente antes de las 00:00:00). Auto-población masiva retroactiva para órdenes históricas de Binance con tasa vacía (`bcv_rate <= 0`).
      3. **OCR Multimodal Inteligente y Clasificación Bancaria (`src/integrations/receipt_ocr.py`)**: Distinción automática de Pago Móvil vs Transferencia, extracción de concepto y teléfono, y cálculo automático de comisiones: 0% en mismo banco, 0.30% en interbancario emitido (compras USDT), y 0% en transferencias recibidas (ventas USDT).
      4. **Motor de Conciliación Multi-Factorial P2P (`src/reporting/reconciliation_engine.py`)**: Filtros excluyentes fail-closed (dirección de fondos: `DEBIT == BUY`, `CREDIT == SELL`; ventana de 30 min para Pago Móvil y 48h para Transferencias). Matriz de scoring (monto exacto 30% + 5% céntimos, banco 30%, referencia 40%, titular 15%) y clasificación por semáforo (Verde $\ge 90\%$ auto-match, Amarillo $60-89\%$ sugerido, Gris $<60\%$ no emparejado).
      5. **Motor Contable de Partida Doble (`src/reporting/accounting_engine.py`)**: Generación de asientos contables donde `Total DEBE == Total HABER`, con encadenamiento criptográfico SHA-256 (`prev_hash -> entry_hash`). Consolidación mensual del Libro Mayor para Banco Nacional VES (`1.1.01`), Activos USDT (`1.1.05`) y Comisiones (`5.2.01`), asegurando que el Saldo Final del mes $M$ sea idéntico al Saldo Inicial del mes $M+1$.
      6. **Exportadores Contables Integrales**:
         - Excel (.xlsx) con 4 pestañas: *Libro Diario*, *Libro Mayor*, *Conciliación Bancaria*, *Liquidación Fiscal SENIAT*.
         - PDF 1.4 legal nativo en Python puro (`src/reporting/pdf_reporter.py`) con membrete fiscal SENIAT y cuadros contables oficiales sin dependencias C complejas.
         - Sincronización en vivo a Google Sheets (`src/reporting/sheets_exporter.py`).
      7. **Endpoints REST FastAPI (`src/api/routes/accounting.py`) & Frontend Next.js 14 (`frontend/src/app/accounting/page.tsx`)**:
         - Rutas REST `/journal`, `/ledger`, `/export/excel`, `/export/pdf`, `/vouchers/upload`, `/vouchers/{id}/match`.
         - Vista interactiva Next.js 14 con selector de período, tarjetas de saldos, visor de Libro Mayor, tabla interactiva de Libro Diario con filtros y verificación de cuadre, y Dropzone para arrastre de comprobantes.
    - **Verificación**:
      - 31 pruebas unitarias e integración de SPEC-017 pasando al 100%.
      - 0 errores de TypeScript (`tsc -p frontend/tsconfig.json --noEmit`).
      - 0 errores en `mypy` (12 archivos fuente).
      - 0 advertencias de `ruff check`.

53. **Migración Integral a Interfaz Institucional "P2P Merchant OS" y Endurecimiento Zero-Secrets en UI (ADR 053 / SPEC-020)**:
    - **Auditoría de Artefactos Stitch (Iteración 3 + Pantalla 8)**:
      - Se detectó en la maqueta HTML de la 8va pantalla (`code (8) (1).html`) una violación a la Regla Constitucional #5 (*Cero Secretos en UI*): exposición de una API Key completa de 64 caracteres en `input value="..."` y `navigator.clipboard.writeText(...)`. Se reemplazó por visualización estrictamente enmascarada (`api_key_masked` y `bot_token_masked`) y formulario *write-only* que limpia la memoria del cliente tras cifrar en `AES-256-GCM`.
      - Se corrigieron inconsistencias heredadas en las vistas generadas: subcajas bancarias duplicadas en Contabilidad, título duplicado en el KPI #3 de la Calculadora, barra de progreso fija al 100% y botones duplicados en Órdenes, omisión del enlace a Calculadora en el sidebar de Sheets, referencias a Bybit/IGTF y recorte de botones en la tabla de Operadores.
    - **Arquitectura Frontend Consolidada (8 Rutas + 2 Redirecciones)**:
      - Sistema de temas institucional dual `[OSCURO | ATENUADO]` (`#0a0e13` Obsidian vs `#131922` Slate Dimmed) gestionado por [`theme-context.tsx`](file:///c:/p2p-bot-merchant/frontend/src/lib/theme-context.tsx) y [`globals.css`](file:///c:/p2p-bot-merchant/frontend/src/app/globals.css).
      - Redirección limpia de rutas heredadas (`/admin` → `/settings`, `/fiscal` → `/accounting`) preservando compatibilidad con marcadores previos.
    - **Extensión de API FastAPI con TDD**:
      - Nuevos endpoints: `POST /api/users/authorize-telegram`, `PATCH /api/users/{id}/sheet`, `GET /api/settings/telegram`, `POST /api/settings/telegram/test` y `POST /api/settings/sheets/sync`, además de `permission_source` en `GET /api/users` y `google_sheet_id` opcional en `POST /api/auth/register`.
    - **Corrección de Tipado Estático CI (`mypy src/ scripts/`) y Visibilidad de Usuarios Render en `/usuarios`**:
      - Resueltos los 35 errores de tipado SQLAlchemy `Column[...]` reportados por GitHub Actions en [`src/reporting/accounting_engine.py`](file:///c:/p2p-bot-merchant/src/reporting/accounting_engine.py) (`Order.created_at.between(...)`), [`src/integrations/telegram_notifier.py`](file:///c:/p2p-bot-merchant/src/integrations/telegram_notifier.py) y [`src/api/routes/accounting.py`](file:///c:/p2p-bot-merchant/src/api/routes/accounting.py) (`Success: no issues found in 82 source files`).
      - Mejorado [`TelegramNotifier._handle_admin_list_users`](file:///c:/p2p-bot-merchant/src/integrations/telegram_notifier.py) (`/usuarios`), [`seed_env_operators`](file:///c:/p2p-bot-merchant/src/data/database.py) e inicialización en [`src/main.py`](file:///c:/p2p-bot-merchant/src/main.py) y [`src/api/main.py`](file:///c:/p2p-bot-merchant/src/api/main.py) para insertar automáticamente en BD desde el segundo 0 del arranque todos los operadores de `TELEGRAM_ALLOWED_USERS` y `TELEGRAM_TRADER_USERS`, reportar el conteo en el mensaje de inicio de Telegram y soportar PostgreSQL externo (`psycopg2-binary` + normalización `postgres://` → `postgresql://` + `pool_pre_ping=True`).

54. **Aislamiento Confidencial Multi-Usuario (Cero Visibilidad Cruzada Admin/Trader), Estado Integral de Usuarios y Mejoras Tácticas UX/UI (ADR 054 / SPEC-022)**:
    - **Aislamiento Confidencial Estricto por Usuario (`user_id` Multi-Tenant)**:
      - Se agregó `user_id` (con migración automática en `init_db()`) a `Order`, `WalletMovement`, `BankVoucher`, `JournalEntry` y `FiscalPeriodSnapshot` en [`src/data/models.py`](file:///c:/p2p-bot-merchant/src/data/models.py) y [`src/data/database.py`](file:///c:/p2p-bot-merchant/src/data/database.py).
      - Se aislaron las consultas en [`src/data/repositories.py`](file:///c:/p2p-bot-merchant/src/data/repositories.py), [`src/reporting/accounting_engine.py`](file:///c:/p2p-bot-merchant/src/reporting/accounting_engine.py), [`src/reporting/fiscal_reconciler.py`](file:///c:/p2p-bot-merchant/src/reporting/fiscal_reconciler.py), [`src/core/binance_history_syncer.py`](file:///c:/p2p-bot-merchant/src/core/binance_history_syncer.py), [`src/integrations/receipt_ocr.py`](file:///c:/p2p-bot-merchant/src/integrations/receipt_ocr.py) y rutas REST ([`orders.py`](file:///c:/p2p-bot-merchant/src/api/routes/orders.py), [`accounting.py`](file:///c:/p2p-bot-merchant/src/api/routes/accounting.py), [`fiscal.py`](file:///c:/p2p-bot-merchant/src/api/routes/fiscal.py)).
      - **Regla de Confidencialidad**: El `ADMIN` **no puede ver** las órdenes, los saldos bancarios/cripto, los comprobantes ni la contabilidad de ningún `TRADER`. Cada operador (incluido el `ADMIN`) posee su propio espacio confidencial aislado.
      - **Bóveda Personal de API Binance por Usuario (`user_{id}:binance_api_key`)**: En [`src/api/routes/settings.py`](file:///c:/p2p-bot-merchant/src/api/routes/settings.py) y [`frontend/src/app/settings/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/settings/page.tsx), tanto cada `TRADER` como el `ADMIN` pueden conectar, cifrar en `AES-256-GCM` y diagnosticar su propia API de Binance para evaluar y operar su propio sistema sin colisionar ni cruzar datos con otros operadores.
    - **Visibilidad de Estatus Operativo Multi-Aspecto para el Admin**:
      - En `GET /api/users` ([`src/api/routes/users.py`](file:///c:/p2p-bot-merchant/src/api/routes/users.py)), `/usuarios` en Telegram ([`src/integrations/telegram_notifier.py`](file:///c:/p2p-bot-merchant/src/integrations/telegram_notifier.py)) y la tabla RBAC en [`frontend/src/app/settings/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/settings/page.tsx), el `ADMIN` visualiza el estado técnico de cada usuario en todos los aspectos:
        1. **Telegram**: `telegram_linked` (`true/false` + ID).
        2. **API Binance**: `binance_api_configured` (`true/false` + tipo `Ed25519` / `HMAC`).
        3. **Google Sheets**: `google_sheet_configured` (`true/false` + ID de hoja).
        4. **Estado y Rol**: `is_active`, `role`, `permission_source`.
    - **Cobertura de Riesgo Cambiario y Mejoras UX/UI**:
      - **Detector de Spread Intrabanco Negativo (`RateAlertService.check_negative_spread_risk`)**: Implementado en [`src/core/rate_alert_service.py`](file:///c:/p2p-bot-merchant/src/core/rate_alert_service.py) y alertas visuales en [`frontend/src/app/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/page.tsx) y [`frontend/src/app/calculator/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/calculator/page.tsx) con botón de ajuste inmediato a tasa objetivo (`Break-Even + 0.8%`).
      - **Deep Linking de 1 Clic Inteligente (`Simular`) & Pinning de Bancos (`📌`)**: En [`frontend/src/app/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/page.tsx), el botón `Simular` pre-selecciona el banco destino óptimo (comparando intrabanco 0% vs interbancario 0.3% Pago Móvil) y permite fijar bancos favoritos en la parte superior (`localStorage`).
      - **Conciliación Manual Ultrarrápida (`Alt+N` / `<5s` sin mouse)**: Nuevo endpoint `POST /api/accounting/vouchers/manual` en [`src/api/routes/accounting.py`](file:///c:/p2p-bot-merchant/src/api/routes/accounting.py) y modal con atajo `Alt+N` en [`frontend/src/app/accounting/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/accounting/page.tsx) para asentar y conciliar pagos en menos de 5 segundos cuando falle el OCR.
      - **Indicador Global de Parada Fail-Closed y Barra Táctica Móvil**: Borde superior y banner constante de emergencia en [`frontend/src/components/app-shell.tsx`](file:///c:/p2p-bot-merchant/frontend/src/components/app-shell.tsx) en todas las pestañas cuando el motor está en pausa, más barra táctica móvil enfocada en `Calculadora`, `Confirmar Pago` y `Matriz P2P`.
    - **Calidad, Seguridad y Verificación**:
      - **233/233 pruebas automatizadas pasando al 100%** en `pytest` (incluyendo `test_multi_tenant_isolation_and_ux.py`, `test_user_simulation_audit.py` y `test_api_auth_routes.py`).
      - `mypy src/ tests/ scripts/` limpio (**0 errores en 142 archivos**).
      - `ruff check .` limpio (**All checks passed!**).
      - `tsc -p frontend/tsconfig.json --noEmit` limpio (**0 errores**).
      - `security-review` limpio (**0 hallazgos**).

55. **Sistema Dual de Spread (Por Banco + Por Precio en Vivo con Filtros Oficiales Binance P2P) y Blindaje DevTools/API (ADR 055)**:
    - **Motor Dual de Spread con Filtros Reales de Binance P2P (`transAmount`, `payTypes`, `merchantCheck`)**:
      - [`SpreadMonitor.resolve_binance_pay_types`](file:///c:/p2p-bot-merchant/src/core/spread_monitor.py): Lista blanca estricta que mapea filtros bancarios (`Pago Móvil`, `Banesco`, `Banco de Venezuela`, `Mercantil`, `BBVA Provincial`, `BNC`, `Bancamiga`, `Transferencia Bancaria`) a los códigos oficiales `payTypes` de Binance P2P, bloqueando cualquier intento de inyección de parámetros.
      - [`SpreadMonitor.fetch_filtered_orderbook`](file:///c:/p2p-bot-merchant/src/core/spread_monitor.py) y `GET /api/spreads/orderbook` ([`src/api/routes/spreads.py`](file:///c:/p2p-bot-merchant/src/api/routes/spreads.py)): Consulta en vivo las columnas **Comprar USDT (`BUY`)** y **Vender USDT (`SELL`)** de Binance P2P filtradas por monto exacto en Bolívares (`transAmount = amount_usdt * tasa_ref`), banco (`payTypes`) y **Solo Comerciantes Verificados (`merchant_only`)**, calculando tanto el **Spread Comerciante (Maker / Con Anuncio)** como el **Spread Directo (Taker / Sin Anuncio)** con caché en memoria de 12 segundos anti-rate-limit.
      - [`SpreadMonitor.fetch_live_quotes`](file:///c:/p2p-bot-merchant/src/core/spread_monitor.py) y `GET /api/spreads/matrix`: Enriquecimiento en vivo por volumen (`trans_amount_ves`) y estado de comerciante verificado para ajustar las puntas de cada banco al ticket operativo seleccionado (`50`, `100`, `250`, `500`, `1000` USDT).
      - [`frontend/src/app/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/page.tsx): Selector de Modo de Análisis (**`Vista Dual (Banco + Precio)`**, **`Spread por Banco`**, **`Spread por Precio (Libro Binance)`**), filtro **`Solo Comerciantes Verificados`**, visualización del libro de anuncios de Compra y Venta con límites `Mín Bs. – Máx Bs.` y botones de simulación directa en 1 clic.
    - **Blindaje ante Inspección en Browser DevTools (`Sources`, `Network`, `WebSockets`)**:
      - [`frontend/next.config.mjs`](file:///c:/p2p-bot-merchant/frontend/next.config.mjs): `productionBrowserSourceMaps: false`, `poweredByHeader: false` y cabeceras de seguridad (`X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Permissions-Policy`).
      - [`frontend/src/lib/api.ts`](file:///c:/p2p-bot-merchant/frontend/src/lib/api.ts): Omisión estricta de la cabecera `Authorization: Bearer` en endpoints públicos de mercado (`/api/spreads/*`), evitando exponer el token JWT en consultas públicas de tasas.
      - [`src/api/main.py`](file:///c:/p2p-bot-merchant/src/api/main.py): Ocultamiento automático de `/docs`, `/redoc` y `/openapi.json` en `ENVIRONMENT == "production"` y middleware de cabeceras de seguridad (`Cache-Control: no-store` en `/api/*`).
       - [`src/api/routes/settings.py`](file:///c:/p2p-bot-merchant/src/api/routes/settings.py) y [`src/api/routes/websockets.py`](file:///c:/p2p-bot-merchant/src/api/routes/websockets.py): Restricción de `/api/settings/*` a `require_trader`, eliminación de fallbacks `.env` ajenos y límite de 256 bytes (`ping`-only) en tramas entrantes de WebSocket.

56. **Sistema de Inteligencia Macroeconómica y Predicción de Mercado con IA Tolerante a Fallos (ADR 056 / SPEC-023)**:
    - **Contexto**:
      - El tipo de cambio USDT/VES en el mercado P2P venezolano experimenta fluctuaciones severas determinadas por fuerzas macroeconómicas exógenas: inyecciones cambiarias semanales del Banco Central de Venezuela (BCV), emisión de liquidez monetaria M2 para financiamiento del déficit fiscal, desembolsos masivos de nóminas de la administración pública y bonos gubernamentales a través del Sistema Patria, y dinámica de la brecha cambiaria (spread entre tasa oficial y tasa paralela/P2P).
      - El comerciante P2P necesita anticipar cambios en la tendencia con horizontes accionables (24h-48h, 3-5 días o semanal) para ajustar su inventario, spreads y exposición bancaria.
      - Para evitar alucinaciones y garantizar alta disponibilidad, se requiere un pipeline de IA que no dependa de un único proveedor ni emita juicios sin contrastación factual independiente.
    - **Decisiones de Arquitectura**:
      1. **Monotonicidad y Numeración Formal (SPEC-023)**:
         - Se asigna formalmente la denominación `023-ai-market-predictor`, respetando la pausa explícita del Paquete 003 (Pricing algorítmico automatizado) acordada con el usuario. La Spec 023 opera de forma autónoma como motor de inteligencia/asesoramiento (Advisory) sin ejecutar órdenes directas en Binance P2P.
      2. **Pipeline Desacoplado de 3 Roles Especializados**:
         - *Rol 1 (Buscador / Recopilador)*: Gemini 2.0/2.5 Flash / Groq Llama 3.3 70B (baja latencia, ventana de contexto de 1M tokens, costo mínimo para ingesta de grandes volúmenes de texto y normalización JSON estructurada).
         - *Rol 2 (Analista / Predictor)*: DeepSeek-R1 / Gemini 2.5 Flash Thinking (capacidad de razonamiento CoT nativo para sopesar oferta y demanda monetaria, calcular la fuerza vectorial neta y deducir dirección, horizonte y confianza).
         - *Rol 3 (Revisor / Auditor)*: Claude 3.5 Sonnet / OpenAI GPT-4o-mini (auditoría factual escéptica y filtro anti-alucinación).
      3. **Principio Innegociable de Verificación Cruzada entre Familias de Modelos (Cross-Family Model Verification)**:
         - El Revisor **nunca** debe pertenecer a la misma familia arquitectónica que el Predictor. Si el Predictor es DeepSeek o Gemini, el Revisor debe ser Anthropic (Claude) u OpenAI (GPT), mitigando sesgos de entrenamiento compartidos y alucinaciones correlacionadas.
      4. **Motor Round-Robin Multi-Proveedor (`MultiProviderAIEngine`)**:
         - Extensión de la arquitectura probada de `AIKeyPool`: rotación proactiva round-robin entre claves del mismo proveedor y conmutación automática por error (failover) en cascada entre proveedores ante códigos HTTP 429, 500, 503 o timeouts, gobernado por un Circuit Breaker con estados CLOSED, OPEN y HALF-OPEN.
      5. **Trazabilidad Criptográfica SHA-256 Append-Only**:
         - Cada predicción emitida se registra en la tabla `macro_predictions` con su timestamp UTC, metadatos de los modelos utilizados, resumen de noticias ponderadas y un hash inmutable encadenado (`prediction_hash = SHA-256(prev_hash + payload)`).
      6. **Comportamiento Fail-Closed y Cero Secretos**:
         - Si las fuentes no están disponibles, si los modelos discrepan irreconciliablemente o si la confianza calculada es insuficiente, el sistema emite el estado seguro `NEUTRAL / INDETERMINADO` advirtiendo al operador.
         - Prohibida terminantemente la exposición de API Keys en logs, prompts salientes o interfaces de usuario, aplicando la sanitización regex obligatoria de `sanitize_message()`.
    - **Verificación**:
      - Validación formal de especificación con `.specify\scripts\validate-spec.ps1` (verificada en `023-ai-market-predictor`).
      - Cobertura de pruebas unitarias y de integración del pipeline con mocks en `tests/unit/test_macro_*.py`.
      - 0 violaciones de seguridad en escaneo con `security-review`.

57. **Registro Enriquecido y Recuperación Segura Multi-Factor de Perfil (ADR 057)**:
    - **Modelo y Migración Automática (`src/data/models.py`, `src/data/database.py`)**:
      - Se agregaron a `User` (`app_users`) los campos `full_name`, `email` (único e indexado), `security_question`, `security_answer_hash`, `recovery_key_hash`, `failed_recovery_attempts` y `recovery_locked_until`, con migración automática segura en `init_db()` para SQLite y PostgreSQL (Neon).
      - **Regla Constitucional #5 (Cero Secretos en Texto Plano)**: Tanto la respuesta secreta normalizada como la Llave Maestra de Recuperación (`P2P-XXXX-XXXX-XXXX`) se almacenan exclusivamente mediante hash **PBKDF2-HMAC-SHA256** con salting aleatorio de 16 bytes y se validan en tiempo constante (`hmac.compare_digest`).
    - **Flujo Multi-Método y Anti-Fuerza Bruta (`src/api/routes/auth.py`, `src/api/schemas/auth.py`, `src/security/auth_service.py`)**:
      - `POST /api/auth/register`: Acepta nombre completo, correo de respaldo y pregunta/respuesta secreta; emite una **Llave Maestra de Recuperación de un solo uso** en la respuesta inicial.
      - `POST /api/auth/recover-options`: Permite identificar el perfil por alias, correo electrónico o Telegram ID, reportando qué métodos de recuperación tiene activos (`Telegram OTP`, `Pregunta Secreta`, `Llave Maestra`).
      - `POST /api/auth/reset-password`: Soporta los 3 métodos (`telegram_otp`, `security_question`, `recovery_key`); al usar la Llave Maestra rota automáticamente a una nueva llave e invalida la anterior; tras 5 intentos fallidos bloquea la recuperación durante 15 minutos (`HTTP 429`).
      - `POST /api/auth/recovery-profile`: Permite a cuentas ya registradas configurar o actualizar su correo, pregunta secreta y regenerar su Llave Maestra desde `/settings`.
    - **Interfaz Frontend (`frontend/src/app/register/page.tsx`, `login/page.tsx`, `settings/page.tsx`)**:
      - Formulario de registro ampliado con descarga/copia única de Llave Maestra `.txt`, recuperación multipaso multi-método en `/login` y panel de respaldo de perfil en `/settings`.

58. **Registro de Skill `modern-web-guidance` y Modernización Integral del Frontend (ADR 058)**:
    - **Instalación Local del Skill**:
      - Registrado [`.agents/skills/modern-web-guidance/SKILL.md`](file:///c:/p2p-bot-merchant/.agents/skills/modern-web-guidance/SKILL.md) desde `GoogleChrome/modern-web-guidance` (`skills/modern-web-guidance/SKILL.md`) e indexado en [`skills-lock.json`](file:///c:/p2p-bot-merchant/skills-lock.json) con hash SHA-256 `1292f0ce14794a5bc49af58e99d5f6d4edf10acd9472cade94ab0c5590892716`.
      - Nota operativa: el CLI `npx modern-web-guidance@latest` requiere Node.js >= 22 (entorno actual `v20.18.0`), por lo que las guías oficiales se consultaron directamente desde el repositorio oficial.
    - **Actualización Transversal de Componentes Next.js**:
      - [`frontend/src/app/globals.css`](file:///c:/p2p-bot-merchant/frontend/src/app/globals.css): Scrollbar nativo accesible (`scrollbar-width: auto`, `scrollbar-color`), `@view-transition { navigation: auto; }`, `color-scheme: dark`, `accent-color: #f59e0b`, `@media (prefers-reduced-motion: reduce)`, `@media (prefers-contrast: more)`, validación diferida `:user-invalid` / `:user-valid`, `.defer-render` (`content-visibility: auto`) y soporte fluido táctil/touchpad (`touch-action: pan-y`).
      - [`frontend/src/components/app-shell.tsx`](file:///c:/p2p-bot-merchant/frontend/src/components/app-shell.tsx): Drawer con `overscroll-contain` + `touch-pan-y`, `aria-label`, `aria-expanded`, `aria-controls`, `aria-current="page"`, y banner de parada segura con `role="alert" aria-live="assertive"`.
      - Formularios y Tablas (`register`, `login`, `settings`, `calculator`, `orders`, `accounting`, `sheets`, `page.tsx`): asociación semántica `htmlFor`+`id`, atributos `autoComplete`, `inputMode`, `enterKeyHint`, alertas `role="alert" aria-live="polite"`, tablas con `<thead className="sticky top-0 z-10">` + `scope="col"` dentro de contenedores `overscroll-x-contain`, modales `role="dialog" aria-modal="true" overscroll-contain`, y diferimiento de renderizado `.defer-render` en tablas pesadas.

59. **Google Sheets OAuth 2.0 Directo y Simplificación Integral de Etiquetas UI (ADR 059)**:
    - **Autenticación Directa por API Google OAuth 2.0 ([`src/integrations/google_oauth.py`](file:///c:/p2p-bot-merchant/src/integrations/google_oauth.py), [`src/api/routes/settings.py`](file:///c:/p2p-bot-merchant/src/api/routes/settings.py), [`src/reporting/sheets_exporter.py`](file:///c:/p2p-bot-merchant/src/reporting/sheets_exporter.py))**:
      - Flujo OAuth 2.0 completo (`GET /api/settings/sheets/oauth/start`, `POST /api/settings/sheets/oauth/callback`, `POST /api/settings/sheets/oauth/credentials`, `POST /api/settings/sheets/oauth/disconnect`) con parámetro `state` firmado HMAC-SHA256 anti-CSRF (TTL 600s vinculado a `user_id`), validación estricta de `redirect_uri` anti-Open-Redirect y almacenamiento cifrado AES-256-GCM en `ApiKeyManager` (`user_{id}:google_refresh_token` y `google_oauth_client`).
      - Soporte para creación automática de hoja de cálculo (`SheetsExporter.create_spreadsheet`) al conectar cuenta Google y soporte OAuth transparente en sincronización manual (`sync_user_sheets_now`), subida OCR (`accounting.py`) y comandos Telegram (`telegram_notifier.py`).
    - **Simplificación Integral de UI y Copy ([`sheets/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/sheets/page.tsx), `app-shell.tsx`, `page.tsx`, `calculator/page.tsx`, `orders/page.tsx`, `accounting/page.tsx`, `settings/page.tsx`, `login/page.tsx`, `register/page.tsx`)**:
      - Eliminación de jerga técnica criptográfica/interna en interfaz (`AES-256-GCM`, `PBKDF2`, `SHA-256`, `Write-Only`, `Regla Constitucional #5`, `Bóveda (.env)`, `Sin IGTF`, `Filtro Binance`), badges redundantes y subtítulos largos, dejando textos concisos y centrados en el operador.

60. **Skill de Contador Público Venezolano (`venezuela-tax-cpa`) y Corrección Normativa de Reportes (ADR 060)**:
    - **Nueva Skill e Integración Obligatoria ([`.agents/skills/venezuela-tax-cpa/SKILL.md`](file:///c:/p2p-bot-merchant/.agents/skills/venezuela-tax-cpa/SKILL.md), [`AGENTS.md`](file:///c:/p2p-bot-merchant/AGENTS.md), [`.specify/memory/constitution.md`](file:///c:/p2p-bot-merchant/.specify/memory/constitution.md))**:
      - Creación del perfil técnico de Auditoría Tributaria y Contable Venezuela (LISLR Art. 1/4/27 y Art. 177 Reglamento, BA VEN-NIF N° 12 FCCPV, LIGTF/Decreto 4.972, Providencia SNAT/2011/00071, Providencia SNAT/2026/00099 cruce SUDEBAN–SENIAT, Hora Legal VET UTC-4 y tasa oficial BCV).
      - Integrado como chequeo continuo obligatorio en [`AGENTS.md`](file:///c:/p2p-bot-merchant/AGENTS.md) y en [`.specify/memory/constitution.md`](file:///c:/p2p-bot-merchant/.specify/memory/constitution.md) equivalente a `security-review` ante cambios contables, fiscales o de exportación.
    - **Correcciones Contables en Exportaciones ([`excel_reporter.py`](file:///c:/p2p-bot-merchant/src/reporting/excel_reporter.py), [`pdf_reporter.py`](file:///c:/p2p-bot-merchant/src/reporting/pdf_reporter.py), [`binance_history_syncer.py`](file:///c:/p2p-bot-merchant/src/core/binance_history_syncer.py), [`accounting.py`](file:///c:/p2p-bot-merchant/src/api/routes/accounting.py))**:
      - `ExcelReporter.generate_accounting_report` ahora emite 6 pestañas (`Libro Diario` en hora VET con fila `SUMAS IGUALES`, `Libro Mayor`, `Estado de Resultados`, `Kardex Inventario USDT`, `Conciliación Bancaria`, `Liquidación Fiscal SENIAT`), corrigiendo el cálculo previo basado en flujo bancario `1.1.01` por enriquecimiento neto gravable real PEPS menos comisiones deducibles, preservando referencias/órdenes como texto (`@`).
      - `PDFReporter.generate_accounting_pdf` migrado a paginación multipágina completa (sin recorte `[:15]`), con Estado de Resultados ISLR PEPS, hora VET y `SUMAS IGUALES`.
      - `BinanceHistorySyncer.generate_orders_df` y `.xlsx` ahora incluyen `Fecha y Hora (VET)`, `Tasa BCV (VES/USD)` y `Equivalente USD (BCV)`.
    - **Identificador Tributario Flexible `tax_id` (Cédula o RIF) ([`models.py`](file:///c:/p2p-bot-merchant/src/data/models.py), [`database.py`](file:///c:/p2p-bot-merchant/src/data/database.py), [`auth.py`](file:///c:/p2p-bot-merchant/src/api/routes/auth.py), [`accounting.py`](file:///c:/p2p-bot-merchant/src/api/routes/accounting.py), `/register`, `/settings`)**:
      - Soporte dual en `User.tax_id` para comerciantes sin RIF (Cédula natural `V-12345678`, `E-12345678`, o solo dígitos normalizados a `V-...`) y contribuyentes con RIF (`V/E/J/G/P-...-X`), persistido con validación estricta en registro y perfil, y estampado en los encabezados de exportación Excel y PDF (`Cédula / RIF` / `C.I./RIF:`).

61. **Importador Universal Multi-Banco de Estados de Cuenta Bancarios (SPEC-024, ADR 061)**:
    - **Arquitectura Híbrida Agnóstica ([`statement_importer.py`](file:///c:/p2p-bot-merchant/src/integrations/statement_importer.py), [`normalizers.py`](file:///c:/p2p-bot-merchant/src/reporting/normalizers.py))**:
      - Agregado `pypdf>=5.0.0` en [`pyproject.toml`](file:///c:/p2p-bot-merchant/pyproject.toml). Extracción espacial de texto/tablas preservando desplazamientos horizontales de columnas (`Cargos`, `Abonos`, `Saldo`), soporte multilínea, detección automática `ASC`/`DESC`, respaldo Gemini para PDF escaneados, y soporte tabular universal `.xlsx`/`.xls`/`.csv`/`.txt` con `column_mapping` manual opcional.
    - **Garantías Contables, Fiscales y de Seguridad**:
      - Verificación matemática fila por fila sobre el saldo acumulado (marcando discrepancias exactas antes de confirmar).
      - Flujo explícito `Preview -> Commit` (`POST /api/accounting/statements/preview` y `POST /api/accounting/statements/commit`) aislado por `user_id` y bloqueado (`HTTP 409`) sobre meses cerrados en `FiscalPeriodSnapshot`.
      - Nuevos métodos contables [`record_bank_fee_voucher`](file:///c:/p2p-bot-merchant/src/reporting/accounting_engine.py) (`5.2.01` deducible) y [`record_capital_transfer_voucher`](file:///c:/p2p-bot-merchant/src/reporting/accounting_engine.py) (`3.1.01` no gravable), exclusión explícita `IGNORE` de gastos personales, ajuste de [`FiscalReconciler`](file:///c:/p2p-bot-merchant/src/reporting/fiscal_reconciler.py) por `voucher_date` + `bank_fee_ves`, sanitización anti-fórmulas (`=`, `+`, `-`, `@`) y validación de magic bytes / límite 10 MB.

62. **Skills Criptográficos JWT (`jwt-decode`, `jwt-encode`, `jwt-validate`), Optimización de Latencia 99% y Grids Móviles 2 Columnas (ADR 062)**:
    - **Integración de Skills JWT en Security Reviewer ([`.github/agents/security.md`](file:///c:/p2p-bot-merchant/.github/agents/security.md), [`.agents/skills/security-review/SKILL.md`](file:///c:/p2p-bot-merchant/.agents/skills/security-review/SKILL.md), [`src/api/security.py`](file:///c:/p2p-bot-merchant/src/api/security.py))**:
      - Instalados `jwt-decode`, `jwt-encode` y `jwt-validate` en `.agents/skills/`. Implementados `inspect_jwt_token` y `validate_jwt_token` en [`src/api/security.py`](file:///c:/p2p-bot-merchant/src/api/security.py) con bloqueo explícito de `alg: none` y cabeceras `jku`/`jwk`/`x5u` no confiables, validados con 14 tests TDD ([`tests/unit/test_jwt_skills_security_review.py`](file:///c:/p2p-bot-merchant/tests/unit/test_jwt_skills_security_review.py)).
    - **Optimización de Latencia e Hidratación Post-Login ([`spread_monitor.py`](file:///c:/p2p-bot-merchant/src/core/spread_monitor.py), [`spreads.py`](file:///c:/p2p-bot-merchant/src/api/routes/spreads.py), [`deps.py`](file:///c:/p2p-bot-merchant/src/api/deps.py), [`database.py`](file:///c:/p2p-bot-merchant/src/data/database.py), [`telegram_notifier.py`](file:///c:/p2p-bot-merchant/src/integrations/telegram_notifier.py), [`frontend/src/lib/api.ts`](file:///c:/p2p-bot-merchant/frontend/src/lib/api.ts))**:
      - Caché de cotizaciones base en `_VOLUME_QUOTES_CACHE`, `fast_cache_key` en `fetch_filtered_orderbook`, paralelización `ThreadPoolExecutor(max_workers=2)` para puntas `BUY`/`SELL`, caché TTL 20s en `_USER_AUTH_CACHE` con invalidación instantánea, despacho asíncrono de alertas Telegram (`send_alert_async`), e hidratación inmediata en `0 ms` de Google Sheets y pestañas al iniciar sesión (`warmAuthenticatedSession` con `scheduler.postTask`).
    - **Diseño Móvil 2 Columnas y Debounce Anti-Tormenta de Teclado ([`bank-amount-input.tsx`](file:///c:/p2p-bot-merchant/frontend/src/components/bank-amount-input.tsx), `accounting/page.tsx`, `page.tsx`, `settings/page.tsx`, `orders/page.tsx`, `sheets/page.tsx`)**:
      - Rejillas compactas `grid-cols-2` en pantallas de teléfono y debounce de `750ms` + `onCommit` en [`BankAmountInput`](file:///c:/p2p-bot-merchant/frontend/src/components/bank-amount-input.tsx) para enviar una única petición al terminar de escribir una cifra.

63. **Perfil Bancario del Usuario, Saldos Desglosados por Banco y Algoritmo de Recomendación de Spreads (ADR 063)**:
    - **Persistencia en Base de Datos y API ([`models.py`](file:///c:/p2p-bot-merchant/src/data/models.py), [`database.py`](file:///c:/p2p-bot-merchant/src/data/database.py), [`schemas/auth.py`](file:///c:/p2p-bot-merchant/src/api/schemas/auth.py), [`routes/settings.py`](file:///c:/p2p-bot-merchant/src/api/routes/settings.py))**:
      - Añadidas columnas `preferred_banks_json` y `bank_balances_json` en `app_users`, hidratadas automáticamente en `UserPublicResponse` al iniciar sesión y gestionadas mediante `GET /api/settings/banks` y `POST /api/settings/banks`.
    - **Saldos Iniciales y Teóricos por Banco en Contabilidad ([`accounting_engine.py`](file:///c:/p2p-bot-merchant/src/reporting/accounting_engine.py), [`routes/accounting.py`](file:///c:/p2p-bot-merchant/src/api/routes/accounting.py), [`accounting/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/accounting/page.tsx))**:
      - Normalización canónica de alias bancarios venezolanos (`SpreadMonitor.canonical_user_bank_name` y `bank_matches_user_bank`, vinculando ej. `"Venezuela"` / `"BDV"` con `"Banco de Venezuela"`).
      - En `/accounting`, el operador selecciona con qué bancos trabaja (`Mis bancos`) e ingresa el saldo inicial VES individual de cada banco (ej. `Banco de Venezuela: 54.545,00`, `Mercantil: 4.464.646,00`), sumando automáticamente el saldo total en bancos en tiempo real y conciliando entradas/salidas por entidad.
    - **Algoritmo de Recomendación "Mis Bancos" vs "Todos" en Matriz ([`spread_monitor.py`](file:///c:/p2p-bot-merchant/src/core/spread_monitor.py), [`frontend/src/app/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/page.tsx), [`register/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/register/page.tsx))**:
      - Implementado `SpreadMonitor.recommend_for_user_profile` y el selector reactivo **`[★ Mis bancos (N) | Todos]`** en Matriz (`/`). En modo **`★ Mis bancos`**, prioriza y filtra las tasas y el Top 3 de rutas de arbitraje ejecutables dentro de los bancos del usuario (indicando si el saldo disponible en ese banco cubre el capital requerido), manteniendo siempre el botón de 1 clic para alternar a **`Todos los bancos`**.

64. **Puente OTP Compartido (Local ↔ Render), Hasheo HMAC + Anti-Fuerza Bruta y Registro Guiado en 3 Pasos (ADR 064)**:
    - **Recuperación OTP Segura con Render ([`src/api/routes/auth.py`](file:///c:/p2p-bot-merchant/src/api/routes/auth.py), [`src/integrations/telegram_notifier.py`](file:///c:/p2p-bot-merchant/src/integrations/telegram_notifier.py), [`src/main.py`](file:///c:/p2p-bot-merchant/src/main.py))**:
      - Hasheo HMAC-SHA256 (`_hash_otp`) para almacenamiento seguro de OTPs en `SystemState` (`recovery_otp:<user>`), sin guardar códigos en texto plano.
      - Unificación de bloqueo anti-fuerza bruta (`_ensure_not_recovery_locked` + `_register_failed_recovery`): 5 fallos de OTP bloquean nuevos códigos y restablecimientos por 15 minutos (`HTTP 429`).
      - Cola outbox (`tg_outbox:<user>`) despachada automáticamente por el Bot en Render (`flush_db_outbox`) + comando directo `/otp` y `/id` / `/start id` disponible para cualquier usuario en Telegram.
    - **Descubrimiento Público del Bot (`GET /api/auth/telegram-bot-info`) ([`config/settings.py`](file:///c:/p2p-bot-merchant/config/settings.py), [`src/integrations/telegram_notifier.py`](file:///c:/p2p-bot-merchant/src/integrations/telegram_notifier.py))**:
      - Sincronización automática del `@username` oficial del bot (`sync_bot_profile_to_db` vía `getMe` o `TELEGRAM_BOT_USERNAME`) en `SystemState`, generando enlace directo `https://t.me/<bot>?start=id` sin exponer secretos.
    - **Registro Guiado en 3 Pasos con Paletas Desplegables ([`frontend/src/app/register/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/register/page.tsx), [`frontend/src/app/login/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/login/page.tsx))**:
      - Wizard accesible de 3 pasos (**Identidad** → **Telegram y Seguridad** → **Bancos y Sheets**) con `<progress>`, `aria-current="step"`, gestión de foco entre pasos y preservación de estado.
      - Paletas desplegables `<select>` pegadas a los inputs de **Correo** (`@gmail.com`, `@hotmail.com`, etc.) y **Cédula/RIF** (`V-`, `E-`, `J-`, `G-`, `P-`, `Sin RIF`) con cambio dinámico de formato y validación contextual `onBlur`.
      - **ID de Telegram obligatorio** en el registro web con botón directo al bot y copia rápida de `@username`.
    - **Verificación de Correo vía SMTP en Registro ([`src/integrations/email_verifier.py`](file:///c:/p2p-bot-merchant/src/integrations/email_verifier.py), [`config/settings.py`](file:///c:/p2p-bot-merchant/config/settings.py), [`src/api/routes/auth.py`](file:///c:/p2p-bot-merchant/src/api/routes/auth.py), [`frontend/src/app/register/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/register/page.tsx))**:
      - Servicio `EmailVerificationService` (`SMTP` / `SMTP_SSL` + `STARTTLS` con timeout de 8s, configurable vía `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_USE_TLS`).
      - Endpoints `POST /api/auth/email/send-code` y `POST /api/auth/email/verify-code` con código OTP de 6 dígitos hasheado con HMAC-SHA256 en `SystemState`, cooldown de 30s, bloqueo de 15 min ante 5 intentos fallidos (`HTTP 429`) y emisión de token JWT `email_verification_token` para marcar `User.email_verified = True` en `/register`.

65. **Historial BCV Oficial (Seed 60 Fechas), Sincronización Histórica por Mes VET, Saldos por Período con Arqueo Real y Balance General BA VEN-NIF N° 12 (ADR 065)**:
    - **Seed Histórico Oficial BCV ([`src/data/bcv_rates_seed.json`](file:///c:/p2p-bot-merchant/src/data/bcv_rates_seed.json), [`src/reporting/bcv_history_service.py`](file:///c:/p2p-bot-merchant/src/reporting/bcv_history_service.py), [`src/data/database.py`](file:///c:/p2p-bot-merchant/src/data/database.py))**:
      - Cargadas 60 fechas valor oficiales del BCV (`2026-08-27` a `2026-11-24`) sembradas de forma idempotente en `bcv_rate_history` al iniciar (`init_db` y lazy fallback en `BCVHistoryService.get_rate_for_date`).
    - **Sincronización Binance P2P por Mes Exacto VET + BCV Histórico ([`src/core/binance_history_syncer.py`](file:///c:/p2p-bot-merchant/src/core/binance_history_syncer.py), [`src/api/routes/orders.py`](file:///c:/p2p-bot-merchant/src/api/routes/orders.py), [`src/api/schemas/orders.py`](file:///c:/p2p-bot-merchant/src/api/schemas/orders.py))**:
      - `sync_orders` acepta `year` y `month` con corte exacto en horario **VET (UTC-4)** en ventanas `<= 30 días` y resuelve la tasa BCV oficial vigente en la fecha real de cada orden (tanto en sync API como en importación de archivos).
    - **Saldos Iniciales/Finales por Período (`YYYY-MM`) + Arqueo Real vs Teórico ([`src/data/models.py`](file:///c:/p2p-bot-merchant/src/data/models.py), [`src/api/routes/accounting.py`](file:///c:/p2p-bot-merchant/src/api/routes/accounting.py), [`frontend/src/app/accounting/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/accounting/page.tsx))**:
      - Nueva tabla `AccountingPeriodBalance` con endpoints `GET/PUT /api/accounting/period-config`, aislamiento total entre meses, arrastre automático Mes N → Mes N+1 y detección visual *Auditoría Histórica vs Mes en Curso* + Arqueo Final Real (USDT y Bs por banco) al cerrar mes.
    - **Exportes SENIAT / BA VEN-NIF N° 12 Completos ([`src/reporting/excel_reporter.py`](file:///c:/p2p-bot-merchant/src/reporting/excel_reporter.py), [`src/reporting/pdf_reporter.py`](file:///c:/p2p-bot-merchant/src/reporting/pdf_reporter.py))**:
      - Excel de 7 pestañas (incorporando **`Balance General (VEN-NIF 12)`** separando Efectivo VES de Criptoactivos USDT al costo, saldos iniciales reales en Mayor/Kardex y arqueo real vs teórico) y PDF multipágina con Estado de Resultados PEPS, Balance General VEN-NIF 12, Kardex USDT, Mayor, Diario completo con Sumas Iguales y Conciliación/IGTF.
    - **Manual de Uso ([`docs/MANUAL_USUARIO.md`](file:///c:/p2p-bot-merchant/docs/MANUAL_USUARIO.md))**: Guía ligera de referencia por módulo y flujo contable mensual.

65b. **Terminal de Velas P2P Independiente (`/market`), Profundidad Top 20, VWAP por Ticket y Predictor Estadístico Fail-Closed (SPEC-025 / ADR 065b)**:
    - **Aislamiento en Botón Aparte ([`app-shell.tsx`](file:///c:/p2p-bot-merchant/frontend/src/components/app-shell.tsx), [`frontend/src/app/market/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/market/page.tsx), [`trading-candles-chart.tsx`](file:///c:/p2p-bot-merchant/frontend/src/components/trading-candles-chart.tsx))**:
      - Botón independiente **`Velas P2P`** (`/market`) en navegación lateral y prefetch automático en [`frontend/src/lib/api.ts`](file:///c:/p2p-bot-merchant/frontend/src/lib/api.ts), sin modificar ni recargar Matriz (`/`), Calculadora (`/calculator`), Órdenes ni Contabilidad.
      - Gráficos interactivos con TradingView `lightweight-charts@^4.2.1` en modo `Velas`, `Línea` y `Área`, temporalidades (`1m`, `5m`, `15m`, `1h`, `4h`, `1D`), overlays `EMA 9 / EMA 21`, histograma de volumen USDT y panel sincronizado `RSI 14 Wilder` (zonas `70/30`).
      - 5 vistas de terminal: `USDT · Venta`, `USDT · Compra`, `Por Banco & Monto`, `Evolución P2P vs BCV` (mismo eje de bolívares) y `Brecha (%)`.
    - **Motor Cuantitativo, Hampel MAD y Recolector Local ([`src/core/market_analytics.py`](file:///c:/p2p-bot-merchant/src/core/market_analytics.py), [`src/data/models.py`](file:///c:/p2p-bot-merchant/src/data/models.py), [`src/data/repositories.py`](file:///c:/p2p-bot-merchant/src/data/repositories.py))**:
      - Nuevas tablas `market_snapshots` y `market_hourly_rollups` con consolidación OHLC horaria y cálculo de máximo sostenido por banco (`pc = min(prev_p, curr_p)`).
      - Filtro estadístico **Hampel MAD** anti-outliers, cálculo **VWAP real por monto de ticket en VES** (`compute_vwap_for_ticket`) con deslizamiento `%` respecto a Punta #1, profundidad `Top 5 / Top 10 / Top 20` con desequilibrio neto y detección de liquidez flaca (`< 60%` de mediana reciente).
      - **Banda Probabilística 90%** por percentiles ponderados exponencialmente + backtest walk-forward sin look-ahead bias, bloqueada en modo **Fail-Closed** mientras `days_count < 20`.
    - **API y Recolector Background ([`src/api/routes/market.py`](file:///c:/p2p-bot-merchant/src/api/routes/market.py), [`src/api/main.py`](file:///c:/p2p-bot-merchant/src/api/main.py))**:
      - Rutas `GET /api/market/candles`, `GET /api/market/analytics` y `POST /api/market/collect` (protegida con cooldown anti-spam de 15s) + bucle periódico cada 120s en `lifespan` (desactivable vía `DISABLE_MARKET_COLLECTOR=1`).

66. **Stack Docker Productivo para Contabo VPS, Proxy Cloudflare y Detección Fail-Closed de IP Pública (SPEC-013 T07–T09 / ADR 066)**:
    - **Detección de IP Saliente y Hardening Startup ([`src/security/permissions.py`](file:///c:/p2p-bot-merchant/src/security/permissions.py), [`src/main.py`](file:///c:/p2p-bot-merchant/src/main.py), [`tests/unit/test_permissions.py`](file:///c:/p2p-bot-merchant/tests/unit/test_permissions.py))**:
      - Implementada función `detect_public_ip()` con fallback HTTPS validado por `ipaddress` y `StartupPermissionValidator.verify_runtime_ip()`. En `ENVIRONMENT=production`, exige detectar y validar la IP pública saliente contra `SERVER_IP_WHITELIST` (Fail-Closed); en desarrollo mantiene fallback local reportando la IP saliente en la alerta de inicio de Telegram para whitelist de Binance.
      - Añadido soporte `DISABLE_EMBEDDED_API=1` en `src/main.py` para desacoplar `engine` y `api` en contenedores separados sin duplicar servidores HTTP.
    - **Arquitectura Docker Multi-Contenedor con Aislamiento de Red ([`docker/`](file:///c:/p2p-bot-merchant/docker/), [`scripts/deploy_vps.sh`](file:///c:/p2p-bot-merchant/scripts/deploy_vps.sh), [`requirements.txt`](file:///c:/p2p-bot-merchant/requirements.txt))**:
      - Añadido `pypdf>=5.0.0` faltante en `requirements.txt` (alineado con `pyproject.toml`).
      - Creados [`docker/Dockerfile.api`](file:///c:/p2p-bot-merchant/docker/Dockerfile.api), [`docker/Dockerfile.frontend`](file:///c:/p2p-bot-merchant/docker/Dockerfile.frontend) y [`docker/Caddyfile`](file:///c:/p2p-bot-merchant/docker/Caddyfile); actualizado [`docker/Dockerfile.engine`](file:///c:/p2p-bot-merchant/docker/Dockerfile.engine) y [`docker/docker-compose.yml`](file:///c:/p2p-bot-merchant/docker/docker-compose.yml) con usuarios no-root, healthchecks reales y aislamiento estricto de `postgres` (`5432`) y `redis` (`6379`) dentro de red privada `p2p_internal` (sin puertos públicos expuestos).
      - Actualizados [`frontend/src/lib/api.ts`](file:///c:/p2p-bot-merchant/frontend/src/lib/api.ts) y [`frontend/src/lib/useWebSocket.ts`](file:///c:/p2p-bot-merchant/frontend/src/lib/useWebSocket.ts) para operar por mismo origen (`/api/*` y `/ws/live`) detrás de Caddy + Cloudflare Proxy en puertos `80`/`443` (evitando bloqueos del puerto `8000` en Cloudflare Free).
      - Creado script automatizado [`scripts/deploy_vps.sh`](file:///c:/p2p-bot-merchant/scripts/deploy_vps.sh) con validación fail-closed de `.env`, verificación de IP pública y configuración firewall `ufw`.

67. **Auto-Despliegue Continuo CI → CD → VPS via SSH y Endurecimiento de Perfil / UX OAuth (ADR 067)**:
    - **Pipeline Encadenado Fail-Closed ([`.github/workflows/ci.yml`](file:///c:/p2p-bot-merchant/.github/workflows/ci.yml), [`.github/workflows/cd.yml`](file:///c:/p2p-bot-merchant/.github/workflows/cd.yml))**:
      - `CI Pipeline` valida Ruff, Mypy, TypeScript (`tsc --noEmit` en `frontend/`) y Pytest en cada push a `main`.
      - `CD Pipeline` escucha exclusivamente `workflow_run` exitoso de `CI Pipeline` en `main`: construye las 3 imágenes reales del VPS (`engine`, `api`, `frontend`), corre `smoke_test.py` y se conecta por OpenSSH nativo (`VPS_HOST`, `VPS_USER`, `VPS_SSH_KEY` sin acciones SSH de terceros ni inyección de shell) ejecutando `git pull --ff-only origin main && bash scripts/deploy_vps.sh`.
    - **Verificación de Correo Automática, Perfil No Destructivo y FOUT Eliminado ([`src/api/routes/auth.py`](file:///c:/p2p-bot-merchant/src/api/routes/auth.py), [`settings/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/settings/page.tsx), [`register/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/register/page.tsx), [`sheets/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/sheets/page.tsx), [`layout.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/layout.tsx), [`globals.css`](file:///c:/p2p-bot-merchant/frontend/src/app/globals.css))**:
      - `update_recovery_profile` ahora valida `email_verification_token` persistiendo `email_verified=True` sin borrar campos previos; `/settings` muestra el correo guardado en tarjeta bloqueada con botón `Cambiar correo` y auto-verifica/guarda al teclear el 6.º dígito OTP; `/register` dispara y valida OTP automáticamente; `/sheets` refresca en modo `fresh` tras OAuth; y Material Symbols usa `display=block` + `overflow: hidden` evitando flash en Times New Roman.

68. **Tarjetas Bloqueadas para Cédula/RIF e ID de Telegram (con OTP por Correo) y Fuentes `.woff2` Locales en Next.js (ADR 068)**:
    - **Protección de Cambios de `telegram_id` y Perfil No Destructivo ([`src/api/routes/auth.py`](file:///c:/p2p-bot-merchant/src/api/routes/auth.py), [`src/api/schemas/auth.py`](file:///c:/p2p-bot-merchant/src/api/schemas/auth.py), [`tests/unit/test_email_verification.py`](file:///c:/p2p-bot-merchant/tests/unit/test_email_verification.py))**:
      - Extraído `_dispatch_email_otp_for_address` para reutilizar el flujo de códigos OTP HMAC-SHA256.
      - Añadido endpoint autenticado `POST /api/auth/profile/send-email-otp` (`send_profile_email_otp`) para despachar OTP exclusivamente al `current_user.email` ya guardado (tanto para verificar un correo pendiente como para autorizar un cambio de `telegram_id`), manteniendo el endpoint público `/api/auth/email/send-code` bloqueado contra correos ya registrados.
      - Actualizado `RecoveryProfileUpdateRequest` y `update_recovery_profile` (`POST /api/auth/recovery-profile`) para aceptar `telegram_id` (5-15 dígitos, verificando unicidad) exigiendo estrictamente `email_verified=True` y un `email_verification_token` válido emitido para `current_user.email`.
    - **Patrón Tarjeta Bloqueada + `Editar` en `/settings` ([`frontend/src/app/settings/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/settings/page.tsx), [`frontend/src/lib/api.ts`](file:///c:/p2p-bot-merchant/frontend/src/lib/api.ts))**:
      - Añadido cliente `sendProfileEmailOtp()` en `api.ts`.
      - Extendido el patrón de tarjeta bloqueada (`✓ Guardada` + `Editar` para `Cédula o RIF`, `✓ Vinculado` + `Cambiar ID` para `ID de Telegram`) evitando reescrituras accidentales e integrando caja de verificación OTP por correo con auto-validación al teclear el 6.º dígito antes de desbloquear el guardado de un nuevo `telegram_id`.
    - **Auto-Hospedaje Local de Fuentes `.woff2` Sin Peticiones Externas ([`frontend/package.json`](file:///c:/p2p-bot-merchant/frontend/package.json), [`frontend/src/app/layout.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/layout.tsx), [`frontend/src/app/globals.css`](file:///c:/p2p-bot-merchant/frontend/src/app/globals.css))**:
      - Instalados paquetes locales `@fontsource-variable/inter`, `@fontsource-variable/jetbrains-mono` y `material-symbols`.
      - Reemplazados todos los enlaces externos a `fonts.googleapis.com` y `fonts.gstatic.com` por `next/font/local` sirviendo archivos `.woff2` propios desde el servidor Next.js (`--font-inter`, `--font-jetbrains-mono`, `--font-material-symbols`), eliminando dependencias y fugas de metadatos hacia Google Fonts.

69. **Motor Geométrico Universal `pdfplumber` para Estados de Cuenta Multi-Banco (SPEC-024 Fase 6 / ADR 069)**:
    - **Dependencia MIT y Detección SUDEBAN Enmascarada / 20 Dígitos ([`requirements.txt`](file:///c:/p2p-bot-merchant/requirements.txt), [`pyproject.toml`](file:///c:/p2p-bot-merchant/pyproject.toml), [`src/reporting/normalizers.py`](file:///c:/p2p-bot-merchant/src/reporting/normalizers.py))**:
      - Agregado `pdfplumber>=0.11.4,<0.11.11` (licencia MIT, evitando conflicto `pillow>=13` con `streamlit`).
      - Ampliado `detect_bank_from_text` para reconocer códigos SUDEBAN de 4 dígitos tanto en cuentas enmascaradas (`0102****3046`) como en cuentas corrientes venezolanas de 20 dígitos continuos sin guiones ni espacios (`0134086698691024513`) y fallback por rieles en descripciones (`_infer_bank_from_concepts` para BNC con logo rasterizado `Pago Movil BNC`, Banesco `Banesco Pago Movil`, BDV `PagomovilBDV`).
    - **Extractor Geométrico Agnóstico al Orden y Layouts Especiales ([`src/integrations/statement_importer.py`](file:///c:/p2p-bot-merchant/src/integrations/statement_importer.py), [`src/api/routes/accounting.py`](file:///c:/p2p-bot-merchant/src/api/routes/accounting.py))**:
      - Implementado `_extract_pdf_with_pdfplumber` usando `_group_words_into_lines` (`x_tolerance=1.8`), `_detect_pdf_word_header` (cabeceras apiladas en 1–3 niveles horizontales como Mercantil `"Número de / Referencia"`, puntaje de calidad `_header_quality_score` para saltar mini-tablas superiores como `CHEQUES` en Banesco, y soporte para cualquier orden de columnas: BDV, Banesco `DIA | REF. | CONCEPTO | CARGOS | ABONOS | SALDOS`, BNC `Fecha | Descripción | Referencia | Debe | Haber | Saldo`, Mercantil `Fecha | Número de Referencia | Descripción | Egresos | Ingresos` sin columna `Saldo`) y `_calibrate_pdf_column_bands`.
      - Soporte multi-panel y formatos venezolanos reales: filtrado de panel izquierdo en Banesco (`x < table_x_min`), extracción automática de año y mes de período (`_extract_period_year_month` desde `Período: 05-2025` o meses escritos `"Febrero de 2024"`, `"05 de octubre de 2024"`) para resolver fechas solo-día (`DIA`), preservación de saldos running negativos (`_parse_signed_balance`, ej. `-1.735,24`), comisiones `"Com,"` y abreviatura `\bCOMIS[.,]?\b` en `_is_bank_fee_concept` (solo débitos, ej. `COMIS CLAVE DE PAGO VIA S` sin falsos positivos en `FIDEICOMISO`), ignorado seguro de filas informativas (`SALDO FINAL`, `SALDO MES ANTERIOR`, `RESUMEN DE SALDOS`), ensamblado de descripciones multilínea con alineación vertical centrada (`vertical-align: middle`) y continuaciones tras salto de página (`54 0424***9895`).
      - Respaldo `pypdf` actualizado (`_DATE_ANY_RE`) sin asumir fecha al principio de línea, ampliación segura a `15 MB / 150 págs / 5,000 filas`, respaldo Gemini en lotes de `4` páginas (`PDF_AI_CHUNK_PAGES = 4`) y filtro matemático en `_verify_and_classify_rows` para depurar filas duplicadas impresas por el banco exigiendo fecha, referencia válida, tipo, monto, **concepto normalizado** y saldo idéntico (`delta == 0`, como BDV `21/05/2026`).
    - **Pruebas TDD ([`tests/unit/test_statement_importer.py`](file:///c:/p2p-bot-merchant/tests/unit/test_statement_importer.py))**:
      - 14/14 tests cubriendo BDV multicapas/duplicados, abreviatura `\bCOMIS[.,]?\b` + dedup por concepto, Banesco split-panel/`DIA`/saldos negativos/mini-tabla `CHEQUES`, BNC `Debe`/`Haber` con logo imagen, Mercantil `Egresos`/`Ingresos` sin `Saldo` + trampa `SALDO FINAL`, Provincial/Internacional, PDFs >60 páginas y respaldo IA por lotes.

70. **Escaneo Trivy Node/Docker y Hardening de Supply Chain en CI/CD (ADR 070)**:
    - **Acción Local Verificada por GPG ([`.github/actions/setup-trivy/action.yml`](file:///c:/p2p-bot-merchant/.github/actions/setup-trivy/action.yml))**:
      - Instala Trivy directamente desde el repositorio APT oficial firmado por GPG (`https://get.trivy.dev/deb`) validando versión `>= 0.70.0` (Fail-Closed frente a los tags/binarios `v0.69.4–v0.69.6` y `aquasecurity/trivy-action` comprometidos en `CVE-2026-33634`), sin depender de tags mutables de acciones de terceros.
    - **Pipeline [`.github/workflows/security.yml`](file:///c:/p2p-bot-merchant/.github/workflows/security.yml)**:
      - Añadido permiso `actions: read` y migrado `github/codeql-action/*` de `@v3` a `@v4` (evitando obsolescencia de CodeQL v3/Node 20 en diciembre 2026).
      - Job `trivy-fs-and-config`: audita dependencias Node (`frontend/package-lock.json`) y Python (`requirements.txt`), además de configuraciones `docker/` y workflows (`trivy config`), publicando reportes SARIF independientes (`trivy-fs`, `trivy-config`) y tablas en `$GITHUB_STEP_SUMMARY`.
      - Job `trivy-docker-images`: construye en matriz las 4 imágenes (`api`, `engine`, `frontend`, `dashboard`) y ejecuta `trivy image --scanners vuln --severity HIGH,CRITICAL --ignore-unfixed` con carga de SARIF individual (`trivy-image-<servicio>`) y artefactos descargables.
      - Desplegado inicialmente con `--exit-code 0` ("Measure first") mientras se planifica la actualización mayor de `frontend` (`next@14.2.35` → Next 15/16) y se endurece el `USER` no-root en [`docker/Dockerfile.dashboard`](file:///c:/p2p-bot-merchant/docker/Dockerfile.dashboard).

71. **Motor Dual-OCR Local (`RapidOCR` ONNX + `Tesseract 5`) con Árbitro Matemático y Soporte Nativo de Imágenes (ADR 071)**:
    - **Dependencias Gratuitas y Privadas ([`requirements.txt`](file:///c:/p2p-bot-merchant/requirements.txt), [`pyproject.toml`](file:///c:/p2p-bot-merchant/pyproject.toml), [`docker/Dockerfile.api`](file:///c:/p2p-bot-merchant/docker/Dockerfile.api))**:
      - Agregados `onnxruntime>=1.17.0`, `rapidocr-onnxruntime>=1.2.3` y `pytesseract>=0.3.13` junto con librerías OpenCV headless y `tesseract-ocr`, `tesseract-ocr-spa`, `tesseract-ocr-eng` en Docker para procesar imágenes y PDFs escaneados localmente en Contabo sin enviar extractos a terceros.
    - **Motor Geométrico y Consenso Matemático ([`src/integrations/statement_importer.py`](file:///c:/p2p-bot-merchant/src/integrations/statement_importer.py), [`src/reporting/normalizers.py`](file:///c:/p2p-bot-merchant/src/reporting/normalizers.py))**:
      - Soporte para cargas `.png`, `.jpg`, `.jpeg` y `.webp` (`IMAGE_EXTENSIONS`) mediante validación estricta de *magic bytes* (`_validate_upload`), límites anti-DoS de dimensiones antes de decodificar píxeles (`MAX_OCR_IMAGE_DIMENSION = 10000`, `MAX_OCR_IMAGE_PIXELS = 36_000_000`), rotación automática `EXIF` (`ImageOps.exif_transpose`), preprocesado `2x` `LANCZOS` (`_preprocess_image_for_ocr`) y timeout de `20s` por llamada a Tesseract.
      - Canal geométrico compartido [`_extract_rows_from_word_pages`](file:///c:/p2p-bot-merchant/src/integrations/statement_importer.py#L2014) para `pdfplumber` y ambos motores OCR (tolerancia adaptativa por altura mediana de palabra, detección difusa en `_match_header_role` y encabezados sin espacios en [`detect_bank_from_text`](file:///c:/p2p-bot-merchant/src/reporting/normalizers.py)).
      - Árbitro [`_extract_with_dual_ocr`](file:///c:/p2p-bot-merchant/src/integrations/statement_importer.py#L1896-L1991): ejecuta `RapidOCR` primero; invoca `Tesseract 5` si existen dudas (`_needs_second_ocr_opinion`: 0 filas, `balance_mismatch_count > 0`, falta de cuadre, `amount_uncertain`, `"S/R"`, `"BANCO DESCONOCIDO"` o confianza `< 0.78`), puntúa candidatos (`+10000` si `balance_verified`, `-1500` por descuadre) y aplica rescate fila-a-fila bidireccional (`_attempt_row_level_ocr_consensus` → `*_CONSENSUS`) usando la ecuación `saldo_anterior ± monto == saldo_actual`. Integrado también en PDFs escaneados (`_parse_pdf_bytes` antes del fallback opcional a Gemini).
    - **UI y Endpoint ([`frontend/src/app/accounting/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/accounting/page.tsx), [`src/api/routes/accounting.py`](file:///c:/p2p-bot-merchant/src/api/routes/accounting.py))**:
      - Selector ampliado a `.pdf,.png,.jpg,.jpeg,.webp,.xlsx,.xls,.csv,.txt`.
    - **Verificación Post-Edición**:
      - `58 passed in 44.01s` en la suite offline (incluyendo `18/18` en [`tests/unit/test_statement_importer.py`](file:///c:/p2p-bot-merchant/tests/unit/test_statement_importer.py)), `ruff check .` (`0` errores), `mypy src/ scripts/` (`87` archivos sin errores), `tsc --noEmit` (`0` errores), `pip check` limpio en global Python y `.venv`. Capturas reales verificadas localmente: BNC (`18/18` filas cuadradas `balance_verified=True`, `opening=1.75`, `closing=0.98`, `fees=1`), Mercantil (`32` filas, `8` comisiones), Banesco (`1024x549` baja resolución rechazada Fail-Closed con `IMAGE_OCR_NONE`).

72. **Hardening de Ingesta Segura Anti-Backdoor / Anti-DoS Sin Fricción para Usuarios (ADR 072)**:
    - **Módulo Central de Guardias ([`src/security/file_guards.py`](file:///c:/p2p-bot-merchant/src/security/file_guards.py))**:
      - **PDF sin falsos positivos ([`validate_pdf_safety`](file:///c:/p2p-bot-merchant/src/security/file_guards.py#L198))**: Recorrido iterativo acotado de objetos (`MAX_PDF_SCAN_OBJECTS = 30000`, `MAX_PDF_SCAN_DEPTH = 32`) que bloquea acciones ejecutables/adjuntos reales (`/JS`, `/JavaScript`, `/Launch`, `/RichMedia`, `/EmbeddedFiles`, `/EmbeddedFile`, `/SubmitForm`, `/ImportData`, `/GoToR`, `/GoToE`, `/EF`), permitiendo sin fricción `/URI` de soporte bancario y `/OpenAction` de zoom/navegación (`/GoTo`). Escala adaptable en PDFium ([`compute_safe_pdf_render_scale`](file:///c:/p2p-bot-merchant/src/security/file_guards.py#L232)) para no desbordar RAM ante escaneos de gran formato sin rechazar archivos válidos.
      - **Excel `.xlsx` y `.xls` ([`validate_xlsx_zip_safety`](file:///c:/p2p-bot-merchant/src/security/file_guards.py#L250), [`validate_xls_safety`](file:///c:/p2p-bot-merchant/src/security/file_guards.py#L307))**: Inspección ZIP previa (`<= 500` entradas, `<= 100 MB` descomprimido, ratio `<= 120:1` anti-ZIP-bomb), rechazo de `vbaProject.bin`/ActiveX/ejecutables internos/XXE (`<!DOCTYPE`, `<!ENTITY`) y apertura `read_only=True, data_only=True`. Para `.xls`, acepta tablas HTML exportadas por banca venezolana parseadas con stdlib (`_StdlibHtmlTableParser`) bloqueando `<script>` y binarios `MZ`/`ELF`/`#!`/`<?php`.
      - **Imágenes y Subprocesos OCR ([`sanitize_and_load_image`](file:///c:/p2p-bot-merchant/src/security/file_guards.py#L417), [`build_clean_ocr_env`](file:///c:/p2p-bot-merchant/src/security/file_guards.py#L454))**: Permite capturas largas móviles con desplazamiento hasta `32,000 px` y `60 MP` totales (`MAX_OCR_IMAGE_LONG_EDGE`, `MAX_OCR_IMAGE_PIXELS`) corrigiendo orientación EXIF y ejecutando *Pixel-Wash* (`Image.frombytes`) para descartar payloads en metadatos EXIF/XMP/ICC antes de OCR/Vision. Tesseract se ejecuta vía `subprocess.run` por `stdin` con entorno depurado sin secretos (`PATH`/`LC_ALL` únicamente) y `timeout=20`.
    - **Cotas HTTP, Endpoints Síncronos y Contenedores ([`accounting.py`](file:///c:/p2p-bot-merchant/src/api/routes/accounting.py), [`orders.py`](file:///c:/p2p-bot-merchant/src/api/routes/orders.py), [`binance_history_syncer.py`](file:///c:/p2p-bot-merchant/src/core/binance_history_syncer.py), [`docker/docker-compose.yml`](file:///c:/p2p-bot-merchant/docker/docker-compose.yml))**:
      - Límites unificados con [`read_upload_bounded`](file:///c:/p2p-bot-merchant/src/security/file_guards.py#L117-L130): `25 MB` en estados de cuenta (`/statements/preview` + pre-chequeo amigable en [`accounting/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/accounting/page.tsx)) y `15 MB` en `/vouchers/upload` y `/orders/upload` (HTTP `413` si se superan). Endpoints convertidos a `def` síncrono para evitar bloqueos/deadlocks del *event loop*.
      - Endurecimiento Docker (`api`, `engine`, `frontend`, `caddy`): `no-new-privileges:true`, `cap_drop: [ALL]` (solo `NET_BIND_SERVICE` en Caddy), límites `mem_limit` (`1536m` en `api`), `pids_limit` y `/tmp` `noexec,nosuid,nodev`.
    - **Verificación Post-Edición**:
      - **`73 passed in 48.25s`** en la suite offline de 14 archivos (incluyendo `7/7` en [`tests/unit/test_file_security_guards.py`](file:///c:/p2p-bot-merchant/tests/unit/test_file_security_guards.py) y validado sin falsos positivos sobre los 4 PDFs y 3 JPGs bancarios reales del usuario), `ruff check .` (`0` errores), `mypy src/ scripts/` (`88` archivos sin errores), `tsc --noEmit` (`0` errores), `pip check` limpio y escaneo estático de 1,505 líneas sin secretos ni *sinks* inseguros.

73. **Rediseño Responsivo Móvil y Simplificación Táctica de Controles (ADR 073)**:
    - **Header Global y Scrollbars ([`globals.css`](file:///c:/p2p-bot-merchant/frontend/src/app/globals.css), [`app-shell.tsx`](file:///c:/p2p-bot-merchant/frontend/src/components/app-shell.tsx))**:
      - Definida utilidad `.no-scrollbar` en CSS global para suprimir barras horizontales fantasma bajo los chips `BCV` / `USDT/VES`.
      - Compactado el encabezado móvil (`P2P` + botón compacto `OSC`/`ATN` bajo `<640 px`) evitando el recorte horizontal en `USDT/VES`, y ampliado margen inferior `pb-24` sobre la barra táctica fija.
    - **Vistas Móviles Ordenadas Sin Desbordes ni Solapamientos**:
      - **Velas / Mercado ([`market/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/market/page.tsx))**: Botones de modo en 2 filas simétricas (`2 + 3`), temporalidades (`grid-cols-6`), controles (`Velas/Línea/Área` + `Medias móviles` / `Fuerza (RSI)` en `grid-cols-2`), presets `grid-cols-5`, y tarjetas móviles (`md:hidden`) para **Tasas y Liquidez por Banco** evitando colisión de columnas y cortes derechos.
      - **Calculadora ([`calculator/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/calculator/page.tsx))**: Eliminado desbordamiento de presets `[100][250][500][1000]` mediante `flex-col sm:flex-row` + `grid-cols-4`, ajuste de texto `Capital req.` y barra simétrica `grid-cols-4` para rotación diaria.
      - **Órdenes ([`orders/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/orders/page.tsx))**: Sincronización/Importar alineados en `grid-cols-2`, filtros separados simétricamente (`grid-cols-3` + `grid-cols-2`) y tarjetas móviles `md:hidden` sin cortes laterales.
      - **Contabilidad ([`accounting/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/accounting/page.tsx))**: Acciones de cabecera en 2 filas balanceadas (período arriba + `Excel | PDF | Cerrar mes` en `grid-cols-3` abajo) y subcajas bancarias `grid-cols-1 sm:grid-cols-2`.
      - **Configuración ([`settings/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/settings/page.tsx))**: Botones de alertas/emergencia y perfil simétricos (`grid-cols-2` / `grid-cols-1 sm:grid-cols-2`), formulario de operadores en `grid-cols-2` y tarjetas móviles `md:hidden` en directorio de operadores.
    - **Verificación Post-Edición**:
      - `tsc -p frontend/tsconfig.json --noEmit` (`0` errores) y `npm --prefix frontend run build` (`Next.js 14.2.35`, `15/15` páginas estáticas generadas sin advertencias).

74. **Corte de Inicio por Período, Movimientos USDT (Binance Pay / Binance ID), Hardening Telegram RBAC y Jerarquía Visual Sobria (ADR 074)**:
    - **Ocultamiento del Prefijo de Token de Bot para `TRADER` ([`src/api/routes/settings.py`](file:///c:/p2p-bot-merchant/src/api/routes/settings.py))**:
      - `GET /api/settings/telegram` devuelve únicamente `"Activo"` a usuarios con rol `TRADER` (sin exponer prefijo/sufijo del token del bot), reservando el diagnóstico enmascarado exclusivamente para `ADMIN`.
      - En [`frontend/src/app/settings/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/settings/page.tsx), cuando la API de Binance ya está guardada, el formulario permanece colapsado tras el botón/título **`Cambiar API`**.
    - **Fecha de Inicio de Corte por Período (`cutoff_start_date`) ([`models.py`](file:///c:/p2p-bot-merchant/src/data/models.py), [`database.py`](file:///c:/p2p-bot-merchant/src/data/database.py), [`accounting.py`](file:///c:/p2p-bot-merchant/src/api/routes/accounting.py), [`orders.py`](file:///c:/p2p-bot-merchant/src/api/routes/orders.py), [`fiscal.py`](file:///c:/p2p-bot-merchant/src/api/routes/fiscal.py), [`binance_history_syncer.py`](file:///c:/p2p-bot-merchant/src/core/binance_history_syncer.py))**:
      - Columna `cutoff_start_date` en `accounting_period_balances` (con migración idempotente en `init_db()`), selector de fecha en `/accounting` acotado al mes activo, valoración BCV por fecha de corte y filtrado consistente VET (`UTC-4`) en sincronización de Binance, saldo en vivo, Libro Mayor, reconciliación de 6 piezas y exportaciones Excel/PDF.
    - **Movimientos USDT no-P2P (Binance Pay / Binance ID / Depósitos / Retiros) ([`binance_client.py`](file:///c:/p2p-bot-merchant/src/core/binance_client.py), [`accounting.py`](file:///c:/p2p-bot-merchant/src/api/routes/accounting.py), [`accounting_engine.py`](file:///c:/p2p-bot-merchant/src/reporting/accounting_engine.py), [`excel_reporter.py`](file:///c:/p2p-bot-merchant/src/reporting/excel_reporter.py), [`pdf_reporter.py`](file:///c:/p2p-bot-merchant/src/reporting/pdf_reporter.py))**:
      - Endpoints `GET/POST/DELETE /api/accounting/wallet-movements` con aislamiento estricto por `user_id` (protección anti-IDOR OWASP A01) y `POST /api/accounting/wallet-movements/sync-binance-pay` sobre `GET /sapi/v1/pay/transactions` (idempotente por `txid`, cooldown 60s por usuario para proteger cuota UID 3,000).
      - Integrados en `SALDO USDT`, pestaña `Movimientos USDT`, Kardex USDT y Balance General (BA VEN-NIF N° 12) **sin** inflar el `Enriquecimiento Neto Gravable ISLR` (validación `venezuela-tax-cpa`).
    - **Jerarquía Visual Sobria Sin Colores Fluorescentes ([`tailwind.config.ts`](file:///c:/p2p-bot-merchant/frontend/tailwind.config.ts), [`globals.css`](file:///c:/p2p-bot-merchant/frontend/src/app/globals.css), [`app-shell.tsx`](file:///c:/p2p-bot-merchant/frontend/src/components/app-shell.tsx), [`accounting/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/accounting/page.tsx), [`settings/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/settings/page.tsx))**:
      - Sustitución de tonos neón (`#4cd7f6`, `#10b981`, `#f59e0b`) por paleta institucional sobria (`#86a8c6`, `#5ea88a`, `#c98b2c`), cifras principales en blanco nítido, botones secundarios monocromos y un único CTA primario por vista.
    - **Verificación Post-Edición**:
      - `34 passed` (incluyendo `4/4` TDD nuevos en [`tests/unit/test_cutoff_wallet_movements_and_rbac.py`](file:///c:/p2p-bot-merchant/tests/unit/test_cutoff_wallet_movements_and_rbac.py)), `ruff check` (`0` errores), `mypy` (`0` errores en 13 archivos), `tsc --noEmit` (`0` errores) y `npm --prefix frontend run build` limpio.

75. **Integridad Relacional Multiusuario (FKs + UNIQUE por Usuario), Bloqueo Real de Sandbox y Corrección BCV de Fecha Valor Vespertina (ADR 075)**:
    - **Claves Foráneas Reales y Restricciones Compuestas ([`models.py`](file:///c:/p2p-bot-merchant/src/data/models.py), [`database.py`](file:///c:/p2p-bot-merchant/src/data/database.py))**:
      - Añadidas `ForeignKey("app_users.id", ondelete="RESTRICT")` en `orders`, `bank_vouchers`, `wallet_movements`, `journal_entries`, `fiscal_period_snapshots` y `accounting_period_balances`, además de `journal_entries.voucher_id -> bank_vouchers.id (ON DELETE SET NULL)`.
      - Sustituido `UNIQUE (order_number)` global por `UNIQUE (user_id, order_number)` (y `UNIQUE (user_id, txid)` / `UNIQUE (user_id, period)`), permitiendo que dos usuarios de la misma plataforma que operan entre sí en Binance P2P registren su contraparte sin colisión. Migración no destructiva en `init_db()` para PostgreSQL sin tocar `app_users`.
    - **Aislamiento Estricto sin Fuga de Filas `NULL` ([`repositories.py`](file:///c:/p2p-bot-merchant/src/data/repositories.py))**:
      - Eliminado el fallback `OR user_id IS NULL` en `_apply_user_scope`: toda consulta de usuario autenticado filtra estrictamente `user_id == uid`.
    - **Apagado Real del Simulador Sandbox en Producción ([`src/main.py`](file:///c:/p2p-bot-merchant/src/main.py))**:
      - Con `USE_SANDBOX=False`, `P2PBotEngine._setup_binance_client()` ya no cae a `MockBinanceP2PClient` cuando no existe llave global heredada; evita reinyección de órdenes simuladas sin dueño.
    - **Regla Legal BCV Fecha Valor Vespertina ([`bcv_history_service.py`](file:///c:/p2p-bot-merchant/src/reporting/bcv_history_service.py))**:
      - Corregido bug en `get_or_fetch_current_rates()` donde la tasa publicada por el BCV en la tarde con Fecha Valor del día hábil siguiente sobrescribía el registro del día actual antes de las `00:00:00 VET`. Ahora persiste exclusivamente bajo `parsed_fv` futuro y devuelve la tasa vigente del día en curso.
    - **Verificación Post-Edición**:
      - `32 passed` (incluyendo `5/5` TDD nuevos en [`tests/unit/test_relational_schema_and_bcv_fecha_valor.py`](file:///c:/p2p-bot-merchant/tests/unit/test_relational_schema_and_bcv_fecha_valor.py)), `ruff check` (`0` errores) y `mypy` (`0` errores).

76. **Expansión Alto Volumen (BDV + Todos los Bancos), Soporte Real Banesco/Mercantil 2 Columnas, Conciliación Sin Techos y Desestrangulamiento RAM VPS (SPEC-024 Fase 9 / ADR 076)**:
    - **Expansión de Límites Seguros para BDV y Alto Volumen P2P ([`src/security/file_guards.py`](file:///c:/p2p-bot-merchant/src/security/file_guards.py), [`src/integrations/statement_importer.py`](file:///c:/p2p-bot-merchant/src/integrations/statement_importer.py), [`src/api/routes/accounting.py`](file:///c:/p2p-bot-merchant/src/api/routes/accounting.py), [`frontend/src/app/accounting/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/accounting/page.tsx))**:
      - Ampliados límites a `50 MB` (`MAX_STATEMENT_UPLOAD_BYTES`), `500 páginas` (`MAX_PDF_PAGES` / `MAX_PDF_GUARD_PAGES`), `25,000 filas` (`MAX_STATEMENT_ROWS` y `StatementCommitRequest.rows`), y `MAX_PDF_SCAN_OBJECTS = 120,000` manteniendo intacta la defensa anti-JS/Launch/EmbeddedFiles.
      - Streaming OCR página-por-página (`_extract_pdf_with_streaming_dual_ocr`), Tesseract quirúrgico solo sobre páginas con descuadres/dudas/baja confianza (`_identify_problematic_ocr_pages`), semáforo `_OCR_CONCURRENCY_SEMAPHORE = BoundedSemaphore(2)`, atajo `<5 ms` para PDFs sin fuentes nativas (`_pdf_reader_has_fonts`, evitando minutos en curvas Bezier), reparación de decimales partidos por OCR (`3.938.263, 48`), y lotes IA `PDF_AI_CHUNK_PAGES = 2` retirando `gemini-1.5-flash`.
    - **Soporte Real Banesco y Mercantil Apaisados de 2 Columnas ([`src/integrations/statement_importer.py`](file:///c:/p2p-bot-merchant/src/integrations/statement_importer.py))**:
      - Divisor geométrico `_split_page_words_into_panels` (lectura cronológica estricta panel izquierdo → panel derecho en págs. 2+ sin mezclar filas a igual coordenada `Y`).
      - **Banesco**: rescate de filas densas con `DIA` omitido por OCR usando referencia explícita + saldo, portada con totales estrictos con decimales y detección de comisión implícita `0.30%` de `"Banesco Pago Movil"` (con o sin espacios OCR) aunque no incluya la palabra `"COM"`.
      - **Mercantil**: soporte columna `NUMERO` (con filtro numérico anti-texto), descripciones multilínea con `POR BS.`, extracción de contraparte/cédula/banco destino/hora exacta VET (`HH:MM:SS` → UTC), fechas de portada `DD-MM-YY`, comas múltiples (`230,379,425,24`), `T-PAGO` / `CREDITO INMEDIATO`, y cuadre matemático contra totales de portada cuando `SALDO` por fila viene vacío.
    - **Conciliación de Alto Volumen, Transacción Atómica, Entrada Manual y Consistencia VET ([`src/data/repositories.py`](file:///c:/p2p-bot-merchant/src/data/repositories.py), [`src/integrations/receipt_ocr.py`](file:///c:/p2p-bot-merchant/src/integrations/receipt_ocr.py), [`src/reporting/accounting_engine.py`](file:///c:/p2p-bot-merchant/src/reporting/accounting_engine.py), [`src/reporting/fiscal_reconciler.py`](file:///c:/p2p-bot-merchant/src/reporting/fiscal_reconciler.py), [`frontend/src/components/statement-import-modal.tsx`](file:///c:/p2p-bot-merchant/frontend/src/components/statement-import-modal.tsx))**:
      - Erradicados techos `limit=500` / `2000` en conciliación de estados, recibos OCR, huérfanos, entrada manual y exportaciones Excel/PDF (`list_associated_order_numbers`, `list_by_date_range`), con índices `O(1)` por referencia y monto, desambiguación por banco/contraparte/hora exacta y guardia anti-doble-comisión entre recibo previo y PDF.
      - `commit_rows` refactorizado a una **única transacción atómica** (`auto_commit=False` + un `db.commit()` con `rollback` ante error, pre-carga de órdenes en bloques de 500, cadena SHA-256 continua y bloqueo Fail-Closed sobre órdenes no `COMPLETED`).
      - Entrada manual (`Alt+N`) ampliada (100% retrocompatible) con `date_vet`, `action` (`P2P` / `BANK_FEE` / `INTERNAL_TRANSFER`), `bank_fee_ves` opcional, corrección de `0.3%` en `INTERBANK` y bloqueo HTTP `409` en meses cerrados.
      - Fronteras mensuales completas unificadas en hora **VET (`UTC-4`)** en `AccountingEngine._period_window` y `FiscalReconciler._parse_period_dates`; paginación (50 filas/pág.), pestañas de estado y buscador en `StatementImportModal`.
    - **Desestrangulamiento de RAM para VPS Contabo 12 GB, Anti-OOM `pdfplumber` y Preview Asíncrono ([`docker/docker-compose.yml`](file:///c:/p2p-bot-merchant/docker/docker-compose.yml), [`src/integrations/statement_importer.py`](file:///c:/p2p-bot-merchant/src/integrations/statement_importer.py), [`src/api/routes/accounting.py`](file:///c:/p2p-bot-merchant/src/api/routes/accounting.py), [`frontend/src/lib/api.ts`](file:///c:/p2p-bot-merchant/frontend/src/lib/api.ts), [`frontend/src/app/accounting/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/accounting/page.tsx))**:
      - Elevados `api` (`mem_limit: 4096m`, `pids_limit: 256`, `/tmp: 512m`, `OMP_THREAD_LIMIT: "2"`), `engine` (`1024m`) y `frontend` (`768m`), preservando `cap_drop: [ALL]`, `no-new-privileges:true` y `noexec,nosuid,nodev`.
      - Corregida fuga de RAM de `pdfplumber`/`pdfminer` detectada en producción (`4.18 GB` OOM-kill sobre Mercantil completo de 255 págs.): purga de caché por página (`page.flush_cache()` + `get_textmap.cache_clear()`), palabras compactas de 5 campos y `gc.collect()` cada 20 páginas.
      - Endpoints asíncronos `POST /api/accounting/statements/preview/start` y `GET /api/accounting/statements/preview/jobs/{job_id}` (aislados estrictamente por `user_id` OWASP A01, TTL 15 min) con polling de progreso en vivo en `/accounting` (inmune al corte HTTP 524 de 100s de Cloudflare) y códigos HTTP reales en `api.ts`.
      - Política de Privacidad [`/privacy`](file:///c:/p2p-bot-merchant/frontend/src/app/privacy/page.tsx), aviso *Limited Use* en [`/sheets`](file:///c:/p2p-bot-merchant/frontend/src/app/sheets/page.tsx) y enlaces legales en [`/login`](file:///c:/p2p-bot-merchant/frontend/src/app/login/page.tsx) alineados al checklist de verificación Google OAuth 2.0 (`spreadsheets` + `drive.file`).
    - **Robustez de Producción VPS, Saldo Inicial con Fechas, Gastos Personales no P2P y Comisiones Banesco ([`src/integrations/statement_importer.py`](file:///c:/p2p-bot-merchant/src/integrations/statement_importer.py), [`src/reporting/excel_reporter.py`](file:///c:/p2p-bot-merchant/src/reporting/excel_reporter.py), [`frontend/src/lib/api.ts`](file:///c:/p2p-bot-merchant/frontend/src/lib/api.ts), [`tests/unit/test_high_volume_reconciliation_and_banks.py`](file:///c:/p2p-bot-merchant/tests/unit/test_high_volume_reconciliation_and_banks.py))**:
      - **Captura de Saldo Inicial con Fechas Intermedias**: Resuelto el caso donde Mercantil/Banesco incluyen fechas del período entre el rótulo y el monto (`SALDO AL INICIO DEL PERIODO: 01/10/2026 Bs. 2.020.338,46`), evitando que el selector numérico se detenga en el primer dígito de la fecha. La cifra oficial de portada ahora tiene precedencia absoluta para alimentar `opening_balance`.
      - **Clasificación Automática de Gastos Personales a `IGNORE`**: Egresos de débito como `CONSUMO TARJETA DE DEBITO`, `USO DEL CANAL SMS`, `CONSUMO POS`, `PAGO DE SERVICIOS` y `RETIRO CAJERO` se clasifican automáticamente con sugerencia `IGNORE` ("Ignorar (gasto personal)"), evitando que se muestren erróneamente como `P2P sin orden` en la conciliación.
      - **Comisiones Banesco Pago Móvil con Concepto `MOVIL CCE` / `PAGO MOVIL CCE` y Cuadre de Saldos Negativos**: Detección de la comisión del 0.30% basada en la referencia idéntica y proporción exacta sobre la fila inmediata, soportando conceptos compactos truncados (`MOVIL CCE`). Soporte robusto de saldos negativos en formatos con signo inicial, final, paréntesis o `DB`, y validación matemática de transición que ratifica el sentido contable DEBIT/CREDIT reduciendo descuadres a 0.
      - **Tolerancia a Cortes Celulares Móviles (LTE)**: Ampliado el límite de reintentos consecutivos de red de 6 a 30 (60 segundos de gracia) en `previewBankStatement` de `api.ts`, traduciendo `Failed to fetch` a mensajes en español y evitando interrupciones ante saltos de antena móvil o bloqueo de pantalla.
    - **Verificación Post-Edición**:
      - `13/13 passed` en [`tests/unit/test_high_volume_reconciliation_and_banks.py`](file:///c:/p2p-bot-merchant/tests/unit/test_high_volume_reconciliation_and_banks.py), `38/38 passed` en el lote de importación y seguridad, `ruff check .` (0 errores de linting), `mypy src/` (82 archivos sin errores), `npx tsc --noEmit` en frontend (0 errores).
    - **ADR 078 — Perspectiva Unificada `Maker (Anuncio)` vs `Taker (Directo)` y Selector Filtrado de Órdenes en Conciliación ([`frontend/src/lib/perspective-context.tsx`](file:///c:/p2p-bot-merchant/frontend/src/lib/perspective-context.tsx), [`frontend/src/components/perspective-toggle.tsx`](file:///c:/p2p-bot-merchant/frontend/src/components/perspective-toggle.tsx), [`frontend/src/app/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/page.tsx), [`frontend/src/app/market/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/market/page.tsx), [`frontend/src/app/calculator/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/calculator/page.tsx), [`frontend/src/components/statement-import-modal.tsx`](file:///c:/p2p-bot-merchant/frontend/src/components/statement-import-modal.tsx))**:
      - Creado contexto global persistente `PerspectiveProvider` (por defecto `MAKER`) con interruptor accesible `Maker (Anuncio)` / `Taker (Directo)` en las cabeceras de **Matriz**, **Velas P2P** y **Calculadora**, eliminando la necesidad de invertir mentalmente las pestañas de Binance.
      - En modo `MAKER` (predeterminado): **Matriz** proyecta tasas Maker, competencia en compra (`sell_ads`) y competencia en venta (`buy_ads`); **Velas P2P** mapea `Tu Venta (Maker)` a la punta `buy` y `Tu Compra (Maker)` a la punta `sell` (incluyendo KPIs, VWAP de competencia, flujo de anuncios, profundidad Top 5/10/20 y tabla horaria por banco); **Calculadora** aplica automáticamente rol `MAKER` con tarifa VIP y sincroniza tasas y roles al alternar a `TAKER` (`0%` fee Binance) o recibir `&role=` por URL.
      - En `StatementImportModal` y `BankStatementImporter.preview_from_bytes`, se garantizó prioridad de órdenes conciliadas en `available_orders` (ventana ampliada a 5,000) y filtrado por fila según sentido (`DEBIT→BUY`, `CREDIT→SELL`), monto (`±0.5%`) y fecha (`±4d`).
    - **ADR 079 — Logos Vectoriales de Banca Venezolana, Rediseño Real de Calculadora P2P y VWAP con Tope `max_ves` ([`frontend/src/components/bank-logo.tsx`](file:///c:/p2p-bot-merchant/frontend/src/components/bank-logo.tsx), [`frontend/src/lib/p2p-calculator.ts`](file:///c:/p2p-bot-merchant/frontend/src/lib/p2p-calculator.ts), [`frontend/src/app/calculator/page.tsx`](file:///c:/p2p-bot-merchant/frontend/src/app/calculator/page.tsx), [`src/core/market_analytics.py`](file:///c:/p2p-bot-merchant/src/core/market_analytics.py))**:
      - Creado componente [`BankLogo`](file:///c:/p2p-bot-merchant/frontend/src/components/bank-logo.tsx) con isotipos SVG locales de 0 ms para bancos venezolanos (*Banesco, BDV, Mercantil, Pago Móvil, BBVA Provincial, BNC, Bancamiga, Banplus, Bancaribe, BFC, Tesoro, Activo, Plaza, BVC, R4, N58*) e integrado en **Matriz**, **Velas P2P** y **Calculadora**.
      - Corregido bug de tasa `0,00 -> 0,01` en `p2p-calculator.ts` (devuelve estado `INCOMPLETE` y `—` en UI sin cifras infladas; precarga referencia P2P real), valoración exacta de comisiones Binance en Bs (no promedio), tabla VIP móvil compacta sin corte ni salto de línea en `+X U`, eliminación de cálculo compuesto ficticio y equivalencia `$ BCV` en ganancia neta, e incorporación de ciclo **`USDT → Bs → USDT`** (Venta y Recompra), comisión bancaria ubicada exclusivamente en la compra/envío de Bs (0% al recibir Bs, con soporte manual de fraccionamiento en múltiples órdenes), calculador inverso de tasa objetivo (`computeTargetRateForMargin`), nombres visibles en escudos VIP, aviso de salto interbancario y semáforo triple (`RENTABLE / MUY JUSTO / EN PÉRDIDA`).
      - Mejorado `compute_vwap_for_ticket` en [`src/core/market_analytics.py`](file:///c:/p2p-bot-merchant/src/core/market_analytics.py#L341-L355) para respetar también `max_ves` (`maxSingleTransAmount`) de cada anuncio Binance al calcular anuncios necesarios y deslizamiento.
    - **Verificación Post-Edición**:
      - `111 passed` en 22 suites offline + `40 passed` en la verificación final (`11/11` TDD en [`tests/unit/test_high_volume_reconciliation_and_banks.py`](file:///c:/p2p-bot-merchant/tests/unit/test_high_volume_reconciliation_and_banks.py) incluyendo `flush_cache()` y aislamiento multi-tenant del job asíncrono, `18/18` en [`tests/unit/test_statement_importer.py`](file:///c:/p2p-bot-merchant/tests/unit/test_statement_importer.py)), validación real sobre extractos PDF rasterizados de Banesco (`486` filas, `27` comisiones, portada exacta) y Mercantil (`83` filas, `12` comisiones, hora VET exacta), `ruff check .` (`0` errores), `mypy src/` (`81` archivos sin errores), `tsc --noEmit` (`0` errores) y `next build` (`18/18` páginas).

    - **ADR 080 — Stack de Skills UI/Frontend/PostgreSQL 16, Fix Logos Bancarios en Producción, ESLint CI y Flujo Visual Laptop/Móvil (`ui-verify`)**:
      - Instaladas vía `npx skills add` en [`.agents/skills/`](file:///c:/p2p-bot-merchant/.agents/skills) y fijadas en [`skills-lock.json`](file:///c:/p2p-bot-merchant/skills-lock.json): `impeccable` (eliminado `scripts/` para anular el descargador de binario externo reportado por Snyk/Socket, usando únicamente referencias Markdown + Playwright/DevTools), `vercel-react-best-practices`, `vercel-composition-patterns`, `web-design-guidelines` y `supabase-postgres-best-practices` (orientado a PostgreSQL 16).
      - Documentados [`PRODUCT.md`](file:///c:/p2p-bot-merchant/PRODUCT.md) y [`DESIGN.md`](file:///c:/p2p-bot-merchant/DESIGN.md) (*Obsidian Deep* / *Slate Dimmed*, compatible con Stitch e Impeccable).
      - Creado workflow [`ui-verify.md`](file:///c:/p2p-bot-merchant/.agents/workflows/ui-verify.md) sin Mobbin y con pipeline visual **Laptop (`1366×768`) + Teléfono (`390×844`)** vía **Playwright MCP** + **Chrome DevTools (`a11y-debugging`, `debug-optimize-lcp`, `memory-leak-debugging`, `cookie-debugging`)**, junto con [`frontend/AGENTS.md`](file:///c:/p2p-bot-merchant/frontend/AGENTS.md) y actualización de [`.github/agents/frontend.md`](file:///c:/p2p-bot-merchant/.github/agents/frontend.md).
      - Corregido bug de logos bancarios en producción en [`docker/Dockerfile.frontend`](file:///c:/p2p-bot-merchant/docker/Dockerfile.frontend) (`COPY --from=builder /app/public ./public`), depurado [`bank-logo.tsx`](file:///c:/p2p-bot-merchant/frontend/src/components/bank-logo.tsx) retirando los SVGs viejos con fallback limpio `onError`, e integrado `<BankLogo>` en chips/tarjetas/badges de Matriz (`/`), Velas (`/market`), Contabilidad (`/accounting`), Órdenes (`/orders`) y Registro (`/register`).
      - Añadido ESLint real (`eslint` + `eslint-config-next` + [`frontend/.eslintrc.json`](file:///c:/p2p-bot-merchant/frontend/.eslintrc.json)) y `npm test` ([`frontend/tests/run-tests.mjs`](file:///c:/p2p-bot-merchant/frontend/tests/run-tests.mjs)) al CI ([`ci.yml`](file:///c:/p2p-bot-merchant/.github/workflows/ci.yml)), archivada `developing-with-streamlit` en [`.agents/archived-skills/`](file:///c:/p2p-bot-merchant/.agents/archived-skills) y alineado `name: security-review` en [`security-review/SKILL.md`](file:///c:/p2p-bot-merchant/.agents/skills/security-review/SKILL.md).

---

## 🎯 Guía Operativa Actual

1. **Frontend Institucional "P2P Merchant OS" (Next.js 14)**:
   - Desarrollo: `cd frontend && npm run dev` (abre en `http://localhost:3000`).
   - Verificación de tipos: `node frontend/node_modules/typescript/bin/tsc -p frontend/tsconfig.json --noEmit`.
2. **API REST y WebSockets (FastAPI)**:
   - Iniciar API: `python -m uvicorn src.api.main:app --host 127.0.0.1 --port 8000 --reload` o `make api` (Swagger docs en `http://localhost:8000/docs` cuando `ENVIRONMENT != "production"`).
   - *(Nota: Los endpoints `SPEC-023` `/api/v1/macro/*` figuran aún pendientes en especificación `0/26`, no implementados en `src/api/routes/`.)*
3. **Dashboard Streamlit (Legacy)**: `streamlit run src/reporting/dashboard/app.py` o `make dashboard`.
4. **Motor en Terminal (Opcional)**: `python -m src.main` o `make run`.
5. **Suite de Pruebas Automatizadas**: `pytest` (**403+ tests unit/e2e/integration offline** + **6 suites `TestClient`** en Linux/fuera del sandbox Windows).
6. **Calidad y Verificación**:
   - `python -m mypy src/ tests/ scripts/` (0 errores en 142 archivos fuente).
   - `python -m ruff check .` (0 errores de linting).
   - `node frontend/node_modules/typescript/bin/tsc -p frontend/tsconfig.json --noEmit` (0 errores TypeScript).
7. **Comandos de Telegram (Bot Interactivo)**:
   - `/prediccion` (alias `/macro`, `/tendencia`): Consulta la última predicción auditada de mercado USDT/VES.
8. **Entradas Bancarias Estilo Pago Móvil (`,00` sin spinners) y Localización Total en Español**:
   - Componente [`frontend/src/components/bank-amount-input.tsx`](file:///c:/p2p-bot-merchant/frontend/src/components/bank-amount-input.tsx) con desplazamiento automático de centavos de derecha a izquierda (`0,00` → `0,05` → `0,50` → `5,00`) y ocultación global de flechas `spin` en CSS ([`frontend/src/app/globals.css`](file:///c:/p2p-bot-merchant/frontend/src/app/globals.css) y [`src/reporting/dashboard/theme.py`](file:///c:/p2p-bot-merchant/src/reporting/dashboard/theme.py)).
   - Traducción integral al español de todas las etiquetas, insignias de rol (`ADMINISTRADOR`, `COMERCIANTE`, `INVITADO`), estados de órdenes (`COMPLETADA`, `CANCELADA`, `PENDIENTE`), estados de comprobantes (`CONCILIADO`, `SIN CONCILIAR`, `VERIFICADO`) y términos financieros en todas las vistas de Next.js.

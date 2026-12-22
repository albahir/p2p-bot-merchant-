# Plan Integral — Bot de Pagos Multi-Banco Conectado por API al Sistema Contable (`p2p-bot-merchant`)

> **Estado:** Solo planificado / guardado para implementación futura (NO implementado todavía).

Aquí tienes el plan integral de arquitectura, capas, requerimientos y planificación detallada por fases, diseñado específicamente para un bot de pagos P2P multi-banco con auditoría previa, catalogación de errores, pruebas de volumen y paso a producción con altos estándares de seguridad y confianza.

---

# 1. Arquitectura y Patrones de Programación Recomendados

Para garantizar que el sistema sea auditable, seguro, mantenible y fácil de certificar antes de mover dinero real, la mejor combinación es:

### Arquitectura Principal: **Hexagonal (Ports & Adapters) + Clean Architecture**
*   **Por qué:** El núcleo del negocio (órdenes P2P, validación de montos, reglas antifraude, máquina de estados) no debe depender de si el banco es Banesco, Mercantil o Provincial, ni de si se usa API bancaria o flujo supervisado. Así puedes probar el núcleo con mocks y auditar cada banco como un adaptador aislado.

```text
┌─────────────────────────────────────────────────────────────┐
│                     Capa de Presentación                    │
│   Dashboard Web (FastAPI) + Bot Telegram (HITL / Alertas)   │
└──────────────────────────────┬──────────────────────────────┘
                               │
┌──────────────────────────────▼──────────────────────────────┐
│                 Capa de Aplicación / Casos de Uso           │
│  Orquestador de Órdenes, Auditoría, Generador PDF, Colas    │
└──────────────────────────────┬──────────────────────────────┘
                               │
┌──────────────────────────────▼──────────────────────────────┐
│                     Núcleo de Dominio                       │
│  Entidades: OrdenP2P, Pago, ErrorCatalogado, ReglaReaccion  │
│  Máquina de Estados + Motor de Reglas + Validadores Pydantic│
└───────────────┬──────────────────────────────┬──────────────┘
                │ Puertos (Interfaces)         │
┌───────────────▼──────────────┐ ┌─────────────▼──────────────┐
│  Adaptador Binance P2P       │ │  Adaptadores Bancarios     │
│  (API Oficial C2C / WS)      │ │  (Banesco, Mercantil, BDV) │
└──────────────────────────────┴─┴────────────────────────────┘
```

### Patrones de Diseño Clave
1.  **State Machine (FSM):** `python-statemachine` o `transitions`. Impide pasar a “Pagado” sin haber pasado por validación de datos, cálculo exacto, captura y verificación bancaria.
2.  **Strategy + Adapter Pattern:** Una interfaz `BankAdapter` implementada por cada banco (`BanescoAdapter`, `MercantilAdapter`, `PagoMovilAdapter`). Permite auditar bancos por separado.
3.  **Chain of Responsibility + Rule Engine:** Para validar datos de Binance/chat y para evaluar el catálogo de errores bancarios (coincidencia por regex/selector -> severidad -> acción).
4.  **Repository Pattern + Unit of Work:** Abstrae SQLite/PostgreSQL. En pruebas usas SQLite en memoria; en producción PostgreSQL.
5.  **Idempotency Key + Event Sourcing (Audit Log inmutable):** Cada intento, captura y cambio de estado guarda un hash SHA-256 y timestamp. Vital para disputas y confianza del usuario.
6.  **Circuit Breaker + Token Bucket:** Evita bloqueos por antifraude bancario y controla concurrencia.
7.  **Human-in-the-Loop (HITL):** Patrón de pausa obligatoria para clave dinámica, datos ambiguos de chat o errores críticos.

---

# 2. Plan por Capas y Fases de Ejecución

## Fase 0 / Capa 0: Fundaciones, Seguridad y Entorno Aislado
**Objetivo:** Preparar el proyecto, secretos, cifrado, base de datos y entorno Dry-Run sin riesgo financiero.

*   **Lenguaje:** Python 3.12+ (asyncio).
*   **Librerías:** `pydantic-settings`, `python-dotenv`, `cryptography` (AES-256-GCM), `SQLAlchemy 2.0`, `Alembic`, `structlog`.
*   **Tareas:**
    *   Estructura de carpetas hexagonal (`domain/`, `application/`, `infrastructure/adapters/banks/`, `infrastructure/adapters/binance/`, `tests/`).
    *   Gestión de secretos fuera del código (cifrado AES-256-GCM en reposo, sin secretos en logs ni UI).
    *   Definir esquema de BD: `ordenes_binance`, `intentos_pago`, `catalogo_errores_bancarios`, `evidencias_auditoria`, `contrapartes`, `plantillas_comprobante`.
    *   Modo global `EXECUTION_MODE = AUDIT | SIMULATION | PRODUCTION` donde `AUDIT` nunca confirma transferencia.

## Fase 1 / Capa 1: Auditoría Bancaria y Catalogación de Errores (Dry-Run / Fault Injection)
**Objetivo:** Descubrir y catalogar todos los errores posibles de cada banco usando datos alterados, sin ejecutar pagos reales (o deteniéndose antes del submit final / usando saldo 0).

*   **Lenguaje/Librerías:** `playwright` (async), `tenacity` (reintentos controlados), `pytest`, `pytest-asyncio`, `Jinja2` (reportes de auditoría).
*   **Técnicas:**
    *   **Intercepción de red (`page.route`):** Bloquear o simular respuestas del endpoint final de transferencia durante la auditoría para observar validaciones del frontend y backend sin mover dinero.
    *   **Matriz de Inyección de Fallos:**
        *   Monto con un `0` extra, monto negativo, monto con decimales excesivos, monto en Bs vs USDT desfasado.
        *   Cédula buena + Cuenta mala; Cuenta buena + Cédula mala; titular distinto.
        *   Cuenta de otro banco en campo Banesco; tipo de cuenta Ahorro vs Corriente.
        *   Campos vacíos, caracteres especiales, inyección XSS/SQL en “Concepto”.
        *   Sesión expirada, clave dinámica vencida/incorrecta, múltiples intentos fallidos (con límite estricto Fail-Closed para no bloquear cuenta real).
    *   **Captura Forense:** Por cada caso, guardar `screenshot`, HTML del modal (`page.content()`), URL, timestamp VET, texto exacto del error y código de red.
*   **Entregable:** Tabla `catalogo_errores_bancarios` poblada con regex/selectores y acciones recomendadas (`ABORTAR`, `SOLICITAR_ACLARACION`, `ESCALAR_HUMANO`, `REINTENTAR_FORMULARIO`).

## Fase 2 / Capa 2: Ingesta Binance P2P (API Oficial) y Normalización de Datos
**Objetivo:** Obtener órdenes vía **API oficial de Binance C2C** (con firma Ed25519 y control de `x-mbx-used-weight` < 5.000, nunca RPA sobre Binance) y normalizar datos bancarios estructurados o enviados por chat/HITL.

*   **Lenguaje/Librerías:** `httpx`, `BinanceP2PClient`, `pydantic`, `regex`, `phonenumbers`, `rapidfuzz` (fuzzy matching de nombres), reutilizando `src/reporting/normalizers.py`.
*   **Tareas:**
    *   Polling por API oficial de órdenes P2P activas del comerciante (`listOrders` / `getUserOrderDetail` con permisos C2C Merchant API o fallback HITL por Telegram).
    *   Extractor de datos desde `paymentMethods` estructurados (`payMethods` / `fields`) y desde chat (`retrieveChatMessages` si está habilitado en Merchant API, o entrada HITL por Telegram).
    *   Normalizador: unificar “Banesco / Banesco Banco Universal / 0134”, “V-12.345.678 / 12345678”, teléfonos `0412... / +58412...`.
    *   Puntuación de confianza (`confidence_score`):
        *   Alta: datos en método de pago estructurado y coinciden nombre KYC.
        *   Media: formato claro con `rapidfuzz` por encima del umbral.
        *   Baja: datos ambiguos, emojis, “mi cuenta de siempre”, datos incompletos -> disparar confirmación HITL en Telegram.

## Fase 3 / Capa 3: Motor de Pagos Controlado + Comprobantes + Conciliación API
**Objetivo:** Ejecutar transferencias controladas (priorizando APIs bancarias/Open Banking donde existan), capturar evidencia real, generar PDF estilo factura y reportar en tiempo real al Sistema Contable vía API.

*   **Lenguaje/Librerías:** `playwright`, `Jinja2`, `WeasyPrint` o `Playwright PDF`, `SQLAlchemy`, `qrcode` / `hashlib` (sellado SHA-256).
*   **Tareas:**
    *   Manejo de sesión segura y pausa HITL obligatoria para **Clave Dinámica / OTP** vía bot de Telegram (`aiogram` / `python-telegram-bot`) con timeout corto.
    *   Doble check pre-submit con `decimal.Decimal` (monto exacto, cuenta, cédula, titular).
    *   Verificación post-pago: leer número de referencia, estado “Operación Exitosa” y validar en movimientos/saldo antes de dar por pagado.
    *   Generador de PDF: plantilla HTML con Jinja2 (datos de la orden Binance + captura real del banco + referencia + hora VET + hash SHA-256).
    *   Confirmar orden en Binance por API oficial (`markOrderAsPaid` en Merchant API o notificación HITL) con idempotencia estricta.
    *   **Reporte inmediato al Sistema Contable (`POST /api/accounting/vouchers/ingest-payment`)** con token scoped del usuario.

## Fase 4 / Capa 4: Pruebas de Volumen, Concurrencia y Gestión Multi-usuario (Staging)
**Objetivo:** Validar soporte de múltiples órdenes simultáneas, colas por cuenta bancaria y aislamiento en el VPS dedicado de cada comerciante.

*   **Lenguaje/Librerías:** `Redis` (locks distribuidos, colas), `ARQ` / `Celery`, `Locust` o `k6`, `PostgreSQL`, `Prometheus` + `Grafana`.
*   **Técnicas:**
    *   **Cola serializada por cuenta bancaria:** Un solo flujo activo por cuenta bancaria para evitar colisiones de sesión y límites antifraude.
    *   **Locks distribuidos (Redis):** Clave única `order_id + intent_id` para garantizar **0 pagos duplicados**.
    *   **Rate Limiter + Circuit Breaker:** Limitar transferencias por minuto/hora y activar Fail-Closed ante errores repetidos.
    *   **Aislamiento en VPS del usuario:** Cada comerciante opera su propio VPS pago; el servidor contable central nunca almacena sesiones ni credenciales bancarias.

## Fase 5 / Capa 5: Producción, Observabilidad, Seguridad y Confianza
**Objetivo:** Operación 24/7 con supervisión, alertas, respaldo y conciliación automática diaria.

*   **Tareas:**
    *   Despliegue Docker con recursos acotados y **Kill Switch** inmediato desde Dashboard y Telegram.
    *   Alertas en Telegram (<10s) ante: error crítico, clave dinámica requerida, discrepancia de titular, tasa de fallos alta o bloqueo preventivo.
    *   Respaldo cifrado de BD y evidencias PDF.
    *   Conciliación diaria automática contra el extracto bancario mensual (`DUPLICATE_EXISTING` detecta pagos ya reportados por el bot sin duplicar asientos ni comisiones `5.2.01`).

---

# 3. Adaptaciones Obligatorias para Integrar con el Sistema Contable (`p2p-bot-merchant`)

1. **Aislamiento Zero-Trust (VPS del usuario vs Servidor Contable)**:
   * El bot de pagos corre en el **VPS dedicado del usuario** (donde residen sus sesiones bancarias locales). El servidor contable central **nunca** almacena credenciales bancarias ni cookies de bancos.
   * El VPS se autentica contra la API contable mediante un **API Token con permisos mínimos** (*scoped* al `user_id`, sin acceso directo a PostgreSQL ni secretos maestros).

2. **Contrato API de Conciliación en Tiempo Real (`POST /api/accounting/vouchers/ingest-payment`)**:
   * Cada pago confirmado envía:
     `order_number`, `bank_name`, `destination_bank`, `reference_number`, `amount_ves`, `bank_fee_ves`, `payment_method`, `voucher_date_utc`, `sender_id`, `sender_name`, `evidence_sha256`.
   * El sistema contable crea/concilia el `BankVoucher` (`verification_status="MATCHED"`), asienta la comisión bancaria (`5.2.01`) en fecha VET (`UTC-4`) y aplica idempotencia por `(user_id, bank_name, reference_number)` + `order_number`.
   * Al cargar el extracto PDF de fin de mes, `BankStatementImporter` marca esos movimientos automáticamente como `DUPLICATE_EXISTING` y evita doble contabilización.

3. **Cumplimiento `AGENTS.md` (Constitución del Repo)**:
   * **Binance 100% API oficial:** Cero RPA o scraping de sesiones web sobre Binance; gestionar habilitación de **Binance C2C Merchant API** o usar fallback HITL por Telegram.
   * **Bancos sin evasión:** Priorizar Open Banking / APIs empresariales donde existan; en banca web, no usar técnicas de evasión de fingerprinting ni automatizar CAPTCHAs/OTPs (pausar siempre en HITL).
   * **Comportamiento Fail-Closed:** Ante cualquier ambigüedad, error no catalogado o timeout de clave dinámica, detener la operación y alertar al operador humano.

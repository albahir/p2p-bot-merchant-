# SPEC-003: Motor de Posicionamiento Algorítmico P2P (14 Capas)

> **Estado:** ⏸️ **PAUSADO POR ESPECIFICACIÓN DEL USUARIO** (ver `AGENTS.md` — no implementar ni activar en producción hasta finalizar el núcleo contable/fiscal).
> **Documento base de investigación:** [`research_bot_posicionamiento.md`](file:///c:/p2p-bot-merchant/.specify/specs/003-algorithmic-positioning/research_bot_posicionamiento.md)

---

## 1. Propósito y Alcance
Motor configurable de **solo posicionamiento** para anuncios Binance P2P (`BUY` y `SELL` como mercados independientes y asimétricos), diseñado para maximizar **margen neto real** y rotación sin acaparar el mercado ni entrar en guerras de precios destructivas.

---

## 2. Arquitectura Conceptual de 14 Capas (4 Bloques)

| Bloque | Capas | Función Principal |
| :--- | :---: | :--- |
| **Decisión de precio** | 1, 2, 3 | Contra quién compito, qué precio pongo, cuál es mi piso rentable |
| **Estrategia competitiva** | 4, 5, 6 | Perfilar oponente (bot sniper vs ballena), táctica defensiva, salud del anuncio |
| **Operación y supervivencia** | 7, 8, 10, 11 | Trackeo de capacidad (anti-order-camping), circuit breaker, stale-feed check, idempotencia de escritura |
| **Higiene y camuflaje** | 9, 12, 13, 14 | Seguridad API/IP/AES-256-GCM, flotante por canal, trazabilidad estructurada, jitter y deadband |

### Resumen por Capa
1. **Capa 1 — Filtrado de Competidores:** Volumen mínimo disponible, rangos solapados, métodos de pago coincidentes, blocklist manual y volumen relativo.
2. **Capa 2 — Motor de Fijación de Precios:** Posición relativa objetivo (ej. Top 3 en lugar de #1 ciego), bandas Min/Max independientes para `BUY` y `SELL`, dominance price con offset, Spot sync y umbral mínimo de movimiento.
3. **Capa 3 — Rentabilidad Neta ("Piso Duro"):** Costo de adquisición real + comisión maker + red prorrateada + colchón cambiario + margen neto mínimo configurable. *(Integración futura directa con el costo base PEPS del motor contable).*
4. **Capa 4 — Detección de Agresores:** Latencia de reacción (milisegundos = bot sniper), frecuencia de undercut y capacidad de absorción (ballena).
5. **Capa 5 — Reacciones Estratégicas:** No perseguir al bot sniper por debajo del margen; modo supervivencia / piso duro frente a ballenas.
6. **Capa 6 — Salud del Anuncio y Ranking:** Ponderación de tasa de completado/tiempo de respuesta y **Auto-Break** (< 1h para evitar deshabilitación nocturna).
7. **Capa 7 — Trackeo de Capacidad (Anti-Order-Camping):** Lectura de slots ocupados separada del precio; congelar reprecio durante capacity squeeze y reanudar al liberar slots.
8. **Capa 8 — Circuit Breaker y Rate Limits:** Pausa global `300s` ante saturación, cooldown `300s` por anuncio, polling agregado `3000ms` y debounce `1500ms`.
9. **Capa 9 — Seguridad de Credenciales (`AGENTS.md`):** API Key estrictamente *Reading + P2P Trading* (sin retiros), IP Allowlist obligatoria, cifrado AES-256-GCM, **100% API oficial de Binance** (cero RPA/cookies) y monitoreo de `x-mbx-used-weight` < `5000`.
10. **Capa 10 — Integridad de Datos (Stale-Feed):** Timestamp Age Check (`< 3000ms`) y Circuit Breaker por feed obsoleto o libro incompleto.
11. **Capa 11 — Idempotencia de Escritura (`PUT`):** ID determinista `(adId, price, timestamp)` + confirmación de lectura post-escritura antes de recalcular.
12. **Capa 12 — Conciencia de Capital por Canal:** Topes por método de pago (float disponible / Rail Risk en bps) y volumen máximo publicable real.
13. **Capa 13 — Observabilidad y Auditoría:** Log estructurado por ciclo (precio calculado, precio aplicado, motivo exacto de bloqueo o cambio).
14. **Capa 14 — Cadencia Orgánica:** Jitter (`±500ms`) y deadband de histéresis (`3–5 bps`) para evitar *write amplification* innecesaria.

---

## 3. Reglas de Alineación con `p2p-bot-merchant`
- **Sin RPA en Binance:** Toda lectura de órdenes propias y actualización de anuncios (`POST /sapi/v1/c2c/ads/update` / Merchant Ads API) se ejecuta exclusivamente vía API oficial firmada (Ed25519).
- **Lectura del Order Book:** Reutiliza `BinanceP2PClient.get_order_book` con rotación de proxies (`P2P_BAPI_PROXY_URLS`).
- **Fail-Closed:** Ante feed obsoleto (`> 3000ms`), `x-mbx-used-weight >= 5000`, error 5xx o caída por debajo del piso PEPS, detener escrituras y mantener último precio seguro o pausar.

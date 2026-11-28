# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

- **Operador P2P / Comerciante Maker (principal):** Publica anuncios de compra y venta USDT/VES en Binance P2P buscando rentabilidad neta tras comisiones VIP de Binance y comisiones bancarias venezolanas.
- **Operador Taker:** Ejecuta operaciones directas contra anuncios publicados del libro P2P (`0%` comisión Binance, asumiendo spread de mercado).
- **Administrador (`ADMIN`):** Controla la pausa/reanudación Fail-Closed del bot, credenciales cifradas (AES-256-GCM), operadores RBAC y cierres fiscales mensuales.
- **Contador / Auditor Fiscal (SENIAT):** Revisa asientos en partida doble, conciliación bancaria OCR/PDF, libro de órdenes y reportes Excel/PDF/Google Sheets en hora VET (`UTC-4`).

## Product Purpose

**Comerciante P2P (P2P Merchant OS)** es un sistema automatizado de trading P2P, analítica de mercado en tiempo real, conciliación bancaria multi-banco y gestión contable/tributaria para operadores de criptoactivos (`USDT/VES`) en Venezuela.

Su propósito es eliminar cálculos manuales propensos a error, proteger la liquidez del operador mediante arquitectura **Fail-Closed**, cruzar las órdenes reales de Binance P2P con extractos bancarios en bolívares y generar cierres fiscales trazables bajo normativa venezolana.

## Positioning

A diferencia de calculadoras genéricas o paneles de trading tradicionales, combina datos reales muestreados del libro P2P por banco y ticket (`250K`, `1M`, `5M` Bs.), modelado fiel de costos de la banca venezolana (`0,30%` Pago Móvil solo al enviar bolívares, niveles VIP Maker Binance sobre tarifa base `0,25%` VES) y conciliación contable cripto-fiat con tasa oficial BCV y cadena de auditoría SHA-256.

## Operating Context

- **Rutas operativas principales:** Matriz de Spreads (`/`), Calculadora de Ciclos P2P (`/calculator`), Velas P2P TradingView (`/market`), Órdenes y Ganancia Real (`/orders`), Contabilidad y Cierre de Caja (`/accounting`), Google Sheets (`/sheets`) y Configuración (`/settings`).
- **Contexto monetario y horario:** Moneda operativa `USDT` y moneda legal/bancaria `VES` (bolívares), valoración de referencia oficial `BCV` (`bcv.org.ve`), huso horario obligatorio **VET (`UTC-4`)**.
- **Bancos soportados en matriz y conciliación:** `Banesco`, `Banco de Venezuela (BDV)`, `Mercantil`, `BBVA Provincial`, `BNC`, `Bancamiga`, `Bancaribe`, `Banplus`, `Banco del Tesoro` y `Pago Móvil`.
- **Modos de operación:** Perspectiva global `MAKER (Anuncio)` / `TAKER (Directo)` y tema de escritorio nocturno/diurno (`Oscuro Obsidian Deep` / `Atenuado Slate Dimmed`).

## Capabilities and Constraints

- **Cero datos inventados ni fallbacks silenciosos:** Si falta una tasa, banco o serie de mercado, se muestra un estado vacío/incompleto explícito (`—`), nunca un valor ficticio ni `0,01`.
- **Seguridad Fail-Closed y Cero Secretos:** API Keys cifradas AES-256-GCM de solo escritura en UI; prohibido exponer claves, tokens o JWT en logs, URLs o interfaz; monitoreo estricto de `x-mbx-used-weight` (`<= 5.000/6.000`).
- **Reglas P2P y bancarias reales:** Tarifa base Maker VES `0,25%` con descuentos VIP (`Estándar 0%`, `Bronce -20%`, `Plata -30%`, `Oro -50%`), Taker `0%`; comisión Pago Móvil/Interbancaria `0,30%` aplicable únicamente en rutas de envío de bolívares (`BUY`), nunca al recibir (`SELL`).
- **Integridad fiscal Venezuela:** Exclusión por defecto de órdenes `CANCELLED`, método `FIFO` o `Costo Promedio (AVG)`, trazabilidad criptográfica SHA-256 en asientos y cumplimiento LISLR / BA VEN-NIF N° 12 / Decreto `4.972` IGTF (`0%` VES) / Providencia `SNAT/2026/00099`.

## Brand Commitments

- **Idioma e identidad:** Español profesional venezolano (`Comerciante P2P`), terminología real de Binance P2P y banca local.
- **Alta densidad operativa:** Interfaz sobria de mesa de dinero institucional; cero tarjetas decorativas redundantes ni métricas ficticias.

## Product Principles

1. **Precisión numérica antes que adorno:** Toda cifra monetaria usa alineación tabular (`tabular-nums`) y distingue explícitamente `USDT`, `Bs.` y referencia `BCV`.
2. **Estado explícito ante fallos (Fail-Closed):** Errores de API, tasas ausentes o sesiones expiradas detienen la acción y muestran el diagnóstico claro al operador.
3. **Resguardar el capital operativo:** La operación se diseña para proteger inventario en `USDT`, advertir márgenes negativos/ajustados (`PÉRDIDA` / `MUY JUSTO` / `RENTABLE`) y evitar fricciones bancarias ocultas.
4. **Cero fricción móvil y de escritorio:** Tablas densas, filtros y botones críticos deben operar sin desbordamiento horizontal ni recorte de columnas desde `390px` hasta escritorio.

# Reglas de Frontend — `frontend/` (P2P Merchant OS)

Toda modificación bajo `frontend/` debe cumplir estas reglas además de [`../AGENTS.md`](../AGENTS.md) y [`../.specify/memory/constitution.md`](../.specify/memory/constitution.md).

## 1. Autoridad de Diseño y Stack
- **Sistema Visual Canónico:** [`../DESIGN.md`](../DESIGN.md) (*Obsidian Deep* `#0a0e13` / *Slate Dimmed* `#131922`) y [`../PRODUCT.md`](../PRODUCT.md).
- **Stack:** Next.js 14 App Router + React 18 + Tailwind CSS 3.4 + `lightweight-charts` + fuentes locales `@fontsource-variable/inter` y `@fontsource-variable/jetbrains-mono` + logos locales en `public/banks/`.
- **Skills Aplicables:** `impeccable`, `vercel-react-best-practices`, `vercel-composition-patterns`, `web-design-guidelines` y `modern-web-guidance`.

## 2. Seguridad en Skills y en Runtime UI
- **Solo Markdown de `impeccable` (sin binarios):** no reintroducir ni ejecutar descargadores binarios bajo `.agents/skills/impeccable/`; lee `PRODUCT.md`, `DESIGN.md` y `.agents/skills/impeccable/reference/*.md` directamente.
- **Cero Secretos en Cliente:** jamás renderizar API Keys, secretos ni tokens en DOM, console logs o query params (`?token=...`); las descargas autenticadas usan `Authorization: Bearer` + `Blob`.
- **Limpieza Multi-Usuario:** al cerrar sesión o cambiar de operador se limpia todo el estado sensible en caché/almacenamiento local.

## 3. Invariantes de UI Financiera P2P Venezuela
- **Alineación Numérica:** toda cifra de precio, tasa BCV, monto USDT/VES, spread y peso API debe usar `.tabular-nums` / `.font-mono` (`JetBrains Mono`) y distinguir explícitamente su unidad (`USDT`, `Bs.`, `%`).
- **Cero Datos Inventados:** nunca rellenar tasas faltantes o en `0` con valores implícitos (`0.01`); mostrar estado explícito `—` o `INCOMPLETE`.
- **Imágenes y Activos Estáticos:** `docker/Dockerfile.frontend` debe preservar `COPY --from=builder /app/public ./public`, y `BankLogo` siempre debe contemplar `onError` hacia monograma limpio sin mostrar imágenes rotas.
- **Realidad Bancaria y Binance P2P:**
  - Tarifa base Maker VES `0,25%` con descuentos VIP (`Estándar 0%`, `Bronce -20%`, `Plata -30%`, `Oro -50%`); Taker `0%`.
  - Comisión Pago Móvil / interbancaria `0,30%` aplica únicamente cuando el operador **envía** bolívares (`BUY`), nunca al recibir (`SELL`).
  - Fechas y filtros operativos mostrados en hora **VET (`UTC-4`)**.

## 4. Calidad y Verificación Obligatoria
- Antes de cerrar cualquier cambio en `frontend/`, seguir [`.agents/workflows/ui-verify.md`](../.agents/workflows/ui-verify.md):
  1. `npx tsc --noEmit`, `npm run lint` y `npm test` (y `npm run build` si cambian rutas, layouts o activos públicos).
  2. Verificación en navegador real con capturas en **Laptop (`1366×768`)** y **Teléfono (`390×844`)** vía **Playwright MCP** (cero overflow horizontal, cero `<img>` rotas, consola/red limpias) + auditoría **Chrome DevTools (`a11y-debugging`, contraste `dark`/`dim`)**.

# Workflow: Diseño UI y Verificación Visual Multi-Viewport (`ui-verify`)

Flujo obligatorio para crear, rediseñar o auditar pantallas en `frontend/` (**P2P Merchant OS**).

## 0. Seguridad Operativa
- **Solo Markdown de `impeccable` (sin binarios):** la carpeta `scripts/` del paquete fue eliminada para evitar descargas de binarios externos. Lee directamente [`PRODUCT.md`](../../PRODUCT.md), [`DESIGN.md`](../../DESIGN.md) y los playbooks Markdown en `.agents/skills/impeccable/reference/`.
- **Cero secretos:** nunca expongas JWTs, API Keys ni tokens en URLs, capturas, DOM o logs del navegador.

## 1. Diseño e Ingeniería Frontend
Activa y combina las guías según la tarea:
- **`impeccable`** (modo **Operate**, nunca *AI slop*): lee `.agents/skills/impeccable/reference/operate.md` y `craft-floor.md`; usa los playbooks según necesidad (`audit`, `distill` para quitar tarjetas anidadas, `normalize`, `clarify`, `extract`, `harden`, `polish`).
- **`vercel-react-best-practices`** y **`vercel-composition-patterns`**: elimina waterfalls async, controla el bundle y evita re-renders en `TradingCandlesChart`, `useWebSocket` y tablas extensas de `/orders` y `/accounting`.
- **`modern-web-guidance`** y **`web-design-guidelines`**: HTML semántico, `:user-invalid`/`:user-valid`, `content-visibility`, accesibilidad y estándares web vigentes.
- **Imágenes locales de bancos (`BankLogo`):** todo logo bajo `frontend/public/banks/*.png` debe copiarse en producción (`docker/Dockerfile.frontend` -> `/app/public`) y renderizarse con fallback ante `onError`, sin dejar iconos rotos ni `BANESCO`/`BDV` SVG antiguos.

## 2. Verificación Estática y Tests Unitarios
Ejecuta en `frontend/`:
```powershell
npx tsc --noEmit
npm run lint
npm test
npm run build   # obligatorio si cambian rutas, layouts, assets públicos o imports dinámicos
```

## 3. Capturas y Evaluación en Navegador Real (Laptop + Teléfono)
Levanta la app local (por ejemplo `npm run dev` o `npm run start` tras `npm run build`, recordando en Windows sondear servidores locales desde un entorno alcanzable o fuera de sandbox si corresponde) y evalúa con **Playwright MCP** + **Chrome DevTools (`chrome-devtools-plugin`) / subagente `browser`**:

### A. Verificación Multi-Viewport con Capturas Inspectables (Playwright MCP)
Evalúa cada ruta afectada en **Laptop (`1366×768`)** y **Teléfono (`390×844`)** (y `768×1024` tablet cuando haya grillas intermedias):
1. `browser_resize` a `1366 × 768` → `browser_navigate` / espera de carga → `browser_take_screenshot` (guardar PNG en la carpeta de artefactos/scratch de la sesión para comparativa antes/después).
2. `browser_resize` a `390 × 844` → `browser_take_screenshot` → inspeccionar ambas capturas con `read_file` para juzgar visualmente densidad, alineación, contraste e integridad de logos bancarios.
3. En ambos viewports ejecutar `browser_evaluate` verificando:
   - `document.documentElement.scrollWidth <= window.innerWidth` (**cero overflow horizontal**).
   - `Array.from(document.images).filter(i => !i.complete || i.naturalWidth === 0)` **vacío** (**cero imágenes rotas**, incluidos `/banks/*.png`).
4. Verificar `browser_console_messages` (cero errores JS/React/hydration) y `browser_network_requests` (cero 4xx/5xx en assets/APIs esperadas), probando además `Maker / Taker`, tema `Oscuro / Atenuado` y `BankAmountInput`.

### B. Chrome DevTools (`chrome-devtools-plugin`) + Subagente `browser` — A11y, LCP y Sesión
1. **`a11y-debugging`**: árbol de accesibilidad, jerarquía de encabezados, contraste WCAG en `dark` y `dim`, navegación con `Tab` / modales y tamaño táctil en móvil.
2. **`debug-optimize-lcp` y `memory-leak-debugging`**: en rutas con gráficos (`lightweight-charts` en `/market`), tablas largas o WebSockets.
3. **`cookie-debugging`**: cuando la tarea afecte `/login`, `/register`, `/settings` o cierre de sesión multi-usuario.

## 4. Auditorías Obligatorias de Constitución
- Si el cambio afecta cálculos fiscales, tasas BCV, inventario o exportes: ejecutar **`venezuela-tax-cpa`**.
- Si afecta auth, tokens, endpoints o dependencias: ejecutar **`security-review`**.

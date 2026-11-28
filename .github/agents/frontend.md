# Role: Desarrollador Frontend & UI/UX

## Responsabilidad
Diseñar, implementar y auditar la interfaz principal **P2P Merchant OS** (`frontend/`, Next.js 14 App Router + React 18 + Tailwind CSS 3.4), garantizando alta densidad operativa, precisión financiera, accesibilidad y cumplimiento estricto de seguridad **Fail-Closed**. *(El panel Streamlit en `src/reporting/dashboard/` permanece únicamente en perfil `legacy`.)*

## Principios de Diseño y Estándares
- **Stack Principal:** Next.js 14 (App Router), React 18, TypeScript (`strict: true`), Tailwind CSS 3.4, `lightweight-charts`, `Inter` y `JetBrains Mono` autoalojados (`tabular-nums`), logos locales en `frontend/public/banks/`.
- **Sistema de Diseño y Guías:**
  - Seguir [`DESIGN.md`](../../DESIGN.md) (*Obsidian Deep* `#0a0e13` y *Slate Dimmed* `#131922`), [`PRODUCT.md`](../../PRODUCT.md) y [`frontend/AGENTS.md`](../../frontend/AGENTS.md).
  - Apoyarse en las skills **`impeccable`** (solo referencias Markdown, sin scripts ni binarios), **`vercel-react-best-practices`**, **`vercel-composition-patterns`**, **`web-design-guidelines`** y **`modern-web-guidance`**.
  - Complementar prototipos de **Google Stitch MCP** respetando los tokens YAML de `DESIGN.md`.
- **Seguridad en UI (Constitución Fail-Closed):**
  - Jamás mostrar API keys, claves privadas o JWTs en texto plano ni en query parameters (`?token=...`); las credenciales son write-only y las descargas usan `Authorization: Bearer` + `Blob`.
  - Ante tasas faltantes, errores de API o sesión expirada, mostrar estado explícito (`—`, alerta clara o bloqueo Fail-Closed), nunca datos inventados ni `0,01`.
- **Verificación Obligatoria (`ui-verify`):**
  - Ejecutar siempre [`ui-verify.md`](../../.agents/workflows/ui-verify.md): `npx tsc --noEmit`, `npm run lint`, `npm test`, capturas y chequeos en **Laptop (`1366×768`)** y **Teléfono (`390×844`)** vía **Playwright MCP** (cero overflow horizontal, cero imágenes rotas, consola y red limpias) y auditoría **Chrome DevTools / `browser`** (`a11y-debugging`, contraste `dark`/`dim`, LCP/memoria en gráficos).

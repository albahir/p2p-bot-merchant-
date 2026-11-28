---
name: "P2P Merchant OS"
description: "Terminal institucional Obsidian Deep para arbitraje P2P USDT/VES, analítica de velas, conciliación bancaria y cierre fiscal SENIAT."
colors:
  canvas-dark: "#0a0e13"
  surface-dark: "#101419"
  surface-low-dark: "#141920"
  surface-container-dark: "#181f29"
  surface-high-dark: "#1e2734"
  border-subtle-dark: "#1e2430"
  canvas-dim: "#131922"
  surface-lowest-dim: "#10161e"
  surface-dim: "#171f2b"
  surface-low-dim: "#1c2533"
  surface-container-dim: "#232e3f"
  surface-high-dim: "#2b384d"
  primary-gold: "#e2b870"
  primary-amber: "#c98b2c"
  on-primary: "#140e04"
  secondary-steel: "#86a8c6"
  secondary-container: "#3b5873"
  on-secondary: "#0b1520"
  tertiary-emerald: "#5ea88a"
  tertiary-container: "#3a7860"
  on-tertiary: "#061b13"
  error-crimson: "#d46a6a"
  error-container: "#7f2323"
  on-error: "#ffffff"
  on-surface: "#e0e2ea"
  on-surface-variant: "#94a3b8"
  outline: "#64748b"
typography:
  body:
    fontFamily: "Inter, system-ui, -apple-system, BlinkMacSystemFont, Segoe UI, Roboto, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.5
  mono:
    fontFamily: "JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace"
    fontSize: "0.8125rem"
    fontWeight: 500
    lineHeight: 1.4
    fontFeature: "tnum 1, zero 1"
rounded:
  md: "8px"
  lg: "12px"
  pill: "9999px"
spacing:
  space-xs: "0.25rem"
  space-sm: "0.5rem"
  space-md: "0.75rem"
  space-lg: "1rem"
  space-xl: "1.5rem"
components:
  button-primary:
    backgroundColor: "{colors.primary-amber}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.md}"
    padding: "0.5rem 0.75rem"
  surface-card:
    backgroundColor: "{colors.surface-low-dark}"
    textColor: "{colors.on-surface}"
    rounded: "{rounded.lg}"
    padding: "1rem"
  input-field:
    backgroundColor: "{colors.canvas-dark}"
    textColor: "{colors.on-surface}"
    rounded: "{rounded.md}"
    padding: "0.5rem 0.625rem"
  nav-item-active:
    backgroundColor: "{colors.surface-container-dark}"
    textColor: "{colors.primary-gold}"
    rounded: "{rounded.md}"
    padding: "0.625rem 0.75rem"
---

# Design System: P2P Merchant OS

## Overview

**Creative North Star: "The Obsidian Trading Desk"**

P2P Merchant OS está diseñado como una terminal financiera sobria para jornadas largas de operación P2P en Venezuela. Prioriza la densidad informativa limpia, la lectura instantánea de precios, spreads y saldos bancarios, y una jerarquía tonal oscura que evita fatiga visual tanto en modo nocturno (**Obsidian Deep**) como en turnos diurnos (**Slate Dimmed**).

Toda decisión visual responde al modo **Operate**: los números mandan sobre la decoración, las alertas críticas (pausa Fail-Closed, margen en pérdida, límite de peso API) destacan de forma inequívoca y se prohíbe el "AI slop" (degradados morados decorativos, tarjetas anidadas sin función o métricas infladas).

**Key Characteristics:**
- Superficies estratificadas por tono (`canvas` → `surface` → `low` → `container` → `high`) delimitadas con bordes finos de `1px`.
- Monoespaciado tabular (`JetBrains Mono` + `tnum 1, zero 1`) obligatorio para toda tasa, monto USDT/VES, porcentaje y hash.
- Acento dorado contenido (`#e2b870` / `#c98b2c`) reservado para acciones primarias, estado activo y foco operativo; verde esmeralda (`#5ea88a`) para rentabilidad/validación y carmesí (`#d46a6a`) exclusivamente para pérdidas o bloqueos Fail-Closed.

## Colors

Paleta de terminal institucional con dos variantes coordinadas vía variables CSS en `frontend/src/app/globals.css` y tokens en `frontend/tailwind.config.ts`.

### Primary
- **Dorado Terminal** (`#e2b870`) y **Ámbar Contenedor** (`#c98b2c`): Estado activo en navegación, bordes de foco, `accent-color` nativo, distintivos `ADMIN` / `MAKER` y acciones primarias sobre texto oscuro `#140e04`.

### Secondary
- **Acero Secundario** (`#86a8c6`) y **Acero Contenedor** (`#3b5873`): Series auxiliares, referencias BCV/Taker e indicadores informativos neutros sin competir con el dorado primario.

### Tertiary
- **Esmeralda Operativo** (`#5ea88a` / `#3a7860`): Estado rentable (`RENTABLE`), validaciones válidas (`:user-valid`), entradas/compras exitosas y conectividad WebSocket estable.

### Neutral & Error
- **Tema Oscuro Institucional (`html.dark`)**: Lienzo `#0a0e13`, superficie `#101419`, `low` `#141920`, `container` `#181f29`, `high` `#1e2734`, borde sutil `#1e2430`.
- **Tema Atenuado (`html.dim`)**: Lienzo `#131922`, `lowest` `#10161e`, superficie `#171f2b`, `low` `#1c2533`, `container` `#232e3f`, `high` `#2b384d`, borde `#2b384d`.
- **Texto y contornos**: Texto principal `#e0e2ea`, secundario `#94a3b8`, contorno `#64748b`.
- **Error / Fail-Closed**: `#d46a6a` sobre `#7f2323` o transparencias bajas; borde superior `border-t-4 border-error` en `AppShell` cuando el bot entra en pausa Fail-Closed.

### Named Rules
**The Restraint Accent Rule.** El acento dorado (`#e2b870` / `#c98b2c`) guía la acción principal o el modo activo; nunca tiñas fondos extensos ni bordes repetitivos de múltiples tarjetas con el mismo brillo primario.

## Typography

**Body Font:** `Inter` (`@fontsource-variable/inter` self-hosted, fallback `system-ui, sans-serif`)
**Label/Mono Font:** `JetBrains Mono` (`@fontsource-variable/jetbrains-mono` self-hosted, fallback `ui-monospace, monospace`)
**Icon Font:** `Material Symbols Outlined` (`FILL 0, wght 500, opsz 20`) + iconos puntuales `Lucide` y logos locales en `/public/banks/`.

**Character:** Sans geométrica limpia para etiquetas de flujo y controles en español, emparejada con monoespaciado de cero barrado (`zero`) y dígitos de ancho fijo (`tnum`) para alinear columnas de precios, balances y fechas VET.

### Hierarchy
- **Page Title:** `18px–20px` (`text-lg` / `text-xl`), `font-bold`, `tracking-tight`, color `#ffffff` / `#e0e2ea`.
- **Section Heading:** `14px` (`text-sm`), `font-semibold`, texto `#e0e2ea`.
- **Table / Card Micro-Header:** `10px–11px` (`text-[10px]` / `text-[11px]`), `font-mono uppercase tracking-wider`, `#94a3b8` / `#64748b`.
- **Body / Controls:** `12px–14px` (`text-xs` / `text-sm`), peso `400–600`.
- **Numeric Values (`.font-mono` / `.tabular-nums`):** `JetBrains Mono`, `font-variant-numeric: tabular-nums`, alineados a la derecha en tablas y KPIs comparativos.

## Layout

Estructura lateral fija en escritorio (`lg:flex-row`, sidebar `w-64` fijo en `lg`) con menú deslizable en móvil y barra superior de telemetría viva (`BCV`, `USDT/VES`, `x-mbx-used-weight`, estado del motor y cierre de sesión).

- **Ritmo interno:** `p-4 sm:p-5` en contenedores principales, `gap-3` / `gap-4` en grillas (`lg:col-span-5` + `lg:col-span-7` en vistas divididas), evitando columnas comprimidas por debajo de `390px`.
- **Rendimiento:** Uso de `.defer-render` (`content-visibility: auto; contain-intrinsic-size: auto 420px`) para diferir bloques extensos fuera de pantalla y `.spa-tab-panel` para conmutación instantánea de pestañas sin destruir estado.

## Elevation & Depth

Sistema **plano por capas tonales (tonal layering)** sin sombras difusas pesadas. La jerarquía entre fondo (`--bg-canvas`), paneles (`--bg-low`), tarjetas (`--bg-container`), hover/resalte (`--bg-high`) y campos de entrada (`--bg-lowest`) se resuelve mediante escalado de luminancia y bordes sólidos de `1px` (`#1e2430` o `#2b384d` en `dim`).

**The Flat-By-Default Rule.** Mantén superficies planas con contraste de borde sutil (`1px`); reserva los blurs (`backdrop-blur`) únicamente para overlays modales o drawers móviles.

## Shapes

- **Paneles y tarjetas principales:** `rounded-xl` (`12px`) con borde `1px solid #1e2430`.
- **Botones, inputs, filas activas y chips:** `rounded-lg` (`8px`).
- **Badges de estado, píldoras de nivel VIP y conmutadores compactos:** `rounded-full` (`9999px`) o `rounded-lg` en segmented controls (`PerspectiveToggle`).

## Components

### Buttons & Toggles
- **Shape:** `rounded-lg` (`8px`).
- **Primary:** Fondo `bg-primary-container` (`#c98b2c`), texto oscuro de alto contraste (`text-on-primary` `#140e04`), `font-bold`, `px-3 py-2` / `py-1.5`.
- **Segmented Control (`PerspectiveToggle`):** Contenedor `bg-surface-container-low border border-[#1e2430] p-0.5 rounded-lg`; opción activa resaltada sin desplazar el layout.

### Cards & Tables
- **Corner Style:** `rounded-xl` (`12px`), fondo `bg-surface-container-low` o `bg-surface-container`, borde `#1e2430`.
- **Tabular Integrity:** Celdas numéricas con `tabular-nums whitespace-nowrap`, sufijos de unidad compactos y scroll horizontal seguro (`overflow-x-auto`) solo cuando la tabla supere el ancho del viewport sin romper la página (`html { overflow-x: clip }`).

### Inputs / Fields
- **Style:** Fondo `bg-surface-container-lowest` (`#0a0e13` / `#10161e`), borde `1px solid #1e2430`, `rounded-lg`.
- **Numeric Inputs (`BankAmountInput`):** Sin botones spinner (`appearance: textfield`), formato venezolano `,00` con desplazamiento de derecha a izquierda y disparo de cálculo final en `Enter`/`Blur` (`onCommit`).
- **Progressive Validation:** Estados nativos `:user-invalid` (borde carmesí) y `:required:user-valid` (borde esmeralda sutil) solo tras interacción del usuario.

### Navigation
- **Sidebar (`AppShell`):** 7 módulos (`Matriz`, `Calculadora`, `Velas P2P`, `Órdenes`, `Contabilidad`, `Google Sheets`, `Configuración`) con prefetch al hacer hover/focus, `aria-current="page"` y acento derecho `border-r-2 border-primary-container` en la ruta activa.

### Domain Signature Components
- **`BankLogo`:** Insignias vectoriales/PNG locales bajo `/public/banks/` sin dependencias de CDN externos.
- **`BinanceTierBadge`:** Escudos diamante SVG para niveles Estándar, Bronce, Plata, Oro y Manual.
- **`TradingCandlesChart`:** Lienzo `lightweight-charts` interactivo con overlays opcionales (EMA 9/21, RSI 14, línea BCV).

## Do's and Don'ts

### Do:
- **Do** usar `.tabular-nums` y `.font-mono` en todo precio, monto, porcentaje, tasa BCV y contador de peso API.
- **Do** mostrar estados explícitos (`—`, `INCOMPLETE`, `PÉRDIDA`, `MUY JUSTO`, `RENTABLE`) cuando falten datos o el spread no cubra costos.
- **Do** verificar cada pantalla modificada en viewports `1440px`, `768px` y `390px` asegurando cero desbordamiento horizontal y contraste válido en modos `dark` y `dim`.
- **Do** mantener iconos, logos bancarios y fuentes autoalojadas (`localFont`, `/public/banks/`) dentro del bundle del proyecto.

### Don't:
- **Don't** introducir degradados morados/neon genéricos, tarjetas decorativas anidadas ("card-in-card") ni métricas sintéticas para rellenar espacios vacíos.
- **Don't** exponer API keys, tokens, secret keys o JWTs en el DOM, atributos `href` o logs del cliente.
- **Don't** sustituir tasas vacías o en `0` por valores artificiales (`0,01`) ni mezclar unidades `USDT`, `Bs.` y `$ BCV` de forma engañosa.
- **Don't** romper la alineación en pantallas de `390px` con columnas anchas sin ajuste compacto o `min-w-0`.

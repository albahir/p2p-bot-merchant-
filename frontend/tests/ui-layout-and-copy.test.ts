import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const frontendRoot = path.resolve(__dirname, "..", "..");

function readSource(relPath: string): string {
  return fs.readFileSync(path.join(frontendRoot, relPath), "utf8");
}

test("/login uses vertical flex-col main container, unified brand, and simplified copy", () => {
  const src = readSource("src/app/login/page.tsx");

  // Layout fix: card and footer must stack vertically, never side-by-side in mobile
  const mainMatch = src.match(/<main\s+className="([^"]+)"/);
  assert.ok(mainMatch, "Expected <main> element in login/page.tsx");
  assert.ok(
    mainMatch[1].includes("flex-col"),
    "login <main> must include flex-col so footer stays below card on 390px viewports"
  );

  // Unified brand & simplified copy
  assert.ok(src.includes("Comerciante P2P"), "login header must use Comerciante P2P brand");
  assert.ok(!src.includes("Sistema P2P"), "login must not keep legacy Sistema P2P label");
  assert.ok(
    !src.includes("Ingresa con tu usuario y contraseña."),
    "login must omit redundant subtitle below Iniciar sesión"
  );

  // Simplified recovery copy
  for (const expected of [
    "Usuario, correo o ID Telegram",
    "Continuar",
    "Pregunta secreta",
    "Respuesta",
    "Llave maestra",
    "Código de correo",
    "Código de Telegram",
    "Nueva contraseña",
    "Confirmar contraseña",
    "Restablecer contraseña",
  ]) {
    assert.ok(src.includes(expected), `login must include simplified label: ${expected}`);
  }

  for (const verbose of [
    "Continuar con Recuperación Segura",
    "Pregunta de Seguridad Configurada:",
    "Tu Respuesta Secreta",
    "Llave Maestra de Respaldo (P2P-XXXX-XXXX-XXXX)",
    "Código OTP por Correo (6 dígitos)",
    "Código OTP de 6 dígitos (Telegram)",
  ]) {
    assert.ok(!src.includes(verbose), `login should simplify verbose label: ${verbose}`);
  }

  // Telegram widget containment & no dark avatar artifact & unclipped 390px placeholder
  assert.ok(
    src.includes('data-userpic", "false"') || src.includes("data-userpic"),
    "Telegram widget should disable userpic avatar fallback artifact"
  );
  assert.ok(
    src.includes('placeholder="usuario o correo@gmail.com"'),
    "login identifier placeholder must fit 390px input width without clipping"
  );
  assert.ok(
    src.includes("max-w-full") && !src.includes("transition-all"),
    "login buttons should use targeted transitions instead of transition-all"
  );
});

test("/register uses unified brand, non-redundant step heading, and Sentence case", () => {
  const src = readSource("src/app/register/page.tsx");

  const mainMatch = src.match(/<main\s+className="([^"]+)"/);
  assert.ok(mainMatch, "Expected <main> element in register/page.tsx");
  assert.ok(mainMatch[1].includes("flex-col"), "register <main> should include flex-col");

  assert.ok(src.includes("Comerciante P2P"), "register header must use Comerciante P2P brand");
  assert.ok(!src.includes("Sistema P2P"), "register must not keep legacy Sistema P2P label");

  assert.ok(
    !src.includes("Paso {step}:"),
    "register active step heading must not repeat 'Paso N:' alongside 1/3 stepper"
  );
  assert.ok(
    src.includes("flex-col sm:flex-row"),
    "register stepper pills should stack icon and label vertically on mobile so step names never truncate"
  );

  for (const expected of [
    "Cuenta creada",
    "Llave maestra (uso único)",
    "Descargar respaldo (.txt)",
    "Ir al panel",
    "URL o ID de hoja (opcional)",
  ]) {
    assert.ok(src.includes(expected), `register must include simplified label: ${expected}`);
  }

  assert.ok(
    !src.includes("¡Cuenta Creada Exitosamente!"),
    "register success screen must use concise Sentence case"
  );
  assert.ok(
    src.includes("aria-valuemin={0}") && !src.includes("aria-valuemin={1}"),
    "register progressbar must use aria-valuemin={0} to match step/3 visual scale"
  );
  assert.ok(!src.includes("transition-all"), "register must use targeted GPU transitions");
});

test("globals.css provides reduced-motion safe panel transitions", () => {
  const css = readSource("src/app/globals.css");
  assert.ok(css.includes(".animate-panel-enter"), "globals.css must define .animate-panel-enter");
  assert.ok(
    css.includes("prefers-reduced-motion: reduce") && css.includes("animation: none"),
    "globals.css must disable custom panel animation when prefers-reduced-motion: reduce"
  );
});

test("/ Matriz simplifies labels, fixes 3-routes mobile grid, integrates 4 KPIs, and avoids flow inversion", () => {
  const src = readSource("src/app/page.tsx");

  // Header without redundant MODO MAKER badge / verbose subtitle
  assert.ok(
    !src.includes('badge={isMaker ? "MODO MAKER" : "MODO TAKER"}'),
    "Matriz should not duplicate Maker/Taker pill alongside PerspectiveToggle"
  );
  assert.ok(
    src.includes("Tasas en vivo USDT/VES y rutas entre bancos."),
    "Matriz subtitle should be concise"
  );

  // Symmetric 4-card KPI grid (no orphaned 5th KPI row on mobile)
  assert.ok(
    src.includes("xl:grid-cols-4") && !src.includes("xl:grid-cols-5"),
    "Matriz KPI section should use 4 balanced cards on 2x2 mobile and 4-col desktop"
  );

  // Mobile routes must stack full-width (grid-cols-1 lg:grid-cols-3) so #2/#3 never clip
  assert.ok(
    src.includes("grid-cols-1 lg:grid-cols-3"),
    "Mejores 3 rutas must stack single-column on mobile and 3-col on desktop"
  );
  assert.ok(
    src.includes("Compras en") && src.includes("Vendes en"),
    "Route cards should use concise Compras en / Vendes en labels"
  );

  // Multi-panel P2P WatchBoard replaces the legacy 2-box fixed orderbook
  assert.ok(
    src.includes("<P2PWatchBoard"),
    "Matriz must mount the multi-panel P2PWatchBoard component"
  );
  assert.ok(
    !src.includes("Compra · Competencia") && !src.includes("Venta · Competencia"),
    "Matriz must remove the legacy fixed 2-column Compra/Venta orderbook boxes"
  );

  const watchBoardSrc = readSource("src/components/p2p-watch-board.tsx");
  for (const expected of [
    "Libro de anuncios",
    "Tu compra",
    "Tu venta",
    "Margen Maker",
    "Ref. Taker",
    "Comprar",
    "Vender",
    "No verif.",
    "Anuncio promocionado",
    "dedupeCanonicalBanks",
    "p2p-panel-container",
    "p2p-ad-card",
    "DEFAULT_P2P_PANEL_COUNT",
    "maxTimeMin",
    "Pantalla completa",
    "fullscreen_exit",
  ]) {
    assert.ok(
      watchBoardSrc.includes(expected),
      `P2PWatchBoard should include element: ${expected}`
    );
  }
  assert.ok(
    !watchBoardSrc.includes("transition-all"),
    "P2PWatchBoard must avoid transition-all"
  );
  assert.ok(
    !watchBoardSrc.includes("p2p-refresh-rate") &&
      !watchBoardSrc.includes("P2P_REFRESH_RATE_OPTIONS") &&
      !watchBoardSrc.includes("Pausar (2s)") &&
      !watchBoardSrc.includes("Reanudar (2s)") &&
      !watchBoardSrc.includes("En vivo · 2s") &&
      !watchBoardSrc.includes("2 segundos") &&
      watchBoardSrc.includes('"Pausar"') &&
      watchBoardSrc.includes('"Reanudar"') &&
      watchBoardSrc.includes('"En vivo"'),
    "P2PWatchBoard must avoid exposing 2s/2 segundos strings while keeping En vivo and Pausar/Reanudar toggle"
  );
  assert.ok(
    !watchBoardSrc.includes("handleResetDefaultSeven") &&
      !watchBoardSrc.includes("Base 7") &&
      !watchBoardSrc.includes("Restablecer los 7 paneles predeterminados"),
    "P2PWatchBoard must remove the Base 7 reset-to-default button"
  );
  assert.ok(
    !watchBoardSrc.includes("#{panelNumber}") &&
      !watchBoardSrc.includes("#{organicRank}") &&
      !watchBoardSrc.includes("#{idx + 1}"),
    "P2PWatchBoard must remove #1/#2 badges from panels, ad cards, and mobile tabs"
  );
  assert.ok(
    watchBoardSrc.includes("BinanceTierBadge") &&
      watchBoardSrc.includes("formatP2PRate") &&
      watchBoardSrc.includes("Vista limpia") &&
      watchBoardSrc.includes("2 filas"),
    "P2PWatchBoard must render BinanceTierBadge, formatP2PRate (.005), Vista limpia toggle, and 2 filas option"
  );
  assert.ok(
    !src.includes("Por banco") &&
      !src.includes("Por precio") &&
      !src.includes('placeholder="Buscar banco..."') &&
      src.includes("Mis bancos"),
    "Matriz must remove legacy filter bar while preserving Mis bancos control"
  );

  const cssSrc = readSource("src/app/globals.css");
  const panelCssSlice = cssSrc.slice(cssSrc.indexOf(".p2p-panel-list"));
  assert.ok(
    !panelCssSlice.includes("scrollbar-gutter: stable;") &&
      cssSrc.includes(".p2p-panel-list::-webkit-scrollbar") &&
      cssSrc.includes("touch-action: pan-x pan-y"),
    "globals.css must hide vertical panel scrollbars cleanly while keeping horizontal scroller and 2-finger pan"
  );

  for (const verbose of [
    "Tu Margen Maker (Anuncio)",
    "Comparativa Directo (Taker)",
    "1. Tu Compra Maker (Competencia comprando USDT)",
    "2. Tu Venta Maker (Competencia vendiendo USDT)",
    "1. TU COMPRA (ANUNCIO)",
    "2. TU VENTA (ANUNCIO)",
  ]) {
    assert.ok(!src.includes(verbose), `Matriz must remove truncated verbose copy: ${verbose}`);
  }

  assert.ok(!src.includes("transition-all"), "Matriz should avoid transition-all");
});

test("AppShell mobile bottom nav aligns Contabilidad label and avoids transition-all", () => {
  const src = readSource("src/components/app-shell.tsx");
  const bottomNavSection = src.slice(src.indexOf("Navegación rápida móvil"));
  assert.ok(
    bottomNavSection.includes("Contabilidad"),
    "AppShell mobile bottom nav must label /accounting as Contabilidad"
  );
  assert.ok(
    !bottomNavSection.includes(">Pagos<"),
    "AppShell mobile bottom nav must not mislabel /accounting as Pagos"
  );
  assert.ok(!src.includes("transition-all"), "AppShell should avoid transition-all");
});

test("/accounting simplifies redundant copy, removes IN/OUT, prevents 390px tab clipping, and preserves CPA fields", () => {
  const src = readSource("src/app/accounting/page.tsx");

  // Copy & badge cleanup
  for (const verbose of [
    "AUDITORÍA HISTÓRICA ·",
    "MES EN CURSO ·",
    "Saldo total en mis bancos (VES)",
    "Sube capturas (.png/.jpg), estados de cuenta (.pdf/.xlsx/.csv) o registra pagos manuales.",
    '>IN<',
    '>OUT<',
  ]) {
    assert.ok(!src.includes(verbose), `/accounting must remove cluttered/English label: ${verbose}`);
  }

  // Simplified mobile-safe controls & 4 visible unclipped tabs at 390px + unclipped USDT card on desktop
  for (const expected of [
    "Saldo bancos (VES)",
    "flex flex-wrap items-center justify-between sm:justify-start",
    "sm:flex-wrap",
    "Diario (",
    "Mayor (",
    "Cuadre",
    "USDT (",
    "animate-panel-enter",
  ]) {
    assert.ok(src.includes(expected), `/accounting must include simplified UI element: ${expected}`);
  }

  assert.ok(
    !src.includes("col-span-2 lg:col-span-3 p-3 sm:p-4") && src.includes("xl:col-span-4"),
    "/accounting Saldo USDT card must allocate responsive lg:col-span-6 xl:col-span-4 so USDT figure and buttons never clip on 1024px or desktop"
  );
  assert.ok(
    !/text-white tabular-nums truncate">\s*\{displayedTheoreticalUsdt/m.test(src),
    "/accounting USDT balance must not truncate with ellipsis"
  );

  // Mandatory venezuela-tax-cpa disclosures preserved
  for (const cpaField of [
    "DPN-99025",
    "DPJ-99026",
    "UT Bs. 43,00",
    "PEPS (FIFO)",
    "Promedio",
    "CERRAR-MES",
    "SNAT/2026/00099",
    "Fecha (VET)",
  ]) {
    assert.ok(src.includes(cpaField), `/accounting must preserve CPA regulatory label: ${cpaField}`);
  }

  assert.ok(!src.includes("transition-all"), "/accounting should avoid transition-all");
});

test("/calculator simplifies mode badge, subtitles, inline cues, and transitions", () => {
  const src = readSource("src/app/calculator/page.tsx");

  for (const verbose of [
    '"MODO MAKER"',
    '"MODO TAKER"',
    "Volver a matriz",
    "Recibir Bs al vender USDT cuesta 0% de comisión bancaria.",
    "Toca cualquier nivel para aplicarlo (base Maker VES 0,25%).",
    "Estimación Teórica a Spread Constante",
    "Impacto por Nivel de Comerciante",
  ]) {
    assert.ok(!src.includes(verbose), `/calculator must remove verbose label: ${verbose}`);
  }

  for (const expected of [
    "Vendes USDT, recibes Bs (0% banco) y recompras USDT.",
    "0% com. bancaria al recibir",
    "Niveles VIP Binance (0,25% base)",
    "Proyección lineal",
    ">Matriz<",
    "Total en Bs",
    'tier.id === "CUSTOM" ? "Manual"',
  ]) {
    assert.ok(src.includes(expected), `/calculator must include simplified copy: ${expected}`);
  }

  assert.ok(!src.includes("transition-all"), "/calculator must avoid transition-all");
});

test("/market simplifies header, removes duplicate Maker/Taker badge and verbose VWAP box copy", () => {
  const src = readSource("src/app/market/page.tsx");

  for (const verbose of [
    "Comportamiento del USDT (Velas en Vivo)",
    "MODO MAKER · ANUNCIANTE",
    "MODO TAKER · DIRECTO",
    "PROMEDIO PONDERADO",
    "Ignora anuncios señuelo de poco saldo",
    "Tasas y Liquidez por Banco (",
    "Haz clic en cualquier banco para ver su gráfica individual según tu modo activo.",
  ]) {
    assert.ok(!src.includes(verbose), `/market must remove verbose label: ${verbose}`);
  }

  for (const expected of [
    "Velas USDT/VES",
    "Evolución en vivo de tus puntas Maker por banco y monto.",
    "VWAP",
    "Tasas por banco (1h)",
  ]) {
    assert.ok(src.includes(expected), `/market must include simplified copy: ${expected}`);
  }

  assert.ok(!src.includes("transition-all"), "/market must avoid transition-all");
});

test("/orders condenses API sync copy, adds collapsible mobile filters, and preserves CPA fields", () => {
  const src = readSource("src/app/orders/page.tsx");

  for (const verbose of [
    'badge={costMethod === "AVERAGE" ? "PROMEDIO" : "PEPS"}',
    "Ganancias Reales y Órdenes",
    "Activa <strong className=\"text-tertiary\">En vivo (30s)</strong> para cargar automáticamente operaciones recién completadas",
  ]) {
    assert.ok(!src.includes(verbose), `/orders must remove redundant/verbose text: ${verbose}`);
  }

  for (const expected of [
    "Máx. 180 días por API (omite canceladas). Para 365d+ usa Importar CSV/Excel.",
    "Ventana API:",
    "showFilters",
    "Filtros",
    "animate-panel-enter",
    "PEPS",
    "Promedio",
    "BCV Hist.",
    "En vivo (30s)",
  ]) {
    assert.ok(src.includes(expected), `/orders must include simplified/responsive element: ${expected}`);
  }

  assert.ok(!src.includes("transition-all"), "/orders must avoid transition-all");
});

test("/sheets flattens nested cards, shortens input label, and preserves Google Limited Use notice", () => {
  const src = readSource("src/app/sheets/page.tsx");

  assert.ok(
    !src.includes("Enlace o ID de hoja (opcional si usas Cuenta Google)"),
    "/sheets must shorten verbose sheet input label"
  );
  assert.ok(
    src.includes("Enlace o ID de hoja"),
    "/sheets must keep concise sheet input label"
  );
  assert.ok(
    src.includes("Política de Privacidad y Uso Limitado (Limited Use)"),
    "/sheets must preserve Google OAuth Limited Use disclosure"
  );
  assert.ok(
    src.includes("divide-y divide-[#1e2430]"),
    "/sheets synced tabs card must use flat list dividers instead of nested cards"
  );
  assert.ok(
    src.includes("animate-panel-enter"),
    "/sheets API credentials drawer should animate cleanly"
  );
  assert.ok(!src.includes("transition-all"), "/sheets must avoid transition-all");
});

test("/settings removes triple/quadruple field status duplication and keeps security controls", () => {
  const src = readSource("src/app/settings/page.tsx");

  for (const redundant of [
    "Cédula o RIF para reportes fiscales, correo, pregunta secreta y llave maestra.",
    ">SENIAT<",
    ">Bot Activo<",
    ">Protegido<",
    ">Protegida<",
    "Pregunta activa",
    "Nombre Completo",
    "Correo de Respaldo",
  ]) {
    assert.ok(!src.includes(redundant), `/settings must remove redundant badge/copy: ${redundant}`);
  }

  for (const preserved of [
    "AES-256-GCM",
    "LECTURA",
    "P2P",
    "Pausa automática ante errores o IP no autorizada",
    "Nombre completo",
    "Correo de respaldo",
    "animate-panel-enter",
    "flex flex-wrap items-center gap-2.5 pt-1",
  ]) {
    assert.ok(src.includes(preserved), `/settings must preserve security/clean label: ${preserved}`);
  }

  assert.ok(!src.includes("transition-all"), "/settings must avoid transition-all");
});

test("StatementImportModal supports rich table filtering, mobile filter toggle, and full-row commit invariant", () => {
  const src = readSource("src/components/statement-import-modal.tsx");

  for (const expected of [
    "filterAndSortStatementRows",
    "summarizeStatementRows",
    "extractStatementPaymentMethods",
    "applyActionToFilteredStatementRows",
    "Ingresos",
    "Egresos",
    "Limpiar",
    "animate-panel-enter",
    "whitespace-nowrap",
  ]) {
    assert.ok(src.includes(expected), `StatementImportModal must include ${expected}`);
  }

  assert.ok(!src.includes("transition-all"), "StatementImportModal must avoid transition-all");
  assert.ok(
    src.includes("payloadRows: StatementCommitRowPayload[] = rows.map") &&
      src.includes("rows: payloadRows"),
    "handleConfirmCommit must still submit full rows array regardless of active UI filters"
  );
  assert.ok(
    src.includes("md:hidden") && src.includes("hidden md:block") && src.includes("xl:max-w-7xl"),
    "StatementImportModal must render mobile stacked cards below md and unclipped wide table on laptop/desktop"
  );
  assert.ok(
    src.includes("candidateOrdersByRow") && !src.includes("getCandidateOrdersForRow(\n      r,"),
    "StatementImportModal must memoize getCandidateOrdersForRow once per row across mobile and desktop renders"
  );
  assert.ok(
    src.includes("preserveIgnored"),
    "StatementImportModal bulk action must protect manually ignored rows unless explicitly filtering excluded rows"
  );
  assert.ok(
    src.includes('id="stmt-bulk-action"') && src.includes("disabled={committing}"),
    "StatementImportModal must disable classification controls while commit is in flight"
  );
  assert.ok(
    !src.includes("Math.max(1, p - 1)") &&
      src.includes("Math.min(p, totalPages) - 1") &&
      src.includes("safePage"),
    "StatementImportModal previous-page handler must step back from clamped visible page when totalPages shrinks"
  );
});

test("MEMORY.md PR #37 entry uses repository-relative markdown links", () => {
  const mem = fs.readFileSync(path.join(frontendRoot, "..", "MEMORY.md"), "utf8");
  const entrySlice = mem.slice(
    mem.indexOf("Filtros Avanzados y Vistas Móvil vs Laptop"),
    mem.indexOf("Correcciones de CodeRabbit (PR #35)")
  );
  assert.ok(entrySlice.includes("](frontend/src/lib/statement-filters.ts)"));
  assert.ok(entrySlice.includes("](frontend/src/components/statement-import-modal.tsx)"));
  assert.ok(entrySlice.includes("](frontend/src/app/accounting/page.tsx)"));
  assert.ok(!entrySlice.includes("file:///c:/p2p-bot-merchant/"));
});

test("/accounting renders mobile cards below md and dense tables on desktop for journal, ledger, and USDT movements", () => {
  const src = readSource("src/app/accounting/page.tsx");
  const journalTab = src.slice(src.indexOf('aria-hidden={activeTab !== "JOURNAL"}'), src.indexOf('aria-hidden={activeTab !== "LEDGER"}'));
  const ledgerTab = src.slice(src.indexOf('aria-hidden={activeTab !== "LEDGER"}'), src.indexOf('aria-hidden={activeTab !== "FISCAL_6"}'));
  const walletTab = src.slice(src.indexOf('aria-hidden={activeTab !== "WALLET"}'));

  for (const [name, chunk] of [
    ["JOURNAL", journalTab],
    ["LEDGER", ledgerTab],
    ["WALLET", walletTab],
  ]) {
    assert.ok(chunk.includes("md:hidden"), `${name} tab must render compact mobile cards below md`);
    assert.ok(chunk.includes("hidden md:block"), `${name} tab must keep desktop table at md+`);
  }
});

test("/accounting supports Pay sync/manual controls, USDT completed filter, auto-period switch, and quick Sheets sync", () => {
  const src = readSource("src/app/accounting/page.tsx");
  const bankSrc = readSource("src/lib/bank-names.ts");
  const marketSrc = readSource("src/app/page.tsx");
  const sheetsSrc = readSource("src/app/sheets/page.tsx");

  for (const expected of [
    "+ Manual Pay",
    "Sync Pay / Retiros",
    "periods_affected",
    "bankBoxes",
    '"warning"',
    "COMPLETED",
    "SUCCESS",
    "syncSheetsNow",
    "Sheets",
  ]) {
    assert.ok(src.includes(expected), `/accounting must include ${expected}`);
  }

  assert.ok(bankSrc.includes('"BFC"'), "bank-names must map accentless BFC");
  assert.ok(
    marketSrc.includes("calculateP2PCycle("),
    "Dashboard / optimal-route loop must use calculateP2PCycle for Maker/Taker fee parity"
  );

  for (const tabName of [
    "Detalle Fiscal",
    "Resumen Ejecutivo",
    "Detalle P2P",
    "Kardex USDT",
    "Depósitos y Retiros",
    "Conciliación Bancaria",
    "Libro Diario",
    "Libro Mayor",
  ]) {
    assert.ok(sheetsSrc.includes(tabName), `/sheets must document tab ${tabName}`);
  }
});

test("/orders syncs filters with fiscal summary and server avg price; /accounting exposes SPE Q1/Q2 and IGTF scope", () => {
  const ordersSrc = readSource("src/app/orders/page.tsx");
  const accountingSrc = readSource("src/app/accounting/page.tsx");
  const apiSrc = readSource("src/lib/api.ts");

  assert.ok(ordersSrc.includes("filteredAvgUnitPrice"));
  assert.ok(ordersSrc.includes("const sharedFilters = {"));
  assert.ok(ordersSrc.includes("...sharedFilters,"));
  assert.ok(ordersSrc.includes("all_time: isAllTime"));
  assert.ok(ordersSrc.includes("date_from: dateFrom || undefined"));
  assert.ok(ordersSrc.includes("latestLoadRef"));
  assert.ok(apiSrc.includes("filtered_avg_unit_price"));

  assert.ok(accountingSrc.includes("wmTransferScope"));
  assert.ok(accountingSrc.includes("THIRD_PARTY_PAYMENT"));
  assert.ok(accountingSrc.includes("q1_advance_1pct_ves"));
  assert.ok(accountingSrc.includes("q2_advance_1pct_ves"));
  assert.ok(accountingSrc.includes("igtf_3pct_estimated_ves"));
  assert.ok(accountingSrc.includes("hasSealedJournal"));
  assert.ok(accountingSrc.includes("wmUnitCostVes"));
  assert.ok(accountingSrc.includes("adjustRetroactiveSellCosts"));
  assert.ok(ordersSrc.includes("deductible_fees_ves"));
  assert.ok(ordersSrc.includes("gross_peps_profit_ves"));
  assert.ok(ordersSrc.includes("net_operating_profit_usdt"));
  assert.ok(ordersSrc.includes("has_missing_cost_basis"));
  assert.ok(ordersSrc.includes("uncovered_usdt"));
  assert.ok(ordersSrc.includes("Ganancia Bruta"));
  assert.ok(ordersSrc.includes("Utilidad Neta"));
  assert.ok(ordersSrc.includes("Ganancia Operativa Real"));
  assert.ok(apiSrc.includes("adjustRetroactiveSellCosts"));
});

test("AppShell supports retractable desktop sidebar rail with persistence and keyboard a11y", () => {
  const src = readSource("src/components/app-shell.tsx");

  for (const expected of [
    "sidebarCollapsed",
    "p2p_sidebar_collapsed",
    "lg:w-[72px]",
    "lg:pl-[72px]",
    "left_panel_close",
    "left_panel_open",
    "Retraer menú lateral",
    "Expandir menú lateral",
    "lg:sr-only",
    "motion-reduce:transition-none",
  ]) {
    assert.ok(src.includes(expected), `AppShell must include collapsible sidebar token: ${expected}`);
  }

  assert.ok(src.includes("w-64"), "AppShell must keep w-64 for mobile drawer and expanded desktop sidebar");
  assert.ok(!src.includes("transition-all"), "AppShell collapsible transitions must avoid transition-all");
});

test("/market and /calculator align merchant colors: Venta in red (rose) and Compra/Recompra in green (emerald)", () => {
  const marketSrc = readSource("src/app/market/page.tsx");
  const chartSrc = readSource("src/components/trading-candles-chart.tsx");
  const calcSrc = readSource("src/app/calculator/page.tsx");

  // Velas P2P (/market): Venta = Rojo, Compra = Verde (sin sky azul en Compra ni emerald en Venta)
  assert.ok(!marketSrc.includes("text-sky-400"), "/market must replace blue sky-400 buy accents with emerald");
  assert.ok(!marketSrc.includes("bg-sky-400/85"), "/market proportion bar must replace blue with emerald");
  assert.ok(!marketSrc.includes("border-sky-500"), "/market COMP. COMPRA box must use emerald border");

  const compCompraIdx = marketSrc.indexOf("COMP. COMPRA");
  const compVentaIdx = marketSrc.indexOf("COMP. VENTA");
  assert.ok(compCompraIdx !== -1 && compVentaIdx !== -1 && compCompraIdx < compVentaIdx);
  const compCompraBlock = marketSrc.slice(Math.max(0, compCompraIdx - 180), compVentaIdx);
  const compVentaBlock = marketSrc.slice(Math.max(0, compVentaIdx - 180), compVentaIdx + 700);
  assert.ok(compCompraBlock.includes("text-emerald-400"), "COMP. COMPRA must use emerald-400");
  assert.ok(compVentaBlock.includes("text-rose-400"), "COMP. VENTA must use rose-400");
  assert.ok(!compVentaBlock.includes("text-emerald-400"), "COMP. VENTA must not use emerald-400");

  assert.ok(
    marketSrc.includes("Tu Venta (Anuncio):") && marketSrc.includes("Tu Compra (Anuncio):"),
    "/market KPI must preserve Maker labels"
  );
  assert.ok(
    chartSrc.includes("#fb7185") && chartSrc.includes("#34d399"),
    "TradingCandlesChart line/area must distinguish sell (rose) and buy (emerald) curves"
  );

  // Calculadora (/calculator): Pierna Compra/Recompra = Verde (arriba), Pierna Venta = Rojo (abajo)
  const calcBuyLegIdx = calcSrc.indexOf("Pierna de COMPRA / RECOMPRA USDT");
  const calcSellLegIdx = calcSrc.indexOf("Pierna de VENTA USDT");
  assert.ok(calcBuyLegIdx !== -1 && calcSellLegIdx !== -1 && calcBuyLegIdx < calcSellLegIdx);
  const calcBuyLeg = calcSrc.slice(calcBuyLegIdx, calcSellLegIdx);
  const calcSellLeg = calcSrc.slice(calcSellLegIdx, calcSellLegIdx + 1800);
  assert.ok(calcBuyLeg.includes("border-emerald-500/40"), "Buy leg container must use emerald border");
  assert.ok(calcBuyLeg.includes("text-emerald-400"), "Buy leg header and rate input must use emerald-400");
  assert.ok(calcSellLeg.includes("border-rose-500/40"), "Sell leg container must use rose border");
  assert.ok(calcSellLeg.includes("text-rose-400"), "Sell leg header and rate input must use rose-400");

  const calcStep1SellIdx = calcSrc.indexOf("Paso 1 • Venta P2P");
  const calcStep3BuyIdx = calcSrc.indexOf("Paso 3 • Recompra P2P");
  const calcStep1BuyIdx = calcSrc.indexOf("Paso 1 • Compra P2P");
  const calcStep3SellIdx = calcSrc.indexOf("Paso 3 • Venta P2P");
  assert.ok(
    calcStep1SellIdx !== -1 &&
      calcStep3BuyIdx !== -1 &&
      calcStep1BuyIdx !== -1 &&
      calcStep3SellIdx !== -1
  );
  assert.ok(
    calcSrc.slice(Math.max(0, calcStep1SellIdx - 280), calcStep1SellIdx + 80).includes("text-rose-400"),
    "Paso 1 • Venta P2P must use rose-400"
  );
  assert.ok(
    calcSrc.slice(Math.max(0, calcStep3BuyIdx - 280), calcStep3BuyIdx + 80).includes("text-emerald-400"),
    "Paso 3 • Recompra P2P must use emerald-400"
  );
  assert.ok(
    calcSrc.slice(Math.max(0, calcStep1BuyIdx - 280), calcStep1BuyIdx + 80).includes("text-emerald-400"),
    "Paso 1 • Compra P2P must use emerald-400"
  );
  assert.ok(
    calcSrc.slice(Math.max(0, calcStep3SellIdx - 280), calcStep3SellIdx + 80).includes("text-rose-400"),
    "Paso 3 • Venta P2P must use rose-400"
  );
  assert.ok(
    calcSrc.includes('Publica <strong>venta</strong> a:{" "}\n                          <strong className="text-rose-400">') ||
      calcSrc.includes('Publica <strong>venta</strong> a:') && calcSrc.includes('text-rose-400'),
    "Target sell rate must use rose-400"
  );
  assert.ok(!calcSrc.includes("transition-all"), "/calculator must avoid transition-all");
  assert.ok(!marketSrc.includes("transition-all"), "/market must avoid transition-all");
});

test("All views follow Compra (left/top, green) -> Venta (right/bottom, red) order and merchant parity", () => {
  const matrizSrc = readSource("src/app/page.tsx");
  const boardSrc = readSource("src/components/p2p-watch-board.tsx");
  const marketSrc = readSource("src/app/market/page.tsx");
  const calcSrc = readSource("src/app/calculator/page.tsx");

  // 1. Matriz y P2PWatchBoard: Tu compra izquierda (dot emerald) -> Tu venta derecha (dot rose) con precios en blanco neutro
  const tuCompraKpiIdx = boardSrc.indexOf('{isMaker ? "Tu compra" : "Compra directa"}');
  const tuVentaKpiIdx = boardSrc.indexOf('{isMaker ? "Tu venta" : "Venta directa"}');
  assert.ok(tuCompraKpiIdx !== -1 && tuVentaKpiIdx !== -1 && tuCompraKpiIdx < tuVentaKpiIdx);
  const compraSlice = boardSrc.slice(Math.max(0, tuCompraKpiIdx - 120), tuVentaKpiIdx);
  const ventaSlice = boardSrc.slice(Math.max(0, tuVentaKpiIdx - 120), tuVentaKpiIdx + 700);
  assert.ok(
    compraSlice.includes("bg-emerald-400") && compraSlice.includes("text-white"),
    "P2PWatchBoard Tu compra KPI must use emerald indicator and neutral white rate"
  );
  assert.ok(
    ventaSlice.includes("bg-rose-400") && ventaSlice.includes("text-white"),
    "P2PWatchBoard Tu venta KPI must use rose indicator and neutral white rate"
  );
  assert.ok(
    boardSrc.includes("bg-emerald-500 text-black") &&
      boardSrc.includes("bg-rose-500 text-white") &&
      boardSrc.includes("isRoseTone"),
    "P2PWatchBoard panel tabs and solid green action buttons must use black text on emerald-500 and sell as rose"
  );
  assert.ok(
    matrizSrc.indexOf("Compras en") < matrizSrc.indexOf("Vendes en"),
    "Mejores 3 rutas must place Compras en left and Vendes en right"
  );

  // 2. Velas P2P (/market): Compra siempre izquierda/arriba -> Venta siempre derecha/abajo + computeBookFlowSummary
  const kpiBuyIdx = marketSrc.indexOf('{isMaker ? "Tu Compra (Anuncio):" : "Compra Directa:"}');
  const kpiSellIdx = marketSrc.indexOf('{isMaker ? "Tu Venta (Anuncio):" : "Venta Directa:"}');
  assert.ok(kpiBuyIdx !== -1 && kpiSellIdx !== -1 && kpiBuyIdx < kpiSellIdx, "/market KPI 1 must order Compra before Venta");

  const vwapBuyIdx = marketSrc.indexOf('{isMaker ? "Tu Compra (Maker)" : "Al Comprar Directo"}');
  const vwapSellIdx = marketSrc.indexOf('{isMaker ? "Tu Venta (Maker)" : "Al Vender Directo"}');
  assert.ok(vwapBuyIdx !== -1 && vwapSellIdx !== -1 && vwapBuyIdx < vwapSellIdx, "/market Competencia Real must put Compra left and Venta right");

  const tableCompraIdx = marketSrc.indexOf('{isMaker ? "Tu Compra Maker" : "Compra Directa"}');
  const tableVentaIdx = marketSrc.indexOf('{isMaker ? "Tu Venta Maker" : "Venta Directa"}');
  assert.ok(tableCompraIdx !== -1 && tableVentaIdx !== -1 && tableCompraIdx < tableVentaIdx, "/market bank table must put Compra left and Venta right");

  assert.ok(marketSrc.includes("computeBookFlowSummary("), "/market must compute Maker-aware pressure_label via computeBookFlowSummary");
  assert.ok(!marketSrc.includes("order_flow?.pressure_label"), "/market must not render unadjusted raw order_flow.pressure_label");
  assert.ok(marketSrc.includes("calculateP2PCycle("), "/market KPI 1 should show estimated net VIP Maker margin");

  // 3. Calculadora (/calculator): Compra/Recompra fija arriba (sin order-last) y Venta fija abajo; textos exactos
  const calcBuySectionIdx = calcSrc.indexOf("Pierna de COMPRA / RECOMPRA USDT");
  const calcSellSectionIdx = calcSrc.indexOf("Pierna de VENTA USDT");
  assert.ok(
    calcBuySectionIdx !== -1 && calcSellSectionIdx !== -1 && calcBuySectionIdx < calcSellSectionIdx,
    "/calculator Parámetros must place Compra/Recompra first and Venta second consistently"
  );
  assert.ok(!calcSrc.includes("order-last"), "/calculator must not swap leg cards via order-last");
  assert.ok(calcSrc.includes("Tasa Recompra (Bs/USDT)"), "/calculator must label Recompra rate accurately in USDT cycle");
  assert.ok(calcSrc.includes("Paso 3 • Venta P2P"), "/calculator Bs->USDT->Bs must label Step 3 clearly as Venta P2P");
  assert.ok(!calcSrc.includes("Paso 3 • Liquidación P2P"), "/calculator must replace Liquidación P2P with Venta P2P");
});

test("P2PWatchBoard avoids mount-time double fetch abort and gracefully handles AbortError and partial fallbacks", () => {
  const boardSrc = readSource("src/components/p2p-watch-board.tsx");
  assert.ok(boardSrc.includes("isHydrated"), "P2PWatchBoard must wait for localStorage hydration before first poll");
  assert.ok(boardSrc.includes("isAbortLikeError("), "P2PWatchBoard must normalize AbortError detection beyond DOMException");
  assert.ok(boardSrc.includes("error_fallback"), "P2PWatchBoard must surface non-fatal partial Binance fallback count cleanly");
});

test("P2PWatchBoard gates merchant tier badges strictly on is_merchant and keeps filtered bank primary with +N más", () => {
  const boardSrc = readSource("src/components/p2p-watch-board.tsx");
  assert.ok(
    boardSrc.includes("ad.is_merchant &&") && boardSrc.includes("<BinanceTierBadge"),
    "P2PWatchBoard must gate BinanceTierBadge on ad.is_merchant"
  );
  assert.ok(
    boardSrc.includes("orderPanelBanks(") && boardSrc.includes("expandedBankCards"),
    "P2PWatchBoard must order filtered bank first and toggle extra banks via +N más"
  );
  assert.ok(
    boardSrc.includes("}, [isHydrated, refreshRateMs, wsRetryNonce]);") && boardSrc.includes("stale_cache"),
    "P2PWatchBoard must keep WS connection open across panel filter edits and support stale_cache SWR fallback"
  );
  assert.ok(
    boardSrc.includes("wsRetryNonce") &&
      boardSrc.includes('"ping"') &&
      boardSrc.includes("lastWsSyncClock"),
    "P2PWatchBoard WebSocket must auto-reconnect, send ping keepalive, and display live sync clock"
  );
  assert.ok(
    boardSrc.includes("bg-amber-500 border-amber-400 text-slate-950") &&
      boardSrc.includes("bg-sky-600 border-sky-500 text-white") &&
      boardSrc.includes("bg-emerald-500 border border-emerald-400") &&
      !boardSrc.includes("bg-emerald-600") &&
      boardSrc.includes("scrollPanelsBy(") &&
      boardSrc.includes("gap-3.5"),
    "P2PWatchBoard must use solid emerald-500 with black text, clear panel spacing, and horizontal remote/TV scroll buttons"
  );
  assert.ok(
    boardSrc.includes("haveStructuralPanelFiltersChanged") &&
      boardSrc.includes("resolveBoardAutoPair") &&
      boardSrc.includes("displayResult") &&
      boardSrc.includes("mergePanelResults") &&
      boardSrc.includes("hasMatchingResult") &&
      !boardSrc.includes("} U · ${"),
    "P2PWatchBoard must guard stale/missing panel payloads (never falsely rendering empty filter), merge results safely, and support USDT<->USDC parity"
  );
  assert.ok(
    boardSrc.includes("border-cyan-400") &&
      boardSrc.includes("bg-cyan-400 text-black") &&
      boardSrc.includes("buildPositioningHudState") &&
      boardSrc.includes("z-[110]"),
    "P2PWatchBoard must highlight merchant cards in cyan and render prioritized non-blocking floating HUD"
  );
  assert.ok(
    boardSrc.includes("togglePanelAlerts") &&
      boardSrc.includes("followedNicks") &&
      boardSrc.includes("border-violet-400") &&
      boardSrc.includes("focusPanelFromHud") &&
      boardSrc.includes("WS_STALE_FALLBACK_MS") &&
      boardSrc.includes("stale_cache"),
    "P2PWatchBoard must support per-panel alert pinning, visual multi-competitor following, HUD jump-to-panel, and WS freeze watchdog + per-panel stale badge"
  );

  const calcSrc = readSource("src/app/calculator/page.tsx");
  assert.ok(
    calcSrc.includes("Promo 0% USDC") &&
      calcSrc.includes('handleSelectAsset("USDC")') &&
      calcSrc.includes("setCalcAsset(") &&
      calcSrc.includes("getBatchOrderbookPanels"),
    "/calculator must support interactive USDT/USDC switching with live USDC bank rates and optional 0% promo override"
  );

  const layoutSrc = readSource("src/app/layout.tsx");
  const appShellSrc = readSource("src/components/app-shell.tsx");
  const cssSrc = readSource("src/app/globals.css");
  assert.ok(
    layoutSrc.includes("viewportFit") && layoutSrc.includes('"cover"'),
    "RootLayout must export viewport with viewportFit cover for landscape phones"
  );
  assert.ok(
    appShellSrc.includes("min-h-screen min-h-dvh") &&
      appShellSrc.includes("landscape-hide-nav") &&
      cssSrc.includes("overflow-x: hidden;\n  overflow-x: clip;") &&
      cssSrc.includes("max-height: 520px") &&
      cssSrc.includes("orientation: landscape"),
    "AppShell and globals.css must include 100vh/overflow-x fallbacks for Smart TV browsers and compact mobile landscape handling"
  );
});

test("RBAC positioning alerts sync live via /api/auth/me and restrict HUD/bell/sound while keeping nick tracking and competitor following open", () => {
  const boardSrc = readSource("src/components/p2p-watch-board.tsx");
  const telemetrySrc = readSource("src/lib/telemetry-context.tsx");
  const settingsSrc = readSource("src/app/settings/page.tsx");

  assert.ok(
    telemetrySrc.includes("getMyProfile(fresh)") &&
      telemetrySrc.includes('addEventListener("focus"'),
    "TelemetryProvider must sync /api/auth/me on refresh and window focus so admin permission toggles activate without relogin"
  );
  assert.ok(
    boardSrc.includes("useTelemetry()") &&
      boardSrc.includes("canUsePositioningAlerts") &&
      boardSrc.includes('data-own-card={isMine ? "true" : undefined}') &&
      boardSrc.includes('{canUsePositioningAlerts && (\n              <>\n                <label htmlFor="p2p-goal-rank-select"') &&
      boardSrc.includes('{canUsePositioningAlerts && cleanMerchantNick && (') &&
      boardSrc.includes('{canUsePositioningAlerts && ownNickSet.size > 0 && hudOpen && (') &&
      !boardSrc.includes("ignorePromotedRank"),
    "P2PWatchBoard must keep Nick input and competitor follow open for everyone without toolbar Orgánico toggle clashing with Sin promo, while gating Meta/HUD/bell/sound behind canUsePositioningAlerts"
  );
  // Nick input must appear BEFORE the gated Meta selector block
  assert.ok(
    boardSrc.indexOf('id="p2p-merchant-nick-input"') < boardSrc.indexOf('id="p2p-goal-rank-select"') &&
      !boardSrc.includes('{canUsePositioningAlerts && (\n          <div className="inline-flex items-center rounded-lg bg-[#151c27]'),
    "Nick(s) input container must not be wrapped inside canUsePositioningAlerts"
  );
  assert.ok(
    settingsSrc.includes("updateUserPositioningAlerts") &&
      settingsSrc.includes("Alertas P2P:"),
    "/settings admin panel must expose per-user Alertas P2P toggle and enabled count"
  );
});

test("P2PWatchBoard separates WS pong heartbeat from panels_update liveness and resyncs immediately on tab return", () => {
  const boardSrc = readSource("src/components/p2p-watch-board.tsx");

  const pongBranchStart = boardSrc.indexOf('if (msg?.type === "pong")');
  const panelsBranchStart = boardSrc.indexOf('if (msg?.type === "panels_update"');
  assert.ok(
    pongBranchStart > 0 &&
      panelsBranchStart > pongBranchStart &&
      !boardSrc
        .slice(pongBranchStart, panelsBranchStart)
        .includes("lastWsSignalAtRef.current"),
    "WS pong must not reset lastWsSignalAtRef so a stalled broadcast loop still triggers HTTP watchdog recovery"
  );
  assert.ok(
    boardSrc.includes("visibilitychange") &&
      boardSrc.includes("syncImmediatelyOnReturn") &&
      boardSrc.includes("sendWsPanelSubscription"),
    "P2PWatchBoard must resync both WS subscription and HTTP panels immediately when returning to the tab from Binance"
  );
  assert.ok(
    boardSrc.includes("{!isCleanView && orderbookFlow && (() => {") &&
      boardSrc.includes('data-testid="p2p-flow-bar"') &&
      !boardSrc.includes("{!isExpanded && !isCleanView && orderbookFlow &&"),
    "P2PWatchBoard must keep the Flujo en Todos bar with full numeric breakdown visible in Pantalla completa / Monitor mode"
  );
  assert.ok(
    boardSrc.includes("getMyBoardPrefs") &&
      boardSrc.includes("saveMyBoardPrefs") &&
      boardSrc.includes("remoteSyncReadyRef"),
    "P2PWatchBoard must persist and restore per-user panels and filters via /api/users/me/board-prefs"
  );
});

test("SPEC-029: /accounting exposes PENDING inbox, classify modal, SPE vs Ordinario IGTF guard, Cerrar mes block, and /settings SPE profile toggle", () => {
  const apiSrc = readSource("src/lib/api.ts");
  const accountingSrc = readSource("src/app/accounting/page.tsx");
  const settingsSrc = readSource("src/app/settings/page.tsx");

  for (const apiToken of [
    "classifyWalletMovement",
    "WalletFiscalCategory",
    "classification_status?: WalletClassificationStatus",
    "pending_classification_count?: number",
    "spe_qualified?: boolean | null",
  ]) {
    assert.ok(apiSrc.includes(apiToken), `api.ts must define SPEC-029 token: ${apiToken}`);
  }

  for (const acctToken of [
    "WALLET_DEPOSIT_OPTIONS",
    "WALLET_WITHDRAWAL_OPTIONS",
    "Pendiente por clasificar",
    "Clasificar movimiento USDT",
    "Contribuyente Ordinario · IGTF 0%",
    "Aplica 3% IGTF (SPE)",
    "pendingWalletCount > 0",
    'disabled={closeConfirmText !== "CERRAR-MES" || pendingWalletCount > 0}',
    "!isUserSpe ?",
  ]) {
    assert.ok(accountingSrc.includes(acctToken), `/accounting must enforce SPEC-029 UI invariant: ${acctToken}`);
  }

  assert.ok(!accountingSrc.includes("transition-all"), "/accounting must never use transition-all");

  for (const settingsToken of [
    'id="rec-spe-qualified"',
    "recSpeQualified",
    "Condición SENIAT (IGTF 3% / SPE)",
    "Contribuyente Ordinario (0% IGTF · exento)",
    "Sujeto Pasivo Especial / SPE (3% IGTF + 1% anticipo)",
  ]) {
    assert.ok(settingsSrc.includes(settingsToken), `/settings must expose SPEC-029 profile control: ${settingsToken}`);
  }
});

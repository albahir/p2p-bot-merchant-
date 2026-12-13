import assert from "node:assert/strict";
import test from "node:test";
import {
  DEFAULT_P2P_PANEL_COUNT,
  DEFAULT_P2P_REFRESH_MS,
  MAX_P2P_PANELS,
  P2P_REFRESH_RATE_OPTIONS,
  P2P_TIME_LIMIT_OPTIONS,
  addP2PPanel,
  buildCalculatorAdHref,
  buildWebSocketLiveUrl,
  computeAutoPanelGridStyle,
  computeNextPollDelayMs,
  createDefaultP2PPanels,
  duplicateP2PPanel,
  formatP2PRate,
  haveStructuralPanelFiltersChanged,
  mergePanelResults,
  orderPanelBanks,
  removeP2PPanel,
  resolveBoardAutoPair,
  resolvePanelActionDescriptor,
  sanitizeStoredLayoutRows,
  sanitizeStoredP2PPanels,
  sanitizeStoredRefreshRateMs,
  updateP2PPanel,
} from "../src/lib/p2p-panels";

test("createDefaultP2PPanels initializes 7 independent merchant panels by default", () => {
  assert.equal(DEFAULT_P2P_PANEL_COUNT, 7);
  const panels = createDefaultP2PPanels();
  assert.equal(panels.length, 7);

  const ids = new Set(panels.map((p) => p.id));
  assert.equal(ids.size, 7, "All 7 default panels must have distinct IDs");
  assert.ok(panels.every((p) => p.fiat === "VES" && (p.asset === "USDT" || p.asset === "USDC")));
});

test("addP2PPanel, duplicateP2PPanel, updateP2PPanel, and removeP2PPanel manage >7 panels independently", () => {
  let panels = createDefaultP2PPanels();
  assert.equal(panels.length, 7);

  // Trader can add an 8th and 9th panel
  panels = addP2PPanel(panels);
  panels = duplicateP2PPanel(panels, panels[0].id);
  assert.equal(panels.length, 9);
  assert.ok(MAX_P2P_PANELS >= 12);

  // Updating panel #2 filters must never mutate panel #1 or #3
  const targetId = panels[1].id;
  const updated = updateP2PPanel(panels, targetId, {
    bank: "Mercantil",
    amountVes: 350000,
    merchantOnly: true,
    asset: "USDC",
    tradeType: "SELL",
  });
  assert.equal(updated[1].bank, "Mercantil");
  assert.equal(updated[1].amountVes, 350000);
  assert.equal(updated[1].merchantOnly, true);
  assert.equal(updated[1].asset, "USDC");
  assert.notEqual(updated[0].id, updated[1].id);
  assert.equal(updated[0].bank, panels[0].bank);

  // Removing panels keeps at least 1 panel
  let reduced = updated;
  for (const p of updated) {
    reduced = removeP2PPanel(reduced, p.id);
  }
  assert.equal(reduced.length, 1, "Must never drop below 1 active panel");
});

test("resolvePanelActionDescriptor and buildCalculatorAdHref match exact Maker/Taker calculator links", () => {
  // User prompt exact scenario:
  // Jat-Import 842 órds • 100% | Disp: 712.45 USDT • Límite: Bs. 70.000 – Bs. 500.000 | Banesco | Bs. 1095.40
  // -> /calculator?buyBank=Banesco&buyRate=1095.40&sellBank=Banesco&sellRate=1098.00&amount=100&role=MAKER
  const makerSellTab = resolvePanelActionDescriptor("SELL", "MAKER");
  assert.equal(makerSellTab.leg, "BUY");
  assert.equal(makerSellTab.buttonLabel, "Fijar compra");
  assert.equal(makerSellTab.tone, "emerald");

  const makerBuyTab = resolvePanelActionDescriptor("BUY", "MAKER");
  assert.equal(makerBuyTab.leg, "SELL");
  assert.equal(makerBuyTab.buttonLabel, "Fijar venta");
  assert.equal(makerBuyTab.tone, "rose");

  const href = buildCalculatorAdHref({
    leg: makerSellTab.leg,
    adPrice: 1095.4,
    adBank: "Banesco",
    pairedBuyBank: null,
    pairedBuyRate: null,
    pairedSellBank: "Banesco",
    pairedSellRate: 1098.0,
    amountUsdt: 100,
    role: "MAKER",
  });

  assert.equal(
    href,
    "/calculator?buyBank=Banesco&buyRate=1095.40&sellBank=Banesco&sellRate=1098.00&amount=100&role=MAKER"
  );

  // Taker mode check
  const takerBuyTab = resolvePanelActionDescriptor("BUY", "TAKER");
  assert.equal(takerBuyTab.leg, "BUY");
  assert.equal(takerBuyTab.buttonLabel, "Comprar");
  assert.equal(takerBuyTab.tone, "emerald");

  const takerSellTab = resolvePanelActionDescriptor("SELL", "TAKER");
  assert.equal(takerSellTab.leg, "SELL");
  assert.equal(takerSellTab.buttonLabel, "Vender");
  assert.equal(takerSellTab.tone, "rose");
});

test("computeAutoPanelGridStyle scales panel columns automatically as panels are added or removed", () => {
  const twoCols = computeAutoPanelGridStyle(2);
  const sevenCols = computeAutoPanelGridStyle(7);
  const tenCols = computeAutoPanelGridStyle(10);

  assert.match(twoCols.gridTemplateColumns, /^repeat\(2, minmax\(\d+px, 1fr\)\)$/);
  assert.match(sevenCols.gridTemplateColumns, /^repeat\(7, minmax\(\d+px, 1fr\)\)$/);
  assert.match(tenCols.gridTemplateColumns, /^repeat\(10, minmax\(\d+px, 1fr\)\)$/);
  // With 7 panels, min column width fits 7 panels comfortably on a 1920px trading desk (~228-240px)
  assert.ok(sevenCols.minColumnPx <= 245 && sevenCols.minColumnPx >= 210);
});

test("sanitizeStoredP2PPanels recovers safely from corrupted localStorage data", () => {
  const fallback = sanitizeStoredP2PPanels("not-json");
  assert.equal(fallback.length, 7);

  const emptyArr = sanitizeStoredP2PPanels("[]");
  assert.equal(emptyArr.length, 7);

  const customValid = sanitizeStoredP2PPanels(
    JSON.stringify([
      {
        id: "custom-1",
        tradeType: "SELL",
        asset: "USDC",
        fiat: "VES",
        bank: "Banesco",
        amountVes: 70000,
        merchantOnly: true,
        hidePromoted: true,
        maxTimeMin: 15,
        sortBy: "ORDERS",
        rows: 15,
      },
    ])
  );
  assert.equal(customValid.length, 1);
  assert.equal(customValid[0].asset, "USDC");
  assert.equal(customValid[0].sortBy, "ORDERS");
  assert.equal(customValid[0].hidePromoted, true);
  assert.equal(customValid[0].maxTimeMin, 15);
});

test("time limit filter presets include 3 min and 15 min, and refresh cadence is fixed at 2s with Pause option", () => {
  assert.ok(P2P_TIME_LIMIT_OPTIONS.includes(3));
  assert.ok(P2P_TIME_LIMIT_OPTIONS.includes(15));
  assert.equal(DEFAULT_P2P_REFRESH_MS, 2000);
  assert.deepEqual(
    P2P_REFRESH_RATE_OPTIONS.map((opt) => opt.ms),
    [2000, 0]
  );
  assert.equal(sanitizeStoredRefreshRateMs("1000"), 2000);
  assert.equal(sanitizeStoredRefreshRateMs("2000"), 2000);
  assert.equal(sanitizeStoredRefreshRateMs("10000"), 2000);
  assert.equal(sanitizeStoredRefreshRateMs("0"), 0);
  assert.equal(sanitizeStoredRefreshRateMs("garbage"), DEFAULT_P2P_REFRESH_MS);
  assert.equal(sanitizeStoredRefreshRateMs(null), DEFAULT_P2P_REFRESH_MS);
});

test("computeNextPollDelayMs adds desync jitter on healthy cycles and applies backoff on failures or fallback", () => {
  assert.equal(
    computeNextPollDelayMs({ baseRefreshMs: 0, consecutiveFailures: 0, degradedRatio: 0, randomUnit: 0.5 }),
    0
  );

  // Jitter suave entre ciclos saludables para evitar sincronización exacta entre clientes
  const lowJitter = computeNextPollDelayMs({
    baseRefreshMs: 2000,
    consecutiveFailures: 0,
    degradedRatio: 0,
    randomUnit: 0,
  });
  const highJitter = computeNextPollDelayMs({
    baseRefreshMs: 2000,
    consecutiveFailures: 0,
    degradedRatio: 0,
    randomUnit: 1,
  });
  assert.ok(lowJitter >= 1800 && lowJitter < 2000);
  assert.ok(highJitter > 2000 && highJitter <= 2400);

  // Degradación parcial (>=50% fallback) o fallos consecutivos aplican backoff exponencial acotado
  const degradedDelay = computeNextPollDelayMs({
    baseRefreshMs: 2000,
    consecutiveFailures: 1,
    degradedRatio: 0.6,
    randomUnit: 0.5,
  });
  assert.ok(degradedDelay >= 4000 && degradedDelay <= 4500);

  const maxBackoff = computeNextPollDelayMs({
    baseRefreshMs: 2000,
    consecutiveFailures: 5,
    degradedRatio: 1,
    randomUnit: 1,
  });
  assert.ok(maxBackoff >= 12000 && maxBackoff <= 12500);
});

test("buildWebSocketLiveUrl converts http/https API base URLs to ws/wss /ws/live", () => {
  assert.equal(buildWebSocketLiveUrl("https://api.example.com"), "wss://api.example.com/ws/live");
  assert.equal(buildWebSocketLiveUrl("http://127.0.0.1:8000/"), "ws://127.0.0.1:8000/ws/live");
});

test("formatP2PRate preserves .005 third decimal precision without banker rounding truncation", () => {
  assert.equal(formatP2PRate(1095.4), "1095.40");
  assert.equal(formatP2PRate(1095.405), "1095.405");
  assert.equal(formatP2PRate(1095.005), "1095.005");
  assert.equal(formatP2PRate(0), "0.00");
});

test("computeAutoPanelGridStyle splits into 2 rows only when layoutRows === 2", () => {
  const singleRow = computeAutoPanelGridStyle(8, 1);
  assert.match(singleRow.gridTemplateColumns, /^repeat\(8, minmax\(\d+px, 1fr\)\)$/);

  const twoRows8 = computeAutoPanelGridStyle(8, 2);
  assert.match(twoRows8.gridTemplateColumns, /^repeat\(4, minmax\(\d+px, 1fr\)\)$/);
  assert.ok(twoRows8.minColumnPx <= 232, "4 columns in 2-row mode must fit 1280px screens comfortably");

  const twoRows7 = computeAutoPanelGridStyle(7, 2);
  assert.match(twoRows7.gridTemplateColumns, /^repeat\(4, minmax\(\d+px, 1fr\)\)$/);

  assert.equal(sanitizeStoredLayoutRows("2"), 2);
  assert.equal(sanitizeStoredLayoutRows("1"), 1);
  assert.equal(sanitizeStoredLayoutRows("invalid"), 1);
});

test("orderPanelBanks puts filtered panel bank first and isolates extra banks cleanly", () => {
  const ordered = orderPanelBanks(
    ["Mercantil", "Pago Móvil", "Banco de Venezuela", "Bank Transfer"],
    "Pago Móvil"
  );
  assert.equal(ordered.primaryBank, "Pago Móvil");
  assert.deepEqual(ordered.extraBanks, ["Mercantil", "Banco de Venezuela", "Bank Transfer"]);

  const orderedAll = orderPanelBanks(["Banesco", "Mercantil"], "Todos");
  assert.equal(orderedAll.primaryBank, "Banesco");
  assert.deepEqual(orderedAll.extraBanks, ["Mercantil"]);

  const orderedTransfer = orderPanelBanks(
    ["Mercantil", "Bank Transfer"],
    "Transferencia Bancaria"
  );
  assert.equal(orderedTransfer.primaryBank, "Bank Transfer");
  assert.deepEqual(orderedTransfer.extraBanks, ["Mercantil"]);
});

test("haveStructuralPanelFiltersChanged triggers immediate refresh on USDC/bank/filter edits but debounces amount typing", () => {
  const base = createDefaultP2PPanels(3);
  const amountOnly = updateP2PPanel(base, base[1].id, { amountVes: 250000 });
  assert.equal(haveStructuralPanelFiltersChanged(base, amountOnly), false);

  const assetChanged = updateP2PPanel(base, base[1].id, { asset: "USDC" });
  assert.equal(haveStructuralPanelFiltersChanged(base, assetChanged), true);

  const bankChanged = updateP2PPanel(base, base[0].id, { bank: "Mercantil" });
  assert.equal(haveStructuralPanelFiltersChanged(base, bankChanged), true);
});

test("resolveBoardAutoPair isolates USDT and USDC rates unless explicitly crossed with pin", () => {
  const panels = [
    ...createDefaultP2PPanels(2), // panel-1 USDT SELL Banesco, panel-2 USDT BUY Banesco
    {
      ...createDefaultP2PPanels(1)[0],
      id: "panel-usdc-sell",
      asset: "USDC" as const,
      tradeType: "BUY" as const,
      bank: "Mercantil",
    },
  ];
  const resultsByPanelId = {
    [panels[0].id]: {
      asset: "USDT",
      trade_type: "SELL",
      ads: [{ adv_no: "u1", nick_name: "U_Buy", price: 1090, is_promoted: false, banks: ["Banesco"], asset: "USDT" }],
    },
    [panels[1].id]: {
      asset: "USDT",
      trade_type: "BUY",
      ads: [{ adv_no: "u2", nick_name: "U_Sell", price: 1097, is_promoted: false, banks: ["Banesco"], asset: "USDT" }],
    },
    [panels[2].id]: {
      asset: "USDC",
      trade_type: "BUY",
      ads: [{ adv_no: "c1", nick_name: "Mito_USDC", price: 1105, is_promoted: false, banks: ["Mercantil"], asset: "USDC" }],
    },
  };

  // Sin pin, mantiene el par homogéneo USDT (1090 -> 1097) sin contaminarlo con USDC (1105)
  const autoPair = resolveBoardAutoPair({
    panels,
    resultsByPanelId,
    perspective: "MAKER",
    isMaker: true,
    pinnedBuy: null,
    pinnedSell: null,
    dedupeBanksFn: (b: string[]) => b,
  });
  assert.equal(autoPair.effBuyAsset, "USDT");
  assert.equal(autoPair.effSellAsset, "USDT");
  assert.equal(autoPair.effSellRate, 1097);
  assert.equal(autoPair.hasMixedAssets, false);

  // Con pin manual en USDC, reporta USDC y señala cruce mixto si la otra pierna sigue en USDT
  const pinnedPair = resolveBoardAutoPair({
    panels,
    resultsByPanelId,
    perspective: "MAKER",
    isMaker: true,
    pinnedBuy: null,
    pinnedSell: { advNo: "c1", nickName: "Mito_USDC", bank: "Mercantil", price: 1105, asset: "USDC" },
    dedupeBanksFn: (b: string[]) => b,
  });
  assert.equal(pinnedPair.effSellAsset, "USDC");
  assert.equal(pinnedPair.effSellRate, 1105);
  assert.equal(pinnedPair.hasMixedAssets, true);
});

test("mergePanelResults preserves existing panels on partial batches and prunes removed IDs", () => {
  const panels = createDefaultP2PPanels(5);
  const mkRes = (id: string, asset: string, tradeType: string) => ({
    panel_id: id,
    asset,
    fiat: "VES",
    trade_type: tradeType,
    bank_filter: "Banesco",
    pay_types: ["Banesco"],
    trans_amount_ves: 100000,
    merchant_only: false,
    hide_promoted: false,
    sort_by: "PRICE",
    total_ads: 10,
    best_price: 1095,
    vwap_price: 1095,
    visible_liquidity_crypto: 1000,
    verified_count: 5,
    unverified_count: 5,
    ads: [],
    source: "binance_bapi",
    timestamp: "",
  });

  const initial = mergePanelResults(
    {},
    [mkRes(panels[0].id, panels[0].asset, panels[0].tradeType), mkRes(panels[3].id, panels[3].asset, panels[3].tradeType)],
    panels
  );
  // Llega una trama parcial con solo panel[0]: NO debe borrar panel[3] que aún está activo
  const afterPartial = mergePanelResults(
    initial,
    [mkRes(panels[0].id, panels[0].asset, panels[0].tradeType)],
    panels
  );
  assert.ok(afterPartial[panels[0].id]);
  assert.ok(afterPartial[panels[3].id]);

  // Si se cierra panels[3], se poda limpiamente
  const pruned = mergePanelResults(afterPartial, [], panels.slice(0, 3));
  assert.equal(pruned[panels[3].id], undefined);
});

test("buildCalculatorAdHref appends asset=USDC only when USDC is passed, preserving default USDT URL", () => {
  const usdcHref = buildCalculatorAdHref({
    leg: "BUY",
    adPrice: 1105.0,
    adBank: "Mercantil",
    pairedSellBank: "Mercantil",
    pairedSellRate: 1110.0,
    amountUsdt: 250,
    role: "MAKER",
    asset: "USDC",
  });
  assert.ok(usdcHref.includes("asset=USDC"));
});

test("togglePanelAlerts mutes all other panels once the merchant pins specific ones, and sanitizeFollowedMerchants deduplicates multiple rivals", async () => {
  const mod = (await import("../src/lib/p2p-panels")) as Record<string, any>;
  assert.equal(typeof mod.togglePanelAlerts, "function");
  assert.equal(typeof mod.resolveNotificationPanels, "function");
  assert.equal(typeof mod.sanitizeFollowedMerchants, "function");

  const base = mod.createDefaultP2PPanels(4);
  // Sin ningún panel fijado: notifican los 4
  assert.equal(mod.resolveNotificationPanels(base).length, 4);

  // Apenas se fija el panel #3 (índice 2), los demás quedan silenciados
  const watchedOne = mod.togglePanelAlerts(base, base[2].id);
  const resolvedOne = mod.resolveNotificationPanels(watchedOne);
  assert.deepEqual(
    resolvedOne.map((p: { id: string }) => p.id),
    [base[2].id]
  );

  // Fijar también el panel #1 incluye ambos y silencia #2 y #4
  const watchedTwo = mod.togglePanelAlerts(watchedOne, base[0].id);
  assert.deepEqual(
    mod.resolveNotificationPanels(watchedTwo).map((p: { id: string }) => p.id),
    [base[0].id, base[2].id]
  );

  // sanitizeStoredP2PPanels conserva alertsEnabled tras persistir en localStorage
  const roundTrip = mod.sanitizeStoredP2PPanels(JSON.stringify(watchedTwo));
  assert.equal(roundTrip[0].alertsEnabled, true);
  assert.equal(roundTrip[1].alertsEnabled, false);
  assert.equal(roundTrip[2].alertsEnabled, true);

  // Seguir múltiples comerciantes (visual) sin duplicados ni vacíos
  const followed = mod.sanitizeFollowedMerchants([" RivalUno ", "rivaluno", "Jat-Import", "  "]);
  assert.deepEqual(followed, ["RivalUno", "Jat-Import"]);
});

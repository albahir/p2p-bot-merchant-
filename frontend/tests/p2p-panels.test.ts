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
  computeAutoPanelGridStyle,
  createDefaultP2PPanels,
  duplicateP2PPanel,
  removeP2PPanel,
  resolvePanelActionDescriptor,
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

test("time limit filter presets include 3 min and 15 min, and refresh options support 1s live rate", () => {
  assert.ok(P2P_TIME_LIMIT_OPTIONS.includes(3));
  assert.ok(P2P_TIME_LIMIT_OPTIONS.includes(15));
  assert.ok(P2P_REFRESH_RATE_OPTIONS.some((opt) => opt.ms === 1000));
  assert.ok(DEFAULT_P2P_REFRESH_MS <= 2000);
  assert.equal(sanitizeStoredRefreshRateMs("1000"), 1000);
  assert.equal(sanitizeStoredRefreshRateMs("0"), 0);
  assert.equal(sanitizeStoredRefreshRateMs("garbage"), DEFAULT_P2P_REFRESH_MS);
});

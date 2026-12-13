import assert from "node:assert/strict";
import test from "node:test";
import { createDefaultP2PPanels } from "../src/lib/p2p-panels";
import {
  buildPositioningHudState,
  evaluatePanelPositioning,
} from "../src/lib/p2p-positioning";

test("evaluatePanelPositioning computes directional undercut/overcut for BUY vs SELL on USDT and USDC", () => {
  const [panelSellTab, panelBuyTab] = createDefaultP2PPanels(2); // p1 SELL (Compra Maker), p2 BUY (Venta Maker)
  const panelUsdcBuyTab = {
    ...panelBuyTab,
    id: "p-usdc-buy",
    asset: "USDC" as const,
    bank: "Mercantil",
  };

  // Pestaña Vender (SELL = Compra Maker, ordenado DESC): #1 1094.00, #2 1093.80, #3 1093.50 (tú)
  const sellEval = evaluatePanelPositioning({
    panel: panelSellTab,
    panelIndex: 0,
    result: {
      panel_id: panelSellTab.id,
      asset: "USDT",
      fiat: "VES",
      trade_type: "SELL",
      bank_filter: "Banesco",
      pay_types: ["Banesco"],
      trans_amount_ves: 100000,
      merchant_only: true,
      hide_promoted: false,
      sort_by: "PRICE",
      total_ads: 40,
      best_price: 1094.0,
      vwap_price: 1093.7,
      visible_liquidity_crypto: 5000,
      verified_count: 10,
      unverified_count: 0,
      source: "binance_bapi",
      timestamp: new Date().toISOString(),
      ads: [
        {
          adv_no: "promo1",
          trade_type: "SELL",
          asset: "USDT",
          price: 1090.0,
          surplus_usdt: 1000,
          min_ves: 10000,
          max_ves: 500000,
          min_usdt: 10,
          max_usdt: 400,
          nick_name: "PromoBot",
          month_orders: 500,
          finish_rate_pct: 99,
          is_merchant: true,
          is_promoted: true,
          banks: ["Banesco"],
        },
        {
          adv_no: "a1",
          trade_type: "SELL",
          asset: "USDT",
          price: 1094.0,
          surplus_usdt: 1200,
          min_ves: 10000,
          max_ves: 500000,
          min_usdt: 10,
          max_usdt: 400,
          nick_name: "RivalTop",
          month_orders: 1200,
          finish_rate_pct: 100,
          is_merchant: true,
          is_promoted: false,
          banks: ["Banesco"],
        },
        {
          adv_no: "a2",
          trade_type: "SELL",
          asset: "USDT",
          price: 1093.8,
          surplus_usdt: 800,
          min_ves: 10000,
          max_ves: 500000,
          min_usdt: 10,
          max_usdt: 400,
          nick_name: "RivalDos",
          month_orders: 900,
          finish_rate_pct: 99,
          is_merchant: true,
          is_promoted: false,
          banks: ["Banesco"],
        },
        {
          adv_no: "me1",
          trade_type: "SELL",
          asset: "USDT",
          price: 1093.5,
          surplus_usdt: 600,
          min_ves: 10000,
          max_ves: 500000,
          min_usdt: 10,
          max_usdt: 400,
          nick_name: "MiComercio",
          month_orders: 750,
          finish_rate_pct: 99.5,
          is_merchant: true,
          merchant_tier: "GOLD",
          is_promoted: false,
          banks: ["Banesco"],
        },
      ],
    },
    merchantNick: "micomercio",
    targetRank: 1,
    ignorePromoted: true,
    stepVes: 0.01,
    perspective: "MAKER",
    merchantTier: "GOLD",
    oppositeLegByAsset: {
      USDT: { buyRate: 1093.5, sellRate: 1105.0, buyBank: "Banesco", sellBank: "Banesco" },
    },
  });

  // Ignora promocionado -> RivalTop es #1 orgánico, MiComercio es #3 orgánico
  assert.equal(sellEval.kind, "OUTRANKED");
  assert.equal(sellEval.myRank, 3);
  assert.equal(sellEval.suggestedPrice, 1094.01);
  assert.equal(sellEval.detectedMerchantTier, "GOLD");
  assert.equal(sellEval.asset, "USDT");

  // Pestaña Comprar en USDC (BUY = Venta Maker, ordenado ASC): #1 1104.50, #2 1105.20 (tú)
  const usdcEval = evaluatePanelPositioning({
    panel: panelUsdcBuyTab,
    panelIndex: 1,
    result: {
      panel_id: panelUsdcBuyTab.id,
      asset: "USDC",
      fiat: "VES",
      trade_type: "BUY",
      bank_filter: "Mercantil",
      pay_types: ["Mercantil"],
      trans_amount_ves: 100000,
      merchant_only: true,
      hide_promoted: true,
      sort_by: "PRICE",
      total_ads: 19,
      best_price: 1104.5,
      vwap_price: 1105.1,
      visible_liquidity_crypto: 2000,
      verified_count: 10,
      unverified_count: 0,
      source: "binance_bapi",
      timestamp: new Date().toISOString(),
      ads: [
        {
          adv_no: "u1",
          trade_type: "BUY",
          asset: "USDC",
          price: 1104.5,
          surplus_usdt: 500,
          min_ves: 10000,
          max_ves: 500000,
          min_usdt: 10,
          max_usdt: 400,
          nick_name: "Mito",
          month_orders: 1200,
          finish_rate_pct: 99.8,
          is_merchant: true,
          is_promoted: false,
          banks: ["Mercantil"],
        },
        {
          adv_no: "u2",
          trade_type: "BUY",
          asset: "USDC",
          price: 1105.2,
          surplus_usdt: 350,
          min_ves: 10000,
          max_ves: 500000,
          min_usdt: 10,
          max_usdt: 400,
          nick_name: "MiComercio",
          month_orders: 750,
          finish_rate_pct: 99.5,
          is_merchant: true,
          merchant_tier: "GOLD",
          is_promoted: false,
          banks: ["Mercantil"],
        },
      ],
    },
    merchantNick: "MiComercio",
    targetRank: 1,
    ignorePromoted: true,
    stepVes: 0.01,
    perspective: "MAKER",
    merchantTier: "GOLD",
    oppositeLegByAsset: {
      USDC: { buyRate: 1088.0, sellRate: 1105.2, buyBank: "Mercantil", sellBank: "Mercantil" },
    },
  });

  assert.equal(usdcEval.kind, "OUTRANKED");
  assert.equal(usdcEval.asset, "USDC");
  assert.equal(usdcEval.myRank, 2);
  // Para bajar de 1105.20 y vencer a 1104.50 en pestaña Comprar (Venta Maker), sugiere 1104.49
  assert.equal(usdcEval.suggestedPrice, 1104.49);
});

test("evaluatePanelPositioning detects CUSHION (#1 over-bidding), TIE_OUTRANKED, MARGIN_ALERT, and depth #11-#20", () => {
  const [pSell, pBuy] = createDefaultP2PPanels(2);

  // 1) Colchón cuando #1 está muy separado del #2
  const cushion = evaluatePanelPositioning({
    panel: pSell,
    panelIndex: 0,
    result: {
      panel_id: pSell.id,
      asset: "USDT",
      fiat: "VES",
      trade_type: "SELL",
      bank_filter: "Banesco",
      pay_types: ["Banesco"],
      trans_amount_ves: 100000,
      merchant_only: true,
      hide_promoted: true,
      sort_by: "PRICE",
      total_ads: 20,
      best_price: 1094.0,
      vwap_price: 1093.5,
      visible_liquidity_crypto: 1500,
      verified_count: 2,
      unverified_count: 0,
      source: "binance_bapi",
      timestamp: new Date().toISOString(),
      ads: [
        {
          adv_no: "me",
          trade_type: "SELL",
          asset: "USDT",
          price: 1094.0,
          surplus_usdt: 800,
          min_ves: 10000,
          max_ves: 500000,
          min_usdt: 10,
          max_usdt: 400,
          nick_name: "MiComercio",
          month_orders: 500,
          finish_rate_pct: 99,
          is_merchant: true,
          is_promoted: false,
          banks: ["Banesco"],
        },
        {
          adv_no: "r2",
          trade_type: "SELL",
          asset: "USDT",
          price: 1093.1,
          surplus_usdt: 800,
          min_ves: 10000,
          max_ves: 500000,
          min_usdt: 10,
          max_usdt: 400,
          nick_name: "Segundo",
          month_orders: 500,
          finish_rate_pct: 99,
          is_merchant: true,
          is_promoted: false,
          banks: ["Banesco"],
        },
      ],
    },
    merchantNick: "MiComercio",
    targetRank: 1,
    ignorePromoted: true,
    stepVes: 0.01,
    perspective: "MAKER",
    merchantTier: "STANDARD",
    oppositeLegByAsset: {
      USDT: { buyRate: 1094.0, sellRate: 1106.0, buyBank: "Banesco", sellBank: "Banesco" },
    },
  });
  assert.equal(cushion.kind, "CUSHION");
  assert.equal(cushion.myRank, 1);
  assert.equal(cushion.suggestedPrice, 1093.11);

  // 2) Guardrail de pérdida cuando #1 rompe equilibrio (ej. Venta Maker a 1090 comprando a 1095)
  const marginGuard = evaluatePanelPositioning({
    panel: pBuy,
    panelIndex: 1,
    result: {
      panel_id: pBuy.id,
      asset: "USDT",
      fiat: "VES",
      trade_type: "BUY",
      bank_filter: "Banesco",
      pay_types: ["Banesco"],
      trans_amount_ves: 100000,
      merchant_only: true,
      hide_promoted: true,
      sort_by: "PRICE",
      total_ads: 20,
      best_price: 1090.0,
      vwap_price: 1095.0,
      visible_liquidity_crypto: 2500,
      verified_count: 3,
      unverified_count: 0,
      source: "binance_bapi",
      timestamp: new Date().toISOString(),
      ads: [
        {
          adv_no: "r1",
          trade_type: "BUY",
          asset: "USDT",
          price: 1090.0,
          surplus_usdt: 500,
          min_ves: 10000,
          max_ves: 500000,
          min_usdt: 10,
          max_usdt: 400,
          nick_name: "Regalado",
          month_orders: 100,
          finish_rate_pct: 99,
          is_merchant: true,
          is_promoted: false,
          banks: ["Banesco"],
        },
        {
          adv_no: "r2",
          trade_type: "BUY",
          asset: "USDT",
          price: 1102.0,
          surplus_usdt: 900,
          min_ves: 10000,
          max_ves: 500000,
          min_usdt: 10,
          max_usdt: 400,
          nick_name: "RentableDos",
          month_orders: 400,
          finish_rate_pct: 99,
          is_merchant: true,
          is_promoted: false,
          banks: ["Banesco"],
        },
        {
          adv_no: "me",
          trade_type: "BUY",
          asset: "USDT",
          price: 1104.0,
          surplus_usdt: 900,
          min_ves: 10000,
          max_ves: 500000,
          min_usdt: 10,
          max_usdt: 400,
          nick_name: "MiComercio",
          month_orders: 500,
          finish_rate_pct: 99,
          is_merchant: true,
          is_promoted: false,
          banks: ["Banesco"],
        },
      ],
    },
    merchantNick: "MiComercio",
    targetRank: 1,
    ignorePromoted: true,
    stepVes: 0.01,
    perspective: "MAKER",
    merchantTier: "STANDARD",
    oppositeLegByAsset: {
      USDT: { buyRate: 1095.0, sellRate: 1104.0, buyBank: "Banesco", sellBank: "Banesco" },
    },
  });
  assert.equal(marginGuard.kind, "MARGIN_ALERT");
  assert.equal(marginGuard.safeAlternativeRank, 2);
  assert.equal(marginGuard.safeAlternativePrice, 1101.99);

  // 3) Buffer #11-#20 usando depth_ranks aunque ads solo muestre top 10
  const depthList = Array.from({ length: 14 }, (_, i) => ({
    nick_name: i === 13 ? "MiComercio" : `Trader${i + 1}`,
    price: 1090 + i * 0.1,
    is_promoted: false,
    is_merchant: true,
    merchant_tier: "BRONZE",
    month_orders: 100,
    finish_rate_pct: 99,
    rank_overall: i + 1,
    rank_organic: i + 1,
  }));
  const inBuffer = evaluatePanelPositioning({
    panel: pBuy,
    panelIndex: 2,
    result: {
      panel_id: pBuy.id,
      asset: "USDT",
      fiat: "VES",
      trade_type: "BUY",
      bank_filter: "Banesco",
      pay_types: ["Banesco"],
      trans_amount_ves: 100000,
      merchant_only: true,
      hide_promoted: true,
      sort_by: "PRICE",
      total_ads: 40,
      best_price: 1090,
      vwap_price: 1091,
      visible_liquidity_crypto: 2000,
      verified_count: 10,
      unverified_count: 0,
      source: "binance_bapi",
      timestamp: new Date().toISOString(),
      ads: [],
      depth_ranks: depthList,
    },
    merchantNick: "MiComercio",
    targetRank: 1,
    ignorePromoted: true,
    stepVes: 0.01,
    perspective: "MAKER",
    merchantTier: "BRONZE",
  });
  assert.equal(inBuffer.kind, "OUTRANKED");
  assert.equal(inBuffer.myRank, 14);
  assert.equal(inBuffer.isBeyondVisibleTop10, true);
});

test("buildPositioningHudState enforces strict priority sorting and caps HUD items to avoid visual saturation", () => {
  const panels = createDefaultP2PPanels(6);
  const resultsByPanelId: Record<string, any> = {};

  // p0: EN META #1 (no debe saturar)
  // p1: COLCHÓN (prioridad 50)
  // p2: SUPERADO #5 -> #1 (prioridad 80)
  // p3: GUARDRAIL PÉRDIDA (prioridad 100 - debe quedar primero como primaryAlert)
  // p4: COLCHÓN en USDC (prioridad 50)
  // p5: SIN ANUNCIO (silencioso en HUD)
  resultsByPanelId[panels[0].id] = {
    panel_id: panels[0].id,
    asset: "USDT",
    fiat: "VES",
    trade_type: panels[0].tradeType,
    bank_filter: panels[0].bank,
    pay_types: [],
    trans_amount_ves: 100000,
    merchant_only: true,
    hide_promoted: true,
    sort_by: "PRICE",
    total_ads: 10,
    best_price: 1094,
    vwap_price: 1094,
    visible_liquidity_crypto: 500,
    verified_count: 1,
    unverified_count: 0,
    source: "binance_bapi",
    timestamp: "",
    ads: [
      { adv_no: "1", trade_type: "SELL", price: 1094, surplus_usdt: 100, min_ves: 10, max_ves: 100, min_usdt: 1, max_usdt: 10, nick_name: "MiComercio", month_orders: 10, finish_rate_pct: 99, is_merchant: true, is_promoted: false, banks: ["Banesco"] },
      { adv_no: "2", trade_type: "SELL", price: 1093.99, surplus_usdt: 100, min_ves: 10, max_ves: 100, min_usdt: 1, max_usdt: 10, nick_name: "Rival", month_orders: 10, finish_rate_pct: 99, is_merchant: true, is_promoted: false, banks: ["Banesco"] },
    ],
  };

  resultsByPanelId[panels[1].id] = {
    panel_id: panels[1].id,
    asset: "USDT",
    fiat: "VES",
    trade_type: panels[1].tradeType,
    bank_filter: panels[1].bank,
    pay_types: [],
    trans_amount_ves: 100000,
    merchant_only: true,
    hide_promoted: true,
    sort_by: "PRICE",
    total_ads: 10,
    best_price: 1096,
    vwap_price: 1096,
    visible_liquidity_crypto: 500,
    verified_count: 1,
    unverified_count: 0,
    source: "binance_bapi",
    timestamp: "",
    ads: [
      { adv_no: "1", trade_type: "BUY", price: 1096, surplus_usdt: 100, min_ves: 10, max_ves: 100, min_usdt: 1, max_usdt: 10, nick_name: "MiComercio", month_orders: 10, finish_rate_pct: 99, is_merchant: true, is_promoted: false, banks: ["Banesco"] },
      { adv_no: "2", trade_type: "BUY", price: 1097.5, surplus_usdt: 100, min_ves: 10, max_ves: 100, min_usdt: 1, max_usdt: 10, nick_name: "Rival2", month_orders: 10, finish_rate_pct: 99, is_merchant: true, is_promoted: false, banks: ["Banesco"] },
    ],
  };

  resultsByPanelId[panels[2].id] = {
    panel_id: panels[2].id,
    asset: "USDT",
    fiat: "VES",
    trade_type: panels[2].tradeType,
    bank_filter: panels[2].bank,
    pay_types: [],
    trans_amount_ves: 100000,
    merchant_only: true,
    hide_promoted: true,
    sort_by: "PRICE",
    total_ads: 10,
    best_price: 1095,
    vwap_price: 1095,
    visible_liquidity_crypto: 500,
    verified_count: 1,
    unverified_count: 0,
    source: "binance_bapi",
    timestamp: "",
    ads: [
      { adv_no: "1", trade_type: "SELL", price: 1095, surplus_usdt: 100, min_ves: 10, max_ves: 100, min_usdt: 1, max_usdt: 10, nick_name: "LiderBDV", month_orders: 10, finish_rate_pct: 99, is_merchant: true, is_promoted: false, banks: ["Banco de Venezuela"] },
      { adv_no: "2", trade_type: "SELL", price: 1094.8, surplus_usdt: 100, min_ves: 10, max_ves: 100, min_usdt: 1, max_usdt: 10, nick_name: "MiComercio", month_orders: 10, finish_rate_pct: 99, is_merchant: true, is_promoted: false, banks: ["Banco de Venezuela"] },
    ],
  };

  resultsByPanelId[panels[3].id] = {
    panel_id: panels[3].id,
    asset: "USDT",
    fiat: "VES",
    trade_type: panels[3].tradeType,
    bank_filter: panels[3].bank,
    pay_types: [],
    trans_amount_ves: 100000,
    merchant_only: true,
    hide_promoted: true,
    sort_by: "PRICE",
    total_ads: 10,
    best_price: 1088,
    vwap_price: 1088,
    visible_liquidity_crypto: 500,
    verified_count: 1,
    unverified_count: 0,
    source: "binance_bapi",
    timestamp: "",
    ads: [
      { adv_no: "1", trade_type: "BUY", price: 1088, surplus_usdt: 100, min_ves: 10, max_ves: 100, min_usdt: 1, max_usdt: 10, nick_name: "QuemaSpread", month_orders: 10, finish_rate_pct: 99, is_merchant: true, is_promoted: false, banks: ["Banco de Venezuela"] },
      { adv_no: "2", trade_type: "BUY", price: 1106, surplus_usdt: 100, min_ves: 10, max_ves: 100, min_usdt: 1, max_usdt: 10, nick_name: "MiComercio", month_orders: 10, finish_rate_pct: 99, is_merchant: true, is_promoted: false, banks: ["Banco de Venezuela"] },
    ],
  };

  const usdcPanel = { ...panels[4], asset: "USDC" as const };
  resultsByPanelId[usdcPanel.id] = {
    panel_id: usdcPanel.id,
    asset: "USDC",
    fiat: "VES",
    trade_type: usdcPanel.tradeType,
    bank_filter: usdcPanel.bank,
    pay_types: [],
    trans_amount_ves: 100000,
    merchant_only: true,
    hide_promoted: true,
    sort_by: "PRICE",
    total_ads: 10,
    best_price: 1109,
    vwap_price: 1109,
    visible_liquidity_crypto: 500,
    verified_count: 1,
    unverified_count: 0,
    source: "binance_bapi",
    timestamp: "",
    ads: [
      { adv_no: "1", trade_type: "SELL", asset: "USDC", price: 1109, surplus_usdt: 100, min_ves: 10, max_ves: 100, min_usdt: 1, max_usdt: 10, nick_name: "MiComercio", month_orders: 10, finish_rate_pct: 99, is_merchant: true, is_promoted: false, banks: ["Mercantil"] },
      { adv_no: "2", trade_type: "SELL", asset: "USDC", price: 1108.1, surplus_usdt: 100, min_ves: 10, max_ves: 100, min_usdt: 1, max_usdt: 10, nick_name: "RivalUSDC", month_orders: 10, finish_rate_pct: 99, is_merchant: true, is_promoted: false, banks: ["Mercantil"] },
    ],
  };

  const allPanels = [panels[0], panels[1], panels[2], panels[3], usdcPanel, panels[5]];
  const hud = buildPositioningHudState({
    panels: allPanels,
    resultsByPanelId,
    merchantNick: "MiComercio",
    targetRank: 1,
    ignorePromoted: true,
    stepVes: 0.01,
    perspective: "MAKER",
    merchantTier: "STANDARD",
    maxSecondaryVisible: 2,
  });

  assert.ok(hud.primaryAlert !== null);
  assert.equal(hud.primaryAlert.kind, "MARGIN_ALERT");
  assert.equal(hud.secondaryAlerts.length, 2, "Must cap secondary HUD rows to prevent UI saturation");
  assert.equal(hud.secondaryAlerts[0].kind, "OUTRANKED");
  assert.ok(hud.remainingAlertsCount >= 1);
  assert.equal(hud.summary.onTargetCount, 1);
  assert.equal(hud.summary.absentCount, 1);
  assert.ok(hud.byPanelId[usdcPanel.id].kind === "CUSHION");
});

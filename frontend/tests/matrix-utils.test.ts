import test from "node:test";
import assert from "node:assert/strict";
import { computeBookFlowSummary, dedupeCanonicalBanks } from "../src/lib/matrix-utils";

test("computeBookFlowSummary aligns Maker pressure badge with Maker buy/sell percentages", () => {
  // In Binance raw API: sell_ads (808) = traders buying USDT (Maker Compra),
  // buy_ads (619) = traders selling USDT (Maker Venta).
  const makerFlow = computeBookFlowSummary({
    totalBuyAds: 619,
    totalSellAds: 808,
    isMaker: true,
  });

  assert.equal(makerFlow.totalAds, 1427);
  assert.equal(makerFlow.leftCount, 808);
  assert.equal(makerFlow.rightCount, 619);
  assert.ok(Math.abs(makerFlow.leftPct - 56.6) < 0.1);
  assert.ok(Math.abs(makerFlow.rightPct - 43.4) < 0.1);
  assert.equal(makerFlow.badgeLabel, "Libro equilibrado (57% Compra · 43% Venta)");

  const takerFlow = computeBookFlowSummary({
    totalBuyAds: 619,
    totalSellAds: 808,
    isMaker: false,
  });
  assert.equal(takerFlow.leftCount, 619);
  assert.equal(takerFlow.rightCount, 808);
  assert.equal(takerFlow.badgeLabel, "Libro equilibrado (43% Compra · 57% Venta)");
});

test("computeBookFlowSummary handles empty book and skewed pressure states", () => {
  const empty = computeBookFlowSummary({ totalBuyAds: 0, totalSellAds: 0, isMaker: true });
  assert.equal(empty.totalAds, 0);
  assert.equal(empty.leftPct, 0);
  assert.equal(empty.rightPct, 0);
  assert.equal(empty.badgeLabel, "Sin anuncios activos");

  const highBuy = computeBookFlowSummary({ totalBuyAds: 30, totalSellAds: 70, isMaker: true });
  assert.equal(highBuy.tone, "buy");
  assert.ok(highBuy.badgeLabel.includes("70%"));

  const highSell = computeBookFlowSummary({ totalBuyAds: 75, totalSellAds: 25, isMaker: true });
  assert.equal(highSell.tone, "sell");
  assert.ok(highSell.badgeLabel.includes("75%"));
});

test("dedupeCanonicalBanks merges BBVA aliases into single BBVA Provincial badge", () => {
  assert.deepEqual(
    dedupeCanonicalBanks(["BBVA", "BBVA Provincial", "BBVABank", "Mercantil"]),
    ["BBVA Provincial", "Mercantil"]
  );
  assert.deepEqual(
    dedupeCanonicalBanks(["PagoMovil", "Pago Móvil", "BancoDeVenezuela", "Venezuela"]),
    ["Pago Móvil", "Banco de Venezuela"]
  );
});

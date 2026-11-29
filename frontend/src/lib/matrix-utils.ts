import { canonicalBankName } from "./bank-names";

export interface BookFlowSummaryInput {
  totalBuyAds: number;
  totalSellAds: number;
  isMaker: boolean;
}

export interface BookFlowSummary {
  totalAds: number;
  leftCount: number;
  rightCount: number;
  leftPct: number;
  rightPct: number;
  tone: "buy" | "sell" | "balanced";
  badgeLabel: string;
}

/**
 * Calcula proporciones y etiqueta de equilibrio del libro alineadas con la perspectiva activa.
 * En Binance: sell_ads = comerciantes comprando USDT (Compra Maker),
 * buy_ads = comerciantes vendiendo USDT (Venta Maker).
 */
export function computeBookFlowSummary({
  totalBuyAds,
  totalSellAds,
  isMaker,
}: BookFlowSummaryInput): BookFlowSummary {
  const safeBuy = Math.max(0, totalBuyAds || 0);
  const safeSell = Math.max(0, totalSellAds || 0);
  const totalAds = safeBuy + safeSell;

  if (totalAds === 0) {
    return {
      totalAds: 0,
      leftCount: 0,
      rightCount: 0,
      leftPct: 50,
      rightPct: 50,
      tone: "balanced",
      badgeLabel: "Sin anuncios activos",
    };
  }

  const leftCount = isMaker ? safeSell : safeBuy;
  const rightCount = isMaker ? safeBuy : safeSell;
  const leftPct = Math.round((leftCount / totalAds) * 1000) / 10;
  const rightPct = Math.round((100 - leftPct) * 10) / 10;

  const leftRound = Math.round(leftPct);
  const rightRound = 100 - leftRound;

  if (leftPct >= 58) {
    return {
      totalAds,
      leftCount,
      rightCount,
      leftPct,
      rightPct,
      tone: "buy",
      badgeLabel: isMaker
        ? `Mayor competencia compra (${leftRound}% Compra · ${rightRound}% Venta)`
        : `Mayor oferta compra (${leftRound}% Compra · ${rightRound}% Venta)`,
    };
  }

  if (rightPct >= 58) {
    return {
      totalAds,
      leftCount,
      rightCount,
      leftPct,
      rightPct,
      tone: "sell",
      badgeLabel: isMaker
        ? `Mayor competencia venta (${leftRound}% Compra · ${rightRound}% Venta)`
        : `Mayor demanda venta (${leftRound}% Compra · ${rightRound}% Venta)`,
    };
  }

  return {
    totalAds,
    leftCount,
    rightCount,
    leftPct,
    rightPct,
    tone: "balanced",
    badgeLabel: `Libro equilibrado (${leftRound}% Compra · ${rightRound}% Venta)`,
  };
}

/**
 * Normaliza y deduplica métodos de pago de un anuncio (ej. "BBVA" + "BBVA Provincial").
 */
export function dedupeCanonicalBanks(banks: readonly string[]): string[] {
  const seen = new Set<string>();
  const unique: string[] = [];
  for (const raw of banks) {
    const norm = canonicalBankName(raw);
    if (!norm || seen.has(norm)) continue;
    seen.add(norm);
    unique.push(norm);
  }
  return unique;
}

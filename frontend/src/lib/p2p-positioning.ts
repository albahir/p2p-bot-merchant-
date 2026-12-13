import type { PanelOrderbookResult } from "./api";
import {
  DEFAULT_VES_BASE_MAKER_FEE_PCT,
  MerchantTier,
  calculateP2PCycle,
} from "./p2p-calculator";
import {
  P2PAssetSymbol,
  P2POrderPerspective,
  P2PWatchPanelConfig,
  formatP2PRate,
  resolvePanelActionDescriptor,
} from "./p2p-panels";

export type PositioningGoalRank = 1 | 2 | 3 | 5;

export type PositioningKind =
  | "MARGIN_ALERT"
  | "OUTRANKED"
  | "TIE_OUTRANKED"
  | "CUSHION"
  | "ON_TARGET"
  | "ABSENT";

export type PositioningTone = "rose" | "amber" | "emerald" | "cyan" | "slate";

export interface OppositeAssetLeg {
  buyRate: number;
  sellRate: number;
  buyBank: string;
  sellBank: string;
}

export interface PanelPositioningEval {
  panelId: string;
  panelIndex: number;
  asset: P2PAssetSymbol | string;
  tradeType: "BUY" | "SELL";
  bank: string;
  leg: "BUY" | "SELL";
  sideLabel: string;
  kind: PositioningKind;
  priority: number;
  tone: PositioningTone;
  targetRank: PositioningGoalRank;
  myRank: number | null;
  isBeyondVisibleTop10: boolean;
  myPrice: number | null;
  targetPrice: number | null;
  targetRivalNick: string | null;
  suggestedPrice: number | null;
  deltaFromMyPrice: number | null;
  gapVsNext: number | null;
  estimatedMarginPct: number | null;
  safeAlternativeRank: number | null;
  safeAlternativePrice: number | null;
  safeAlternativeMarginPct: number | null;
  detectedMerchantTier: MerchantTier | null;
  headline: string;
  actionHint: string;
  filterContext: string;
  calcBuyBank: string;
  calcBuyRate: number;
  calcSellBank: string;
  calcSellRate: number;
}

export interface PositioningHudSummary {
  totalEvaluated: number;
  totalMatched: number;
  marginAlertCount: number;
  outrankedCount: number;
  cushionCount: number;
  onTargetCount: number;
  absentCount: number;
  actionableCount: number;
}

export interface PositioningHudState {
  primaryAlert: PanelPositioningEval | null;
  secondaryAlerts: PanelPositioningEval[];
  allActionableAlerts: PanelPositioningEval[];
  remainingAlertsCount: number;
  byPanelId: Record<string, PanelPositioningEval>;
  detectedMerchantTier: MerchantTier | null;
  summary: PositioningHudSummary;
}

const VALID_DETECTED_TIERS = new Set<string>(["BRONZE", "SILVER", "GOLD"]);

function roundPrice3(value: number): number {
  return Math.round((value + Number.EPSILON) * 1000) / 1000;
}

function normalizeDetectedTier(
  isMerchant: boolean | undefined,
  rawTier: string | undefined
): MerchantTier | null {
  if (!isMerchant || !rawTier) return null;
  const up = rawTier.trim().toUpperCase();
  return VALID_DETECTED_TIERS.has(up) ? (up as MerchantTier) : null;
}

interface RankPoolItem {
  nick_name: string;
  price: number;
  is_promoted: boolean;
  is_merchant: boolean;
  merchant_tier?: string;
}

function extractRankPool(result: PanelOrderbookResult): RankPoolItem[] {
  if (result.depth_ranks && result.depth_ranks.length > 0) {
    return result.depth_ranks.map((item) => ({
      nick_name: item.nick_name,
      price: item.price,
      is_promoted: Boolean(item.is_promoted),
      is_merchant: Boolean(item.is_merchant),
      merchant_tier: item.merchant_tier,
    }));
  }
  return result.ads.map((ad) => ({
    nick_name: ad.nick_name,
    price: ad.price,
    is_promoted: Boolean(ad.is_promoted),
    is_merchant: Boolean(ad.is_merchant),
    merchant_tier: ad.merchant_tier,
  }));
}

function buildFilterContext(panel: P2PWatchPanelConfig, ignorePromoted: boolean): string {
  const parts: string[] = [
    panel.bank === "Todos" ? "Todos" : panel.bank,
    panel.asset,
  ];
  if (panel.amountVes && panel.amountVes > 0) {
    parts.push(`Bs. ${panel.amountVes.toLocaleString("es-VE", { maximumFractionDigits: 0 })}`);
  }
  if (panel.merchantOnly) parts.push("Verif.");
  if (panel.hidePromoted) parts.push("Sin promo");
  if (panel.maxTimeMin !== null) parts.push(`≤${panel.maxTimeMin}m`);
  parts.push(ignorePromoted ? "Orgánico" : "Global");
  return parts.join(" · ");
}

function computeRoiForLeg(params: {
  leg: "BUY" | "SELL";
  candidatePrice: number;
  panelBank: string;
  opposite?: OppositeAssetLeg | null;
  perspective: P2POrderPerspective;
  merchantTier: MerchantTier;
  capitalCrypto: number;
}): {
  roiPct: number | null;
  buyBank: string;
  buyRate: number;
  sellBank: string;
  sellRate: number;
} {
  const { leg, candidatePrice, panelBank, opposite, perspective, merchantTier, capitalCrypto } =
    params;
  if (candidatePrice <= 0 || !opposite) {
    return {
      roiPct: null,
      buyBank: panelBank,
      buyRate: leg === "BUY" ? candidatePrice : 0,
      sellBank: panelBank,
      sellRate: leg === "SELL" ? candidatePrice : 0,
    };
  }
  const buyRate = leg === "BUY" ? candidatePrice : opposite.buyRate;
  const sellRate = leg === "SELL" ? candidatePrice : opposite.sellRate;
  const buyBank = leg === "BUY" ? panelBank : opposite.buyBank || panelBank;
  const sellBank = leg === "SELL" ? panelBank : opposite.sellBank || panelBank;

  if (buyRate <= 0 || sellRate <= 0) {
    return { roiPct: null, buyBank, buyRate, sellBank, sellRate };
  }
  const sameBank = buyBank === sellBank && buyBank !== "Todos";
  const sim = calculateP2PCycle({
    capitalUsdt: Math.max(10, capitalCrypto),
    buyRate,
    sellRate,
    buyRole: perspective,
    sellRole: perspective,
    cycleDirection: "USDT_VES_USDT",
    bankTransferType: sameBank ? "SAME_BANK" : "INTERBANK_PM",
    merchantTier,
    baseMakerFeePct: DEFAULT_VES_BASE_MAKER_FEE_PCT,
    cyclesPerDay: 1,
  });
  return {
    roiPct: sim.hasValidRates ? sim.netRoiPct : null,
    buyBank,
    buyRate,
    sellBank,
    sellRate,
  };
}

export function evaluatePanelPositioning(params: {
  panel: P2PWatchPanelConfig;
  panelIndex: number;
  result?: PanelOrderbookResult | null;
  merchantNick: string;
  targetRank?: PositioningGoalRank;
  ignorePromoted?: boolean;
  stepVes?: number;
  perspective: P2POrderPerspective;
  merchantTier: MerchantTier;
  capitalCrypto?: number;
  oppositeLegByAsset?: Partial<Record<string, OppositeAssetLeg>>;
}): PanelPositioningEval {
  const {
    panel,
    panelIndex,
    result,
    merchantNick,
    targetRank = 1,
    ignorePromoted = true,
    stepVes = 0.01,
    perspective,
    merchantTier,
    capitalCrypto = 100,
    oppositeLegByAsset,
  } = params;

  const cleanNick = merchantNick.trim().toLowerCase();
  const safeStep = stepVes > 0 && Number.isFinite(stepVes) ? stepVes : 0.01;
  const actionDesc = resolvePanelActionDescriptor(panel.tradeType, perspective);
  const sideLabel =
    actionDesc.leg === "BUY"
      ? perspective === "MAKER"
        ? "Compra Maker"
        : "Compra directa"
      : perspective === "MAKER"
      ? "Venta Maker"
      : "Venta directa";
  const filterContext = buildFilterContext(panel, ignorePromoted);

  const makeAbsent = (detectedTier: MerchantTier | null = null): PanelPositioningEval => ({
    panelId: panel.id,
    panelIndex,
    asset: panel.asset,
    tradeType: panel.tradeType,
    bank: panel.bank,
    leg: actionDesc.leg,
    sideLabel,
    kind: "ABSENT",
    priority: 0,
    tone: "slate",
    targetRank,
    myRank: null,
    isBeyondVisibleTop10: false,
    myPrice: null,
    targetPrice: null,
    targetRivalNick: null,
    suggestedPrice: null,
    deltaFromMyPrice: null,
    gapVsNext: null,
    estimatedMarginPct: null,
    safeAlternativeRank: null,
    safeAlternativePrice: null,
    safeAlternativeMarginPct: null,
    detectedMerchantTier: detectedTier,
    headline: `${panel.bank} · ${panel.asset} (${sideLabel})`,
    actionHint: "Sin anuncio propio en el Top 20 de este filtro.",
    filterContext,
    calcBuyBank: panel.bank,
    calcBuyRate: 0,
    calcSellBank: panel.bank,
    calcSellRate: 0,
  });

  if (!cleanNick || !result || result.asset !== panel.asset || result.trade_type !== panel.tradeType) {
    return makeAbsent(null);
  }

  const allEntries = extractRankPool(result);
  const overallHit = allEntries.find((e) => e.nick_name.trim().toLowerCase() === cleanNick);
  const detectedTier = overallHit
    ? normalizeDetectedTier(overallHit.is_merchant, overallHit.merchant_tier)
    : null;

  const pool = ignorePromoted ? allEntries.filter((e) => !e.is_promoted) : allEntries;
  const myIdx = pool.findIndex((e) => e.nick_name.trim().toLowerCase() === cleanNick);
  if (myIdx === -1) {
    return makeAbsent(detectedTier);
  }

  const myEntry = pool[myIdx];
  const myRank = myIdx + 1;
  const visibleRows = Math.max(1, panel.rows || 10);
  const isBeyondVisibleTop10 = myRank > visibleRows;
  const effTier = detectedTier && merchantTier === "STANDARD" ? detectedTier : merchantTier;
  const opp = oppositeLegByAsset?.[panel.asset] ?? null;

  // En Binance: pestaña SELL (Compra Maker) ordena DESC (subir precio supera); pestaña BUY (Venta Maker) ordena ASC (bajar precio supera)
  const isSellTab = panel.tradeType === "SELL";
  const beatDir: 1 | -1 = isSellTab ? 1 : -1;
  const targetIdx = Math.min(Math.max(1, targetRank) - 1, pool.length - 1);

  if (myIdx > targetIdx) {
    const targetEntry = pool[targetIdx];
    const isTie = Math.abs(myEntry.price - targetEntry.price) < safeStep * 0.5;
    const candidatePrice = roundPrice3(targetEntry.price + beatDir * safeStep);
    const roiInfo = computeRoiForLeg({
      leg: actionDesc.leg,
      candidatePrice,
      panelBank: panel.bank,
      opposite: opp,
      perspective,
      merchantTier: effTier,
      capitalCrypto,
    });

    if (roiInfo.roiPct !== null && roiInfo.roiPct < 0) {
      let safeAltRank: number | null = null;
      let safeAltPrice: number | null = null;
      let safeAltMargin: number | null = null;

      for (let idx = targetIdx + 1; idx < Math.min(pool.length, 10); idx += 1) {
        const rival = pool[idx];
        const cand =
          rival.nick_name.trim().toLowerCase() === cleanNick
            ? myEntry.price
            : roundPrice3(rival.price + beatDir * safeStep);
        const altRoi = computeRoiForLeg({
          leg: actionDesc.leg,
          candidatePrice: cand,
          panelBank: panel.bank,
          opposite: opp,
          perspective,
          merchantTier: effTier,
          capitalCrypto,
        });
        if (altRoi.roiPct !== null && altRoi.roiPct >= 0) {
          safeAltRank = idx + 1;
          safeAltPrice = cand;
          safeAltMargin = altRoi.roiPct;
          break;
        }
      }

      const fallbackCalc = computeRoiForLeg({
        leg: actionDesc.leg,
        candidatePrice: safeAltPrice ?? candidatePrice,
        panelBank: panel.bank,
        opposite: opp,
        perspective,
        merchantTier: effTier,
        capitalCrypto,
      });

      return {
        panelId: panel.id,
        panelIndex,
        asset: panel.asset,
        tradeType: panel.tradeType,
        bank: panel.bank,
        leg: actionDesc.leg,
        sideLabel,
        kind: "MARGIN_ALERT",
        priority: 100,
        tone: "rose",
        targetRank,
        myRank,
        isBeyondVisibleTop10,
        myPrice: myEntry.price,
        targetPrice: targetEntry.price,
        targetRivalNick: targetEntry.nick_name,
        suggestedPrice: safeAltPrice ?? candidatePrice,
        deltaFromMyPrice: roundPrice3((safeAltPrice ?? candidatePrice) - myEntry.price),
        gapVsNext: null,
        estimatedMarginPct: roiInfo.roiPct,
        safeAlternativeRank: safeAltRank,
        safeAlternativePrice: safeAltPrice,
        safeAlternativeMarginPct: safeAltMargin,
        detectedMerchantTier: detectedTier,
        headline: `${panel.bank} · ${panel.asset} (${sideLabel}) · #${myRank} → Meta #${targetRank}`,
        actionHint:
          safeAltRank && safeAltPrice
            ? `Meta #${targetRank} (Bs. ${formatP2PRate(candidatePrice)}) da ${roiInfo.roiPct.toFixed(
                2
              )}% pérdida. Mejor puesto rentable: #${safeAltRank} a Bs. ${formatP2PRate(
                safeAltPrice
              )} (+${(safeAltMargin ?? 0).toFixed(2)}%).`
            : `Meta #${targetRank} (Bs. ${formatP2PRate(candidatePrice)}) rompe equilibrio (${roiInfo.roiPct.toFixed(
                2
              )}%). Mantener margen.`,
        filterContext,
        calcBuyBank: fallbackCalc.buyBank,
        calcBuyRate: fallbackCalc.buyRate,
        calcSellBank: fallbackCalc.sellBank,
        calcSellRate: fallbackCalc.sellRate,
      };
    }

    const delta = roundPrice3(candidatePrice - myEntry.price);
    const kind: PositioningKind = isTie ? "TIE_OUTRANKED" : "OUTRANKED";
    const priority = isTie ? 65 : 80;
    const prefixTag = isBeyondVisibleTop10 ? `#${myRank} (Top 20)` : `#${myRank}`;
    return {
      panelId: panel.id,
      panelIndex,
      asset: panel.asset,
      tradeType: panel.tradeType,
      bank: panel.bank,
      leg: actionDesc.leg,
      sideLabel,
      kind,
      priority,
      tone: "amber",
      targetRank,
      myRank,
      isBeyondVisibleTop10,
      myPrice: myEntry.price,
      targetPrice: targetEntry.price,
      targetRivalNick: targetEntry.nick_name,
      suggestedPrice: candidatePrice,
      deltaFromMyPrice: delta,
      gapVsNext: null,
      estimatedMarginPct: roiInfo.roiPct,
      safeAlternativeRank: null,
      safeAlternativePrice: null,
      safeAlternativeMarginPct: null,
      detectedMerchantTier: detectedTier,
      headline: `${panel.bank} · ${panel.asset} (${sideLabel}) · ${prefixTag} → Meta #${targetRank}`,
      actionHint: isTie
        ? `Empate en Bs. ${formatP2PRate(targetEntry.price)} con ${targetEntry.nick_name}. Ajusta a Bs. ${formatP2PRate(
            candidatePrice
          )} para tomar desempate.`
        : `Publica a Bs. ${formatP2PRate(candidatePrice)} (${delta >= 0 ? "+" : ""}${delta.toFixed(
            2
          )} Bs vs tu tasa) para superar a ${targetEntry.nick_name}.`,
      filterContext,
      calcBuyBank: roiInfo.buyBank,
      calcBuyRate: roiInfo.buyRate,
      calcSellBank: roiInfo.sellBank,
      calcSellRate: roiInfo.sellRate,
    };
  }

  // Ya está dentro de la meta (myRank <= targetRank)
  if (myRank === 1 && pool.length >= 2) {
    const secondEntry = pool[1];
    const gap = roundPrice3(
      isSellTab ? myEntry.price - secondEntry.price : secondEntry.price - myEntry.price
    );
    if (gap > safeStep * 2.001) {
      const cushionPrice = roundPrice3(secondEntry.price + beatDir * safeStep);
      const roiInfo = computeRoiForLeg({
        leg: actionDesc.leg,
        candidatePrice: cushionPrice,
        panelBank: panel.bank,
        opposite: opp,
        perspective,
        merchantTier: effTier,
        capitalCrypto,
      });
      return {
        panelId: panel.id,
        panelIndex,
        asset: panel.asset,
        tradeType: panel.tradeType,
        bank: panel.bank,
        leg: actionDesc.leg,
        sideLabel,
        kind: "CUSHION",
        priority: 50,
        tone: "emerald",
        targetRank,
        myRank,
        isBeyondVisibleTop10,
        myPrice: myEntry.price,
        targetPrice: secondEntry.price,
        targetRivalNick: secondEntry.nick_name,
        suggestedPrice: cushionPrice,
        deltaFromMyPrice: roundPrice3(cushionPrice - myEntry.price),
        gapVsNext: gap,
        estimatedMarginPct: roiInfo.roiPct,
        safeAlternativeRank: null,
        safeAlternativePrice: null,
        safeAlternativeMarginPct: null,
        detectedMerchantTier: detectedTier,
        headline: `${panel.bank} · ${panel.asset} (${sideLabel}) · Líder #1`,
        actionHint: `Tienes +${gap.toFixed(2)} Bs de colchón sobre #2 (${secondEntry.nick_name}). Ajusta a Bs. ${formatP2PRate(
          cushionPrice
        )} sin perder el #1.`,
        filterContext,
        calcBuyBank: roiInfo.buyBank,
        calcBuyRate: roiInfo.buyRate,
        calcSellBank: roiInfo.sellBank,
        calcSellRate: roiInfo.sellRate,
      };
    }
  }

  const currentRoi = computeRoiForLeg({
    leg: actionDesc.leg,
    candidatePrice: myEntry.price,
    panelBank: panel.bank,
    opposite: opp,
    perspective,
    merchantTier: effTier,
    capitalCrypto,
  });

  return {
    panelId: panel.id,
    panelIndex,
    asset: panel.asset,
    tradeType: panel.tradeType,
    bank: panel.bank,
    leg: actionDesc.leg,
    sideLabel,
    kind: "ON_TARGET",
    priority: 20,
    tone: "cyan",
    targetRank,
    myRank,
    isBeyondVisibleTop10,
    myPrice: myEntry.price,
    targetPrice: myEntry.price,
    targetRivalNick: null,
    suggestedPrice: myEntry.price,
    deltaFromMyPrice: 0,
    gapVsNext: null,
    estimatedMarginPct: currentRoi.roiPct,
    safeAlternativeRank: null,
    safeAlternativePrice: null,
    safeAlternativeMarginPct: null,
    detectedMerchantTier: detectedTier,
    headline: `${panel.bank} · ${panel.asset} (${sideLabel}) · En meta #${myRank}`,
    actionHint: "Posición calibrada en tu objetivo. Mantener tasa actual.",
    filterContext,
    calcBuyBank: currentRoi.buyBank,
    calcBuyRate: currentRoi.buyRate,
    calcSellBank: currentRoi.sellBank,
    calcSellRate: currentRoi.sellRate,
  };
}

function deriveOppositeLegsByAsset(
  panels: readonly P2PWatchPanelConfig[],
  resultsByPanelId: Record<string, PanelOrderbookResult | undefined>,
  perspective: P2POrderPerspective,
  merchantNick: string
): Record<string, OppositeAssetLeg> {
  const cleanNick = merchantNick.trim().toLowerCase();
  const marketMap: Record<string, OppositeAssetLeg> = {};
  const ownMap: Record<string, OppositeAssetLeg> = {};

  const recordCandidate = (
    targetMap: Record<string, OppositeAssetLeg>,
    asset: string,
    bank: string,
    leg: "BUY" | "SELL",
    price: number
  ) => {
    if (price <= 0) return;
    if (!targetMap[asset]) {
      targetMap[asset] = {
        buyRate: 0,
        sellRate: 0,
        buyBank: bank,
        sellBank: bank,
      };
    }
    const entry = targetMap[asset];
    if (leg === "BUY") {
      if (entry.buyRate <= 0 || price < entry.buyRate) {
        entry.buyRate = price;
        entry.buyBank = bank;
      }
    } else if (entry.sellRate <= 0 || price > entry.sellRate) {
      entry.sellRate = price;
      entry.sellBank = bank;
    }
  };

  for (const panel of panels) {
    const res = resultsByPanelId[panel.id];
    if (!res || !res.ads.length || res.asset !== panel.asset || res.trade_type !== panel.tradeType) {
      continue;
    }
    const action = resolvePanelActionDescriptor(panel.tradeType, perspective);
    const organicAd = res.ads.find((a) => !a.is_promoted) ?? res.ads[0];
    if (organicAd) {
      recordCandidate(marketMap, panel.asset, panel.bank, action.leg, organicAd.price);
    }
    if (cleanNick) {
      const pool = extractRankPool(res);
      const ownItem = pool.find((item) => item.nick_name.trim().toLowerCase() === cleanNick);
      if (ownItem) {
        recordCandidate(ownMap, panel.asset, panel.bank, action.leg, ownItem.price);
      }
    }
  }

  const assets = new Set([...Object.keys(marketMap), ...Object.keys(ownMap)]);
  const merged: Record<string, OppositeAssetLeg> = {};
  for (const asset of assets) {
    const mkt = marketMap[asset];
    const own = ownMap[asset];
    merged[asset] = {
      buyRate: own && own.buyRate > 0 ? own.buyRate : mkt?.buyRate ?? 0,
      buyBank: own && own.buyRate > 0 ? own.buyBank : mkt?.buyBank ?? "Banesco",
      sellRate: own && own.sellRate > 0 ? own.sellRate : mkt?.sellRate ?? 0,
      sellBank: own && own.sellRate > 0 ? own.sellBank : mkt?.sellBank ?? "Banesco",
    };
  }
  return merged;
}

export function buildPositioningHudState(params: {
  panels: readonly P2PWatchPanelConfig[];
  resultsByPanelId: Record<string, PanelOrderbookResult | undefined>;
  merchantNick: string;
  targetRank?: PositioningGoalRank;
  ignorePromoted?: boolean;
  stepVes?: number;
  perspective: P2POrderPerspective;
  merchantTier: MerchantTier;
  capitalCrypto?: number;
  oppositeLegByAsset?: Partial<Record<string, OppositeAssetLeg>>;
  maxSecondaryVisible?: number;
}): PositioningHudState {
  const {
    panels,
    resultsByPanelId,
    merchantNick,
    targetRank = 1,
    ignorePromoted = true,
    stepVes = 0.01,
    perspective,
    merchantTier,
    capitalCrypto = 100,
    oppositeLegByAsset,
    maxSecondaryVisible = 2,
  } = params;

  const autoOpposite = deriveOppositeLegsByAsset(
    panels,
    resultsByPanelId,
    perspective,
    merchantNick
  );
  const mergedOpposite: Partial<Record<string, OppositeAssetLeg>> = {
    ...autoOpposite,
    ...oppositeLegByAsset,
  };

  let detectedTier: MerchantTier | null = null;
  const byPanelId: Record<string, PanelPositioningEval> = {};
  const evals: PanelPositioningEval[] = [];

  panels.forEach((panel, panelIndex) => {
    const ev = evaluatePanelPositioning({
      panel,
      panelIndex,
      result: resultsByPanelId[panel.id],
      merchantNick,
      targetRank,
      ignorePromoted,
      stepVes,
      perspective,
      merchantTier,
      capitalCrypto,
      oppositeLegByAsset: mergedOpposite,
    });
    byPanelId[panel.id] = ev;
    evals.push(ev);
    if (!detectedTier && ev.detectedMerchantTier) {
      detectedTier = ev.detectedMerchantTier;
    }
  });

  const actionable = evals
    .filter(
      (ev) =>
        ev.kind === "MARGIN_ALERT" ||
        ev.kind === "OUTRANKED" ||
        ev.kind === "TIE_OUTRANKED" ||
        ev.kind === "CUSHION"
    )
    .sort((a, b) => {
      if (b.priority !== a.priority) return b.priority - a.priority;
      const gapA = (a.myRank ?? 0) - a.targetRank;
      const gapB = (b.myRank ?? 0) - b.targetRank;
      if (gapB !== gapA) return gapB - gapA;
      return a.panelIndex - b.panelIndex;
    });

  const summary: PositioningHudSummary = {
    totalEvaluated: evals.length,
    totalMatched: evals.filter((e) => e.kind !== "ABSENT").length,
    marginAlertCount: evals.filter((e) => e.kind === "MARGIN_ALERT").length,
    outrankedCount: evals.filter((e) => e.kind === "OUTRANKED" || e.kind === "TIE_OUTRANKED").length,
    cushionCount: evals.filter((e) => e.kind === "CUSHION").length,
    onTargetCount: evals.filter((e) => e.kind === "ON_TARGET").length,
    absentCount: evals.filter((e) => e.kind === "ABSENT").length,
    actionableCount: actionable.length,
  };

  const capSecondary = Math.max(0, maxSecondaryVisible);
  return {
    primaryAlert: actionable[0] ?? null,
    secondaryAlerts: actionable.slice(1, 1 + capSecondary),
    allActionableAlerts: actionable,
    remainingAlertsCount: Math.max(0, actionable.length - (1 + capSecondary)),
    byPanelId,
    detectedMerchantTier: detectedTier,
    summary,
  };
}

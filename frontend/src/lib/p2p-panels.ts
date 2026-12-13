export type P2PTradeSide = "BUY" | "SELL";
export type P2PAssetSymbol = "USDT" | "USDC";
export type P2PPanelSortBy = "PRICE" | "ORDERS" | "COMPLETION";
export type P2POrderPerspective = "MAKER" | "TAKER";
export type P2PBoardLayoutRows = 1 | 2;

export interface P2PWatchPanelConfig {
  id: string;
  tradeType: P2PTradeSide;
  asset: P2PAssetSymbol;
  fiat: "VES";
  bank: string;
  amountVes: number | null;
  merchantOnly: boolean;
  hidePromoted: boolean;
  maxTimeMin: number | null;
  sortBy: P2PPanelSortBy;
  rows: number;
  alertsEnabled?: boolean;
}

export const DEFAULT_P2P_PANEL_COUNT = 7;
export const MAX_P2P_PANELS = 16;
export const P2P_PANELS_STORAGE_KEY = "p2p_watch_panels_v1";
export const P2P_FOLLOWED_MERCHANTS_KEY = "p2p_followed_merchants_v1";
export const P2P_REFRESH_STORAGE_KEY = "p2p_panels_refresh_ms";
export const P2P_LAYOUT_ROWS_STORAGE_KEY = "p2p_panels_layout_rows_v1";
export const P2P_CLEAN_VIEW_STORAGE_KEY = "p2p_panels_clean_view_v1";
export const DEFAULT_P2P_REFRESH_MS = 2000;

export function sanitizeStoredLayoutRows(raw: string | null): P2PBoardLayoutRows {
  return raw === "2" ? 2 : 1;
}

export function formatP2PRate(price: number): string {
  if (!Number.isFinite(price) || price <= 0) return "0.00";
  const scaled3 = Math.round((price + Number.EPSILON) * 1000) / 1000;
  const thirdDecimalDigit = Math.round(scaled3 * 1000) % 10;
  return thirdDecimalDigit !== 0 ? scaled3.toFixed(3) : scaled3.toFixed(2);
}

export const P2P_TIME_LIMIT_OPTIONS = [3, 5, 10, 15, 30, 45, 60] as const;

export const P2P_REFRESH_RATE_OPTIONS: ReadonlyArray<{ ms: number; label: string }> = [
  { ms: DEFAULT_P2P_REFRESH_MS, label: "2s" },
  { ms: 0, label: "Pausa" },
];

export function sanitizeStoredRefreshRateMs(raw: string | null): number {
  if (raw === "0") return 0;
  return DEFAULT_P2P_REFRESH_MS;
}

export const P2P_PANEL_BANK_OPTIONS: readonly string[] = [
  "Todos",
  "Banesco",
  "Banco de Venezuela",
  "Mercantil",
  "Pago Móvil",
  "BBVA Provincial",
  "BNC",
  "Bancamiga",
  "Bancaribe",
  "Banplus",
  "BFC",
  "Banco Plaza",
  "Transferencia Bancaria",
];

const DEFAULT_SEVEN_TEMPLATES: ReadonlyArray<Omit<P2PWatchPanelConfig, "id">> = [
  {
    tradeType: "SELL",
    asset: "USDT",
    fiat: "VES",
    bank: "Banesco",
    amountVes: 100000,
    merchantOnly: false,
    hidePromoted: false,
    maxTimeMin: null,
    sortBy: "PRICE",
    rows: 10,
  },
  {
    tradeType: "BUY",
    asset: "USDT",
    fiat: "VES",
    bank: "Banesco",
    amountVes: 100000,
    merchantOnly: false,
    hidePromoted: false,
    maxTimeMin: null,
    sortBy: "PRICE",
    rows: 10,
  },
  {
    tradeType: "SELL",
    asset: "USDT",
    fiat: "VES",
    bank: "Banco de Venezuela",
    amountVes: 100000,
    merchantOnly: false,
    hidePromoted: false,
    maxTimeMin: null,
    sortBy: "PRICE",
    rows: 10,
  },
  {
    tradeType: "BUY",
    asset: "USDT",
    fiat: "VES",
    bank: "Banco de Venezuela",
    amountVes: 100000,
    merchantOnly: false,
    hidePromoted: false,
    maxTimeMin: null,
    sortBy: "PRICE",
    rows: 10,
  },
  {
    tradeType: "SELL",
    asset: "USDT",
    fiat: "VES",
    bank: "Mercantil",
    amountVes: 100000,
    merchantOnly: false,
    hidePromoted: false,
    maxTimeMin: null,
    sortBy: "PRICE",
    rows: 10,
  },
  {
    tradeType: "BUY",
    asset: "USDT",
    fiat: "VES",
    bank: "Mercantil",
    amountVes: 100000,
    merchantOnly: false,
    hidePromoted: false,
    maxTimeMin: null,
    sortBy: "PRICE",
    rows: 10,
  },
  {
    tradeType: "SELL",
    asset: "USDT",
    fiat: "VES",
    bank: "Pago Móvil",
    amountVes: 50000,
    merchantOnly: false,
    hidePromoted: false,
    maxTimeMin: null,
    sortBy: "PRICE",
    rows: 10,
  },
];

let _nextSeq = 100;
function nextPanelId(): string {
  _nextSeq += 1;
  return `p2p-panel-${Date.now().toString(36)}-${_nextSeq}`;
}

export function createDefaultP2PPanels(count: number = DEFAULT_P2P_PANEL_COUNT): P2PWatchPanelConfig[] {
  const safeCount = Math.max(1, Math.min(MAX_P2P_PANELS, Math.trunc(count || DEFAULT_P2P_PANEL_COUNT)));
  const panels: P2PWatchPanelConfig[] = [];
  for (let i = 0; i < safeCount; i += 1) {
    const tpl = DEFAULT_SEVEN_TEMPLATES[i % DEFAULT_SEVEN_TEMPLATES.length];
    panels.push({
      ...tpl,
      id: `p2p-default-${i + 1}`,
    });
  }
  return panels;
}

export function setP2PPanelCount(
  current: readonly P2PWatchPanelConfig[],
  targetCount: number
): P2PWatchPanelConfig[] {
  const safeTarget = Math.max(1, Math.min(MAX_P2P_PANELS, Math.trunc(targetCount || 1)));
  if (current.length === safeTarget) {
    return [...current];
  }
  if (current.length > safeTarget) {
    return current.slice(0, safeTarget);
  }
  let working = [...current];
  while (working.length < safeTarget) {
    const tpl = DEFAULT_SEVEN_TEMPLATES[working.length % DEFAULT_SEVEN_TEMPLATES.length];
    working = addP2PPanel(working, tpl);
  }
  return working;
}

export function addP2PPanel(
  current: readonly P2PWatchPanelConfig[],
  template?: Partial<Omit<P2PWatchPanelConfig, "id">>
): P2PWatchPanelConfig[] {
  if (current.length >= MAX_P2P_PANELS) {
    return [...current];
  }
  const fallbackBase =
    current[current.length - 1] ?? DEFAULT_SEVEN_TEMPLATES[0];
  const nextSide: P2PTradeSide =
    template?.tradeType ?? (fallbackBase.tradeType === "SELL" ? "BUY" : "SELL");
  const nextItem: P2PWatchPanelConfig = {
    id: nextPanelId(),
    tradeType: nextSide,
    asset: template?.asset === "USDC" ? "USDC" : (template?.asset ?? fallbackBase.asset ?? "USDT"),
    fiat: "VES",
    bank: template?.bank ?? fallbackBase.bank ?? "Todos",
    amountVes:
      template && "amountVes" in template
        ? template.amountVes ?? null
        : fallbackBase.amountVes ?? null,
    merchantOnly: template?.merchantOnly ?? fallbackBase.merchantOnly ?? false,
    hidePromoted: template?.hidePromoted ?? fallbackBase.hidePromoted ?? false,
    maxTimeMin:
      template && "maxTimeMin" in template
        ? template.maxTimeMin ?? null
        : fallbackBase.maxTimeMin ?? null,
    sortBy: template?.sortBy ?? fallbackBase.sortBy ?? "PRICE",
    rows: Math.max(5, Math.min(20, template?.rows ?? fallbackBase.rows ?? 10)),
  };
  return [...current, nextItem];
}

export function duplicateP2PPanel(
  current: readonly P2PWatchPanelConfig[],
  sourceId: string
): P2PWatchPanelConfig[] {
  if (current.length >= MAX_P2P_PANELS) {
    return [...current];
  }
  const idx = current.findIndex((p) => p.id === sourceId);
  if (idx === -1) {
    return addP2PPanel(current);
  }
  const src = current[idx];
  const copy: P2PWatchPanelConfig = {
    ...src,
    id: nextPanelId(),
    alertsEnabled: Boolean(src.alertsEnabled),
  };
  return [...current.slice(0, idx + 1), copy, ...current.slice(idx + 1)];
}

export function removeP2PPanel(
  current: readonly P2PWatchPanelConfig[],
  targetId: string
): P2PWatchPanelConfig[] {
  if (current.length <= 1) {
    return [...current];
  }
  const filtered = current.filter((p) => p.id !== targetId);
  return filtered.length > 0 ? filtered : [current[0]];
}

export function updateP2PPanel(
  current: readonly P2PWatchPanelConfig[],
  targetId: string,
  patch: Partial<Omit<P2PWatchPanelConfig, "id" | "fiat">>
): P2PWatchPanelConfig[] {
  return current.map((panel) => {
    if (panel.id !== targetId) return panel;
    return {
      ...panel,
      ...patch,
      id: panel.id,
      fiat: "VES",
      rows:
        patch.rows !== undefined
          ? Math.max(5, Math.min(20, Math.trunc(patch.rows)))
          : panel.rows,
    };
  });
}

export function togglePanelAlerts(
  current: readonly P2PWatchPanelConfig[],
  targetId: string
): P2PWatchPanelConfig[] {
  return current.map((panel) =>
    panel.id === targetId
      ? { ...panel, alertsEnabled: !Boolean(panel.alertsEnabled) }
      : { ...panel, alertsEnabled: Boolean(panel.alertsEnabled) }
  );
}

export function clearAllPanelAlerts(
  current: readonly P2PWatchPanelConfig[]
): P2PWatchPanelConfig[] {
  return current.map((panel) => ({ ...panel, alertsEnabled: false }));
}

export function resolveNotificationPanels(
  panels: readonly P2PWatchPanelConfig[]
): P2PWatchPanelConfig[] {
  const watched = panels.filter((p) => Boolean(p.alertsEnabled));
  return watched.length > 0 ? watched : [...panels];
}

export function sanitizeFollowedMerchants(raw: unknown): string[] {
  const items: string[] = Array.isArray(raw)
    ? raw.filter((v): v is string => typeof v === "string")
    : typeof raw === "string"
    ? raw.split(/[,\n]+/)
    : [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const rawNick of items) {
    const clean = rawNick.replace(/\s+/g, " ").trim().slice(0, 80);
    if (!clean) continue;
    const key = clean.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(clean);
    if (out.length >= 12) break;
  }
  return out;
}

export function sanitizeStoredP2PPanels(rawJson: string | null): P2PWatchPanelConfig[] {
  if (!rawJson) return createDefaultP2PPanels();
  try {
    const parsed = JSON.parse(rawJson);
    if (!Array.isArray(parsed) || parsed.length === 0) {
      return createDefaultP2PPanels();
    }
    const seenIds = new Set<string>();
    const valid: P2PWatchPanelConfig[] = [];
    for (const item of parsed.slice(0, MAX_P2P_PANELS)) {
      if (!item || typeof item !== "object") continue;
      const rawId = typeof item.id === "string" && item.id.trim() ? item.id.trim() : nextPanelId();
      const uniqueId = seenIds.has(rawId) ? nextPanelId() : rawId;
      seenIds.add(uniqueId);

      const tradeType: P2PTradeSide = item.tradeType === "SELL" ? "SELL" : "BUY";
      const asset: P2PAssetSymbol = item.asset === "USDC" ? "USDC" : "USDT";
      const bank =
        typeof item.bank === "string" && item.bank.trim() ? item.bank.trim().slice(0, 64) : "Todos";
      const numAmt = Number(item.amountVes);
      const amountVes =
        item.amountVes !== null &&
        item.amountVes !== undefined &&
        item.amountVes !== "" &&
        Number.isFinite(numAmt) &&
        numAmt > 0
          ? Math.min(500_000_000, Math.round(numAmt * 100) / 100)
          : null;
      const sortBy: P2PPanelSortBy =
        item.sortBy === "ORDERS" || item.sortBy === "COMPLETION" ? item.sortBy : "PRICE";
      const rawTime = Number(item.maxTimeMin);
      const maxTimeMin =
        item.maxTimeMin !== null &&
        item.maxTimeMin !== undefined &&
        item.maxTimeMin !== "" &&
        Number.isFinite(rawTime) &&
        rawTime >= 1 &&
        rawTime <= 180
          ? Math.trunc(rawTime)
          : null;
      const numRows = Number(item.rows);
      const rows = Number.isFinite(numRows) ? Math.max(5, Math.min(20, Math.trunc(numRows))) : 10;

      valid.push({
        id: uniqueId,
        tradeType,
        asset,
        fiat: "VES",
        bank,
        amountVes,
        merchantOnly: Boolean(item.merchantOnly),
        hidePromoted: Boolean(item.hidePromoted),
        maxTimeMin,
        sortBy,
        rows,
        alertsEnabled: Boolean(item.alertsEnabled),
      });
    }
    return valid.length > 0 ? valid : createDefaultP2PPanels();
  } catch {
    return createDefaultP2PPanels();
  }
}

export interface PanelActionDescriptor {
  leg: "BUY" | "SELL";
  buttonLabel: string;
  badgeLabel: string;
  tone: "emerald" | "rose";
}

/**
 * En Binance P2P:
 * - Pestaña "SELL" (Vender) lista comerciantes COMPRANDO cripto (en modo MAKER es tu competencia de Compra -> "Fijar compra").
 * - Pestaña "BUY" (Comprar) lista comerciantes VENDIENDO cripto (en modo MAKER es tu competencia de Venta -> "Fijar venta").
 * - En modo TAKER tomas directamente el anuncio: "Comprar" en BUY y "Vender" en SELL.
 */
export function resolvePanelActionDescriptor(
  panelTradeType: P2PTradeSide,
  perspective: P2POrderPerspective
): PanelActionDescriptor {
  if (perspective === "MAKER") {
    if (panelTradeType === "SELL") {
      return {
        leg: "BUY",
        buttonLabel: "Fijar compra",
        badgeLabel: "Comp. Compra Maker",
        tone: "emerald",
      };
    }
    return {
      leg: "SELL",
      buttonLabel: "Fijar venta",
      badgeLabel: "Comp. Venta Maker",
      tone: "rose",
    };
  }

  if (panelTradeType === "BUY") {
    return {
      leg: "BUY",
      buttonLabel: "Comprar",
      badgeLabel: "Ofertas Compra",
      tone: "emerald",
    };
  }
  return {
    leg: "SELL",
    buttonLabel: "Vender",
    badgeLabel: "Demandas Venta",
    tone: "rose",
  };
}

export function buildCalculatorAdHref(params: {
  leg: "BUY" | "SELL";
  adPrice: number;
  adBank: string;
  pairedBuyBank?: string | null;
  pairedBuyRate?: number | null;
  pairedSellBank?: string | null;
  pairedSellRate?: number | null;
  amountUsdt: number;
  role: P2POrderPerspective;
  asset?: P2PAssetSymbol | string;
}): string {
  const cleanBank = (params.adBank || "Pago Móvil").trim() || "Pago Móvil";
  const safePrice = Number.isFinite(params.adPrice) && params.adPrice > 0 ? params.adPrice : 0;

  const buyBank =
    params.leg === "BUY"
      ? cleanBank
      : (params.pairedBuyBank || cleanBank).trim() || cleanBank;
  const buyRate =
    params.leg === "BUY"
      ? safePrice
      : params.pairedBuyRate && params.pairedBuyRate > 0
      ? params.pairedBuyRate
      : safePrice;

  const sellBank =
    params.leg === "SELL"
      ? cleanBank
      : (params.pairedSellBank || cleanBank).trim() || cleanBank;
  const sellRate =
    params.leg === "SELL"
      ? safePrice
      : params.pairedSellRate && params.pairedSellRate > 0
      ? params.pairedSellRate
      : safePrice;

  const query = new URLSearchParams();
  query.set("buyBank", buyBank);
  query.set("buyRate", formatP2PRate(buyRate));
  query.set("sellBank", sellBank);
  query.set("sellRate", formatP2PRate(sellRate));
  query.set("amount", String(params.amountUsdt > 0 ? params.amountUsdt : 100));
  query.set("role", params.role);
  if (params.asset && params.asset.trim().toUpperCase() === "USDC") {
    query.set("asset", "USDC");
  }

  return `/calculator?${query.toString()}`;
}

export function computeNextPollDelayMs(params: {
  baseRefreshMs: number;
  consecutiveFailures: number;
  degradedRatio?: number;
  randomUnit?: number;
}): number {
  const base = Math.max(0, Math.round(params.baseRefreshMs || 0));
  if (base <= 0) return 0;

  const u =
    typeof params.randomUnit === "number" && Number.isFinite(params.randomUnit)
      ? Math.min(1, Math.max(0, params.randomUnit))
      : Math.random();

  const degraded = (params.degradedRatio ?? 0) >= 0.5;
  const failures = Math.max(0, Math.trunc(params.consecutiveFailures || 0));

  if (failures > 0 || degraded) {
    const exp = Math.max(1, Math.min(4, failures || 1));
    const backoffBase = Math.min(12000, Math.round(base * Math.pow(2, exp)));
    return backoffBase + Math.round(u * 500);
  }

  // Jitter suave (-10% a +20%) para desfasar navegadores en el tiempo
  const minOffset = -Math.min(200, Math.round(base * 0.1));
  const maxOffset = Math.min(400, Math.round(base * 0.2));
  const jitter = Math.round(minOffset + u * (maxOffset - minOffset));
  return Math.max(850, base + jitter);
}

export function buildWebSocketLiveUrl(apiBaseUrl?: string): string {
  const configuredApi =
    (apiBaseUrl && apiBaseUrl.trim()) ||
    (typeof process !== "undefined" && process.env.NEXT_PUBLIC_API_URL
      ? process.env.NEXT_PUBLIC_API_URL.trim()
      : "");
  if (configuredApi) {
    const clean = configuredApi.replace(/\/+$/, "");
    if (clean.startsWith("https://")) {
      return `wss://${clean.slice("https://".length)}/ws/live`;
    }
    if (clean.startsWith("http://")) {
      return `ws://${clean.slice("http://".length)}/ws/live`;
    }
    return `${clean}/ws/live`;
  }

  if (typeof window !== "undefined" && window.location?.hostname) {
    const wsProto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const port = window.location.port;
    if (!port || port === "80" || port === "443") {
      return `${wsProto}//${window.location.host}/ws/live`;
    }
    return `${wsProto}//${window.location.hostname}:8000/ws/live`;
  }

  return "ws://127.0.0.1:8000/ws/live";
}

export function computeAutoPanelGridStyle(
  panelCount: number,
  layoutRows: P2PBoardLayoutRows = 1
): {
  gridTemplateColumns: string;
  minColumnPx: number;
  columnsPerRow: number;
} {
  const safeCount = Math.max(1, Math.min(MAX_P2P_PANELS, Math.trunc(panelCount || 1)));
  const columnsPerRow =
    layoutRows === 2 && safeCount > 1 ? Math.ceil(safeCount / 2) : safeCount;
  // En modo normal o en 2 filas, escala el ancho mínimo para encajar 4 columnas en TV/laptops 1280px
  const minColumnPx =
    columnsPerRow <= 2 ? 300 : columnsPerRow <= 4 ? 228 : columnsPerRow <= 7 ? 234 : 228;
  return {
    gridTemplateColumns: `repeat(${columnsPerRow}, minmax(${minColumnPx}px, 1fr))`,
    minColumnPx,
    columnsPerRow,
  };
}

export interface OrderedPanelBanks {
  primaryBank: string | null;
  extraBanks: string[];
}

function normalizeBankCompareKey(bank: string): string {
  const low = (bank || "").trim().toLowerCase();
  if (
    low === "bank transfer" ||
    low === "transferencia bancaria" ||
    low === "banktransfer"
  ) {
    return "transferencia bancaria";
  }
  return low;
}

/**
 * Ordena los métodos de pago de un anuncio poniendo primero el banco filtrado
 * en el panel (o el primero canónico si el filtro es "Todos") para alinear
 * visualmente todas las tarjetas a 1 línea y agrupar el resto bajo "+N más".
 */
export function orderPanelBanks(
  canonicalBanks: readonly string[],
  filterBank: string
): OrderedPanelBanks {
  const cleanBanks = canonicalBanks.filter((b) => Boolean(b && b.trim()));
  if (cleanBanks.length === 0) {
    return { primaryBank: null, extraBanks: [] };
  }

  const cleanFilter = (filterBank || "").trim();
  if (!cleanFilter || cleanFilter.toLowerCase() === "todos") {
    return {
      primaryBank: cleanBanks[0],
      extraBanks: cleanBanks.slice(1),
    };
  }

  const targetKey = normalizeBankCompareKey(cleanFilter);
  const matchIdx = cleanBanks.findIndex((b) => {
    const key = normalizeBankCompareKey(b);
    return key === targetKey || key.includes(targetKey) || targetKey.includes(key);
  });

  if (matchIdx <= 0) {
    return {
      primaryBank: cleanBanks[0],
      extraBanks: cleanBanks.slice(1),
    };
  }

  const primaryBank = cleanBanks[matchIdx];
  const extraBanks = cleanBanks.filter((_, idx) => idx !== matchIdx);
  return { primaryBank, extraBanks };
}

export function mergePanelResults<
  T extends {
    panel_id: string;
    source?: string;
    asset?: string;
    trade_type?: string;
    ads?: readonly unknown[];
  }
>(
  prev: Record<string, T | undefined>,
  incoming: readonly T[],
  activePanels: readonly Pick<P2PWatchPanelConfig, "id">[]
): Record<string, T> {
  const activeIds = new Set(activePanels.map((p) => p.id));
  const merged: Record<string, T> = {};
  for (const [key, val] of Object.entries(prev)) {
    if (val && activeIds.has(key)) {
      merged[key] = val;
    }
  }
  for (const item of incoming) {
    if (!activeIds.has(item.panel_id)) continue;
    const prevItem = merged[item.panel_id];
    const isEmptyFallback =
      item.source === "error_fallback" && (!item.ads || item.ads.length === 0);
    if (
      isEmptyFallback &&
      prevItem &&
      prevItem.ads &&
      prevItem.ads.length > 0 &&
      prevItem.asset === item.asset &&
      prevItem.trade_type === item.trade_type
    ) {
      merged[item.panel_id] = {
        ...prevItem,
        source: "stale_cache",
      };
      continue;
    }
    merged[item.panel_id] = item;
  }
  return merged;
}

export function haveStructuralPanelFiltersChanged(
  prev: readonly P2PWatchPanelConfig[],
  next: readonly P2PWatchPanelConfig[]
): boolean {
  if (prev.length !== next.length) return true;
  for (let i = 0; i < prev.length; i += 1) {
    const a = prev[i];
    const b = next[i];
    if (
      a.id !== b.id ||
      a.tradeType !== b.tradeType ||
      a.asset !== b.asset ||
      a.fiat !== b.fiat ||
      a.bank !== b.bank ||
      a.merchantOnly !== b.merchantOnly ||
      a.hidePromoted !== b.hidePromoted ||
      a.maxTimeMin !== b.maxTimeMin ||
      a.sortBy !== b.sortBy ||
      a.rows !== b.rows
    ) {
      return true;
    }
  }
  return false;
}

export interface BoardLegCandidate {
  advNo: string;
  nickName: string;
  bank: string;
  price: number;
  asset: string;
}

export interface BoardPanelResultLike {
  asset: string;
  trade_type: string;
  ads: Array<{
    adv_no: string;
    nick_name: string;
    price: number;
    is_promoted?: boolean;
    banks: string[];
    asset?: string;
  }>;
}

export interface ResolvedBoardAutoPair {
  effBuyBank: string;
  effBuyRate: number;
  effBuyNick: string | null;
  effBuyAsset: string;
  effSellBank: string;
  effSellRate: number;
  effSellNick: string | null;
  effSellAsset: string;
  hasMixedAssets: boolean;
  spreadVes: number;
  spreadPct: number;
  refOppositeVes: number;
  refOppositePct: number;
}

export function resolveBoardAutoPair(params: {
  panels: readonly P2PWatchPanelConfig[];
  resultsByPanelId: Record<string, BoardPanelResultLike | undefined>;
  perspective: P2POrderPerspective;
  isMaker: boolean;
  pinnedBuy: BoardLegCandidate | null;
  pinnedSell: BoardLegCandidate | null;
  fallbackBuyBank?: string;
  fallbackBuyRate?: number;
  fallbackSellBank?: string;
  fallbackSellRate?: number;
  dedupeBanksFn: (banks: string[]) => string[];
}): ResolvedBoardAutoPair {
  const {
    panels,
    resultsByPanelId,
    perspective,
    isMaker,
    pinnedBuy,
    pinnedSell,
    fallbackBuyBank,
    fallbackBuyRate,
    fallbackSellBank,
    fallbackSellRate,
    dedupeBanksFn,
  } = params;

  const targetAutoAsset =
    pinnedBuy && !pinnedSell
      ? pinnedBuy.asset
      : pinnedSell && !pinnedBuy
      ? pinnedSell.asset
      : panels.some((p) => p.asset === "USDT")
      ? "USDT"
      : panels[0]?.asset ?? "USDT";

  const scanLegs = (filterAsset?: string) => {
    let bestBuy: BoardLegCandidate | null = null;
    let bestSell: BoardLegCandidate | null = null;
    for (const panel of panels) {
      if (filterAsset && panel.asset !== filterAsset) continue;
      const res = resultsByPanelId[panel.id];
      if (!res || !res.ads.length) continue;
      if (res.asset !== panel.asset || res.trade_type !== panel.tradeType) continue;
      const action = resolvePanelActionDescriptor(panel.tradeType, perspective);
      const organicAd = res.ads.find((a) => !a.is_promoted) ?? res.ads[0];
      if (!organicAd || organicAd.price <= 0) continue;
      const cleanBank =
        dedupeBanksFn(organicAd.banks)[0] ||
        (panel.bank !== "Todos" ? panel.bank : "Pago Móvil");
      const adAsset = organicAd.asset || res.asset || panel.asset;

      if (action.leg === "BUY") {
        const isBetter =
          !bestBuy ||
          (isMaker ? organicAd.price > bestBuy.price : organicAd.price < bestBuy.price);
        if (isBetter) {
          bestBuy = {
            advNo: organicAd.adv_no,
            nickName: organicAd.nick_name,
            bank: cleanBank,
            price: organicAd.price,
            asset: adAsset,
          };
        }
      } else {
        const isBetter =
          !bestSell ||
          (isMaker ? organicAd.price < bestSell.price : organicAd.price > bestSell.price);
        if (isBetter) {
          bestSell = {
            advNo: organicAd.adv_no,
            nickName: organicAd.nick_name,
            bank: cleanBank,
            price: organicAd.price,
            asset: adAsset,
          };
        }
      }
    }
    return { bestBuy, bestSell };
  };

  const primaryLegs = scanLegs(targetAutoAsset);
  const fallbackLegs =
    !primaryLegs.bestBuy || !primaryLegs.bestSell ? scanLegs(undefined) : primaryLegs;
  const autoBuy = primaryLegs.bestBuy ?? fallbackLegs.bestBuy;
  const autoSell = primaryLegs.bestSell ?? fallbackLegs.bestSell;

  const effBuyBank = pinnedBuy?.bank || autoBuy?.bank || fallbackBuyBank || "Banesco";
  const effBuyRate = pinnedBuy?.price || autoBuy?.price || fallbackBuyRate || 0;
  const effBuyNick = pinnedBuy?.nickName || autoBuy?.nickName || null;
  const effBuyAsset = pinnedBuy?.asset || autoBuy?.asset || targetAutoAsset;

  const effSellBank = pinnedSell?.bank || autoSell?.bank || fallbackSellBank || "Banesco";
  const effSellRate = pinnedSell?.price || autoSell?.price || fallbackSellRate || 0;
  const effSellNick = pinnedSell?.nickName || autoSell?.nickName || null;
  const effSellAsset = pinnedSell?.asset || autoSell?.asset || targetAutoAsset;

  const hasMixedAssets =
    effBuyRate > 0 && effSellRate > 0 && effBuyAsset !== effSellAsset;
  const spreadVes =
    effBuyRate > 0 && effSellRate > 0 ? effSellRate - effBuyRate : 0;
  const spreadPct =
    effBuyRate > 0 && effSellRate > 0 ? (spreadVes / effBuyRate) * 100 : 0;
  const refOppositeVes = -spreadVes;
  const refOppositePct =
    effSellRate > 0 && effBuyRate > 0 ? (refOppositeVes / effSellRate) * 100 : 0;

  return {
    effBuyBank,
    effBuyRate,
    effBuyNick,
    effBuyAsset,
    effSellBank,
    effSellRate,
    effSellNick,
    effSellAsset,
    hasMixedAssets,
    spreadVes,
    spreadPct,
    refOppositeVes,
    refOppositePct,
  };
}

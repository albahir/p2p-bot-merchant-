export type P2PTradeSide = "BUY" | "SELL";
export type P2PAssetSymbol = "USDT" | "USDC";
export type P2PPanelSortBy = "PRICE" | "ORDERS" | "COMPLETION";
export type P2POrderPerspective = "MAKER" | "TAKER";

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
}

export const DEFAULT_P2P_PANEL_COUNT = 7;
export const MAX_P2P_PANELS = 16;
export const P2P_PANELS_STORAGE_KEY = "p2p_watch_panels_v1";
export const P2P_REFRESH_STORAGE_KEY = "p2p_panels_refresh_ms";
export const DEFAULT_P2P_REFRESH_MS = 2000;

export const P2P_TIME_LIMIT_OPTIONS = [3, 5, 10, 15, 30, 45, 60] as const;

export const P2P_REFRESH_RATE_OPTIONS: ReadonlyArray<{ ms: number; label: string }> = [
  { ms: 1000, label: "1s" },
  { ms: 2000, label: "2s" },
  { ms: 3000, label: "3s" },
  { ms: 5000, label: "5s" },
  { ms: 10000, label: "10s" },
  { ms: 20000, label: "20s" },
  { ms: 0, label: "Pausa" },
];

export function sanitizeStoredRefreshRateMs(raw: string | null): number {
  if (raw === null || raw === "") return DEFAULT_P2P_REFRESH_MS;
  const num = Number(raw);
  if (P2P_REFRESH_RATE_OPTIONS.some((opt) => opt.ms === num)) {
    return num;
  }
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
  query.set("buyRate", buyRate.toFixed(2));
  query.set("sellBank", sellBank);
  query.set("sellRate", sellRate.toFixed(2));
  query.set("amount", String(params.amountUsdt > 0 ? params.amountUsdt : 100));
  query.set("role", params.role);

  return `/calculator?${query.toString()}`;
}

export function computeAutoPanelGridStyle(panelCount: number): {
  gridTemplateColumns: string;
  minColumnPx: number;
} {
  const safeCount = Math.max(1, Math.min(MAX_P2P_PANELS, Math.trunc(panelCount || 1)));
  // En modo normal con sidebar retraído (1920px) o expandido full-width, 240px mantiene 7 columnas cómodas y botones sin corte
  const minColumnPx =
    safeCount <= 2 ? 320 : safeCount <= 4 ? 276 : safeCount <= 7 ? 240 : 234;
  return {
    gridTemplateColumns: `repeat(${safeCount}, minmax(${minColumnPx}px, 1fr))`,
    minColumnPx,
  };
}

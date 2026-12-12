"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import Link from "next/link";
import { BankLogo } from "@/components/bank-logo";
import {
  FilteredOrderbook,
  OrderbookAd,
  PanelOrderbookResult,
  getBatchOrderbookPanels,
} from "@/lib/api";
import { computeBookFlowSummary, dedupeCanonicalBanks } from "@/lib/matrix-utils";
import {
  DEFAULT_P2P_PANEL_COUNT,
  DEFAULT_P2P_REFRESH_MS,
  MAX_P2P_PANELS,
  P2PAssetSymbol,
  P2POrderPerspective,
  P2PPanelSortBy,
  P2PWatchPanelConfig,
  P2P_PANELS_STORAGE_KEY,
  P2P_PANEL_BANK_OPTIONS,
  P2P_REFRESH_RATE_OPTIONS,
  P2P_REFRESH_STORAGE_KEY,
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
  setP2PPanelCount,
  updateP2PPanel,
} from "@/lib/p2p-panels";

interface PinnedLegState {
  advNo: string;
  nickName: string;
  bank: string;
  price: number;
  asset: string;
}

interface P2PWatchBoardProps {
  perspective: P2POrderPerspective;
  isMaker: boolean;
  amountUsdt: number;
  selectedBankChip?: string;
  orderbookFlow?: FilteredOrderbook | null;
  externalRefreshKey?: number;
  fallbackBuyBank?: string;
  fallbackBuyRate?: number;
  fallbackSellBank?: string;
  fallbackSellRate?: number;
}

const PANEL_COUNT_PRESETS = [2, 4, 7] as const;

export function P2PWatchBoard({
  perspective,
  isMaker,
  amountUsdt,
  selectedBankChip = "Todos",
  orderbookFlow = null,
  externalRefreshKey = 0,
  fallbackBuyBank,
  fallbackBuyRate,
  fallbackSellBank,
  fallbackSellRate,
}: P2PWatchBoardProps) {
  const [panels, setPanels] = useState<P2PWatchPanelConfig[]>(() =>
    createDefaultP2PPanels(DEFAULT_P2P_PANEL_COUNT)
  );
  const [debouncedPanels, setDebouncedPanels] = useState<P2PWatchPanelConfig[]>(() =>
    createDefaultP2PPanels(DEFAULT_P2P_PANEL_COUNT)
  );
  const [amountDrafts, setAmountDrafts] = useState<Record<string, string>>({});
  const [resultsByPanelId, setResultsByPanelId] = useState<
    Record<string, PanelOrderbookResult>
  >({});
  const [loading, setLoading] = useState<boolean>(true);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [boardError, setBoardError] = useState<string | null>(null);
  const [refreshRateMs, setRefreshRateMs] = useState<number>(DEFAULT_P2P_REFRESH_MS);
  const [lastLatencyMs, setLastLatencyMs] = useState<number | null>(null);
  const [activeMobilePanelIdx, setActiveMobilePanelIdx] = useState<number>(0);

  const [isExpanded, setIsExpanded] = useState<boolean>(false);
  const [isOsFullscreen, setIsOsFullscreen] = useState<boolean>(false);

  const [pinnedBuy, setPinnedBuy] = useState<PinnedLegState | null>(null);
  const [pinnedSell, setPinnedSell] = useState<PinnedLegState | null>(null);

  const hydratedRef = useRef<boolean>(false);
  const latestReqRef = useRef<number>(0);
  const inFlightControllerRef = useRef<AbortController | null>(null);
  const sectionRef = useRef<HTMLElement | null>(null);
  const expandBtnRef = useRef<HTMLButtonElement | null>(null);

  // Hidratar paneles y frecuencia de actualización desde localStorage
  useEffect(() => {
    if (typeof window === "undefined") return;
    const stored = sanitizeStoredP2PPanels(
      window.localStorage.getItem(P2P_PANELS_STORAGE_KEY)
    );
    const storedRefresh = sanitizeStoredRefreshRateMs(
      window.localStorage.getItem(P2P_REFRESH_STORAGE_KEY)
    );
    hydratedRef.current = true;
    setPanels(stored);
    setDebouncedPanels(stored);
    setRefreshRateMs(storedRefresh);
  }, []);

  // Persistir paneles con debounce suave para evitar ráfagas mientras el operador escribe montos
  useEffect(() => {
    if (!hydratedRef.current || typeof window === "undefined") return;
    try {
      window.localStorage.setItem(P2P_PANELS_STORAGE_KEY, JSON.stringify(panels));
    } catch {
      // Ignorar si almacenamiento local está restringido
    }
    const timer = window.setTimeout(() => {
      setDebouncedPanels(panels);
    }, 320);
    return () => window.clearTimeout(timer);
  }, [panels]);

  // Persistir tasa fija de refresco
  useEffect(() => {
    if (!hydratedRef.current || typeof window === "undefined") return;
    try {
      window.localStorage.setItem(P2P_REFRESH_STORAGE_KEY, String(refreshRateMs));
    } catch {
      // Ignorar errores de almacenamiento
    }
  }, [refreshRateMs]);

  // Mantener índice móvil dentro de límites al cerrar paneles
  useEffect(() => {
    if (activeMobilePanelIdx >= panels.length) {
      setActiveMobilePanelIdx(Math.max(0, panels.length - 1));
    }
  }, [activeMobilePanelIdx, panels.length]);

  // Soporte Escape + bloqueo limpio de scroll subyacente en modo expandido a toda la pantalla
  useEffect(() => {
    if (typeof document === "undefined") return;
    const onFullscreenChange = () => {
      setIsOsFullscreen(Boolean(document.fullscreenElement));
    };
    document.addEventListener("fullscreenchange", onFullscreenChange);
    return () => document.removeEventListener("fullscreenchange", onFullscreenChange);
  }, []);

  useEffect(() => {
    if (!isExpanded || typeof document === "undefined") return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setIsExpanded(false);
        if (document.fullscreenElement && typeof document.exitFullscreen === "function") {
          void document.exitFullscreen().catch(() => null);
        }
        window.requestAnimationFrame(() => {
          expandBtnRef.current?.focus();
        });
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [isExpanded]);

  const fetchAllPanels = useCallback(
    async (
      targetPanels: P2PWatchPanelConfig[],
      options?: { isBackground?: boolean; forceAbortPrevious?: boolean }
    ): Promise<boolean> => {
      if (!targetPanels.length) return true;
      const isBackground = options?.isBackground ?? false;
      const forceAbort = options?.forceAbortPrevious ?? false;

      if (forceAbort && inFlightControllerRef.current) {
        inFlightControllerRef.current.abort();
      }

      const controller = new AbortController();
      inFlightControllerRef.current = controller;
      const reqId = latestReqRef.current + 1;
      latestReqRef.current = reqId;

      if (!isBackground) {
        setRefreshing(true);
      }

      const t0 = typeof performance !== "undefined" ? performance.now() : Date.now();

      try {
        const response = await getBatchOrderbookPanels(
          targetPanels.map((p) => ({
            panel_id: p.id,
            asset: p.asset,
            fiat: p.fiat,
            trade_type: p.tradeType,
            bank: p.bank,
            amount_ves: p.amountVes,
            merchant_only: p.merchantOnly,
            hide_promoted: p.hidePromoted,
            max_time_min: p.maxTimeMin,
            sort_by: p.sortBy,
            rows: p.rows,
          })),
          { signal: controller.signal }
        );
        if (reqId !== latestReqRef.current) return true;

        const elapsed =
          (typeof performance !== "undefined" ? performance.now() : Date.now()) - t0;
        const nextMap: Record<string, PanelOrderbookResult> = {};
        for (const item of response.panels) {
          nextMap[item.panel_id] = item;
        }
        setResultsByPanelId(nextMap);
        setLastLatencyMs(Math.max(1, Math.round(elapsed)));
        setBoardError(null);
        return true;
      } catch (err: unknown) {
        if (
          controller.signal.aborted ||
          (err instanceof DOMException && err.name === "AbortError")
        ) {
          return true;
        }
        if (reqId !== latestReqRef.current) return false;
        setBoardError(
          err instanceof Error
            ? err.message
            : "No se pudo consultar el libro multipanel de Binance P2P."
        );
        return false;
      } finally {
        if (inFlightControllerRef.current === controller) {
          inFlightControllerRef.current = null;
        }
        if (reqId === latestReqRef.current) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    []
  );

  // Carga inmediata y bucle secuencial no-solapado a tasa fija (desde 1s) con pausa en pestaña oculta y backoff
  useEffect(() => {
    let cancelled = false;
    let timerId: number | null = null;
    let consecutiveFailures = 0;

    async function runLoop(initial = false) {
      if (cancelled) return;
      const hidden =
        typeof document !== "undefined" && document.visibilityState === "hidden";

      let ok = true;
      if (!hidden || initial) {
        ok = await fetchAllPanels(debouncedPanels, {
          isBackground: !initial,
          forceAbortPrevious: initial,
        });
      }
      if (cancelled || refreshRateMs <= 0) return;

      consecutiveFailures = ok ? 0 : Math.min(4, consecutiveFailures + 1);
      const nextDelayMs = ok
        ? refreshRateMs
        : Math.min(10000, refreshRateMs * Math.pow(2, consecutiveFailures));

      timerId = window.setTimeout(() => {
        void runLoop(false);
      }, nextDelayMs);
    }

    void runLoop(true);

    return () => {
      cancelled = true;
      if (timerId !== null) {
        window.clearTimeout(timerId);
      }
      if (inFlightControllerRef.current) {
        inFlightControllerRef.current.abort();
      }
    };
  }, [debouncedPanels, externalRefreshKey, fetchAllPanels, refreshRateMs]);

  // Resolver mejores puntas activas entre los paneles abiertos (o ancladas manualmente por el operador)
  const resolvedPair = useMemo(() => {
    let autoBuy: PinnedLegState | null = null;
    let autoSell: PinnedLegState | null = null;

    for (const panel of panels) {
      const res = resultsByPanelId[panel.id];
      if (!res || !res.ads.length) continue;
      const action = resolvePanelActionDescriptor(panel.tradeType, perspective);
      const organicAd = res.ads.find((a) => !a.is_promoted) ?? res.ads[0];
      if (!organicAd || organicAd.price <= 0) continue;
      const cleanBank =
        dedupeCanonicalBanks(organicAd.banks)[0] ||
        (panel.bank !== "Todos" ? panel.bank : "Pago Móvil");

      if (action.leg === "BUY") {
        const isBetter =
          !autoBuy ||
          (isMaker ? organicAd.price > autoBuy.price : organicAd.price < autoBuy.price);
        if (isBetter) {
          autoBuy = {
            advNo: organicAd.adv_no,
            nickName: organicAd.nick_name,
            bank: cleanBank,
            price: organicAd.price,
            asset: panel.asset,
          };
        }
      } else {
        const isBetter =
          !autoSell ||
          (isMaker ? organicAd.price < autoSell.price : organicAd.price > autoSell.price);
        if (isBetter) {
          autoSell = {
            advNo: organicAd.adv_no,
            nickName: organicAd.nick_name,
            bank: cleanBank,
            price: organicAd.price,
            asset: panel.asset,
          };
        }
      }
    }

    const effBuyBank = pinnedBuy?.bank || autoBuy?.bank || fallbackBuyBank || "Banesco";
    const effBuyRate = pinnedBuy?.price || autoBuy?.price || fallbackBuyRate || 0;
    const effBuyNick = pinnedBuy?.nickName || autoBuy?.nickName || null;

    const effSellBank = pinnedSell?.bank || autoSell?.bank || fallbackSellBank || "Banesco";
    const effSellRate = pinnedSell?.price || autoSell?.price || fallbackSellRate || 0;
    const effSellNick = pinnedSell?.nickName || autoSell?.nickName || null;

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
      effSellBank,
      effSellRate,
      effSellNick,
      spreadVes,
      spreadPct,
      refOppositeVes,
      refOppositePct,
    };
  }, [
    fallbackBuyBank,
    fallbackBuyRate,
    fallbackSellBank,
    fallbackSellRate,
    isMaker,
    panels,
    perspective,
    pinnedBuy,
    pinnedSell,
    resultsByPanelId,
  ]);

  const gridStyle = useMemo(
    () => computeAutoPanelGridStyle(panels.length),
    [panels.length]
  );

  function handleAddPanel() {
    setPanels((prev) => {
      const next = addP2PPanel(prev);
      setActiveMobilePanelIdx(next.length - 1);
      return next;
    });
  }

  function handleResetDefaultSeven() {
    const defaults = createDefaultP2PPanels(DEFAULT_P2P_PANEL_COUNT);
    setAmountDrafts({});
    setPanels(defaults);
    setDebouncedPanels(defaults);
    setActiveMobilePanelIdx(0);
  }

  function handleToggleExpandedBoard() {
    const next = !isExpanded;
    setIsExpanded(next);
    if (!next && typeof document !== "undefined" && document.fullscreenElement) {
      void document.exitFullscreen().catch(() => null);
    }
    window.requestAnimationFrame(() => {
      expandBtnRef.current?.focus();
    });
  }

  async function handleToggleMonitorFullscreen() {
    if (typeof document === "undefined") return;
    try {
      if (document.fullscreenElement) {
        await document.exitFullscreen();
      } else {
        const targetEl = sectionRef.current ?? document.documentElement;
        if (typeof targetEl.requestFullscreen === "function") {
          setIsExpanded(true);
          await targetEl.requestFullscreen();
        }
      }
    } catch {
      setIsExpanded(true);
    }
  }

  function handleAmountInputChange(panelId: string, rawVal: string) {
    setAmountDrafts((prev) => ({ ...prev, [panelId]: rawVal }));
    const cleaned = rawVal.replace(/[^\d.]/g, "");
    if (!cleaned) {
      setPanels((prev) => updateP2PPanel(prev, panelId, { amountVes: null }));
      return;
    }
    const num = Number(cleaned);
    if (Number.isFinite(num) && num >= 0) {
      setPanels((prev) =>
        updateP2PPanel(prev, panelId, { amountVes: num > 0 ? num : null })
      );
    }
  }

  function handleTogglePinAd(
    leg: "BUY" | "SELL",
    ad: OrderbookAd,
    fallbackPanelBank: string,
    asset: string
  ) {
    const cleanBank =
      dedupeCanonicalBanks(ad.banks)[0] ||
      (fallbackPanelBank !== "Todos" ? fallbackPanelBank : "Pago Móvil");
    if (leg === "BUY") {
      setPinnedBuy((prev) =>
        prev?.advNo === ad.adv_no
          ? null
          : {
              advNo: ad.adv_no,
              nickName: ad.nick_name,
              bank: cleanBank,
              price: ad.price,
              asset,
            }
      );
    } else {
      setPinnedSell((prev) =>
        prev?.advNo === ad.adv_no
          ? null
          : {
              advNo: ad.adv_no,
              nickName: ad.nick_name,
              bank: cleanBank,
              price: ad.price,
              asset,
            }
      );
    }
  }

  function renderSinglePanel(panel: P2PWatchPanelConfig, index: number) {
    const panelNumber = index + 1;
    const panelResult = resultsByPanelId[panel.id];
    const ads = panelResult?.ads ?? [];
    const actionDesc = resolvePanelActionDescriptor(panel.tradeType, perspective);
    const draftValue =
      amountDrafts[panel.id] !== undefined
        ? amountDrafts[panel.id]
        : panel.amountVes !== null
        ? String(panel.amountVes)
        : "";

    const isRoseTone = actionDesc.tone === "rose";
    const minAvailableTime = panelResult?.min_available_time_min ?? null;
    let organicRank = 0;

    return (
      <div
        key={panel.id}
        className={`p2p-panel-container rounded-xl bg-surface-container-low/95 border border-[#232b3a] flex flex-col overflow-hidden ${
          isExpanded ? "h-full min-h-0" : ""
        }`}
      >
        {/* Cabecera estilo pestaña Binance P2P con filtros independientes */}
        <div className="p-2.5 bg-surface-container-low border-b border-[#1e2430] space-y-2 shrink-0">
          {/* Fila 1: #Panel + Comprar/Vender (tabs Binance) + Duplicar/Cerrar */}
          <div className="flex items-center justify-between gap-1.5">
            <div className="flex items-center gap-1.5 min-w-0">
              <span className="px-1.5 py-0.5 rounded bg-surface-container border border-[#1e2430] text-[10px] font-mono font-bold text-slate-300 tabular-nums shrink-0">
                #{panelNumber}
              </span>

              <div
                role="group"
                aria-label={`Lado Binance panel ${panelNumber}`}
                className="inline-flex rounded-lg bg-surface-container-lowest border border-[#1e2430] p-0.5"
              >
                <button
                  type="button"
                  aria-pressed={panel.tradeType === "BUY"}
                  title={
                    isMaker
                      ? "Pestaña Comprar en Binance (tu competencia de VENTA Maker)"
                      : "Ofertas para comprar directo en Binance"
                  }
                  onClick={() =>
                    setPanels((prev) =>
                      updateP2PPanel(prev, panel.id, { tradeType: "BUY" })
                    )
                  }
                  className={`px-2 py-0.5 rounded-md text-[11px] font-semibold transition-colors cursor-pointer ${
                    panel.tradeType === "BUY"
                      ? isMaker
                        ? "bg-rose-500/25 text-rose-300 border border-rose-500/45 font-bold"
                        : "bg-emerald-500 text-slate-950 font-bold"
                      : "text-slate-400 hover:text-white"
                  }`}
                >
                  Comprar
                </button>
                <button
                  type="button"
                  aria-pressed={panel.tradeType === "SELL"}
                  title={
                    isMaker
                      ? "Pestaña Vender en Binance (tu competencia de COMPRA Maker)"
                      : "Demandas para vender directo en Binance"
                  }
                  onClick={() =>
                    setPanels((prev) =>
                      updateP2PPanel(prev, panel.id, { tradeType: "SELL" })
                    )
                  }
                  className={`px-2 py-0.5 rounded-md text-[11px] font-semibold transition-colors cursor-pointer ${
                    panel.tradeType === "SELL"
                      ? isMaker
                        ? "bg-emerald-500/25 text-emerald-300 border border-emerald-500/45 font-bold"
                        : "bg-rose-500 text-white font-bold"
                      : "text-slate-400 hover:text-white"
                  }`}
                >
                  Vender
                </button>
              </div>
            </div>

            <div className="flex items-center gap-0.5 shrink-0">
              <button
                type="button"
                onClick={() =>
                  setPanels((prev) => duplicateP2PPanel(prev, panel.id))
                }
                disabled={panels.length >= MAX_P2P_PANELS}
                aria-label={`Duplicar panel ${panelNumber}`}
                title="Duplicar este panel"
                className="p-1 rounded-md text-slate-400 hover:text-white hover:bg-surface-container disabled:opacity-40 transition-colors cursor-pointer"
              >
                <span
                  className="material-symbols-outlined text-[14px]"
                  aria-hidden="true"
                >
                  content_copy
                </span>
              </button>
              <button
                type="button"
                onClick={() =>
                  setPanels((prev) => removeP2PPanel(prev, panel.id))
                }
                disabled={panels.length <= 1}
                aria-label={`Cerrar panel ${panelNumber}`}
                title="Quitar panel"
                className="p-1 rounded-md text-slate-400 hover:text-error hover:bg-error/10 disabled:opacity-30 transition-colors cursor-pointer"
              >
                <span
                  className="material-symbols-outlined text-[15px]"
                  aria-hidden="true"
                >
                  close
                </span>
              </button>
            </div>
          </div>

          {/* Fila 2: Cripto (USDT/USDC) + Importe VES */}
          <div className="grid grid-cols-12 gap-1.5">
            <div className="col-span-5">
              <label htmlFor={`p2p-asset-${panel.id}`} className="sr-only">
                Criptoactivo panel {panelNumber}
              </label>
              <select
                id={`p2p-asset-${panel.id}`}
                value={panel.asset}
                onChange={(e) =>
                  setPanels((prev) =>
                    updateP2PPanel(prev, panel.id, {
                      asset: e.target.value as P2PAssetSymbol,
                    })
                  )
                }
                className="w-full px-1.5 py-1 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-[11px] font-mono font-bold text-white cursor-pointer"
              >
                <option value="USDT">USDT</option>
                <option value="USDC">USDC</option>
              </select>
            </div>

            <div className="col-span-7 relative">
              <label htmlFor={`p2p-amount-${panel.id}`} className="sr-only">
                Importe en bolívares panel {panelNumber}
              </label>
              <input
                id={`p2p-amount-${panel.id}`}
                type="number"
                inputMode="numeric"
                min={0}
                step={1000}
                value={draftValue}
                onChange={(e) => handleAmountInputChange(panel.id, e.target.value)}
                onBlur={() => {
                  setAmountDrafts((prev) => {
                    const copy = { ...prev };
                    delete copy[panel.id];
                    return copy;
                  });
                }}
                placeholder="Monto"
                className="w-full pl-2 pr-8 py-1 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-[11px] font-mono text-white placeholder:text-slate-500 tabular-nums"
              />
              <span className="absolute right-2 top-1/2 -translate-y-1/2 text-[9px] font-mono text-slate-400 pointer-events-none">
                VES
              </span>
            </div>
          </div>

          {/* Fila 3: Método de pago / Banco + Filtro individual de tiempo (3 min, 15 min, etc.) */}
          <div className="grid grid-cols-12 gap-1.5 items-center">
            <div className="col-span-7 flex items-center gap-1 min-w-0">
              {panel.bank !== "Todos" && (
                <span className="shrink-0">
                  <BankLogo bankName={panel.bank} size={15} />
                </span>
              )}
              <label htmlFor={`p2p-bank-${panel.id}`} className="sr-only">
                Método de pago panel {panelNumber}
              </label>
              <select
                id={`p2p-bank-${panel.id}`}
                value={panel.bank}
                onChange={(e) =>
                  setPanels((prev) =>
                    updateP2PPanel(prev, panel.id, { bank: e.target.value })
                  )
                }
                className="flex-1 min-w-0 px-1.5 py-1 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-[11px] font-medium text-slate-200 cursor-pointer truncate"
              >
                {P2P_PANEL_BANK_OPTIONS.map((bankOpt) => (
                  <option key={bankOpt} value={bankOpt}>
                    {bankOpt === "Todos" ? "Todos pagos" : bankOpt}
                  </option>
                ))}
              </select>
            </div>

            <div className="col-span-5">
              <label htmlFor={`p2p-time-${panel.id}`} className="sr-only">
                Tiempo máximo de pago o liberación en minutos panel {panelNumber}
              </label>
              <select
                id={`p2p-time-${panel.id}`}
                value={panel.maxTimeMin !== null ? String(panel.maxTimeMin) : ""}
                onChange={(e) => {
                  const val = e.target.value ? Number(e.target.value) : null;
                  setPanels((prev) =>
                    updateP2PPanel(prev, panel.id, { maxTimeMin: val })
                  );
                }}
                title="Filtrar por tiempo máximo de pago/liberación"
                className={`w-full px-1.5 py-1 rounded-lg bg-surface-container-lowest border focus:border-primary-container focus:outline-hidden text-[10px] font-mono tabular-nums cursor-pointer ${
                  panel.maxTimeMin !== null
                    ? "border-primary-container/60 text-primary font-bold"
                    : "border-[#1e2430] text-slate-300"
                }`}
              >
                <option value="">Tiempo</option>
                {P2P_TIME_LIMIT_OPTIONS.map((mins) => (
                  <option key={mins} value={String(mins)}>
                    ≤ {mins} min
                  </option>
                ))}
              </select>
            </div>
          </div>

          {/* Fila 4: Ordenar por + Filtros Verificados / Sin promocionados */}
          <div className="flex items-center justify-between gap-1">
            <div className="min-w-0 flex-1">
              <label htmlFor={`p2p-sort-${panel.id}`} className="sr-only">
                Ordenar anuncios panel {panelNumber}
              </label>
              <select
                id={`p2p-sort-${panel.id}`}
                value={panel.sortBy}
                onChange={(e) =>
                  setPanels((prev) =>
                    updateP2PPanel(prev, panel.id, {
                      sortBy: e.target.value as P2PPanelSortBy,
                    })
                  )
                }
                className="w-full px-1.5 py-0.5 rounded bg-surface-container-lowest border border-[#1e2430] text-[10px] font-mono text-slate-300 focus:border-primary-container focus:outline-hidden cursor-pointer"
              >
                <option value="PRICE">Precio</option>
                <option value="ORDERS">Órdenes</option>
                <option value="COMPLETION">% Compl.</option>
              </select>
            </div>

            <div className="flex items-center gap-1 shrink-0">
              <button
                type="button"
                aria-pressed={panel.merchantOnly}
                aria-label={`Filtrar solo comerciantes verificados en panel ${panelNumber}`}
                title="Solo comerciantes verificados (escudo dorado)"
                onClick={() =>
                  setPanels((prev) =>
                    updateP2PPanel(prev, panel.id, {
                      merchantOnly: !panel.merchantOnly,
                    })
                  )
                }
                className={`px-1.5 py-0.5 rounded border text-[10px] font-mono inline-flex items-center gap-0.5 transition-colors cursor-pointer ${
                  panel.merchantOnly
                    ? "bg-primary-container/20 border-primary-container/50 text-primary font-semibold"
                    : "bg-surface-container border-[#1e2430] text-slate-400 hover:text-white"
                }`}
              >
                <span
                  className="material-symbols-outlined text-[12px] text-amber-400"
                  aria-hidden="true"
                >
                  verified
                </span>
                <span>Verif.</span>
              </button>

              <button
                type="button"
                aria-pressed={panel.hidePromoted}
                aria-label={`Ocultar anuncios promocionados en panel ${panelNumber}`}
                title="Ocultar anuncios promocionados (Promoted Ad)"
                onClick={() =>
                  setPanels((prev) =>
                    updateP2PPanel(prev, panel.id, {
                      hidePromoted: !panel.hidePromoted,
                    })
                  )
                }
                className={`px-1.5 py-0.5 rounded border text-[10px] font-mono transition-colors cursor-pointer ${
                  panel.hidePromoted
                    ? "bg-secondary-container/30 border-secondary/50 text-secondary font-semibold"
                    : "bg-surface-container border-[#1e2430] text-slate-400 hover:text-white"
                }`}
              >
                Sin promo
              </button>
            </div>
          </div>

          {/* Franja de métricas agregadas del panel */}
          <div className="pt-1.5 border-t border-[#1e2430]/80 flex flex-col gap-1 text-[10px] font-mono tabular-nums">
            <div className="flex items-center justify-between gap-1">
              <span
                className={`font-semibold truncate ${
                  isRoseTone ? "text-rose-400" : "text-emerald-400"
                }`}
              >
                {actionDesc.badgeLabel}
              </span>
              <span className="text-slate-200 font-bold shrink-0">
                {panelResult && panelResult.best_price > 0
                  ? `Bs. ${panelResult.best_price.toFixed(2)}`
                  : "—"}
              </span>
            </div>
            <div className="flex items-center justify-between gap-1 text-slate-400">
              <span title="Liquidez disponible visible en este panel">
                Liq:{" "}
                <strong className="text-slate-200">
                  {panelResult
                    ? `${panelResult.visible_liquidity_crypto.toLocaleString("es-VE", {
                        maximumFractionDigits: 0,
                      })} ${panel.asset}`
                    : "—"}
                </strong>
              </span>
              <span title="Comerciantes verificados (V) vs no verificados (NV) y total de anuncios">
                {panelResult
                  ? `${panelResult.verified_count}V/${panelResult.unverified_count}NV · ${panelResult.total_ads.toLocaleString("es-VE")} an.`
                  : "..."}
              </span>
            </div>
          </div>
        </div>

        {/* Lista de tarjetas independientes contenidas por anuncio */}
        {loading && !panelResult ? (
          <div className="p-6 text-center text-xs font-mono text-slate-400">
            Consultando Binance P2P...
          </div>
        ) : ads.length === 0 ? (
          <div className="p-4 text-center text-xs font-mono text-slate-400 space-y-2">
            <div>
              {panel.maxTimeMin !== null && minAvailableTime !== null
                ? `Ningún anuncio cumple ≤ ${panel.maxTimeMin} min (mín. reportado: ${minAvailableTime} min).`
                : "Sin anuncios activos para este filtro."}
            </div>
            <div className="flex flex-wrap items-center justify-center gap-2">
              {panel.maxTimeMin !== null && (
                <button
                  type="button"
                  onClick={() =>
                    setPanels((prev) =>
                      updateP2PPanel(prev, panel.id, { maxTimeMin: null })
                    )
                  }
                  className="px-2 py-0.5 rounded bg-surface-container border border-[#2a3444] text-[11px] text-primary hover:underline cursor-pointer"
                >
                  Quitar tiempo
                </button>
              )}
              {panel.amountVes && (
                <button
                  type="button"
                  onClick={() => handleAmountInputChange(panel.id, "")}
                  className="px-2 py-0.5 rounded bg-surface-container border border-[#2a3444] text-[11px] text-slate-200 hover:underline cursor-pointer"
                >
                  Limpiar VES
                </button>
              )}
            </div>
          </div>
        ) : (
          <ul
            role="list"
            className={`p-2 space-y-2 p2p-panel-list p2p-scroller list-none m-0 ${
              isExpanded ? "flex-1 min-h-0" : "max-h-[500px]"
            }`}
          >
            {ads.map((ad, adIdx) => {
              const isPromo = Boolean(ad.is_promoted);
              if (!isPromo) {
                organicRank += 1;
              }
              const canonicalBanks = dedupeCanonicalBanks(ad.banks);
              const primaryAdBank =
                canonicalBanks[0] ||
                (panel.bank !== "Todos" ? panel.bank : "Pago Móvil");

              const calcHref = buildCalculatorAdHref({
                leg: actionDesc.leg,
                adPrice: ad.price,
                adBank: primaryAdBank,
                pairedBuyBank: resolvedPair.effBuyBank,
                pairedBuyRate:
                  resolvedPair.effBuyRate > 0 ? resolvedPair.effBuyRate : ad.price,
                pairedSellBank: resolvedPair.effSellBank,
                pairedSellRate:
                  resolvedPair.effSellRate > 0 ? resolvedPair.effSellRate : ad.price,
                amountUsdt,
                role: perspective,
              });

              const isPinned =
                actionDesc.leg === "BUY"
                  ? pinnedBuy?.advNo === ad.adv_no
                  : pinnedSell?.advNo === ad.adv_no;

              const timeDisplayMin =
                ad.effective_time_min ?? ad.pay_time_limit_min ?? null;

              return (
                <li
                  key={`${panel.id}-${ad.adv_no}-${adIdx}`}
                  className={`p2p-ad-card text-xs space-y-1.5 ${
                    isPromo
                      ? "!border-primary-container/40 !bg-primary-container/5"
                      : isPinned
                      ? "!border-primary !bg-primary-container/10"
                      : ""
                  }`}
                >
                  {isPromo && (
                    <div className="flex items-center justify-between gap-1">
                      <span className="px-1.5 py-0.2 rounded bg-primary-container/15 border border-primary-container/35 text-[9px] font-mono uppercase tracking-wider text-primary">
                        Anuncio promocionado
                      </span>
                    </div>
                  )}

                  {/* Cabecera del card: Posición + Nickname + Insignia de Verificación */}
                  <div className="flex items-center justify-between gap-1.5 min-w-0">
                    <div className="flex items-center gap-1 min-w-0 flex-1">
                      {!isPromo && (
                        <span className="text-[10px] font-mono text-slate-500 tabular-nums shrink-0">
                          #{organicRank}
                        </span>
                      )}
                      <span
                        className="font-semibold text-white truncate"
                        title={ad.nick_name}
                      >
                        {ad.nick_name}
                      </span>
                      {ad.is_merchant ? (
                        <span
                          className="inline-flex items-center gap-0.5 shrink-0"
                          title={
                            ad.is_pro_merchant
                              ? "Comerciante Pro Verificado Binance P2P"
                              : "Comerciante Verificado Binance P2P"
                          }
                        >
                          <span
                            className="material-symbols-outlined text-[14px] text-amber-400"
                            aria-hidden="true"
                          >
                            verified
                          </span>
                          {ad.is_pro_merchant && (
                            <span className="px-1 rounded bg-primary-container/20 text-[9px] font-mono font-bold text-primary">
                              PRO
                            </span>
                          )}
                        </span>
                      ) : (
                        <span
                          className="px-1 py-0.2 rounded bg-surface-container-low border border-[#2a3344] text-[9px] font-mono text-slate-400 shrink-0"
                          title="Anunciante no verificado"
                        >
                          No verif.
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Métricas de reputación y tiempo de liberación/pago SIEMPRE visibles */}
                  <div className="text-[10px] font-mono text-slate-400 tabular-nums flex items-center gap-1.5 flex-wrap">
                    <span>
                      {ad.month_orders.toLocaleString("es-VE")} órds •{" "}
                      {ad.finish_rate_pct}%
                    </span>
                    {timeDisplayMin !== null && (
                      <span
                        className="inline-flex items-center gap-0.5 px-1 rounded bg-surface-container-low border border-[#232b3a] text-slate-300"
                        title="Tiempo de pago o liberación estimado/ventana Binance"
                      >
                        <span
                          className="material-symbols-outlined text-[11px] text-secondary"
                          aria-hidden="true"
                        >
                          schedule
                        </span>
                        <span>{timeDisplayMin} min</span>
                      </span>
                    )}
                    {typeof ad.positive_rate_pct === "number" && (
                      <span className="p2p-ad-extra-stats text-slate-400">
                        • {ad.positive_rate_pct}% pos.
                      </span>
                    )}
                  </div>

                  {/* Liquidez y límites */}
                  <div className="text-[10.5px] font-mono text-slate-400 tabular-nums leading-snug">
                    Disp:{" "}
                    <strong className="text-slate-200">
                      {ad.surplus_usdt.toFixed(2)} {ad.asset || panel.asset}
                    </strong>{" "}
                    • Límite:{" "}
                    <span className="text-slate-300">
                      Bs.{" "}
                      {ad.min_ves.toLocaleString("es-VE", {
                        maximumFractionDigits: 0,
                      })}{" "}
                      – Bs.{" "}
                      {ad.max_ves.toLocaleString("es-VE", {
                        maximumFractionDigits: 0,
                      })}
                    </span>
                  </div>

                  {/* Métodos de pago */}
                  <div className="flex items-center gap-1 flex-wrap">
                    {canonicalBanks.map((bankName) => (
                      <span
                        key={`${panel.id}-${ad.adv_no}-${bankName}`}
                        className="px-1.5 py-0.5 rounded bg-surface-container-high text-[10px] font-mono text-slate-200 inline-flex items-center gap-1"
                      >
                        <BankLogo bankName={bankName} size={12} />
                        <span>{bankName}</span>
                      </span>
                    ))}
                  </div>

                  {/* Barra inferior contenida: Precio a la izquierda + Pin & Botón completo a la derecha (nunca se recorta) */}
                  <div className="pt-1.5 border-t border-[#1e2430]/80 flex items-center justify-between gap-1 flex-wrap">
                    <div
                      className={`text-[13px] font-mono font-bold tabular-nums whitespace-nowrap min-w-0 ${
                        isRoseTone ? "text-rose-400" : "text-emerald-400"
                      }`}
                    >
                      Bs. {ad.price.toFixed(2)}
                    </div>

                    <div className="flex items-center gap-1 shrink-0">
                      <button
                        type="button"
                        aria-pressed={isPinned}
                        aria-label={`Anclar tasa de ${ad.nick_name} Bs. ${ad.price.toFixed(2)} en comparador`}
                        title="Anclar esta tasa en el comparador superior"
                        onClick={() =>
                          handleTogglePinAd(
                            actionDesc.leg,
                            ad,
                            panel.bank,
                            ad.asset || panel.asset
                          )
                        }
                        className={`p-1 rounded border text-[10px] transition-colors cursor-pointer shrink-0 ${
                          isPinned
                            ? "bg-primary-container text-on-primary border-primary-container"
                            : "bg-surface-container-lowest border-[#252e3e] text-slate-400 hover:text-white"
                        }`}
                      >
                        <span
                          className="material-symbols-outlined text-[12px]"
                          aria-hidden="true"
                        >
                          push_pin
                        </span>
                      </button>

                      <Link
                        href={calcHref}
                        className={`inline-flex items-center justify-center px-1.5 py-0.5 rounded border text-[10px] font-mono font-semibold whitespace-nowrap shrink-0 transition-colors ${
                          isRoseTone
                            ? "bg-rose-500/15 border-rose-500/40 hover:bg-rose-500/25 text-rose-400"
                            : "bg-emerald-500/15 border-emerald-500/40 hover:bg-emerald-500/25 text-emerald-400"
                        }`}
                      >
                        {actionDesc.buttonLabel}
                      </Link>
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    );
  }

  const sectionNode = (
    <section
      ref={sectionRef}
      aria-label="Tablero multi-panel de anuncios Binance P2P"
      className={
        isExpanded
          ? "fixed inset-0 z-[100] bg-background flex flex-col gap-3 p-3 sm:p-4 overflow-hidden"
          : "rounded-xl bg-surface-container-low border border-[#1e2430] overflow-hidden space-y-3 p-3.5 sm:p-4"
      }
    >
      {/* Cabecera de control Multi-Panel */}
      <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-[#1e2430] shrink-0">
        <div className="flex items-center gap-2 flex-wrap">
          <span
            className="material-symbols-outlined text-[19px] text-primary"
            aria-hidden="true"
          >
            view_column
          </span>
          <h2 className="text-sm font-bold text-white flex items-center gap-2 flex-wrap">
            <span>Libro de anuncios</span>
            <span className="px-2 py-0.5 rounded bg-primary-container/20 text-primary text-[10px] font-mono tabular-nums">
              {panels.length} {panels.length === 1 ? "panel" : "paneles"}
            </span>
          </h2>
          {refreshRateMs > 0 && (
            <span
              className="hidden sm:inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-tertiary/10 border border-tertiary/30 text-[10px] font-mono text-tertiary tabular-nums"
              title="Cadencia fija de actualización en vivo y última latencia medida"
            >
              <span className="w-1.5 h-1.5 rounded-full bg-tertiary animate-pulse motion-reduce:animate-none" />
              <span>
                En vivo · {refreshRateMs / 1000}s
                {lastLatencyMs !== null ? ` · ${lastLatencyMs}ms` : ""}
              </span>
            </span>
          )}
        </div>

        {/* Controles: Cantidad + Agregar + Tasa fija de refresco + Pantalla completa + Simular */}
        <div className="flex items-center gap-1.5 flex-wrap">
          <div
            role="group"
            aria-label="Cantidad rápida de paneles P2P"
            className="inline-flex items-center rounded-lg bg-surface-container border border-[#1e2430] p-0.5 gap-0.5"
          >
            <span className="px-1.5 text-[10px] font-mono text-slate-400 hidden sm:inline">
              Paneles:
            </span>
            {PANEL_COUNT_PRESETS.map((countPreset) => (
              <button
                key={countPreset}
                type="button"
                aria-pressed={panels.length === countPreset}
                onClick={() =>
                  setPanels((prev) => setP2PPanelCount(prev, countPreset))
                }
                className={`px-2 py-0.5 rounded text-[11px] font-mono tabular-nums transition-colors cursor-pointer ${
                  panels.length === countPreset
                    ? "bg-primary-container text-on-primary font-bold"
                    : "text-slate-300 hover:text-white"
                }`}
              >
                {countPreset}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={handleAddPanel}
            disabled={panels.length >= MAX_P2P_PANELS}
            className="px-2.5 py-1 rounded-lg bg-surface-container hover:bg-surface-container-high border border-[#1e2430] text-xs font-mono font-semibold text-white inline-flex items-center gap-1 disabled:opacity-40 transition-colors cursor-pointer"
          >
            <span
              className="material-symbols-outlined text-[15px] text-primary"
              aria-hidden="true"
            >
              add
            </span>
            <span>Panel</span>
          </button>

          <button
            type="button"
            onClick={handleResetDefaultSeven}
            title="Restablecer los 7 paneles predeterminados"
            className="px-2 py-1 rounded-lg bg-surface-container hover:bg-surface-container-high border border-[#1e2430] text-[11px] font-mono text-slate-300 hover:text-white transition-colors cursor-pointer"
          >
            Base 7
          </button>

          {/* Selector de tasa fija de actualización por segundo (1s .. 20s / Pausa) */}
          <div className="inline-flex items-center gap-1 rounded-lg bg-surface-container border border-[#1e2430] px-2 py-0.5">
            <span
              className="material-symbols-outlined text-[13px] text-tertiary"
              aria-hidden="true"
            >
              bolt
            </span>
            <label htmlFor="p2p-refresh-rate" className="sr-only">
              Frecuencia de actualización en vivo
            </label>
            <select
              id="p2p-refresh-rate"
              value={String(refreshRateMs)}
              onChange={(e) => setRefreshRateMs(Number(e.target.value))}
              title="Frecuencia fija de actualización de anuncios"
              className="bg-transparent text-[11px] font-mono text-slate-200 focus:outline-hidden cursor-pointer tabular-nums py-0.5"
            >
              {P2P_REFRESH_RATE_OPTIONS.map((opt) => (
                <option
                  key={opt.ms}
                  value={String(opt.ms)}
                  className="bg-surface-container text-white"
                >
                  Refresco: {opt.label}
                </option>
              ))}
            </select>
          </div>

          <button
            type="button"
            onClick={() =>
              void fetchAllPanels(panels, {
                isBackground: false,
                forceAbortPrevious: true,
              })
            }
            disabled={refreshing}
            aria-label="Actualizar paneles del libro de anuncios"
            title="Actualizar ahora"
            className="px-2 py-1 rounded-lg bg-surface-container hover:bg-surface-container-high border border-[#1e2430] text-[11px] font-mono text-slate-200 inline-flex items-center gap-1 disabled:opacity-50 transition-colors cursor-pointer"
          >
            <span
              className={`material-symbols-outlined text-[14px] ${
                refreshing ? "animate-spin motion-reduce:animate-none" : ""
              }`}
              aria-hidden="true"
            >
              refresh
            </span>
          </button>

          {/* Botón expandir tablero a toda la pantalla */}
          <button
            ref={expandBtnRef}
            type="button"
            aria-pressed={isExpanded}
            aria-label={
              isExpanded
                ? "Salir de pantalla completa del tablero"
                : "Expandir tablero a toda la pantalla"
            }
            onClick={handleToggleExpandedBoard}
            className={`px-2.5 py-1 rounded-lg border text-[11px] font-mono font-semibold inline-flex items-center gap-1 transition-colors cursor-pointer ${
              isExpanded
                ? "bg-primary-container/20 border-primary-container/60 text-primary"
                : "bg-surface-container hover:bg-surface-container-high border-[#1e2430] text-slate-200 hover:text-white"
            }`}
          >
            <span
              className="material-symbols-outlined text-[15px]"
              aria-hidden="true"
            >
              {isExpanded ? "fullscreen_exit" : "fullscreen"}
            </span>
            <span>{isExpanded ? "Salir (Esc)" : "Pantalla completa"}</span>
          </button>

          {isExpanded && (
            <button
              type="button"
              onClick={() => void handleToggleMonitorFullscreen()}
              title="Alternar pantalla completa del navegador (F11)"
              className="hidden sm:inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-surface-container hover:bg-surface-container-high border border-[#1e2430] text-[11px] font-mono text-slate-300 hover:text-white transition-colors cursor-pointer"
            >
              <span
                className="material-symbols-outlined text-[14px]"
                aria-hidden="true"
              >
                {isOsFullscreen ? "close_fullscreen" : "open_in_full"}
              </span>
              <span>Monitor</span>
            </button>
          )}

          {resolvedPair.effBuyRate > 0 && resolvedPair.effSellRate > 0 && (
            <Link
              href={buildCalculatorAdHref({
                leg: "BUY",
                adPrice: resolvedPair.effBuyRate,
                adBank: resolvedPair.effBuyBank,
                pairedSellBank: resolvedPair.effSellBank,
                pairedSellRate: resolvedPair.effSellRate,
                amountUsdt,
                role: perspective,
              })}
              className="px-3 py-1 rounded-lg bg-primary-container text-on-primary text-xs font-mono font-bold inline-flex items-center gap-1.5 hover:brightness-110 transition-[filter] duration-150"
            >
              <span>Simular</span>
              <span
                className="material-symbols-outlined text-[15px]"
                aria-hidden="true"
              >
                calculate
              </span>
            </Link>
          )}
        </div>
      </div>

      {/* Comparador compacto de Puntas Activas / Ancladas entre los paneles (oculto en Pantalla completa para maximizar altura) */}
      {!isExpanded && (
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2 shrink-0">
        <div className="p-2 rounded-lg bg-surface-container border border-emerald-500/35 min-w-0">
          <div className="flex items-center justify-between gap-1">
            <span className="inline-flex items-center gap-1 text-[10px] font-mono uppercase text-emerald-400 truncate">
              <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 shrink-0" aria-hidden="true" />
              {isMaker ? "Tu compra" : "Compra directa"}
            </span>
            {pinnedBuy && (
              <button
                type="button"
                onClick={() => setPinnedBuy(null)}
                className="text-[10px] font-mono text-primary hover:underline cursor-pointer"
              >
                Anclada ×
              </button>
            )}
          </div>
          <div className="mt-0.5 text-sm sm:text-base font-mono font-bold text-emerald-400 tabular-nums truncate">
            {resolvedPair.effBuyRate > 0
              ? `Bs. ${resolvedPair.effBuyRate.toFixed(2)}`
              : "—"}
          </div>
          <div className="text-[10px] font-mono text-slate-400 truncate">
            {resolvedPair.effBuyBank}
            {resolvedPair.effBuyNick ? ` · ${resolvedPair.effBuyNick}` : ""}
          </div>
        </div>

        <div className="p-2 rounded-lg bg-surface-container border border-rose-500/35 min-w-0">
          <div className="flex items-center justify-between gap-1">
            <span className="inline-flex items-center gap-1 text-[10px] font-mono uppercase text-rose-400 truncate">
              <span className="w-1.5 h-1.5 rounded-full bg-rose-400 shrink-0" aria-hidden="true" />
              {isMaker ? "Tu venta" : "Venta directa"}
            </span>
            {pinnedSell && (
              <button
                type="button"
                onClick={() => setPinnedSell(null)}
                className="text-[10px] font-mono text-primary hover:underline cursor-pointer"
              >
                Anclada ×
              </button>
            )}
          </div>
          <div className="mt-0.5 text-sm sm:text-base font-mono font-bold text-rose-400 tabular-nums truncate">
            {resolvedPair.effSellRate > 0
              ? `Bs. ${resolvedPair.effSellRate.toFixed(2)}`
              : "—"}
          </div>
          <div className="text-[10px] font-mono text-slate-400 truncate">
            {resolvedPair.effSellBank}
            {resolvedPair.effSellNick ? ` · ${resolvedPair.effSellNick}` : ""}
          </div>
        </div>

        <div className="p-2 rounded-lg bg-surface-container border border-primary-container/35 min-w-0">
          <div className="text-[10px] font-mono uppercase text-primary truncate">
            {isMaker ? "Margen Maker" : "Margen Taker"}
          </div>
          <div
            className={`mt-0.5 text-sm sm:text-base font-mono font-bold tabular-nums truncate ${
              resolvedPair.spreadPct > 0 ? "text-tertiary" : "text-error"
            }`}
          >
            {resolvedPair.effBuyRate > 0 && resolvedPair.effSellRate > 0
              ? `${resolvedPair.spreadPct >= 0 ? "+" : ""}${resolvedPair.spreadPct.toFixed(
                  2
                )}%`
              : "—"}
          </div>
          <div className="text-[10px] font-mono text-slate-300 tabular-nums truncate">
            {resolvedPair.effBuyRate > 0 && resolvedPair.effSellRate > 0
              ? `${resolvedPair.spreadVes >= 0 ? "+" : ""}Bs. ${resolvedPair.spreadVes.toFixed(
                  2
                )} · ${resolvedPair.effBuyRate.toFixed(2)}→${resolvedPair.effSellRate.toFixed(2)}`
              : "Sin par"}
          </div>
        </div>

        <div className="p-2 rounded-lg bg-surface-container border border-[#1e2430] min-w-0">
          <div className="text-[10px] font-mono uppercase text-slate-400 truncate">
            {isMaker ? "Ref. Taker" : "Ref. Maker"}
          </div>
          <div
            className={`mt-0.5 text-sm sm:text-base font-mono font-bold tabular-nums truncate ${
              resolvedPair.refOppositePct > 0 ? "text-tertiary" : "text-error"
            }`}
          >
            {resolvedPair.effBuyRate > 0 && resolvedPair.effSellRate > 0
              ? `${resolvedPair.refOppositePct >= 0 ? "+" : ""}${resolvedPair.refOppositePct.toFixed(
                  2
                )}%`
              : "—"}
          </div>
          <div className="text-[10px] font-mono text-slate-400 tabular-nums truncate">
            {resolvedPair.effBuyRate > 0 && resolvedPair.effSellRate > 0
              ? `${resolvedPair.refOppositeVes >= 0 ? "+" : ""}Bs. ${resolvedPair.refOppositeVes.toFixed(
                  2
                )} · Pin para cruzar`
              : "Usa pin para cruzar"}
          </div>
        </div>
      </div>
      )}

      {/* Barra de Flujo en Todos / Banco seleccionado (oculta en Pantalla completa) */}
      {!isExpanded && orderbookFlow && (() => {
        const totalBuy = orderbookFlow.total_buy_ads ?? orderbookFlow.buy_ads.length;
        const totalSell = orderbookFlow.total_sell_ads ?? orderbookFlow.sell_ads.length;
        const flow = computeBookFlowSummary({
          totalBuyAds: totalBuy,
          totalSellAds: totalSell,
          isMaker,
        });
        const pressureBadgeClass =
          flow.tone === "buy"
            ? "bg-emerald-500/15 text-emerald-400 border-emerald-500/35"
            : flow.tone === "sell"
            ? "bg-rose-500/15 text-rose-400 border-rose-500/35"
            : "bg-surface-container text-slate-300 border-[#263042]";

        return (
          <div className="p-3 rounded-lg bg-surface-container-lowest border border-[#1e2430] space-y-2 shrink-0">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-xs">
                <span className="material-symbols-outlined text-[16px] text-secondary" aria-hidden="true">
                  stacked_bar_chart
                </span>
                <span className="font-semibold text-white">
                  Flujo en {selectedBankChip}:
                </span>
                <span className="font-mono text-[11px] text-slate-400 tabular-nums">
                  {flow.totalAds.toLocaleString("es-VE")} anuncios
                </span>
              </div>
              <div className="flex items-center gap-2 flex-wrap">
                <span className="text-[11px] font-mono tabular-nums text-emerald-400 font-semibold">
                  {isMaker ? "Comprando" : "Ofertas compra"}:{" "}
                  {flow.totalAds > 0
                    ? `${flow.leftCount.toLocaleString("es-VE")} (${flow.leftPct.toFixed(1)}%)`
                    : "—"}
                </span>
                <span className="text-slate-600">•</span>
                <span className="text-[11px] font-mono tabular-nums text-rose-400 font-semibold">
                  {isMaker ? "Vendiendo" : "Demandas venta"}:{" "}
                  {flow.totalAds > 0
                    ? `${flow.rightCount.toLocaleString("es-VE")} (${flow.rightPct.toFixed(1)}%)`
                    : "—"}
                </span>
                <span
                  className={`px-2 py-0.5 rounded border text-[10px] font-mono font-semibold ${pressureBadgeClass}`}
                >
                  {flow.badgeLabel}
                </span>
              </div>
            </div>
            {flow.totalAds > 0 && (
              <div
                className="w-full h-2 rounded-full bg-surface-container overflow-hidden flex"
                aria-label="Proporción de anuncios en el libro"
              >
                <div
                  className="h-full bg-emerald-500 transition-[width] duration-300"
                  style={{
                    width: `${Math.min(100, Math.max(0, flow.leftPct))}%`,
                  }}
                />
                <div
                  className="h-full bg-rose-500 transition-[width] duration-300"
                  style={{
                    width: `${Math.min(100, Math.max(0, flow.rightPct))}%`,
                  }}
                />
              </div>
            )}
            {(orderbookFlow.buy_month_orders_sum !== undefined ||
              orderbookFlow.sell_month_orders_sum !== undefined) && (
              <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono text-slate-400 tabular-nums">
                <span>
                  {isMaker ? "Comp. compra:" : "Top ofertas:"}{" "}
                  {(isMaker ? orderbookFlow.sell_merchants_count : orderbookFlow.buy_merchants_count) ?? 0} verif. •{" "}
                  {((isMaker ? orderbookFlow.sell_month_orders_sum : orderbookFlow.buy_month_orders_sum) ?? 0).toLocaleString("es-VE")} órds/mes
                </span>
                <span>
                  {isMaker ? "Comp. venta:" : "Top demandas:"}{" "}
                  {(isMaker ? orderbookFlow.buy_merchants_count : orderbookFlow.sell_merchants_count) ?? 0} verif. •{" "}
                  {((isMaker ? orderbookFlow.buy_month_orders_sum : orderbookFlow.sell_month_orders_sum) ?? 0).toLocaleString("es-VE")} órds/mes
                </span>
              </div>
            )}
          </div>
        );
      })()}

      {boardError && (
        <div
          role="alert"
          className="px-3 py-2 rounded-lg bg-error/10 border border-error/40 text-xs font-mono text-error flex items-center justify-between gap-2 shrink-0"
        >
          <span>{boardError}</span>
          <button
            type="button"
            onClick={() =>
              void fetchAllPanels(panels, {
                isBackground: false,
                forceAbortPrevious: true,
              })
            }
            className="px-2 py-0.5 rounded bg-error/20 hover:bg-error/30 text-white font-semibold cursor-pointer"
          >
            Reintentar
          </button>
        </div>
      )}

      {/* Selector rápido de pestaña en móvil (< md) para navegar los 7+ paneles sin desbordar 390px */}
      <div className={`md:hidden space-y-2.5 ${isExpanded ? "flex-1 min-h-0 flex flex-col" : ""}`}>
        <div className="flex items-center gap-1.5 overflow-x-auto no-scrollbar pb-1 shrink-0">
          {panels.map((p, idx) => {
            const active = idx === activeMobilePanelIdx;
            const shortBank =
              p.bank === "Banco de Venezuela"
                ? "BDV"
                : p.bank === "BBVA Provincial"
                ? "Provincial"
                : p.bank === "Transferencia Bancaria"
                ? "Transf."
                : p.bank;
            return (
              <button
                key={`mob-tab-${p.id}`}
                type="button"
                aria-pressed={active}
                onClick={() => setActiveMobilePanelIdx(idx)}
                className={`px-2.5 py-1 rounded-lg border text-[11px] font-mono whitespace-nowrap inline-flex items-center gap-1 shrink-0 transition-colors cursor-pointer ${
                  active
                    ? "bg-primary-container text-on-primary border-primary-container font-bold"
                    : "bg-surface-container border-[#1e2430] text-slate-300"
                }`}
              >
                <span>#{idx + 1}</span>
                <span>{p.tradeType === "BUY" ? "C" : "V"}</span>
                <span>·</span>
                <span>{shortBank}</span>
                {p.maxTimeMin !== null && <span>·{p.maxTimeMin}m</span>}
              </button>
            );
          })}
        </div>

        <div className={isExpanded ? "flex-1 min-h-0 flex flex-col" : ""}>
          {panels[activeMobilePanelIdx] &&
            renderSinglePanel(panels[activeMobilePanelIdx], activeMobilePanelIdx)}
        </div>
      </div>

      {/* Mesa Multi-Panel en Escritorio (md+): auto-ajusta el ancho de 1 a 7+ columnas */}
      <div
        className={`hidden md:block overflow-x-auto overscroll-x-contain p2p-scroller pb-1 ${
          isExpanded ? "flex-1 min-h-0" : ""
        }`}
      >
        <div
          className={`grid gap-2.5 ${isExpanded ? "h-full min-h-0" : ""}`}
          style={{ gridTemplateColumns: gridStyle.gridTemplateColumns }}
        >
          {panels.map((panel, idx) => renderSinglePanel(panel, idx))}
        </div>
      </div>
    </section>
  );

  if (isExpanded && typeof document !== "undefined") {
    return createPortal(sectionNode, document.body);
  }
  return sectionNode;
}

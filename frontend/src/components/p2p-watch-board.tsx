"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { BankLogo } from "@/components/bank-logo";
import {
  OrderbookAd,
  PanelOrderbookResult,
  getBatchOrderbookPanels,
} from "@/lib/api";
import { dedupeCanonicalBanks } from "@/lib/matrix-utils";
import {
  DEFAULT_P2P_PANEL_COUNT,
  MAX_P2P_PANELS,
  P2PAssetSymbol,
  P2POrderPerspective,
  P2PPanelSortBy,
  P2PWatchPanelConfig,
  P2P_PANELS_STORAGE_KEY,
  P2P_PANEL_BANK_OPTIONS,
  addP2PPanel,
  buildCalculatorAdHref,
  computeAutoPanelGridStyle,
  createDefaultP2PPanels,
  duplicateP2PPanel,
  removeP2PPanel,
  resolvePanelActionDescriptor,
  sanitizeStoredP2PPanels,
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
  const [autoRefresh, setAutoRefresh] = useState<boolean>(true);
  const [activeMobilePanelIdx, setActiveMobilePanelIdx] = useState<number>(0);

  const [pinnedBuy, setPinnedBuy] = useState<PinnedLegState | null>(null);
  const [pinnedSell, setPinnedSell] = useState<PinnedLegState | null>(null);

  const hydratedRef = useRef<boolean>(false);
  const latestReqRef = useRef<number>(0);

  // Hidratar configuración de paneles del comerciante desde localStorage sin desajuste SSR
  useEffect(() => {
    if (typeof window === "undefined") return;
    const stored = sanitizeStoredP2PPanels(
      window.localStorage.getItem(P2P_PANELS_STORAGE_KEY)
    );
    hydratedRef.current = true;
    setPanels(stored);
    setDebouncedPanels(stored);
  }, []);

  // Persistir cambios en localStorage y aplicar debounce suave para evitar ráfagas al escribir montos
  useEffect(() => {
    if (!hydratedRef.current || typeof window === "undefined") return;
    try {
      window.localStorage.setItem(P2P_PANELS_STORAGE_KEY, JSON.stringify(panels));
    } catch {
      // Ignorar si almacenamiento local está lleno o restringido
    }
    const timer = window.setTimeout(() => {
      setDebouncedPanels(panels);
    }, 380);
    return () => window.clearTimeout(timer);
  }, [panels]);

  // Mantener índice móvil dentro de límites al cerrar paneles
  useEffect(() => {
    if (activeMobilePanelIdx >= panels.length) {
      setActiveMobilePanelIdx(Math.max(0, panels.length - 1));
    }
  }, [activeMobilePanelIdx, panels.length]);

  const fetchAllPanels = useCallback(
    async (targetPanels: P2PWatchPanelConfig[], isBackground = false) => {
      if (!targetPanels.length) return;
      const reqId = latestReqRef.current + 1;
      latestReqRef.current = reqId;

      if (!isBackground) {
        setRefreshing(true);
      }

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
            sort_by: p.sortBy,
            rows: p.rows,
          }))
        );
        if (reqId !== latestReqRef.current) return;

        const nextMap: Record<string, PanelOrderbookResult> = {};
        for (const item of response.panels) {
          nextMap[item.panel_id] = item;
        }
        setResultsByPanelId(nextMap);
        setBoardError(null);
      } catch (err: unknown) {
        if (reqId !== latestReqRef.current) return;
        setBoardError(
          err instanceof Error
            ? err.message
            : "No se pudo consultar el libro multipanel de Binance P2P."
        );
      } finally {
        if (reqId === latestReqRef.current) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    []
  );

  useEffect(() => {
    void fetchAllPanels(debouncedPanels, false);
  }, [debouncedPanels, externalRefreshKey, fetchAllPanels]);

  useEffect(() => {
    if (!autoRefresh) return;
    const interval = window.setInterval(() => {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") {
        return;
      }
      void fetchAllPanels(debouncedPanels, true);
    }, 20000);
    return () => window.clearInterval(interval);
  }, [autoRefresh, debouncedPanels, fetchAllPanels]);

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
        // Maker: busca comprar más barato o competir en punta alta de SELL; Taker: menor precio de compra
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

    const isEmeraldTone = actionDesc.tone === "emerald";
    let organicRank = 0;

    return (
      <div
        key={panel.id}
        className="p2p-panel-container rounded-xl bg-surface-container-lowest border border-[#1e2430] flex flex-col overflow-hidden"
      >
        {/* Cabecera estilo pestaña Binance P2P con filtros independientes */}
        <div className="p-2.5 bg-surface-container-low border-b border-[#1e2430] space-y-2">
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
                  onClick={() =>
                    setPanels((prev) =>
                      updateP2PPanel(prev, panel.id, { tradeType: "BUY" })
                    )
                  }
                  className={`px-2 py-0.5 rounded-md text-[11px] font-semibold transition-colors cursor-pointer ${
                    panel.tradeType === "BUY"
                      ? "bg-tertiary text-on-tertiary font-bold"
                      : "text-slate-400 hover:text-white"
                  }`}
                >
                  Comprar
                </button>
                <button
                  type="button"
                  aria-pressed={panel.tradeType === "SELL"}
                  onClick={() =>
                    setPanels((prev) =>
                      updateP2PPanel(prev, panel.id, { tradeType: "SELL" })
                    )
                  }
                  className={`px-2 py-0.5 rounded-md text-[11px] font-semibold transition-colors cursor-pointer ${
                    panel.tradeType === "SELL"
                      ? "bg-error text-on-error font-bold"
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

          {/* Fila 2: Cripto (USDT/USDC) + Importe VES (transAmount igual a Binance) */}
          <div className="grid grid-cols-12 gap-1.5">
            <div className="col-span-5">
              <label
                htmlFor={`p2p-asset-${panel.id}`}
                className="sr-only"
              >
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
              <label
                htmlFor={`p2p-amount-${panel.id}`}
                className="sr-only"
              >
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

          {/* Fila 3: Método de pago / Banco independiente */}
          <div className="flex items-center gap-1.5">
            {panel.bank !== "Todos" && (
              <span className="shrink-0">
                <BankLogo bankName={panel.bank} size={16} />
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
              className="flex-1 min-w-0 px-2 py-1 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-[11px] font-medium text-slate-200 cursor-pointer truncate"
            >
              {P2P_PANEL_BANK_OPTIONS.map((bankOpt) => (
                <option key={bankOpt} value={bankOpt}>
                  {bankOpt === "Todos" ? "Todos los pagos" : bankOpt}
                </option>
              ))}
            </select>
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

          {/* Franja de métricas agregadas del panel: Liquidez, Punta, Total y Verificados vs No Verif. */}
          <div className="pt-1.5 border-t border-[#1e2430]/80 flex flex-col gap-1 text-[10px] font-mono tabular-nums">
            <div className="flex items-center justify-between gap-1">
              <span
                className={`font-semibold truncate ${
                  isEmeraldTone ? "text-tertiary" : "text-primary"
                }`}
              >
                {actionDesc.badgeLabel}
              </span>
              <span className="text-slate-300 font-bold shrink-0">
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

        {/* Lista vertical de anuncios del panel */}
        {loading && !panelResult ? (
          <div className="p-6 text-center text-xs font-mono text-slate-400">
            Consultando Binance P2P...
          </div>
        ) : ads.length === 0 ? (
          <div className="p-5 text-center text-xs font-mono text-slate-400 space-y-1">
            <div>Sin anuncios activos para este filtro.</div>
            {panel.amountVes && (
              <button
                type="button"
                onClick={() => handleAmountInputChange(panel.id, "")}
                className="text-[11px] text-primary hover:underline cursor-pointer"
              >
                Limpiar monto VES
              </button>
            )}
          </div>
        ) : (
          <ul
            role="list"
            className="divide-y divide-[#1e2430]/75 max-h-[460px] p2p-panel-list p2p-scroller list-none m-0 p-0"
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

              return (
                <li
                  key={`${panel.id}-${ad.adv_no}-${adIdx}`}
                  className={`p-2.5 hover:bg-surface-container/60 transition-colors text-xs ${
                    isPromo
                      ? "bg-primary-container/5"
                      : isPinned
                      ? "bg-primary-container/10"
                      : ""
                  }`}
                >
                  {isPromo && (
                    <div className="mb-1 flex items-center justify-between gap-1">
                      <span className="px-1.5 py-0.2 rounded bg-primary-container/15 border border-primary-container/35 text-[9px] font-mono uppercase tracking-wider text-primary">
                        Anuncio promocionado
                      </span>
                    </div>
                  )}

                  <div className="p2p-ad-row">
                    <div className="min-w-0 flex-1 space-y-1">
                      {/* Línea 1: Posición + Nickname + Estado explícito Verificado / No verificado */}
                      <div className="flex items-center gap-1 flex-wrap min-w-0">
                        {!isPromo && (
                          <span className="text-[10px] font-mono text-slate-500 tabular-nums shrink-0">
                            #{organicRank}
                          </span>
                        )}
                        <span
                          className="font-semibold text-white truncate max-w-[135px]"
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
                            className="px-1 py-0.2 rounded bg-surface-container border border-[#252d3d] text-[9px] font-mono text-slate-400 shrink-0"
                            title="Anunciante no verificado"
                          >
                            No verif.
                          </span>
                        )}
                      </div>

                      {/* Línea 2: Órdenes • % completado (+ % positivo y minutos si hay espacio) */}
                      <div className="text-[10px] font-mono text-slate-400 tabular-nums flex items-center gap-1 flex-wrap">
                        <span>
                          {ad.month_orders.toLocaleString("es-VE")} órds •{" "}
                          {ad.finish_rate_pct}%
                        </span>
                        <span className="p2p-ad-extra-stats items-center gap-1 text-slate-400">
                          {typeof ad.positive_rate_pct === "number" && (
                            <span>• {ad.positive_rate_pct}% pos.</span>
                          )}
                          {typeof ad.pay_time_limit_min === "number" && (
                            <span>• {ad.pay_time_limit_min}m</span>
                          )}
                        </span>
                      </div>

                      {/* Línea 3: Liquidez disponible + Límites en Bs. */}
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

                      {/* Línea 4: Métodos de pago / Bancos */}
                      <div className="flex items-center gap-1 flex-wrap pt-0.5">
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
                    </div>

                    {/* Precio + Anclar en comparador + Enlace directo a Calculadora */}
                    <div className="p2p-ad-price-col">
                      <div
                        className={`text-sm font-mono font-bold tabular-nums whitespace-nowrap ${
                          isEmeraldTone ? "text-tertiary" : "text-primary"
                        }`}
                      >
                        Bs. {ad.price.toFixed(2)}
                      </div>

                      <div className="flex items-center gap-1">
                        <button
                          type="button"
                          aria-pressed={isPinned}
                          aria-label={`Anclar tasa de ${ad.nick_name} Bs. ${ad.price.toFixed(2)} en comparador`}
                          title="Anclar esta tasa en el comparador superior para cruzar con otro panel"
                          onClick={() =>
                            handleTogglePinAd(
                              actionDesc.leg,
                              ad,
                              panel.bank,
                              ad.asset || panel.asset
                            )
                          }
                          className={`p-1 rounded border text-[10px] transition-colors cursor-pointer ${
                            isPinned
                              ? "bg-primary-container text-on-primary border-primary-container"
                              : "bg-surface-container border-[#1e2430] text-slate-400 hover:text-white"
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
                          className={`inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-mono font-semibold whitespace-nowrap transition-colors ${
                            isEmeraldTone
                              ? "bg-tertiary/15 hover:bg-tertiary/25 text-tertiary"
                              : "bg-primary-container/20 hover:bg-primary-container/30 text-primary"
                          }`}
                        >
                          {actionDesc.buttonLabel}
                        </Link>
                      </div>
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

  return (
    <section className="rounded-xl bg-surface-container-low border border-[#1e2430] overflow-hidden space-y-3.5 p-3.5 sm:p-4">
      {/* Cabecera de control Multi-Panel */}
      <div className="flex flex-wrap items-center justify-between gap-2.5 pb-3 border-b border-[#1e2430]">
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
        </div>

        {/* Selector de cantidad de paneles + Agregar + Auto-refresco + Simular */}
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

          <button
            type="button"
            aria-pressed={autoRefresh}
            onClick={() => setAutoRefresh((v) => !v)}
            className={`px-2 py-1 rounded-lg border text-[11px] font-mono inline-flex items-center gap-1 transition-colors cursor-pointer ${
              autoRefresh
                ? "bg-tertiary/15 border-tertiary/35 text-tertiary font-semibold"
                : "bg-surface-container border-[#1e2430] text-slate-400 hover:text-white"
            }`}
          >
            <span
              className="material-symbols-outlined text-[13px]"
              aria-hidden="true"
            >
              autorenew
            </span>
            <span>20s</span>
          </button>

          <button
            type="button"
            onClick={() => void fetchAllPanels(panels, false)}
            disabled={refreshing}
            aria-label="Actualizar paneles del libro de anuncios"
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

      {/* Comparador compacto de Puntas Activas / Ancladas entre los paneles */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2 sm:gap-2.5">
        <div className="p-2.5 rounded-lg bg-surface-container border border-[#1e2430] min-w-0">
          <div className="flex items-center justify-between gap-1">
            <span className="text-[10px] font-mono uppercase text-slate-400 truncate">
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
          <div className="mt-0.5 text-sm sm:text-base font-mono font-bold text-tertiary tabular-nums truncate">
            {resolvedPair.effBuyRate > 0
              ? `Bs. ${resolvedPair.effBuyRate.toFixed(2)}`
              : "—"}
          </div>
          <div className="text-[10px] font-mono text-slate-400 truncate">
            {resolvedPair.effBuyBank}
            {resolvedPair.effBuyNick ? ` · ${resolvedPair.effBuyNick}` : ""}
          </div>
        </div>

        <div className="p-2.5 rounded-lg bg-surface-container border border-[#1e2430] min-w-0">
          <div className="flex items-center justify-between gap-1">
            <span className="text-[10px] font-mono uppercase text-slate-400 truncate">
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
          <div className="mt-0.5 text-sm sm:text-base font-mono font-bold text-primary tabular-nums truncate">
            {resolvedPair.effSellRate > 0
              ? `Bs. ${resolvedPair.effSellRate.toFixed(2)}`
              : "—"}
          </div>
          <div className="text-[10px] font-mono text-slate-400 truncate">
            {resolvedPair.effSellBank}
            {resolvedPair.effSellNick ? ` · ${resolvedPair.effSellNick}` : ""}
          </div>
        </div>

        <div className="p-2.5 rounded-lg bg-surface-container border border-primary-container/35 min-w-0">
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

        <div className="p-2.5 rounded-lg bg-surface-container border border-[#1e2430] min-w-0">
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

      {boardError && (
        <div
          role="alert"
          className="px-3 py-2 rounded-lg bg-error/10 border border-error/40 text-xs font-mono text-error flex items-center justify-between gap-2"
        >
          <span>{boardError}</span>
          <button
            type="button"
            onClick={() => void fetchAllPanels(panels, false)}
            className="px-2 py-0.5 rounded bg-error/20 hover:bg-error/30 text-white font-semibold cursor-pointer"
          >
            Reintentar
          </button>
        </div>
      )}

      {/* Selector rápido de pestaña en móvil (< md) para navegar los 7+ paneles sin desbordar 390px */}
      <div className="md:hidden space-y-2.5">
        <div className="flex items-center gap-1.5 overflow-x-auto no-scrollbar pb-1">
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
              </button>
            );
          })}
        </div>

        {panels[activeMobilePanelIdx] &&
          renderSinglePanel(panels[activeMobilePanelIdx], activeMobilePanelIdx)}
      </div>

      {/* Mesa Multi-Panel en Escritorio (md+): auto-ajusta el ancho de 1 a 7+ columnas */}
      <div className="hidden md:block overflow-x-auto overscroll-x-contain p2p-scroller pb-1">
        <div
          className="grid gap-2.5"
          style={{ gridTemplateColumns: gridStyle.gridTemplateColumns }}
        >
          {panels.map((panel, idx) => renderSinglePanel(panel, idx))}
        </div>
      </div>
    </section>
  );
}

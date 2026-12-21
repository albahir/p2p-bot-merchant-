"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import Link from "next/link";
import { BankLogo } from "@/components/bank-logo";
import { BinanceTierBadge } from "@/components/binance-tier-badge";
import { CryptoIcon } from "@/components/crypto-icon";
import {
  FilteredOrderbook,
  OrderbookAd,
  PanelOrderbookResult,
  PanelQueryRequestItem,
  UserBoardPrefsPayload,
  getBatchOrderbookPanels,
  getCurrentUser,
  getMyBoardPrefs,
  saveMyBoardPrefs,
  updateRecoveryProfile,
} from "@/lib/api";
import { computeBookFlowSummary, dedupeCanonicalBanks } from "@/lib/matrix-utils";
import type { MerchantTier } from "@/lib/p2p-calculator";
import {
  DEFAULT_P2P_PANEL_COUNT,
  DEFAULT_P2P_REFRESH_MS,
  MAX_P2P_PANELS,
  P2PAssetSymbol,
  P2PBoardLayoutRows,
  P2POrderPerspective,
  P2PPanelSortBy,
  P2PWatchPanelConfig,
  P2P_CLEAN_VIEW_STORAGE_KEY,
  P2P_FOLLOWED_MERCHANTS_KEY,
  P2P_LAYOUT_ROWS_STORAGE_KEY,
  P2P_PANELS_STORAGE_KEY,
  P2P_PANEL_BANK_OPTIONS,
  P2P_REFRESH_STORAGE_KEY,
  P2P_TIME_LIMIT_OPTIONS,
  addP2PPanel,
  buildCalculatorAdHref,
  buildWebSocketLiveUrl,
  clearAllPanelAlerts,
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
  sanitizeFollowedMerchants,
  sanitizeStoredLayoutRows,
  sanitizeStoredP2PPanels,
  sanitizeStoredRefreshRateMs,
  setP2PPanelCount,
  togglePanelAlerts,
  updateP2PPanel,
} from "@/lib/p2p-panels";
import {
  PositioningGoalRank,
  buildPositioningHudState,
  evaluateCriticalAlertSound,
  parseMerchantNickList,
} from "@/lib/p2p-positioning";
import { useTelemetry } from "@/lib/telemetry-context";

const P2P_MERCHANT_NICK_KEY = "p2p_merchant_nick_v1";
const P2P_POSITIONING_GOAL_KEY = "p2p_positioning_goal_v1";
const P2P_POSITIONING_HUD_OPEN_KEY = "p2p_positioning_hud_open_v1";
const P2P_POSITIONING_SOUND_KEY = "p2p_positioning_sound_v1";
const WS_STALE_FALLBACK_MS = 4500;
const WS_HARD_RECONNECT_MS = 9500;

function sendWsPanelSubscription(
  ws: WebSocket | null,
  targetPanels: readonly P2PWatchPanelConfig[],
  pendingSyncRef?: { current: number | null }
): boolean {
  if (!ws || ws.readyState !== WebSocket.OPEN) return false;
  try {
    if (pendingSyncRef) {
      pendingSyncRef.current =
        typeof performance !== "undefined" ? performance.now() : Date.now();
    }
    ws.send(
      JSON.stringify({
        action: "subscribe_panels",
        panels: toPanelQueryItems(targetPanels),
      })
    );
    return true;
  } catch {
    return false;
  }
}

function playCriticalAlertTone(severity: "MARGIN" | "OUTRANKED"): void {
  if (typeof window === "undefined") return;
  try {
    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext })
        .webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    if (ctx.state === "suspended") {
      void ctx.resume().catch(() => null);
    }
    const now = ctx.currentTime;
    const scheduleBeep = (startOffset: number, freq: number, duration: number) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, now + startOffset);
      gain.gain.setValueAtTime(0.001, now + startOffset);
      gain.gain.exponentialRampToValueAtTime(0.11, now + startOffset + 0.015);
      gain.gain.exponentialRampToValueAtTime(0.001, now + startOffset + duration);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now + startOffset);
      osc.stop(now + startOffset + duration + 0.02);
    };

    if (severity === "MARGIN") {
      scheduleBeep(0, 880, 0.12);
      scheduleBeep(0.15, 660, 0.16);
    } else {
      scheduleBeep(0, 740, 0.12);
    }

    window.setTimeout(() => {
      void ctx.close().catch(() => null);
    }, 600);
  } catch {
    // Ignorar si el navegador bloquea AudioContext antes de interacción
  }
}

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
  merchantTier?: MerchantTier;
  selectedBankChip?: string;
  orderbookFlow?: FilteredOrderbook | null;
  externalRefreshKey?: number;
  fallbackBuyBank?: string;
  fallbackBuyRate?: number;
  fallbackSellBank?: string;
  fallbackSellRate?: number;
}

const PANEL_COUNT_PRESETS = [2, 4, 7] as const;

function formatLiveClockNow(): string {
  return new Date().toLocaleTimeString("es-VE", {
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function isAbortLikeError(err: unknown, signal?: AbortSignal): boolean {
  if (signal?.aborted) return true;
  if (err && typeof err === "object") {
    const rec = err as { name?: unknown; message?: unknown };
    if (rec.name === "AbortError") return true;
    const msg = typeof rec.message === "string" ? rec.message.toLowerCase() : "";
    if (
      msg &&
      !msg.includes("servidor") &&
      !msg.includes("http ") &&
      (msg.includes("aborted") || msg.includes("abortada") || msg.includes("abortado"))
    ) {
      return true;
    }
  }
  return false;
}

function toPanelQueryItems(
  targetPanels: readonly P2PWatchPanelConfig[]
): PanelQueryRequestItem[] {
  return targetPanels.map((p) => ({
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
  }));
}

export function P2PWatchBoard({
  perspective,
  isMaker,
  amountUsdt,
  merchantTier = "STANDARD",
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
  const [isCleanView, setIsCleanView] = useState<boolean>(false);
  const [layoutRows, setLayoutRows] = useState<P2PBoardLayoutRows>(1);

  const [pinnedBuy, setPinnedBuy] = useState<PinnedLegState | null>(null);
  const [pinnedSell, setPinnedSell] = useState<PinnedLegState | null>(null);
  const [expandedBankCards, setExpandedBankCards] = useState<Record<string, boolean>>({});
  const [isHydrated, setIsHydrated] = useState<boolean>(false);
  const [wsConnected, setWsConnected] = useState<boolean>(false);
  const [wsRetryNonce, setWsRetryNonce] = useState<number>(0);
  const [lastWsSyncClock, setLastWsSyncClock] = useState<string | null>(null);
  const [merchantNick, setMerchantNick] = useState<string>("");
  const [nickDraft, setNickDraft] = useState<string>("");
  const [goalRank, setGoalRank] = useState<PositioningGoalRank>(1);
  const [hudOpen, setHudOpen] = useState<boolean>(true);
  const [hudMinimized, setHudMinimized] = useState<boolean>(false);
  const [hudShowAll, setHudShowAll] = useState<boolean>(false);
  const [soundEnabled, setSoundEnabled] = useState<boolean>(true);
  const [followedNicks, setFollowedNicks] = useState<string[]>([]);
  const [highlightedPanelId, setHighlightedPanelId] = useState<string | null>(null);

  const { user: telemetryUser } = useTelemetry();
  const sessionUser = telemetryUser ?? getCurrentUser();
  const authUserId = sessionUser?.id ?? null;
  const canUsePositioningAlerts = Boolean(
    sessionUser?.role === "ADMIN" || sessionUser?.can_use_positioning_alerts
  );

  const hydratedRef = useRef<boolean>(false);
  const remoteSyncReadyRef = useRef<boolean>(false);
  const lastSavedRemoteJsonRef = useRef<string>("");
  const lastSoundAtRef = useRef<number>(0);
  const lastSoundSigRef = useRef<string | null>(null);
  const wasLiveRef = useRef<boolean>(false);
  const wsRef = useRef<WebSocket | null>(null);
  const panelsRef = useRef<P2PWatchPanelConfig[]>(panels);
  panelsRef.current = panels;
  const debouncedPanelsRef = useRef<P2PWatchPanelConfig[]>(debouncedPanels);
  debouncedPanelsRef.current = debouncedPanels;
  const pendingWsSyncAtRef = useRef<number | null>(null);
  const lastWsSignalAtRef = useRef<number>(0);
  const lastWatchdogFetchRef = useRef<number>(0);
  const lastResumeSyncAtRef = useRef<number>(0);
  const latestReqRef = useRef<number>(0);
  const inFlightControllerRef = useRef<AbortController | null>(null);
  const sectionRef = useRef<HTMLElement | null>(null);
  const expandBtnRef = useRef<HTMLButtonElement | null>(null);
  const desktopScrollerRef = useRef<HTMLDivElement | null>(null);
  const panelElementRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const highlightTimerRef = useRef<number | null>(null);

  function scrollPanelsBy(direction: -1 | 1) {
    const el = desktopScrollerRef.current;
    if (!el) return;
    const step = Math.max(260, Math.round(el.clientWidth * 0.65));
    el.scrollBy({ left: direction * step, behavior: "smooth" });
  }

  // Hidratar paneles y frecuencia de actualización desde localStorage
  useEffect(() => {
    if (typeof window === "undefined") return;
    const stored = sanitizeStoredP2PPanels(
      window.localStorage.getItem(P2P_PANELS_STORAGE_KEY)
    );
    const storedRefresh = sanitizeStoredRefreshRateMs(
      window.localStorage.getItem(P2P_REFRESH_STORAGE_KEY)
    );
    const storedLayout = sanitizeStoredLayoutRows(
      window.localStorage.getItem(P2P_LAYOUT_ROWS_STORAGE_KEY)
    );
    const storedClean =
      window.localStorage.getItem(P2P_CLEAN_VIEW_STORAGE_KEY) === "1";
    const profileNick = getCurrentUser()?.binance_nickname?.trim() || "";
    const storedNick = (window.localStorage.getItem(P2P_MERCHANT_NICK_KEY) || "").trim();
    const initialNick = profileNick || storedNick;
    const rawGoal = Number(window.localStorage.getItem(P2P_POSITIONING_GOAL_KEY));
    const initialGoal: PositioningGoalRank =
      rawGoal === 2 || rawGoal === 3 || rawGoal === 5 ? rawGoal : 1;
    const initialHudOpen = window.localStorage.getItem(P2P_POSITIONING_HUD_OPEN_KEY) !== "0";
    const initialSoundEnabled = window.localStorage.getItem(P2P_POSITIONING_SOUND_KEY) !== "0";
    let initialFollowed: string[] = [];
    try {
      const rawFollowed = window.localStorage.getItem(P2P_FOLLOWED_MERCHANTS_KEY);
      initialFollowed = rawFollowed ? sanitizeFollowedMerchants(JSON.parse(rawFollowed)) : [];
    } catch {
      initialFollowed = [];
    }

    hydratedRef.current = true;
    setPanels(stored);
    setDebouncedPanels(stored);
    setRefreshRateMs(storedRefresh);
    setLayoutRows(storedLayout);
    setIsCleanView(storedClean);
    setMerchantNick(initialNick);
    setNickDraft(initialNick);
    setGoalRank(initialGoal);
    setHudOpen(initialHudOpen);
    setSoundEnabled(initialSoundEnabled);
    setFollowedNicks(initialFollowed);
    setIsHydrated(true);
  }, []);

  // Persistir paneles y aplicar filtros estructurales (USDC, banco, lado, badges) sin espera; debounce solo al tipear montos
  useEffect(() => {
    if (!hydratedRef.current || typeof window === "undefined") return;
    try {
      window.localStorage.setItem(P2P_PANELS_STORAGE_KEY, JSON.stringify(panels));
    } catch {
      // Ignorar si almacenamiento local está restringido
    }
    if (haveStructuralPanelFiltersChanged(debouncedPanelsRef.current, panels)) {
      setDebouncedPanels(panels);
      return;
    }
    const timer = window.setTimeout(() => {
      setDebouncedPanels(panels);
    }, 380);
    return () => window.clearTimeout(timer);
  }, [panels]);

  // Podar resultados de paneles cerrados sin borrar paneles vigentes en espera
  useEffect(() => {
    setResultsByPanelId((prev) => mergePanelResults(prev, [], panels));
  }, [panels]);

  // Persistir preferencia de posicionamiento y comerciantes seguidos
  useEffect(() => {
    if (!hydratedRef.current || typeof window === "undefined") return;
    try {
      window.localStorage.setItem(P2P_MERCHANT_NICK_KEY, merchantNick);
      window.localStorage.setItem(P2P_POSITIONING_GOAL_KEY, String(goalRank));
      window.localStorage.setItem(P2P_POSITIONING_HUD_OPEN_KEY, hudOpen ? "1" : "0");
      window.localStorage.setItem(
        P2P_FOLLOWED_MERCHANTS_KEY,
        JSON.stringify(followedNicks)
      );
    } catch {
      // Ignorar errores de almacenamiento
    }
  }, [merchantNick, goalRank, hudOpen, followedNicks]);

  function commitMerchantNick(raw: string) {
    const clean = raw.replace(/\s+/g, " ").trim().slice(0, 80);
    setMerchantNick(clean);
    setNickDraft(clean);
    if (clean) {
      setHudOpen(true);
      setHudMinimized(false);
    }
    if (getCurrentUser()) {
      void updateRecoveryProfile({ binance_nickname: clean }).catch(() => null);
    }
  }

  // Persistir tasa fija de refresco
  useEffect(() => {
    if (!hydratedRef.current || typeof window === "undefined") return;
    try {
      window.localStorage.setItem(P2P_REFRESH_STORAGE_KEY, String(refreshRateMs));
    } catch {
      // Ignorar errores de almacenamiento
    }
  }, [refreshRateMs]);

  // Persistir partición de filas (1 fila / 2 filas) y Vista limpia
  useEffect(() => {
    if (!hydratedRef.current || typeof window === "undefined") return;
    try {
      window.localStorage.setItem(P2P_LAYOUT_ROWS_STORAGE_KEY, String(layoutRows));
      window.localStorage.setItem(P2P_CLEAN_VIEW_STORAGE_KEY, isCleanView ? "1" : "0");
    } catch {
      // Ignorar errores de almacenamiento
    }
  }, [layoutRows, isCleanView]);

  // Cargar paneles y filtros guardados del usuario desde la BD (si cambia de laptop/navegador se conservan)
  useEffect(() => {
    if (!isHydrated || !authUserId || typeof window === "undefined") {
      remoteSyncReadyRef.current = false;
      lastSavedRemoteJsonRef.current = "";
      return;
    }
    const token = window.localStorage.getItem("p2p_token");
    if (!token) {
      remoteSyncReadyRef.current = false;
      return;
    }

    let cancelled = false;
    remoteSyncReadyRef.current = false;

    const serializePrefs = (p: {
      panels: P2PWatchPanelConfig[];
      layoutRows: P2PBoardLayoutRows;
      isCleanView: boolean;
      refreshRateMs: number;
      goalRank: PositioningGoalRank;
      hudOpen: boolean;
      soundEnabled: boolean;
      followedNicks: string[];
    }): UserBoardPrefsPayload => ({
      panels: p.panels.slice(0, MAX_P2P_PANELS).map((item) => ({
        id: item.id,
        tradeType: item.tradeType,
        asset: item.asset,
        fiat: item.fiat,
        bank: item.bank || "Todos",
        amountVes: item.amountVes ?? null,
        merchantOnly: Boolean(item.merchantOnly),
        hidePromoted: Boolean(item.hidePromoted),
        maxTimeMin: item.maxTimeMin ?? null,
        sortBy: item.sortBy,
        rows: item.rows,
        alertsEnabled: item.alertsEnabled !== false,
      })),
      layout_rows: p.layoutRows === 2 ? 2 : 1,
      is_clean_view: Boolean(p.isCleanView),
      refresh_rate_ms: p.refreshRateMs <= 0 ? 0 : 2000,
      goal_rank: p.goalRank,
      hud_open: Boolean(p.hudOpen),
      sound_enabled: Boolean(p.soundEnabled),
      followed_nicks: p.followedNicks,
    });

    void getMyBoardPrefs(true)
      .then((remote) => {
        if (cancelled) return;
        if (remote.has_saved_prefs && Array.isArray(remote.panels) && remote.panels.length > 0) {
          const nextPanels = sanitizeStoredP2PPanels(JSON.stringify(remote.panels));
          const nextLayout: P2PBoardLayoutRows = remote.layout_rows === 2 ? 2 : 1;
          const nextClean = Boolean(remote.is_clean_view);
          const nextRefresh = remote.refresh_rate_ms <= 0 ? 0 : DEFAULT_P2P_REFRESH_MS;
          const nextGoal: PositioningGoalRank =
            remote.goal_rank === 2 || remote.goal_rank === 3 || remote.goal_rank === 5
              ? remote.goal_rank
              : 1;
          const nextHudOpen = Boolean(remote.hud_open);
          const nextSound = Boolean(remote.sound_enabled);
          const nextFollowed = sanitizeFollowedMerchants(remote.followed_nicks || []);

          const syncedPayload = serializePrefs({
            panels: nextPanels,
            layoutRows: nextLayout,
            isCleanView: nextClean,
            refreshRateMs: nextRefresh,
            goalRank: nextGoal,
            hudOpen: nextHudOpen,
            soundEnabled: nextSound,
            followedNicks: nextFollowed,
          });
          lastSavedRemoteJsonRef.current = JSON.stringify(syncedPayload);
          remoteSyncReadyRef.current = true;

          setPanels(nextPanels);
          setDebouncedPanels(nextPanels);
          setLayoutRows(nextLayout);
          setIsCleanView(nextClean);
          setRefreshRateMs(nextRefresh);
          setGoalRank(nextGoal);
          setHudOpen(nextHudOpen);
          setSoundEnabled(nextSound);
          setFollowedNicks(nextFollowed);
          return;
        }

        // Primera vez del usuario: migrar automáticamente los filtros actuales de su laptop a BD
        remoteSyncReadyRef.current = true;
        const initialPayload = serializePrefs({
          panels: panelsRef.current,
          layoutRows,
          isCleanView,
          refreshRateMs,
          goalRank,
          hudOpen,
          soundEnabled,
          followedNicks,
        });
        const initialJson = JSON.stringify(initialPayload);
        void saveMyBoardPrefs(initialPayload)
          .then(() => {
            if (!cancelled) {
              lastSavedRemoteJsonRef.current = initialJson;
            }
          })
          .catch(() => null);
      })
      .catch(() => {
        // Mantener remoteSyncReadyRef=false ante error transitorio para no sobrescribir filtros de BD con defaults
      });

    return () => {
      cancelled = true;
    };
    // Solo recargar desde servidor al hidratar o cambiar de cuenta autenticada
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isHydrated, authUserId]);

  // Sincronizar cambios del tablero hacia BD con debounce (1.2s)
  useEffect(() => {
    if (!isHydrated || !authUserId || !remoteSyncReadyRef.current || typeof window === "undefined") {
      return;
    }
    const token = window.localStorage.getItem("p2p_token");
    if (!token) return;

    const payload: UserBoardPrefsPayload = {
      panels: panels.slice(0, MAX_P2P_PANELS).map((item) => ({
        id: item.id,
        tradeType: item.tradeType,
        asset: item.asset,
        fiat: item.fiat,
        bank: item.bank || "Todos",
        amountVes: item.amountVes ?? null,
        merchantOnly: Boolean(item.merchantOnly),
        hidePromoted: Boolean(item.hidePromoted),
        maxTimeMin: item.maxTimeMin ?? null,
        sortBy: item.sortBy,
        rows: item.rows,
        alertsEnabled: item.alertsEnabled !== false,
      })),
      layout_rows: layoutRows === 2 ? 2 : 1,
      is_clean_view: Boolean(isCleanView),
      refresh_rate_ms: refreshRateMs <= 0 ? 0 : 2000,
      goal_rank: goalRank,
      hud_open: Boolean(hudOpen),
      sound_enabled: Boolean(soundEnabled),
      followed_nicks: followedNicks,
    };
    const nextJson = JSON.stringify(payload);
    if (nextJson === lastSavedRemoteJsonRef.current) {
      return;
    }

    const timer = window.setTimeout(() => {
      void saveMyBoardPrefs(payload)
        .then(() => {
          lastSavedRemoteJsonRef.current = nextJson;
        })
        .catch(() => null);
    }, 1200);

    return () => window.clearTimeout(timer);
  }, [
    isHydrated,
    authUserId,
    panels,
    layoutRows,
    isCleanView,
    refreshRateMs,
    goalRank,
    hudOpen,
    soundEnabled,
    followedNicks,
  ]);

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
    if ((!isExpanded && !isCleanView) || typeof document === "undefined") return;
    const prevOverflow = document.body.style.overflow;
    if (isExpanded) {
      document.body.style.overflow = "hidden";
    }

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (isCleanView) {
          setIsCleanView(false);
        }
        if (isExpanded) {
          setIsExpanded(false);
          if (document.fullscreenElement && typeof document.exitFullscreen === "function") {
            void document.exitFullscreen().catch(() => null);
          }
          window.requestAnimationFrame(() => {
            expandBtnRef.current?.focus();
          });
        }
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      if (isExpanded) {
        document.body.style.overflow = prevOverflow;
      }
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [isExpanded, isCleanView]);

  const fetchAllPanels = useCallback(
    async (
      targetPanels: P2PWatchPanelConfig[],
      options?: { isBackground?: boolean; forceAbortPrevious?: boolean }
    ): Promise<{ ok: boolean; fallbackRatio: number }> => {
      if (!targetPanels.length) return { ok: true, fallbackRatio: 0 };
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
          toPanelQueryItems(targetPanels),
          { signal: controller.signal }
        );
        if (reqId !== latestReqRef.current) return { ok: true, fallbackRatio: 0 };

        const elapsed =
          (typeof performance !== "undefined" ? performance.now() : Date.now()) - t0;
        let fallbackCount = 0;
        for (const item of response.panels) {
          if (item.source === "error_fallback" || item.source === "stale_cache") {
            fallbackCount += 1;
          }
        }
        const fallbackRatio = response.panels.length > 0 ? fallbackCount / response.panels.length : 0;
        setResultsByPanelId((prev) =>
          mergePanelResults(prev, response.panels, panelsRef.current)
        );
        setLastLatencyMs(Math.max(1, Math.round(elapsed)));
        setLastWsSyncClock(formatLiveClockNow());
        setBoardError(null);
        return { ok: true, fallbackRatio };
      } catch (err: unknown) {
        if (isAbortLikeError(err, controller.signal)) {
          return { ok: true, fallbackRatio: 0 };
        }
        if (reqId !== latestReqRef.current) return { ok: false, fallbackRatio: 1 };
        const msg =
          err instanceof Error
            ? err.message
            : "No se pudo consultar el libro multipanel de Binance P2P.";
        if (!/HTTP\s*50[23]|Reconectando/i.test(msg)) {
          setBoardError(msg);
        }
        return { ok: false, fallbackRatio: 1 };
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

  // Canal WebSocket persistente (/ws/live) con ping de vida y reconexión automática
  useEffect(() => {
    if (!isHydrated || refreshRateMs <= 0 || typeof WebSocket === "undefined") {
      setWsConnected(false);
      if (wsRef.current) {
        wsRef.current.close();
        wsRef.current = null;
      }
      return;
    }

    let closedByEffect = false;
    let pingTimer: number | null = null;
    let reconnectTimer: number | null = null;
    const ws = new WebSocket(buildWebSocketLiveUrl());
    wsRef.current = ws;

    const sendSubscription = () => {
      if (ws.readyState !== WebSocket.OPEN) return;
      pendingWsSyncAtRef.current =
        typeof performance !== "undefined" ? performance.now() : Date.now();
      ws.send(
        JSON.stringify({
          action: "subscribe_panels",
          panels: toPanelQueryItems(debouncedPanelsRef.current),
        })
      );
    };

    ws.onopen = () => {
      if (closedByEffect) return;
      lastWsSignalAtRef.current = Date.now();
      setWsConnected(true);
      sendSubscription();
      pingTimer = window.setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ action: "ping" }));
        }
      }, 15000);
    };

    ws.onmessage = (evt) => {
      if (closedByEffect || typeof evt.data !== "string") return;
      try {
        const msg = JSON.parse(evt.data) as {
          type?: string;
          panels?: PanelOrderbookResult[];
        };
        if (msg?.type === "connected") {
          lastWsSignalAtRef.current = Date.now();
          return;
        }
        if (msg?.type === "pong") {
          return;
        }
        if (msg?.type === "panels_update" && Array.isArray(msg.panels)) {
          if (msg.panels.length > 0 || debouncedPanelsRef.current.length === 0) {
            lastWsSignalAtRef.current = Date.now();
          }
          const incomingPanels = msg.panels;
          if (pendingWsSyncAtRef.current !== null) {
            const nowMs =
              typeof performance !== "undefined" ? performance.now() : Date.now();
            setLastLatencyMs(Math.max(1, Math.round(nowMs - pendingWsSyncAtRef.current)));
            pendingWsSyncAtRef.current = null;
          }
          setLastWsSyncClock(formatLiveClockNow());
          setResultsByPanelId((prev) =>
            mergePanelResults(prev, incomingPanels, panelsRef.current)
          );
          setBoardError(null);
          setLoading(false);
          setRefreshing(false);
        }
      } catch {
        // Ignorar tramas no JSON
      }
    };

    ws.onerror = () => {
      if (!closedByEffect) {
        setWsConnected(false);
        try {
          ws.close();
        } catch {
          // Ignorar error cerrando socket fallido
        }
      }
    };

    ws.onclose = () => {
      if (pingTimer !== null) {
        window.clearInterval(pingTimer);
        pingTimer = null;
      }
      if (!closedByEffect) {
        setWsConnected(false);
        if (refreshRateMs > 0) {
          reconnectTimer = window.setTimeout(() => {
            setWsRetryNonce((n) => n + 1);
          }, 2500);
        }
      }
      if (wsRef.current === ws) wsRef.current = null;
    };

    return () => {
      closedByEffect = true;
      if (pingTimer !== null) window.clearInterval(pingTimer);
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      setWsConnected(false);
      ws.close();
      if (wsRef.current === ws) wsRef.current = null;
    };
  }, [isHydrated, refreshRateMs, wsRetryNonce]);

  // Watchdog anti-congelamiento: si WebSocket no entrega actualización ni pong en >5.5s, activa respaldo HTTP y reconecta si supera 11s
  useEffect(() => {
    if (!isHydrated || !wsConnected || refreshRateMs <= 0) return;
    const timer = window.setInterval(() => {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") {
        return;
      }
      const now = Date.now();
      const silenceMs = now - lastWsSignalAtRef.current;
      if (silenceMs >= WS_STALE_FALLBACK_MS && now - lastWatchdogFetchRef.current >= 2000) {
        lastWatchdogFetchRef.current = now;
        sendWsPanelSubscription(wsRef.current, debouncedPanelsRef.current, pendingWsSyncAtRef);
        void fetchAllPanels(debouncedPanelsRef.current, { isBackground: true });
      }
      if (silenceMs >= WS_HARD_RECONNECT_MS) {
        lastWsSignalAtRef.current = now;
        setWsRetryNonce((n) => n + 1);
      }
    }, 1500);
    return () => window.clearInterval(timer);
  }, [fetchAllPanels, isHydrated, refreshRateMs, wsConnected]);

  // Al volver de verificar precios en Binance (visibilitychange/focus/online), resincronizar de inmediato
  useEffect(() => {
    if (!isHydrated || refreshRateMs <= 0 || typeof window === "undefined") return;
    const syncImmediatelyOnReturn = () => {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") {
        return;
      }
      const now = Date.now();
      if (now - lastResumeSyncAtRef.current < 900) return;
      lastResumeSyncAtRef.current = now;
      lastWatchdogFetchRef.current = now;
      sendWsPanelSubscription(wsRef.current, debouncedPanelsRef.current, pendingWsSyncAtRef);
      void fetchAllPanels(debouncedPanelsRef.current, { isBackground: true });
    };
    const handleVisibility = () => {
      if (document.visibilityState === "visible") {
        syncImmediatelyOnReturn();
      }
    };
    document.addEventListener("visibilitychange", handleVisibility);
    window.addEventListener("focus", syncImmediatelyOnReturn);
    window.addEventListener("online", syncImmediatelyOnReturn);
    return () => {
      document.removeEventListener("visibilitychange", handleVisibility);
      window.removeEventListener("focus", syncImmediatelyOnReturn);
      window.removeEventListener("online", syncImmediatelyOnReturn);
    };
  }, [fetchAllPanels, isHydrated, refreshRateMs]);

  // Sincronizar cambios de filtros sobre el WebSocket abierto sin disparar POST HTTP ni spinner
  useEffect(() => {
    if (!isHydrated || !wsConnected || refreshRateMs <= 0) return;
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    pendingWsSyncAtRef.current =
      typeof performance !== "undefined" ? performance.now() : Date.now();
    ws.send(
      JSON.stringify({
        action: "subscribe_panels",
        panels: toPanelQueryItems(debouncedPanels),
      })
    );
  }, [debouncedPanels, externalRefreshKey, isHydrated, refreshRateMs, wsConnected]);

  // Carga inmediata y bucle secuencial no-solapado a tasa fija de 2s (respaldo automático si WS no está activo)
  useEffect(() => {
    if (!isHydrated) return;
    if (wsConnected && refreshRateMs > 0) return;
    const justPaused = wasLiveRef.current && refreshRateMs <= 0;
    wasLiveRef.current = refreshRateMs > 0;
    if (justPaused) {
      setLoading(false);
      setRefreshing(false);
      return;
    }

    let cancelled = false;
    let timerId: number | null = null;
    let consecutiveFailures = 0;

    async function runLoop(initial = false) {
      if (cancelled) return;
      const hidden =
        typeof document !== "undefined" && document.visibilityState === "hidden";

      let result = { ok: true, fallbackRatio: 0 };
      if (!hidden || initial) {
        result = await fetchAllPanels(debouncedPanels, {
          isBackground: !initial,
          forceAbortPrevious: initial,
        });
      }
      if (cancelled || refreshRateMs <= 0) return;

      const isDegraded = !result.ok || result.fallbackRatio >= 0.5;
      consecutiveFailures = isDegraded ? Math.min(4, consecutiveFailures + 1) : 0;
      const nextDelayMs = computeNextPollDelayMs({
        baseRefreshMs: DEFAULT_P2P_REFRESH_MS,
        consecutiveFailures,
        degradedRatio: result.fallbackRatio,
      });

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
  }, [debouncedPanels, externalRefreshKey, fetchAllPanels, isHydrated, refreshRateMs, wsConnected]);

  // Resolver mejores puntas activas dentro del mismo activo (aislando USDT vs USDC salvo cruce explícito con pin)
  const resolvedPair = useMemo(
    () =>
      resolveBoardAutoPair({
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
        dedupeBanksFn: dedupeCanonicalBanks,
      }),
    [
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
    ]
  );

  const hudState = useMemo(
    () =>
      buildPositioningHudState({
        panels,
        resultsByPanelId,
        merchantNick,
        targetRank: goalRank,
        ignorePromoted: false,
        stepVes: 0.01,
        perspective,
        merchantTier,
        capitalCrypto: amountUsdt,
        maxSecondaryVisible: 2,
      }),
    [
      panels,
      resultsByPanelId,
      merchantNick,
      goalRank,
      perspective,
      merchantTier,
      amountUsdt,
    ]
  );

  const ownNicks = useMemo(
    () => parseMerchantNickList(merchantNick),
    [merchantNick]
  );
  const ownNickSet = useMemo(
    () => new Set(ownNicks.map((n) => n.toLowerCase())),
    [ownNicks]
  );
  const followedNickSet = useMemo(
    () => new Set(followedNicks.map((n) => n.toLowerCase())),
    [followedNicks]
  );
  const cleanMerchantNick = ownNicks.length > 0 ? ownNicks[0].toLowerCase() : "";

  useEffect(() => {
    if (!hydratedRef.current || typeof window === "undefined") return;
    try {
      window.localStorage.setItem(P2P_POSITIONING_SOUND_KEY, soundEnabled ? "1" : "0");
    } catch {
      // Ignorar si almacenamiento local está restringido
    }
  }, [soundEnabled]);

  useEffect(() => {
    if (!isHydrated || !canUsePositioningAlerts || ownNickSet.size === 0) return;
    const decision = evaluateCriticalAlertSound({
      primaryAlert: hudState.primaryAlert,
      soundEnabled,
      isPaused: refreshRateMs <= 0,
      nowMs: Date.now(),
      lastPlayedAtMs: lastSoundAtRef.current,
      lastSignature: lastSoundSigRef.current,
    });
    if (decision.shouldPlay && decision.severity) {
      lastSoundAtRef.current = Date.now();
      lastSoundSigRef.current = decision.signature;
      playCriticalAlertTone(decision.severity);
    }
  }, [isHydrated, canUsePositioningAlerts, ownNickSet.size, hudState.primaryAlert, soundEnabled, refreshRateMs]);
  const hasExplicitWatchFilter = useMemo(
    () => panels.some((p) => Boolean(p.alertsEnabled)),
    [panels]
  );

  const gridStyle = useMemo(
    () => computeAutoPanelGridStyle(panels.length, layoutRows),
    [panels.length, layoutRows]
  );

  useEffect(() => {
    if (layoutRows === 2 && desktopScrollerRef.current) {
      desktopScrollerRef.current.scrollLeft = 0;
    }
  }, [layoutRows]);

  function handleToggleFollowMerchant(rawNick: string) {
    const clean = rawNick.replace(/\s+/g, " ").trim().slice(0, 80);
    if (!clean) return;
    const key = clean.toLowerCase();
    setFollowedNicks((prev) => {
      const exists = prev.some((n) => n.toLowerCase() === key);
      if (exists) {
        return prev.filter((n) => n.toLowerCase() !== key);
      }
      return sanitizeFollowedMerchants([...prev, clean]);
    });
  }

  function focusPanelFromHud(panelId: string, panelIndex: number) {
    if (panelIndex >= 0 && panelIndex < panelsRef.current.length) {
      setActiveMobilePanelIdx(panelIndex);
    }
    setHighlightedPanelId(panelId);
    if (highlightTimerRef.current !== null && typeof window !== "undefined") {
      window.clearTimeout(highlightTimerRef.current);
    }
    if (typeof window !== "undefined") {
      highlightTimerRef.current = window.setTimeout(() => {
        setHighlightedPanelId((cur) => (cur === panelId ? null : cur));
      }, 2400);
      window.requestAnimationFrame(() => {
        const el = panelElementRefs.current[panelId];
        if (el && typeof el.scrollIntoView === "function") {
          el.scrollIntoView({ behavior: "smooth", block: "nearest", inline: "center" });
        }
      });
    }
  }

  function handleAddPanel() {
    setPanels((prev) => {
      const next = addP2PPanel(prev);
      setActiveMobilePanelIdx(next.length - 1);
      return next;
    });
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

  function handleToggleCardBanks(cardKey: string) {
    setExpandedBankCards((prev) => ({
      ...prev,
      [cardKey]: !prev[cardKey],
    }));
  }

  function handleTogglePinAd(
    leg: "BUY" | "SELL",
    ad: OrderbookAd,
    fallbackPanelBank: string,
    asset: string
  ) {
    const cleanBank =
      orderPanelBanks(dedupeCanonicalBanks(ad.banks), fallbackPanelBank).primaryBank ||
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

  function renderSinglePanel(panel: P2PWatchPanelConfig, panelIndex: number) {
    const panelTag = `P${panelIndex + 1}`;
    const panelDesc = `${panelTag} ${panel.bank === "Todos" ? "Todos pagos" : panel.bank} (${
      panel.tradeType === "BUY" ? "Comprar" : "Vender"
    })`;
    const rawPanelResult = resultsByPanelId[panel.id];
    const hasMatchingResult = Boolean(
      rawPanelResult &&
        rawPanelResult.asset === panel.asset &&
        rawPanelResult.trade_type === panel.tradeType
    );
    const displayResult = hasMatchingResult ? rawPanelResult : undefined;
    const isStalePanel = displayResult?.source === "stale_cache";
    const isPanelWatched = Boolean(panel.alertsEnabled);
    const isPanelMutedByWatch = hasExplicitWatchFilter && !isPanelWatched;
    const isPanelHighlighted = highlightedPanelId === panel.id;
    const ads = displayResult?.ads ?? [];
    const panelPos = hudState.byPanelId[panel.id];
    const actionDesc = resolvePanelActionDescriptor(panel.tradeType, perspective);
    const draftValue =
      amountDrafts[panel.id] !== undefined
        ? amountDrafts[panel.id]
        : panel.amountVes !== null
        ? String(panel.amountVes)
        : "";

    const isRoseTone = actionDesc.tone === "rose";
    const isTwoRow = layoutRows === 2;
    const minAvailableTime = displayResult?.min_available_time_min ?? null;

    const myRankPillEl = ownNickSet.size > 0 && panelPos ? (
      panelPos.myRank !== null ? (
        <button
          type="button"
          onClick={() => {
            const panelEl = panelElementRefs.current[panel.id];
            const ownCard = panelEl?.querySelector('[data-own-card="true"]');
            if (ownCard && typeof ownCard.scrollIntoView === "function") {
              ownCard.scrollIntoView({ behavior: "smooth", block: "nearest" });
            }
          }}
          title={
            canUsePositioningAlerts
              ? `${panelPos.actionHint} (clic para ir a tu anuncio)`
              : `Tu anuncio está en posición #${panelPos.myRank} (clic para desplazarte hacia él)`
          }
          className={`px-1 py-0.5 rounded text-[9px] font-mono font-bold tabular-nums shrink-0 cursor-pointer hover:brightness-110 ${
            !canUsePositioningAlerts
              ? "bg-cyan-400 text-black"
              : panelPos.kind === "MARGIN_ALERT"
              ? "bg-rose-600 text-white"
              : panelPos.kind === "OUTRANKED" || panelPos.kind === "TIE_OUTRANKED"
              ? "bg-amber-500 text-black"
              : "bg-cyan-400 text-black"
          }`}
        >
          Tú:#{panelPos.myRank}
        </button>
      ) : (
        <span
          title="Ninguno de tus nicks aparece en el Top 20 de este filtro"
          className="px-1 py-0.5 rounded bg-[#111722] border border-[#2d384c] text-[9px] font-mono text-slate-400 shrink-0"
        >
          --
        </span>
      )
    ) : null;

    const sideTabsEl = (
      <div
        role="group"
        aria-label={`Lado Binance ${panelDesc}`}
        className="inline-flex rounded-lg bg-[#0d121a] border border-[#2d384c] p-0.5 shrink-0"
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
          className={`px-1.5 py-0.5 rounded-md text-[10.5px] font-semibold transition-colors cursor-pointer ${
            panel.tradeType === "BUY"
              ? "bg-emerald-500 text-black font-bold"
              : "text-slate-300 hover:text-white"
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
          className={`px-1.5 py-0.5 rounded-md text-[10.5px] font-semibold transition-colors cursor-pointer ${
            panel.tradeType === "SELL"
              ? "bg-rose-500 text-white font-bold"
              : "text-slate-300 hover:text-white"
          }`}
        >
          Vender
        </button>
      </div>
    );

    const copyCloseEl = (
      <div className="flex items-center gap-0.5 shrink-0">
        {canUsePositioningAlerts && (
          <button
            type="button"
            aria-pressed={isPanelWatched}
            onClick={() => setPanels((prev) => togglePanelAlerts(prev, panel.id))}
            aria-label={`Alertas HUD para ${panelDesc}`}
            title={
              isPanelWatched
                ? "Alertas activas solo en este/estos panel(es) fijados (clic para soltar)"
                : isPanelMutedByWatch
                ? "Silenciado (tienes otros paneles fijados). Clic para incluir este panel"
                : "Fijar alertas HUD en este panel (silencia los demás automáticamente)"
            }
            className={`p-0.5 rounded bg-[#111722] border transition-colors cursor-pointer ${
              isPanelWatched
                ? "!bg-amber-500 border-amber-400 text-slate-950 font-bold"
                : isPanelMutedByWatch
                ? "border-[#263042] text-slate-500 opacity-65 hover:opacity-100 hover:text-white"
                : "border-[#2c3648] text-slate-300 hover:text-amber-300 hover:bg-[#1e2738]"
            }`}
          >
            <span className="material-symbols-outlined text-[12px]" aria-hidden="true">
              {isPanelMutedByWatch ? "notifications_off" : "notifications_active"}
            </span>
          </button>
        )}
        <button
          type="button"
          onClick={() => setPanels((prev) => duplicateP2PPanel(prev, panel.id))}
          disabled={panels.length >= MAX_P2P_PANELS}
          aria-label={`Duplicar ${panelDesc}`}
          title="Duplicar este panel"
          className="p-0.5 rounded bg-[#111722] border border-[#2c3648] text-slate-300 hover:text-white hover:bg-[#1e2738] disabled:opacity-40 transition-colors cursor-pointer"
        >
          <span
            className="material-symbols-outlined text-[12px]"
            aria-hidden="true"
          >
            content_copy
          </span>
        </button>
        <button
          type="button"
          onClick={() => setPanels((prev) => removeP2PPanel(prev, panel.id))}
          disabled={panels.length <= 1}
          aria-label={`Cerrar ${panelDesc}`}
          title="Quitar panel"
          className="p-0.5 rounded bg-[#111722] border border-[#2c3648] text-slate-300 hover:text-white hover:bg-rose-600 hover:border-rose-500 disabled:opacity-30 transition-colors cursor-pointer"
        >
          <span
            className="material-symbols-outlined text-[12px]"
            aria-hidden="true"
          >
            close
          </span>
        </button>
      </div>
    );

    const assetSelectEl = (
      <>
        <label htmlFor={`p2p-asset-${panel.id}`} className="sr-only">
          Criptoactivo {panelDesc}
        </label>
        <div className="flex items-center gap-1 w-full">
          <CryptoIcon asset={panel.asset} size={14} />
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
            className="flex-1 min-w-0 px-1.5 py-1 rounded-lg bg-[#0d121a] border border-[#2d384c] focus:border-primary-container focus:outline-none text-[11px] font-mono font-bold text-white cursor-pointer"
          >
            <option value="USDT">USDT</option>
            <option value="USDC">USDC</option>
          </select>
        </div>
      </>
    );

    const amountInputEl = (
      <div className="relative w-full">
        <label htmlFor={`p2p-amount-${panel.id}`} className="sr-only">
          Importe en bolívares {panelDesc}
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
          className="w-full pl-2 pr-8 py-1 rounded-lg bg-[#0d121a] border border-[#2d384c] focus:border-primary-container focus:outline-none text-[11px] font-mono text-white placeholder:text-slate-500 tabular-nums"
        />
        <span className="absolute right-2 top-1/2 -translate-y-1/2 text-[9px] font-mono text-slate-400 pointer-events-none">
          VES
        </span>
      </div>
    );

    const bankSelectEl = (
      <div className="flex items-center gap-1 min-w-0 flex-1">
        {panel.bank !== "Todos" && (
          <span className="shrink-0">
            <BankLogo bankName={panel.bank} size={14} />
          </span>
        )}
        <label htmlFor={`p2p-bank-${panel.id}`} className="sr-only">
          Método de pago {panelDesc}
        </label>
        <select
          id={`p2p-bank-${panel.id}`}
          value={panel.bank}
          onChange={(e) =>
            setPanels((prev) =>
              updateP2PPanel(prev, panel.id, { bank: e.target.value })
            )
          }
          className="flex-1 min-w-0 px-1.5 py-1 rounded-lg bg-[#0d121a] border border-[#2d384c] focus:border-primary-container focus:outline-none text-[11px] font-medium text-slate-100 cursor-pointer truncate"
        >
          {P2P_PANEL_BANK_OPTIONS.map((bankOpt) => (
            <option key={bankOpt} value={bankOpt}>
              {bankOpt === "Todos" ? "Todos pagos" : bankOpt}
            </option>
          ))}
        </select>
      </div>
    );

    const timeSelectEl = (
      <>
        <label htmlFor={`p2p-time-${panel.id}`} className="sr-only">
          Tiempo máximo de pago o liberación {panelDesc}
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
          className={`w-full px-1.5 py-1 rounded-lg border focus:outline-none text-[10px] font-mono tabular-nums cursor-pointer [color-scheme:dark] ${
            panel.maxTimeMin !== null
              ? "bg-amber-500 border-amber-400 text-slate-950 font-bold"
              : "bg-[#0d121a] border-[#2d384c] text-slate-200 focus:border-primary-container"
          }`}
        >
          <option value="">Tiempo</option>
          {P2P_TIME_LIMIT_OPTIONS.map((mins) => (
            <option key={mins} value={String(mins)}>
              ≤ {mins} min
            </option>
          ))}
        </select>
      </>
    );

    const sortSelectEl = (
      <>
        <label htmlFor={`p2p-sort-${panel.id}`} className="sr-only">
          Ordenar anuncios {panelDesc}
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
          className="w-full px-1.5 py-0.5 rounded bg-[#0d121a] border border-[#2d384c] text-[10px] font-mono text-slate-200 focus:border-primary-container focus:outline-none cursor-pointer"
        >
          <option value="PRICE">Precio</option>
          <option value="ORDERS">Órdenes</option>
          <option value="COMPLETION">% Compl.</option>
        </select>
      </>
    );

    const verifBtnEl = (
      <button
        type="button"
        aria-pressed={panel.merchantOnly}
        aria-label={`Filtrar solo comerciantes verificados en ${panelDesc}`}
        title="Solo comerciantes verificados (escudo dorado)"
        onClick={() =>
          setPanels((prev) =>
            updateP2PPanel(prev, panel.id, {
              merchantOnly: !panel.merchantOnly,
            })
          )
        }
        className={`p-1 rounded border text-[10px] font-mono inline-flex items-center justify-center transition-colors cursor-pointer shrink-0 ${
          panel.merchantOnly
            ? "bg-amber-500 border-amber-400 text-slate-950 font-bold"
            : "bg-[#111722] border-[#2d384c] text-slate-300 hover:text-white hover:border-[#435370]"
        }`}
      >
        <span
          className={`material-symbols-outlined text-[13px] ${
            panel.merchantOnly ? "text-slate-950" : "text-amber-400"
          }`}
          aria-hidden="true"
        >
          verified
        </span>
        <span className="sr-only">Verificados</span>
      </button>
    );

    const noPromoBtnEl = (
      <button
        type="button"
        aria-pressed={panel.hidePromoted}
        aria-label={`Ocultar anuncios promocionados en ${panelDesc}`}
        title="Ocultar anuncios promocionados (Promoted Ad)"
        onClick={() =>
          setPanels((prev) =>
            updateP2PPanel(prev, panel.id, {
              hidePromoted: !panel.hidePromoted,
            })
          )
        }
        className={`px-1.5 py-0.5 rounded border text-[9.5px] font-mono transition-colors cursor-pointer shrink-0 ${
          panel.hidePromoted
            ? "bg-sky-600 border-sky-500 text-white font-bold"
            : "bg-[#111722] border-[#2d384c] text-slate-300 hover:text-white hover:border-[#435370]"
        }`}
      >
        Sin promo
      </button>
    );

    const panelTagBadgeEl = (
      <span
        className={`px-1 py-0.5 rounded text-[9px] font-mono font-bold tabular-nums shrink-0 ${
          isPanelHighlighted
            ? "bg-cyan-400 text-black"
            : isPanelWatched
            ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
            : "bg-[#111722] text-slate-400 border border-[#263042]"
        }`}
        title={panelDesc}
      >
        {panelTag}
      </span>
    );

    const staleBadgeEl = isStalePanel ? (
      <span
        className="px-1 py-0.5 rounded bg-amber-500/20 border border-amber-500/40 text-amber-300 inline-flex items-center shrink-0"
        title="Respaldo reciente en caché mientras Binance recupera señal fresca"
      >
        <span className="material-symbols-outlined text-[11px]" aria-hidden="true">
          cached
        </span>
        <span className="sr-only">Caché</span>
      </span>
    ) : null;

    return (
      <div
        key={panel.id}
        data-panel-id={panel.id}
        ref={(el) => {
          panelElementRefs.current[panel.id] = el;
        }}
        className={`p2p-panel-container rounded-xl bg-[#0e131c] border-2 ${
          isPanelHighlighted
            ? "border-cyan-400 ring-2 ring-cyan-400/50"
            : "border-[#313e54]"
        } border-t-[3px] ${
          panel.tradeType === "BUY"
            ? "border-t-emerald-500"
            : "border-t-rose-500"
        } flex flex-col overflow-hidden transition-[border-color,box-shadow] duration-200 ${
          isExpanded ? "h-full min-h-0" : ""
        }`}
      >
        {isCleanView ? (
          <div className="px-2 py-1.5 bg-[#171f2e] border-b-2 border-[#313e54] flex items-center justify-between gap-1 shrink-0">
            <div className="flex items-center gap-1 min-w-0 flex-1">
              {panelTagBadgeEl}
              <span
                className={`px-1 py-0.5 rounded text-[9.5px] font-bold shrink-0 ${
                  panel.tradeType === "BUY"
                    ? "bg-emerald-500 text-black"
                    : "bg-rose-500 text-white"
                }`}
              >
                {panel.tradeType === "BUY" ? "Comprar" : "Vender"}
              </span>
              {panel.bank !== "Todos" && (
                <span className="shrink-0">
                  <BankLogo bankName={panel.bank} size={13} />
                </span>
              )}
              <span className="text-[10.5px] font-medium text-slate-100 truncate min-w-0">
                {panel.bank === "Todos" ? "Todos" : panel.bank}
              </span>
              {panel.maxTimeMin !== null && (
                <span className="text-[9.5px] font-mono text-amber-400 font-bold shrink-0">
                  ≤{panel.maxTimeMin}m
                </span>
              )}
            </div>
            <div className="flex items-center gap-1 shrink-0">
              {staleBadgeEl}
              {myRankPillEl}
              <span className="text-[10.5px] font-mono font-bold text-white tabular-nums">
                {displayResult && displayResult.best_price > 0
                  ? `Bs. ${formatP2PRate(displayResult.best_price)}`
                  : "—"}
              </span>
            </div>
          </div>
        ) : isTwoRow ? (
          /* Cabecera compacta sin colisiones para 2 filas (228px-303px) */
          <div className="p-2 bg-[#171f2e] border-b-2 border-[#313e54] space-y-1.5 shrink-0">
            <div className="flex items-center justify-between gap-1 min-w-0">
              <div className="flex items-center gap-1 min-w-0">
                {panelTagBadgeEl}
                {sideTabsEl}
              </div>
              {copyCloseEl}
            </div>

            <div className="grid grid-cols-12 gap-1 items-center">
              <div className="col-span-5">{assetSelectEl}</div>
              <div className="col-span-7">{amountInputEl}</div>
            </div>

            <div className="grid grid-cols-12 gap-1 items-center">
              <div className="col-span-7 flex items-center min-w-0">{bankSelectEl}</div>
              <div className="col-span-5">{timeSelectEl}</div>
            </div>

            <div className="flex items-center justify-between gap-1">
              <div className="min-w-0 flex-1">{sortSelectEl}</div>
              <div className="flex items-center gap-1 shrink-0">
                {verifBtnEl}
                {noPromoBtnEl}
              </div>
            </div>

            <div className="pt-1 border-t border-[#283449] flex flex-col gap-0.5 text-[10px] font-mono tabular-nums">
              <div className="flex items-center justify-between gap-1 min-w-0">
                <span className="font-semibold text-slate-300 truncate min-w-0">
                  {actionDesc.badgeLabel}
                </span>
                <span className="text-white font-bold shrink-0">
                  {displayResult && displayResult.best_price > 0
                    ? `Bs. ${formatP2PRate(displayResult.best_price)}`
                    : "—"}
                </span>
              </div>
              <div className="flex items-center justify-between gap-1 text-slate-300 min-w-0">
                <div className="flex items-center gap-1 min-w-0 truncate">
                  {myRankPillEl}
                  {staleBadgeEl}
                  <span className="truncate">
                    {displayResult
                      ? `${displayResult.visible_liquidity_crypto.toLocaleString("es-VE", {
                          maximumFractionDigits: 0,
                        })} ${displayResult.asset || panel.asset}`
                      : "—"}
                  </span>
                </div>
                <span className="shrink-0">
                  {displayResult
                    ? `${displayResult.verified_count}V/${displayResult.unverified_count}NV`
                    : "..."}
                </span>
              </div>
            </div>
          </div>
        ) : (
          /* Cabecera estándar en 1 fila continua (sin solapamiento entre Comprar/Vender y botones) */
          <div className="p-2 bg-[#171f2e] border-b-2 border-[#313e54] space-y-1.5 shrink-0">
            <div className="flex items-center justify-between gap-1 min-w-0">
              <div className="flex items-center gap-1 min-w-0">
                {panelTagBadgeEl}
                {sideTabsEl}
              </div>
              {copyCloseEl}
            </div>

            <div className="grid grid-cols-12 gap-1.5">
              <div className="col-span-5">{assetSelectEl}</div>
              <div className="col-span-7">{amountInputEl}</div>
            </div>

            <div className="grid grid-cols-12 gap-1.5 items-center">
              <div className="col-span-7 flex items-center min-w-0">
                {bankSelectEl}
              </div>
              <div className="col-span-5">{timeSelectEl}</div>
            </div>

            <div className="flex items-center justify-between gap-1">
              <div className="min-w-0 flex-1">{sortSelectEl}</div>
              <div className="flex items-center gap-1 shrink-0">
                {verifBtnEl}
                {noPromoBtnEl}
              </div>
            </div>

            <div className="pt-1.5 border-t border-[#283449] flex flex-col gap-1 text-[10px] font-mono tabular-nums">
              <div className="flex items-center justify-between gap-1 min-w-0">
                <span className="font-semibold text-slate-300 truncate min-w-0">
                  {actionDesc.badgeLabel}
                </span>
                <span className="text-white font-bold shrink-0">
                  {displayResult && displayResult.best_price > 0
                    ? `Bs. ${formatP2PRate(displayResult.best_price)}`
                    : "—"}
                </span>
              </div>
              <div className="flex items-center justify-between gap-1 text-slate-300 min-w-0">
                <div className="flex items-center gap-1 min-w-0 truncate" title="Liquidez disponible visible en este panel">
                  {myRankPillEl}
                  {staleBadgeEl}
                  <span className="truncate">
                    {ownNickSet.size === 0 && !isStalePanel ? "Liq: " : ""}
                    <strong className="text-white">
                      {displayResult
                        ? `${displayResult.visible_liquidity_crypto.toLocaleString("es-VE", {
                            maximumFractionDigits: 0,
                          })} ${displayResult.asset || panel.asset}`
                        : "—"}
                    </strong>
                  </span>
                </div>
                <span className="shrink-0" title="Comerciantes verificados (V) vs no verificados (NV) y total de anuncios">
                  {displayResult
                    ? `${displayResult.verified_count}V/${displayResult.unverified_count}NV · ${displayResult.total_ads.toLocaleString("es-VE")} an.`
                    : "..."}
                </span>
              </div>
            </div>
          </div>
        )}

        {/* Lista de tarjetas independientes contenidas por anuncio */}
        {!displayResult ? (
          <div className="p-6 text-center text-xs font-mono text-slate-400">
            {refreshRateMs <= 0 && !loading
              ? `Panel en pausa (${panel.asset}). Pulsa Reanudar o Actualizar.`
              : `Consultando ${panel.asset} en Binance P2P...`}
          </div>
        ) : ads.length === 0 ? (
          <div className="p-4 text-center text-xs font-mono text-slate-400 space-y-2">
            <div>
              {displayResult?.source === "error_fallback"
                ? "Binance P2P no respondió temporalmente para este panel."
                : panel.maxTimeMin !== null && minAvailableTime !== null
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
            className={`p2p-panel-list list-none m-0 ${
              isTwoRow ? "p-1.5 space-y-1.5" : "p-2 space-y-2"
            } ${
              isExpanded
                ? "flex-1 min-h-0"
                : layoutRows === 2
                ? "max-h-[360px]"
                : isCleanView
                ? "max-h-[620px]"
                : "max-h-[500px]"
            }`}
          >
            {ads.map((ad, adIdx) => {
              const isPromo = Boolean(ad.is_promoted);
              const canonicalBanks = dedupeCanonicalBanks(ad.banks);
              const { primaryBank, extraBanks } = orderPanelBanks(
                canonicalBanks,
                panel.bank
              );
              const cardBankKey = `${panel.id}-${ad.adv_no}`;
              const isBanksExpanded = Boolean(expandedBankCards[cardBankKey]);
              const primaryAdBank =
                primaryBank ||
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
                asset: ad.asset || panel.asset,
              });

              const lowerNick = ad.nick_name.trim().toLowerCase();
              const isMine = ownNickSet.has(lowerNick);
              const isFollowed = !isMine && followedNickSet.has(lowerNick);
              const isPinned =
                actionDesc.leg === "BUY"
                  ? pinnedBuy?.advNo === ad.adv_no
                  : pinnedSell?.advNo === ad.adv_no;

              const timeDisplayMin =
                ad.effective_time_min ?? ad.pay_time_limit_min ?? null;
              const formattedPrice = formatP2PRate(ad.price);
              const tier =
                ad.is_merchant &&
                (ad.merchant_tier === "BRONZE" ||
                  ad.merchant_tier === "SILVER" ||
                  ad.merchant_tier === "GOLD")
                  ? ad.merchant_tier
                  : null;
              const nickInitial = (ad.nick_name.trim()[0] || "C").toUpperCase();
              const isDenseGridCard = isTwoRow && (isExpanded || isCleanView);

              const actionControls = (
                <div className="flex items-center justify-end gap-1 shrink-0">
                  {!isMine && (
                    <button
                      type="button"
                      aria-pressed={isFollowed}
                      aria-label={
                        isFollowed
                          ? `Dejar de seguir visualmente a ${ad.nick_name}`
                          : `Seguir visualmente a ${ad.nick_name} en el tablero`
                      }
                      title={
                        isFollowed
                          ? "Comerciante fijado visualmente (clic para soltar)"
                          : "Seguir visualmente a este comerciante (sin alertas)"
                      }
                      onClick={() => handleToggleFollowMerchant(ad.nick_name)}
                      className={`p-1 rounded border text-[10px] transition-colors cursor-pointer shrink-0 ${
                        isFollowed
                          ? "bg-violet-500 text-white border-violet-400"
                          : "bg-[#141a24] border-[#313e54] text-slate-300 hover:text-violet-300 hover:border-violet-400/60"
                      }`}
                    >
                      <span
                        className="material-symbols-outlined text-[12px]"
                        aria-hidden="true"
                      >
                        {isFollowed ? "visibility" : "person_add"}
                      </span>
                    </button>
                  )}

                  <button
                    type="button"
                    aria-pressed={isPinned}
                    aria-label={`Anclar tasa de ${ad.nick_name} Bs. ${formattedPrice} en comparador`}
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
                        ? "bg-amber-500 text-slate-950 border-amber-400"
                        : "bg-[#141a24] border-[#313e54] text-slate-300 hover:text-white hover:border-[#495b7a]"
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
                    className={`inline-flex items-center justify-center px-2 py-0.5 rounded-md border text-[10px] font-mono font-bold whitespace-nowrap shrink-0 transition-colors ${
                      isRoseTone
                        ? "bg-rose-600 border-rose-500 hover:bg-rose-500 text-white"
                        : "bg-emerald-500 border-emerald-400 hover:bg-emerald-400 text-black"
                    }`}
                  >
                    {actionDesc.buttonLabel}
                  </Link>
                </div>
              );

              const bankBadgeControls = (
                <div className="border-l-2 border-primary/60 pl-1.5 flex items-center gap-1 min-w-0">
                  {primaryBank ? (
                    <span
                      title={primaryBank}
                      className="px-1.5 py-0.5 rounded bg-surface-container-high text-[10px] font-mono text-slate-200 inline-flex items-center gap-1 min-w-0 max-w-full"
                    >
                      <BankLogo bankName={primaryBank} size={12} />
                      <span className="truncate whitespace-nowrap">
                        {primaryBank}
                      </span>
                    </span>
                  ) : (
                    <span className="text-[10px] font-mono text-slate-500 whitespace-nowrap truncate">
                      {primaryAdBank}
                    </span>
                  )}

                  {extraBanks.length > 0 && (
                    <button
                      type="button"
                      aria-expanded={isBanksExpanded}
                      aria-label={
                        isBanksExpanded
                          ? `Ocultar métodos adicionales de ${ad.nick_name}`
                          : `Ver ${extraBanks.length} métodos adicionales de ${ad.nick_name}`
                      }
                      onClick={() => handleToggleCardBanks(cardBankKey)}
                      className="px-1 py-0.5 rounded bg-[#141a24] border border-[#37455e] hover:bg-[#222c3d] text-[9.5px] font-mono text-slate-100 whitespace-nowrap shrink-0 cursor-pointer transition-colors"
                    >
                      {isBanksExpanded ? "Ocultar" : `+${extraBanks.length}`}
                    </button>
                  )}
                </div>
              );

              return (
                <li
                  key={`${panel.id}-${ad.adv_no}-${adIdx}`}
                  data-own-card={isMine ? "true" : undefined}
                  className={`p2p-ad-card text-xs ${
                    isDenseGridCard
                      ? "p2p-ad-card-compact !py-1.5 !px-2 space-y-1"
                      : isTwoRow
                      ? "p2p-ad-card-compact space-y-1"
                      : "space-y-1.5"
                  } ${
                    isMine
                      ? "!border-cyan-400 !bg-cyan-950/35 ring-1 ring-cyan-400/50"
                      : isFollowed
                      ? "!border-violet-400 !bg-violet-950/35 ring-1 ring-violet-400/50"
                      : isPromo
                      ? "!border-amber-500 !bg-[#231d12]"
                      : isPinned
                      ? "!border-amber-400 !bg-[#221c12]"
                      : ""
                  }`}
                >
                  {(isPromo || isMine || isFollowed) && (
                    <div className="flex items-center justify-between gap-1 flex-wrap">
                      {isMine && (
                        <span className="px-1.5 py-0.2 rounded bg-cyan-400 text-[9px] font-mono font-bold uppercase tracking-wider text-black">
                          {panelPos?.myRank ? `TÚ · #${panelPos.myRank}` : "TÚ"}
                        </span>
                      )}
                      {isFollowed && (
                        <span className="px-1.5 py-0.2 rounded bg-violet-500 text-[9px] font-mono font-bold uppercase tracking-wider text-white">
                          Seguido · #{adIdx + 1}
                        </span>
                      )}
                      {isPromo && (
                        <span className="px-1.5 py-0.2 rounded bg-amber-500 border border-amber-400 text-[9px] font-mono font-bold uppercase tracking-wider text-slate-950">
                          Anuncio promocionado
                        </span>
                      )}
                    </div>
                  )}

                  {isDenseGridCard ? (
                    <>
                      {/* Fila 1 compacta: Avatar + Nick + Métricas a la izquierda | Precio dominante a la derecha */}
                      <div className="flex items-start justify-between gap-2 min-w-0">
                        <div className="min-w-0 flex-1 space-y-0.5">
                          <div className="flex items-center gap-1 min-w-0">
                            <span
                              className="w-4 h-4 rounded-full bg-surface-container-high border border-[#2c3648] text-[9px] font-bold text-slate-200 flex items-center justify-center shrink-0"
                              aria-hidden="true"
                            >
                              {nickInitial}
                            </span>
                            <span
                              className="font-semibold text-white truncate text-[11.5px]"
                              title={ad.nick_name}
                            >
                              {ad.nick_name}
                            </span>
                            {tier && (
                              <span
                                className="inline-flex items-center shrink-0"
                                title={`Nivel ${
                                  tier === "GOLD"
                                    ? "Oro"
                                    : tier === "SILVER"
                                    ? "Plata"
                                    : "Bronce"
                                } Binance P2P`}
                              >
                                <BinanceTierBadge tier={tier} size={13} />
                              </span>
                            )}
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
                                  className="material-symbols-outlined text-[13px] text-amber-400"
                                  aria-hidden="true"
                                >
                                  verified
                                </span>
                                {ad.is_pro_merchant && (
                                  <span className="px-1 rounded bg-amber-500 text-[8.5px] font-mono font-bold text-slate-950">
                                    PRO
                                  </span>
                                )}
                              </span>
                            ) : (
                              <span
                                className="px-1 rounded bg-[#242c3b] border border-[#3a4760] text-[8.5px] font-mono text-slate-200 shrink-0"
                                title="Anunciante no verificado"
                              >
                                No verif.
                              </span>
                            )}
                          </div>
                          <div className="text-[9.5px] font-mono text-slate-400 tabular-nums flex items-center gap-1 truncate">
                            <span>
                              {ad.month_orders.toLocaleString("es-VE")} órds • {ad.finish_rate_pct}%
                            </span>
                            {timeDisplayMin !== null && (
                              <span className="text-slate-300">• {timeDisplayMin}m</span>
                            )}
                          </div>
                        </div>

                        <div className="text-[14px] font-mono font-bold text-white tabular-nums whitespace-nowrap shrink-0 leading-tight">
                          Bs. {formattedPrice}
                        </div>
                      </div>

                      {/* Fila 2 compacta: Disp + Límite a la izquierda | Banco + Botones a la derecha */}
                      <div className="pt-1 border-t border-[#1e2430]/80 space-y-1">
                        <div className="flex items-center justify-between gap-1.5 min-w-0">
                          <div className="min-w-0 flex-1 text-[9.5px] font-mono text-slate-400 tabular-nums leading-tight space-y-0.5">
                            <div className="flex items-center gap-1 truncate">
                              <CryptoIcon asset={ad.asset || panel.asset} size={10} />
                              <strong className="text-slate-200 font-semibold">
                                {ad.surplus_usdt.toFixed(2)} {ad.asset || panel.asset}
                              </strong>
                            </div>
                            <div className="truncate text-slate-300">
                              Lím:{" "}
                              {ad.min_ves.toLocaleString("es-VE", { maximumFractionDigits: 0 })}–
                              {ad.max_ves.toLocaleString("es-VE", { maximumFractionDigits: 0 })}
                            </div>
                          </div>

                          <div className="flex items-center gap-1 shrink-0 min-w-0 max-w-[58%]">
                            {bankBadgeControls}
                            {actionControls}
                          </div>
                        </div>

                        {isBanksExpanded && extraBanks.length > 0 && (
                          <div className="flex items-center gap-1 flex-wrap pt-0.5 pl-1.5 border-l-2 border-primary/40">
                            {extraBanks.map((bankName) => (
                              <span
                                key={`${cardBankKey}-${bankName}`}
                                title={bankName}
                                className="px-1.5 py-0.5 rounded bg-surface-container-high/80 text-[10px] font-mono text-slate-300 inline-flex items-center gap-1 whitespace-nowrap"
                              >
                                <BankLogo bankName={bankName} size={11} />
                                <span>{bankName}</span>
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    </>
                  ) : (
                    <>
                      {/* 1. Nombre del comerciante + Medalla Bronce/Plata/Oro + Verificado/PRO (estilo Binance) */}
                      <div className="flex items-center justify-between gap-1.5 min-w-0">
                        <div className="flex items-center gap-1.5 min-w-0 flex-1">
                          <span
                            className="w-5 h-5 rounded-full bg-surface-container-high border border-[#2c3648] text-[10px] font-bold text-slate-200 flex items-center justify-center shrink-0"
                            aria-hidden="true"
                          >
                            {nickInitial}
                          </span>
                          <span
                            className="font-semibold text-white truncate"
                            title={ad.nick_name}
                          >
                            {ad.nick_name}
                          </span>
                          {tier && (
                            <span
                              className="inline-flex items-center shrink-0"
                              title={`Nivel ${
                                tier === "GOLD"
                                  ? "Oro"
                                  : tier === "SILVER"
                                  ? "Plata"
                                  : "Bronce"
                              } Binance P2P`}
                            >
                              <BinanceTierBadge tier={tier} size={15} />
                            </span>
                          )}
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
                                <span className="px-1 rounded bg-amber-500 text-[9px] font-mono font-bold text-slate-950">
                                  PRO
                                </span>
                              )}
                            </span>
                          ) : (
                            <span
                              className="px-1.5 py-0.2 rounded bg-[#242c3b] border border-[#3a4760] text-[9px] font-mono text-slate-200 shrink-0"
                              title="Anunciante no verificado"
                            >
                              No verif.
                            </span>
                          )}
                        </div>
                      </div>

                      {/* 2. Métricas del comerciante: total órdenes, % finalización, % positivo y tiempo */}
                      <div className="text-[10px] font-mono text-slate-400 tabular-nums flex items-center gap-1.5 flex-wrap">
                        <span>
                          {ad.month_orders.toLocaleString("es-VE")} órds •{" "}
                          {ad.finish_rate_pct}%
                        </span>
                        {typeof ad.positive_rate_pct === "number" && (
                          <span className="p2p-ad-extra-stats text-slate-400">
                            • {ad.positive_rate_pct}% pos.
                          </span>
                        )}
                        {timeDisplayMin !== null && (
                          <span
                            className="inline-flex items-center gap-0.5 text-slate-300"
                            title="Tiempo de pago o liberación estimado/ventana Binance"
                          >
                            <span
                              className="material-symbols-outlined text-[11px] text-slate-400"
                              aria-hidden="true"
                            >
                              schedule
                            </span>
                            <span>{timeDisplayMin} min</span>
                          </span>
                        )}
                      </div>

                      {/* 3. Precio dominante en blanco neutro (sin rojo/verde ni truncar .005) */}
                      <div className="pt-0.5 text-[15px] font-mono font-bold text-white tabular-nums whitespace-nowrap">
                        Bs. {formattedPrice}
                      </div>

                      {/* 4. Disponibilidad en USDT/USDC y Límite en líneas dedicadas bajo el precio */}
                      <div className="text-[10.5px] font-mono text-slate-400 tabular-nums space-y-0.5 leading-snug">
                        <div className="flex items-center gap-1 flex-wrap">
                          <span>Disponible:</span>
                          <strong className="text-slate-200 font-semibold inline-flex items-center gap-1">
                            <CryptoIcon asset={ad.asset || panel.asset} size={11} />
                            <span>{ad.surplus_usdt.toFixed(2)} {ad.asset || panel.asset}</span>
                          </strong>
                        </div>
                        <div>
                          Límite:{" "}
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
                      </div>

                      {/* 5. Banco filtrado + acciones compactas en una sola fila */}
                      <div className="pt-1 border-t border-[#1e2430]/80 space-y-1">
                        <div className="flex items-center justify-between gap-1 min-w-0">
                          <div className="flex-1 min-w-0">{bankBadgeControls}</div>
                          {actionControls}
                        </div>

                        {isBanksExpanded && extraBanks.length > 0 && (
                          <div className="flex items-center gap-1 flex-wrap pt-0.5 pl-1.5 border-l-2 border-primary/40">
                            {extraBanks.map((bankName) => (
                              <span
                                key={`${cardBankKey}-${bankName}`}
                                title={bankName}
                                className="px-1.5 py-0.5 rounded bg-surface-container-high/80 text-[10px] font-mono text-slate-300 inline-flex items-center gap-1 whitespace-nowrap"
                              >
                                <BankLogo bankName={bankName} size={11} />
                                <span>{bankName}</span>
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    </>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    );
  }

  const isPaused = refreshRateMs <= 0;

  const sectionNode = (
    <section
      ref={sectionRef}
      aria-label="Tablero multi-panel de anuncios Binance P2P"
      className={
        isExpanded
          ? "p2p-board-expanded fixed inset-0 z-[100] bg-background flex flex-col gap-2.5 overflow-hidden"
          : "rounded-xl bg-[#10151e] border border-[#2d384c] overflow-hidden space-y-3 p-3.5 sm:p-4"
      }
    >
      {/* Cabecera de control Multi-Panel (oculta completa en Vista limpia junto a los filtros de panel) */}
      {isCleanView ? (
        <div className="flex items-center justify-end gap-2 shrink-0 flex-wrap">
          <button
            type="button"
            aria-pressed={isPaused}
            onClick={() =>
              setRefreshRateMs((prev) =>
                prev <= 0 ? DEFAULT_P2P_REFRESH_MS : 0
              )
            }
            title={
              isPaused
                ? "Reanudar actualización automática"
                : "Pausar actualización automática"
            }
            className={`px-2.5 py-1 rounded-lg border text-[11px] font-mono inline-flex items-center gap-1.5 transition-colors cursor-pointer ${
              isPaused
                ? "bg-amber-500 border-amber-400 text-slate-950 font-bold"
                : "bg-emerald-500 border-emerald-400 text-black font-bold hover:bg-emerald-400"
            }`}
          >
            <span
              className={`w-1.5 h-1.5 rounded-full ${
                isPaused
                  ? "bg-slate-950"
                  : "bg-black animate-pulse motion-reduce:animate-none"
              }`}
            />
            <span>
              {isPaused
                ? "Pausado"
                : lastWsSyncClock
                ? `En vivo · ${lastWsSyncClock}`
                : "En vivo"}
            </span>
          </button>

          <button
            type="button"
            onClick={() => setIsCleanView(false)}
            title="Mostrar barra superior y filtros de los paneles (Esc)"
            className="px-2.5 py-1 rounded-lg bg-primary-container border border-primary text-[11px] font-mono font-bold text-on-primary hover:brightness-110 inline-flex items-center gap-1 transition-colors cursor-pointer"
          >
            <span
              className="material-symbols-outlined text-[14px]"
              aria-hidden="true"
            >
              visibility
            </span>
            <span>Mostrar controles (Esc)</span>
          </button>
        </div>
      ) : (
      <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-[#283347] shrink-0">
        <div className="flex items-center gap-2 flex-wrap">
          <span
            className="material-symbols-outlined text-[19px] text-primary"
            aria-hidden="true"
          >
            view_column
          </span>
          <h2 className="text-sm font-bold text-white flex items-center gap-1.5">
            <span>Libro de anuncios</span>
            <span
              title={`${panels.length} ${panels.length === 1 ? "panel activo" : "paneles activos"}`}
              className="px-1.5 py-0.5 rounded bg-[#232c3d] border border-[#3a4760] text-slate-100 text-[10px] font-mono font-bold tabular-nums"
            >
              {panels.length}
            </span>
          </h2>
          {!isPaused ? (
            <span
              className="hidden sm:inline-flex items-center gap-1 px-2 py-0.5 rounded bg-emerald-500 border border-emerald-400 text-[10px] font-mono font-bold text-black tabular-nums"
              title={`Señal en tiempo real${lastWsSyncClock ? ` · Última sincronización: ${lastWsSyncClock}` : ""}${
                lastLatencyMs !== null ? ` · ${lastLatencyMs}ms` : ""
              }`}
            >
              <span className="w-1.5 h-1.5 rounded-full bg-black animate-pulse motion-reduce:animate-none" />
              <span>En vivo</span>
              {lastWsSyncClock && (
                <span className="sr-only">{lastWsSyncClock}</span>
              )}
            </span>
          ) : (
            <span
              className="hidden sm:inline-flex items-center gap-1 px-2 py-0.5 rounded bg-amber-500 border border-amber-400 text-[10px] font-mono font-bold text-slate-950 tabular-nums"
              title="Actualización automática en pausa; usa Reanudar o Actualizar ahora"
            >
              <span className="w-1.5 h-1.5 rounded-full bg-slate-950" />
              <span>Pausado</span>
            </span>
          )}
        </div>

        {/* Controles compactos: identidad/marcado para todos; meta/HUD/sonido solo si tiene permiso */}
        <div className="flex items-center gap-1 flex-wrap">
          <div className="inline-flex items-center rounded-lg bg-[#151c27] border border-[#313e54] p-0.5 gap-1">
            <label htmlFor="p2p-merchant-nick-input" className="sr-only">
              Tu usuario comerciante Binance P2P
            </label>
            <input
              id="p2p-merchant-nick-input"
              type="text"
              value={nickDraft}
              onChange={(e) => setNickDraft(e.target.value)}
              onBlur={() => {
                if (nickDraft.trim() !== merchantNick) commitMerchantNick(nickDraft);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  commitMerchantNick(nickDraft);
                }
              }}
              placeholder="Nick(s)..."
              title="Tu(s) alias de comerciante en Binance P2P (separa varios con coma) para detectar posición y alertas"
              className="w-24 sm:w-28 px-1.5 py-0.5 rounded bg-[#0d121a] border border-[#2d384c] focus:border-cyan-400 focus:outline-none text-[10.5px] font-mono text-white placeholder:text-slate-500"
            />
            {nickDraft.trim() !== merchantNick && (
              <button
                type="button"
                onClick={() => commitMerchantNick(nickDraft)}
                className="px-1.5 py-0.5 rounded bg-cyan-400 text-black text-[10px] font-mono font-bold cursor-pointer"
              >
                Fijar
              </button>
            )}
            {canUsePositioningAlerts && (
              <>
                <label htmlFor="p2p-goal-rank-select" className="sr-only">
                  Posición objetivo
                </label>
                <select
                  id="p2p-goal-rank-select"
                  value={goalRank}
                  onChange={(e) => setGoalRank(Number(e.target.value) as PositioningGoalRank)}
                  title="Meta de posicionamiento para calcular recomendación"
                  className="px-1 py-0.5 rounded bg-[#0d121a] border border-[#2d384c] text-[10.5px] font-mono font-bold text-cyan-300 cursor-pointer"
                >
                  <option value={1}>#1</option>
                  <option value={2}>#2</option>
                  <option value={3}>#3</option>
                  <option value={5}>Top 5</option>
                </select>
              </>
            )}
            {canUsePositioningAlerts && cleanMerchantNick && (
              <button
                type="button"
                aria-pressed={hudOpen}
                aria-label="Mostrar u ocultar ventana flotante HUD de posicionamiento"
                onClick={() => {
                  setHudOpen((prev) => !prev);
                  setHudMinimized(false);
                }}
                title={
                  hudState.summary.isFilteredByWatch
                    ? `HUD · Vigilando ${hudState.summary.watchedCount} de ${panels.length} paneles (los demás silenciados)`
                    : "Mostrar u ocultar ventana flotante de posicionamiento (HUD)"
                }
                className={`px-1.5 py-0.5 rounded text-[10px] font-mono font-bold inline-flex items-center gap-0.5 cursor-pointer tabular-nums ${
                  hudState.summary.marginAlertCount > 0
                    ? "bg-rose-600 text-white"
                    : hudState.summary.outrankedCount > 0
                    ? "bg-amber-500 text-black"
                    : "bg-cyan-400 text-black"
                }`}
              >
                <span className="material-symbols-outlined text-[12px]" aria-hidden="true">
                  radar
                </span>
                <span>{hudState.summary.actionableCount > 0 ? hudState.summary.actionableCount : "OK"}</span>
                {hudState.summary.isFilteredByWatch && (
                  <span className="text-[9px]">{hudState.summary.watchedCount}🔔</span>
                )}
              </button>
            )}
            {followedNicks.length > 0 && (
              <button
                type="button"
                aria-label={`Dejar de seguir ${followedNicks.length} competidor(es)`}
                onClick={() => setFollowedNicks([])}
                title={`Siguiendo visualmente (${followedNicks.join(", ")}). Clic para limpiar lista`}
                className="px-1.5 py-0.5 rounded bg-violet-500/25 border border-violet-400/50 text-violet-200 hover:bg-violet-500/40 text-[10px] font-mono font-semibold inline-flex items-center gap-0.5 cursor-pointer tabular-nums"
              >
                <span className="material-symbols-outlined text-[12px]" aria-hidden="true">
                  visibility
                </span>
                <span>{followedNicks.length}×</span>
              </button>
            )}
          </div>

          <div
            role="group"
            aria-label="Cantidad rápida de paneles P2P"
            className="inline-flex items-center rounded-lg bg-[#151c27] border border-[#313e54] p-0.5 gap-0.5"
          >
            <span
              className="material-symbols-outlined text-[14px] text-slate-400 px-1 hidden sm:inline"
              title="Cantidad rápida de paneles"
              aria-hidden="true"
            >
              view_week
            </span>
            {PANEL_COUNT_PRESETS.map((countPreset) => (
              <button
                key={countPreset}
                type="button"
                aria-pressed={panels.length === countPreset}
                aria-label={`Mostrar ${countPreset} paneles`}
                title={`Mostrar ${countPreset} paneles`}
                onClick={() =>
                  setPanels((prev) => setP2PPanelCount(prev, countPreset))
                }
                className={`px-1.5 py-0.5 rounded text-[11px] font-mono tabular-nums transition-colors cursor-pointer ${
                  panels.length === countPreset
                    ? "bg-primary-container text-on-primary font-bold"
                    : "text-slate-300 hover:text-white hover:bg-[#222d40]"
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
            aria-label="Agregar un nuevo panel P2P"
            title={`Agregar panel (${panels.length}/${MAX_P2P_PANELS})`}
            className="px-2 py-1 rounded-lg bg-[#1c2433] hover:bg-[#273348] border border-[#33415a] text-xs font-mono font-semibold text-white inline-flex items-center gap-0.5 disabled:opacity-40 transition-colors cursor-pointer"
          >
            <span
              className="material-symbols-outlined text-[15px] text-primary"
              aria-hidden="true"
            >
              add
            </span>
            <span className="sr-only">Agregar panel</span>
          </button>

          {/* Selector compacto por iconos: 1 fila vs 2 filas */}
          <div
            role="group"
            aria-label="Distribución de paneles por filas"
            className="hidden md:inline-flex items-center rounded-lg bg-[#151c27] border border-[#313e54] p-0.5 gap-0.5"
          >
            <button
              type="button"
              aria-pressed={layoutRows === 1}
              aria-label="Distribución en 1 fila continua"
              onClick={() => setLayoutRows(1)}
              title="1 fila: mostrar todos los paneles en 1 fila continua"
              className={`px-1.5 py-0.5 rounded inline-flex items-center transition-colors cursor-pointer ${
                layoutRows === 1
                  ? "bg-slate-200 text-slate-950 font-bold"
                  : "text-slate-300 hover:text-white"
              }`}
            >
              <span className="material-symbols-outlined text-[14px]" aria-hidden="true">
                view_column
              </span>
              <span className="sr-only">1 fila</span>
            </button>
            <button
              type="button"
              aria-pressed={layoutRows === 2}
              aria-label="Distribución en 2 filas"
              onClick={() => setLayoutRows(2)}
              title="2 filas: particionar paneles en 2 filas para aprovechar pantalla"
              className={`px-1.5 py-0.5 rounded inline-flex items-center transition-colors cursor-pointer ${
                layoutRows === 2
                  ? "bg-primary-container text-on-primary font-bold"
                  : "text-slate-300 hover:text-white"
              }`}
            >
              <span className="material-symbols-outlined text-[14px]" aria-hidden="true">
                grid_view
              </span>
              <span className="sr-only">2 filas</span>
            </button>
          </div>

          {/* Controles direccionales horizontales para Smart TV o mouse sin rueda lateral */}
          <div
            role="group"
            aria-label="Desplazar paneles horizontalmente"
            className="hidden md:inline-flex items-center rounded-lg bg-[#151c27] border border-[#313e54] p-0.5 gap-0.5"
          >
            <button
              type="button"
              onClick={() => scrollPanelsBy(-1)}
              aria-label="Desplazar paneles a la izquierda"
              title="Desplazar paneles a la izquierda"
              className="p-0.5 rounded text-slate-300 hover:text-white hover:bg-[#222d40] transition-colors cursor-pointer"
            >
              <span className="material-symbols-outlined text-[15px]" aria-hidden="true">
                chevron_left
              </span>
            </button>
            <button
              type="button"
              onClick={() => scrollPanelsBy(1)}
              aria-label="Desplazar paneles a la derecha"
              title="Desplazar paneles a la derecha"
              className="p-0.5 rounded text-slate-300 hover:text-white hover:bg-[#222d40] transition-colors cursor-pointer"
            >
              <span className="material-symbols-outlined text-[15px]" aria-hidden="true">
                chevron_right
              </span>
            </button>
          </div>

          {/* Botón icono Vista limpia */}
          <button
            type="button"
            aria-pressed={isCleanView}
            aria-label="Activar Vista limpia (oculta filtros y cabecera)"
            onClick={() => setIsCleanView(true)}
            title="Vista limpia: ocultar barra superior y filtros para ampliar anuncios"
            className="px-2 py-1 rounded-lg bg-[#1c2433] hover:bg-[#273348] border border-[#33415a] text-[11px] font-mono text-slate-100 inline-flex items-center gap-1 transition-colors cursor-pointer"
          >
            <span
              className="material-symbols-outlined text-[14px] text-slate-200"
              aria-hidden="true"
            >
              visibility_off
            </span>
            <span className="sr-only">Vista limpia</span>
          </button>

          {/* Botón icono Pausar / Reanudar */}
          <button
            type="button"
            aria-pressed={isPaused}
            aria-label={
              isPaused
                ? "Reanudar actualización en vivo"
                : "Pausar actualización en vivo"
            }
            title={
              isPaused
                ? "Reanudar actualización en vivo"
                : "Pausar actualización automática"
            }
            onClick={() =>
              setRefreshRateMs((prev) =>
                prev <= 0 ? DEFAULT_P2P_REFRESH_MS : 0
              )
            }
            className={`px-2 py-1 rounded-lg border text-[11px] font-mono inline-flex items-center gap-1 transition-colors cursor-pointer touch-manipulation focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/70 ${
              isPaused
                ? "bg-emerald-500 hover:bg-emerald-400 border-emerald-400 text-black font-bold"
                : "bg-[#1c2433] hover:bg-[#273348] border-[#33415a] text-slate-100 font-semibold"
            }`}
          >
            <span
              className={`material-symbols-outlined text-[14px] ${
                isPaused ? "text-black" : "text-amber-400"
              }`}
              aria-hidden="true"
            >
              {isPaused ? "play_arrow" : "pause"}
            </span>
            <span className="sr-only">{isPaused ? "Reanudar" : "Pausar"}</span>
          </button>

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
            className="px-2 py-1 rounded-lg bg-[#1c2433] hover:bg-[#273348] border border-[#33415a] text-[11px] font-mono text-slate-100 inline-flex items-center gap-1 disabled:opacity-50 transition-colors cursor-pointer"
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

          {/* Botón icono expandir tablero a toda la pantalla */}
          <button
            ref={expandBtnRef}
            type="button"
            aria-pressed={isExpanded}
            aria-label={
              isExpanded
                ? "Salir de pantalla completa del tablero"
                : "Expandir tablero a toda la pantalla"
            }
            title={
              isExpanded
                ? "Salir de pantalla completa (Esc)"
                : "Pantalla completa: expandir tablero"
            }
            onClick={handleToggleExpandedBoard}
            className={`px-2 py-1 rounded-lg border text-[11px] font-mono font-bold inline-flex items-center gap-1 transition-colors cursor-pointer ${
              isExpanded
                ? "bg-rose-600 hover:bg-rose-500 border-rose-500 text-white"
                : "bg-[#1c2433] hover:bg-[#273348] border-[#33415a] text-slate-100"
            }`}
          >
            <span
              className="material-symbols-outlined text-[15px]"
              aria-hidden="true"
            >
              {isExpanded ? "fullscreen_exit" : "fullscreen"}
            </span>
            <span className="sr-only">{isExpanded ? "Salir (Esc)" : "Pantalla completa"}</span>
          </button>

          {isExpanded && (
            <button
              type="button"
              aria-label="Alternar pantalla completa del navegador (F11)"
              onClick={() => void handleToggleMonitorFullscreen()}
              title="Alternar pantalla completa del navegador (F11)"
              className="hidden sm:inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-[#1c2433] hover:bg-[#273348] border border-[#33415a] text-[11px] font-mono text-slate-100 transition-colors cursor-pointer"
            >
              <span
                className="material-symbols-outlined text-[14px]"
                aria-hidden="true"
              >
                {isOsFullscreen ? "close_fullscreen" : "open_in_full"}
              </span>
              <span className="sr-only">Monitor</span>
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
                asset:
                  resolvedPair.effBuyAsset === "USDC" && !resolvedPair.hasMixedAssets
                    ? "USDC"
                    : "USDT",
              })}
              aria-label="Simular ciclo completo en la calculadora"
              title="Simular ciclo completo en la calculadora"
              className="px-2.5 py-1 rounded-lg bg-primary-container text-on-primary text-xs font-mono font-bold inline-flex items-center gap-1 hover:brightness-110 transition-[filter] duration-150"
            >
              <span
                className="material-symbols-outlined text-[15px]"
                aria-hidden="true"
              >
                calculate
              </span>
              <span className="hidden xl:inline">Simular</span>
            </Link>
          )}
        </div>
      </div>
      )}

      {/* Comparador compacto de Puntas Activas / Ancladas entre los paneles (oculto en Pantalla completa y Vista limpia) */}
      {!isExpanded && !isCleanView && (
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2 shrink-0">
        <div className="p-2 rounded-lg bg-surface-container border border-[#252e3e] min-w-0">
          <div className="flex items-center justify-between gap-1">
            <span className="inline-flex items-center gap-1 text-[10px] font-mono uppercase text-slate-300 truncate">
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
          <div className="mt-0.5 text-sm sm:text-base font-mono font-bold text-white tabular-nums truncate">
            {resolvedPair.effBuyRate > 0
              ? `Bs. ${formatP2PRate(resolvedPair.effBuyRate)}`
              : "—"}
          </div>
          <div className="text-[10px] font-mono text-slate-400 truncate">
            {resolvedPair.effBuyAsset} · {resolvedPair.effBuyBank}
            {resolvedPair.effBuyNick ? ` · ${resolvedPair.effBuyNick}` : ""}
          </div>
        </div>

        <div className="p-2 rounded-lg bg-surface-container border border-[#252e3e] min-w-0">
          <div className="flex items-center justify-between gap-1">
            <span className="inline-flex items-center gap-1 text-[10px] font-mono uppercase text-slate-300 truncate">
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
          <div className="mt-0.5 text-sm sm:text-base font-mono font-bold text-white tabular-nums truncate">
            {resolvedPair.effSellRate > 0
              ? `Bs. ${formatP2PRate(resolvedPair.effSellRate)}`
              : "—"}
          </div>
          <div className="text-[10px] font-mono text-slate-400 truncate">
            {resolvedPair.effSellAsset} · {resolvedPair.effSellBank}
            {resolvedPair.effSellNick ? ` · ${resolvedPair.effSellNick}` : ""}
          </div>
        </div>

        <div className="p-2 rounded-lg bg-surface-container border border-primary-container/35 min-w-0">
          <div className="text-[10px] font-mono uppercase text-primary truncate">
            {isMaker ? "Margen Maker" : "Margen Taker"}
          </div>
          <div className="mt-0.5 text-sm sm:text-base font-mono font-bold text-white tabular-nums truncate">
            {resolvedPair.effBuyRate > 0 && resolvedPair.effSellRate > 0
              ? `${resolvedPair.spreadPct >= 0 ? "+" : ""}${resolvedPair.spreadPct.toFixed(
                  2
                )}%`
              : "—"}
          </div>
          <div className="text-[10px] font-mono text-slate-400 tabular-nums truncate">
            {resolvedPair.effBuyRate > 0 && resolvedPair.effSellRate > 0
              ? `${resolvedPair.spreadVes >= 0 ? "+" : ""}Bs. ${resolvedPair.spreadVes.toFixed(
                  2
                )} · ${formatP2PRate(resolvedPair.effBuyRate)}→${formatP2PRate(resolvedPair.effSellRate)}${
                  resolvedPair.hasMixedAssets
                    ? ` (${resolvedPair.effBuyAsset}→${resolvedPair.effSellAsset})`
                    : ""
                }`
              : "Sin par"}
          </div>
        </div>

        <div className="p-2 rounded-lg bg-surface-container border border-[#1e2430] min-w-0">
          <div className="text-[10px] font-mono uppercase text-slate-400 truncate">
            {isMaker ? "Ref. Taker" : "Ref. Maker"}
          </div>
          <div className="mt-0.5 text-sm sm:text-base font-mono font-bold text-white tabular-nums truncate">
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

      {/* Barra de Flujo en Todos / Banco seleccionado (visible también en Pantalla completa y Vista oculta) */}
      {orderbookFlow && (() => {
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
          <div
            data-testid="p2p-flow-bar"
            className={`rounded-lg bg-surface-container-lowest border border-[#1e2430] shrink-0 ${
              isExpanded || isCleanView ? "px-2.5 py-1.5 space-y-1" : "p-3 space-y-2"
            }`}
          >
            <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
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
                className={`w-full rounded-full bg-surface-container overflow-hidden flex ${
                  isExpanded || isCleanView ? "h-1.5" : "h-2"
                }`}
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

      {!boardError && (() => {
        const fallbackCount = panels.filter(
          (p) => resultsByPanelId[p.id]?.source === "error_fallback"
        ).length;
        const staleCount = panels.filter(
          (p) => resultsByPanelId[p.id]?.source === "stale_cache"
        ).length;
        // Solo mostrar banner global si hay caída múltiple (>=3 paneles en caché o algún error_fallback real); 1-2 paneles usan su pill discreto
        if (fallbackCount === 0 && staleCount < 3) return null;
        if (fallbackCount > 0) {
          return (
            <div
              role="status"
              className="px-3 py-2 rounded-lg bg-amber-500/10 border border-amber-500/35 text-xs font-mono text-amber-300 flex items-center justify-between gap-2 shrink-0"
            >
              <span>
                {fallbackCount === 1
                  ? "1 panel sin respuesta temporal de Binance P2P (límite o latencia). Reintentando..."
                  : `${fallbackCount} paneles sin respuesta temporal de Binance P2P (límite o latencia). Reintentando...`}
              </span>
            </div>
          );
        }
        return (
          <div
            role="status"
            className="px-3 py-1.5 rounded-lg bg-surface-container border border-amber-500/25 text-[11px] font-mono text-slate-300 flex items-center justify-between gap-2 shrink-0"
          >
            <span>
              Respaldo reciente en caché ({staleCount}{" "}
              {staleCount === 1 ? "panel" : "paneles"}) mientras Binance P2P recupera la señal en vivo...
            </span>
          </div>
        );
      })()}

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
                <span className="opacity-75">P{idx + 1}</span>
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

      {/* Mesa Multi-Panel en Escritorio (md+): scrollbar lateral visible, delimitación clara y 1 o 2 filas */}
      <div
        ref={desktopScrollerRef}
        onWheel={(e) => {
          if (e.shiftKey && Math.abs(e.deltaY) > 0) {
            e.currentTarget.scrollLeft += e.deltaY;
            e.preventDefault();
          }
        }}
        className={`hidden md:block overflow-x-auto overscroll-x-contain p2p-scroller rounded-xl bg-[#090d13] border border-[#222b3c] p-2 ${
          isExpanded ? "flex-1 min-h-0" : ""
        }`}
      >
        <div
          className={`grid p2p-desktop-grid ${
            layoutRows === 2 ? "gap-y-3.5 gap-x-1.5" : "gap-3.5"
          } ${
            isExpanded
              ? layoutRows === 2
                ? "h-full min-h-0 grid-rows-2 auto-rows-fr"
                : "h-full min-h-0"
              : ""
          }`}
          style={{ gridTemplateColumns: gridStyle.gridTemplateColumns }}
        >
          {panels.map((panel, panelIndex) => renderSinglePanel(panel, panelIndex))}
        </div>
      </div>

      {/* Ventana emergente flotante no bloqueante (HUD) priorizada para USDT y USDC sin saturar */}
      {canUsePositioningAlerts && ownNickSet.size > 0 && hudOpen && (
        <aside
          aria-label="Recomendaciones de posicionamiento P2P"
          className="fixed bottom-16 md:bottom-4 right-2 md:right-4 z-[110] w-[calc(100vw-1rem)] sm:w-[360px]"
        >
          {hudMinimized ? (
            <button
              type="button"
              onClick={() => setHudMinimized(false)}
              className={`ml-auto px-3 py-1.5 rounded-full border shadow-xl text-[11px] font-mono font-bold flex items-center gap-2 cursor-pointer ${
                hudState.primaryAlert?.tone === "rose"
                  ? "bg-rose-600 border-rose-400 text-white"
                  : hudState.primaryAlert?.tone === "amber"
                  ? "bg-amber-500 border-amber-400 text-black"
                  : hudState.primaryAlert?.tone === "emerald"
                  ? "bg-emerald-500 border-emerald-400 text-black"
                  : "bg-cyan-400 border-cyan-300 text-black"
              }`}
            >
              <span className="w-2 h-2 rounded-full bg-current" aria-hidden="true" />
              <span>
                {hudState.primaryAlert
                  ? `${hudState.primaryAlert.panelTag} · ${hudState.summary.actionableCount} ${
                      hudState.summary.actionableCount === 1 ? "alerta" : "alertas"
                    } · ${hudState.primaryAlert.bank} ${hudState.primaryAlert.asset}`
                  : hudState.summary.onTargetCount > 0
                  ? `En meta #${goalRank} (${hudState.summary.onTargetCount} OK)`
                  : `${ownNicks[0]} · Monitoreando`}
              </span>
            </button>
          ) : (
            <div
              className={`rounded-xl bg-[#0e141f] border-2 shadow-2xl overflow-hidden text-xs ${
                hudState.primaryAlert?.tone === "rose"
                  ? "border-rose-500"
                  : hudState.primaryAlert?.tone === "amber"
                  ? "border-amber-500"
                  : hudState.primaryAlert?.tone === "emerald"
                  ? "border-emerald-500"
                  : "border-cyan-400"
              }`}
            >
              {/* Nivel 1 HUD: Identidad + modo vigilancia + controles */}
              <div className="px-3 py-2 bg-[#161e2e] border-b border-[#29354a] flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 min-w-0">
                  <span
                    className="px-1.5 py-0.2 rounded bg-cyan-400 text-black text-[9.5px] font-mono font-bold truncate max-w-[120px]"
                    title={ownNicks.join(", ")}
                  >
                    {ownNicks.length > 1
                      ? `${ownNicks[0]} +${ownNicks.length - 1}`
                      : ownNicks[0]}
                  </span>
                  {hudState.detectedMerchantTier && (
                    <BinanceTierBadge tier={hudState.detectedMerchantTier} size={14} />
                  )}
                  <span className="text-[10px] font-mono text-slate-300 truncate">
                    Meta #{goalRank}
                    {hudState.summary.isFilteredByWatch
                      ? ` · ${hudState.summary.watchedCount}🔔`
                      : ` · ${hudState.summary.onTargetCount} OK`}
                  </span>
                </div>
                <div className="flex items-center gap-1 shrink-0">
                  {hudState.summary.isFilteredByWatch && (
                    <button
                      type="button"
                      onClick={() => setPanels((prev) => clearAllPanelAlerts(prev))}
                      title="Quitar filtro de campana y vigilar todos los paneles"
                      className="px-1.5 py-0.5 rounded bg-[#232f44] hover:bg-[#31415d] text-[9.5px] font-mono text-amber-300 cursor-pointer"
                    >
                      Todos
                    </button>
                  )}
                  <button
                    type="button"
                    aria-pressed={soundEnabled}
                    onClick={() => setSoundEnabled((prev) => !prev)}
                    aria-label={
                      soundEnabled
                        ? "Silenciar sonido de alerta crítica"
                        : "Activar sonido de alerta crítica"
                    }
                    title={
                      soundEnabled
                        ? "Sonido activo solo para la alerta más crítica (cooldown 15s anti-bot). Clic para silenciar"
                        : "Sonido de alerta crítica silenciado. Clic para activar"
                    }
                    className={`p-0.5 rounded cursor-pointer transition-colors ${
                      soundEnabled
                        ? "text-cyan-300 hover:text-white hover:bg-[#232f44]"
                        : "text-slate-500 hover:text-slate-300 hover:bg-[#232f44]"
                    }`}
                  >
                    <span className="material-symbols-outlined text-[15px]" aria-hidden="true">
                      {soundEnabled ? "volume_up" : "volume_off"}
                    </span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setHudMinimized(true)}
                    aria-label="Minimizar ventana de posicionamiento"
                    title="Minimizar"
                    className="p-0.5 rounded text-slate-300 hover:text-white hover:bg-[#232f44] cursor-pointer"
                  >
                    <span className="material-symbols-outlined text-[15px]" aria-hidden="true">
                      remove
                    </span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setHudOpen(false)}
                    aria-label="Cerrar ventana de posicionamiento"
                    title="Ocultar HUD"
                    className="p-0.5 rounded text-slate-300 hover:text-white hover:bg-rose-600 cursor-pointer"
                  >
                    <span className="material-symbols-outlined text-[15px]" aria-hidden="true">
                      close
                    </span>
                  </button>
                </div>
              </div>

              {/* Contenido priorizado (1 alerta principal + máx 2 secundarias para no saturar) */}
              {hudState.primaryAlert ? (
                <div className="p-3 space-y-2.5">
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between gap-1.5">
                      <button
                        type="button"
                        onClick={() =>
                          hudState.primaryAlert &&
                          focusPanelFromHud(
                            hudState.primaryAlert.panelId,
                            hudState.primaryAlert.panelIndex
                          )
                        }
                        title={`Ir al panel ${hudState.primaryAlert.panelTag} (${hudState.primaryAlert.tabHintLabel})`}
                        className="flex items-center gap-1.5 min-w-0 text-left group cursor-pointer"
                      >
                        <span className="px-1.5 py-0.2 rounded bg-cyan-400 text-black text-[9.5px] font-mono font-bold shrink-0 group-hover:brightness-110">
                          {hudState.primaryAlert.panelTag}
                        </span>
                        <span className="font-mono text-[10.5px] font-bold text-slate-100 truncate group-hover:text-cyan-300">
                          {hudState.primaryAlert.bank} · {hudState.primaryAlert.asset} · {hudState.primaryAlert.sideLabel}
                        </span>
                      </button>
                      <span
                        className={`px-1.5 py-0.2 rounded text-[9px] font-mono font-bold uppercase shrink-0 ${
                          hudState.primaryAlert.tone === "rose"
                            ? "bg-rose-600 text-white"
                            : hudState.primaryAlert.tone === "amber"
                            ? "bg-amber-500 text-black"
                            : "bg-emerald-500 text-black"
                        }`}
                      >
                        {hudState.primaryAlert.kind === "MARGIN_ALERT"
                          ? "Margen"
                          : hudState.primaryAlert.kind === "CUSHION"
                          ? "Colchón"
                          : hudState.primaryAlert.kind === "TIE_OUTRANKED"
                          ? "Empate"
                          : "Superado"}
                      </span>
                    </div>

                    {/* Nivel 2 HUD: Precio dominante sugerido */}
                    <div className="flex items-baseline justify-between gap-2">
                      <div className="flex items-baseline gap-2 min-w-0">
                        <div className="text-lg font-mono font-bold text-white tabular-nums">
                          {hudState.primaryAlert.suggestedPrice
                            ? `Bs. ${formatP2PRate(hudState.primaryAlert.suggestedPrice)}`
                            : "Ajustar"}
                        </div>
                        {hudState.primaryAlert.matchedNick && ownNicks.length > 1 && (
                          <span className="text-[9.5px] font-mono text-cyan-300 truncate">
                            ({hudState.primaryAlert.matchedNick})
                          </span>
                        )}
                      </div>
                      {hudState.primaryAlert.estimatedMarginPct !== null && (
                        <span
                          className={`text-[10.5px] font-mono font-bold tabular-nums shrink-0 ${
                            hudState.primaryAlert.estimatedMarginPct >= 0
                              ? "text-emerald-400"
                              : "text-rose-400"
                          }`}
                        >
                          ROI est.: {hudState.primaryAlert.estimatedMarginPct >= 0 ? "+" : ""}
                          {hudState.primaryAlert.estimatedMarginPct.toFixed(2)}%
                        </span>
                      )}
                    </div>

                    <p className="text-[11px] text-slate-200 leading-snug">
                      {hudState.primaryAlert.actionHint}
                    </p>

                    {/* Nivel 3 HUD: Ubicación exacta + filtros + botones Ir/Simular */}
                    <div className="pt-1 border-t border-[#222d40] flex items-center justify-between gap-2 text-[10px] font-mono">
                      <span
                        className="text-slate-400 truncate"
                        title={`${hudState.primaryAlert.tabHintLabel} · ${hudState.primaryAlert.filterContext}`}
                      >
                        {hudState.primaryAlert.tabHintLabel} · {hudState.primaryAlert.filterContext}
                      </span>
                      <div className="flex items-center gap-1 shrink-0">
                        <button
                          type="button"
                          onClick={() =>
                            hudState.primaryAlert &&
                            focusPanelFromHud(
                              hudState.primaryAlert.panelId,
                              hudState.primaryAlert.panelIndex
                            )
                          }
                          className="px-1.5 py-0.5 rounded bg-[#1d2738] border border-[#32435e] text-cyan-300 hover:bg-[#27344a] font-semibold cursor-pointer"
                        >
                          Ver {hudState.primaryAlert.panelTag}
                        </button>
                        {hudState.primaryAlert.calcBuyRate > 0 &&
                          hudState.primaryAlert.calcSellRate > 0 && (
                            <Link
                              href={buildCalculatorAdHref({
                                leg: hudState.primaryAlert.leg,
                                adPrice:
                                  hudState.primaryAlert.suggestedPrice ??
                                  hudState.primaryAlert.myPrice ??
                                  0,
                                adBank: hudState.primaryAlert.bank,
                                pairedBuyBank: hudState.primaryAlert.calcBuyBank,
                                pairedBuyRate: hudState.primaryAlert.calcBuyRate,
                                pairedSellBank: hudState.primaryAlert.calcSellBank,
                                pairedSellRate: hudState.primaryAlert.calcSellRate,
                                amountUsdt,
                                role: "MAKER",
                                asset: hudState.primaryAlert.asset,
                              })}
                              className="px-2 py-0.5 rounded bg-primary-container text-on-primary font-bold hover:brightness-110"
                            >
                              Simular
                            </Link>
                          )}
                      </div>
                    </div>
                  </div>

                  {/* Lista compacta de prioridades secundarias (clicables para saltar al panel) */}
                  {hudState.secondaryAlerts.length > 0 && (
                    <div className="pt-2 border-t border-[#263246] space-y-1">
                      {(hudShowAll
                        ? hudState.allActionableAlerts.slice(1)
                        : hudState.secondaryAlerts
                      ).map((al) => (
                        <button
                          key={`hud-sec-${al.panelId}`}
                          type="button"
                          onClick={() => focusPanelFromHud(al.panelId, al.panelIndex)}
                          title={`Ir a ${al.panelTag} (${al.tabHintLabel})`}
                          className="w-full flex items-center justify-between gap-2 px-2 py-1 rounded bg-[#141b28] hover:bg-[#1c2638] border border-[#253145] text-[10.5px] font-mono text-left cursor-pointer transition-colors"
                        >
                          <span className="truncate text-slate-200">
                            <span className="text-cyan-300 font-bold mr-1">{al.panelTag}</span>
                            <span
                              className={
                                al.tone === "rose"
                                  ? "text-rose-400 font-bold"
                                  : al.tone === "amber"
                                  ? "text-amber-400 font-bold"
                                  : "text-emerald-400 font-bold"
                              }
                            >
                              #{al.myRank}
                            </span>{" "}
                            {al.bank} · {al.asset} ({al.sideLabel})
                          </span>
                          <span className="text-white font-bold tabular-nums shrink-0">
                            → Bs. {al.suggestedPrice ? formatP2PRate(al.suggestedPrice) : "—"}
                          </span>
                        </button>
                      ))}

                      {hudState.remainingAlertsCount > 0 && (
                        <button
                          type="button"
                          onClick={() => setHudShowAll((v) => !v)}
                          className="w-full text-center text-[10px] font-mono text-cyan-300 hover:underline pt-0.5 cursor-pointer"
                        >
                          {hudShowAll
                            ? "Mostrar menos"
                            : `Ver ${hudState.remainingAlertsCount} alertas más`}
                        </button>
                      )}
                    </div>
                  )}
                </div>
              ) : (
                <div className="p-3 text-[11px] font-mono text-slate-200 flex items-center justify-between gap-2">
                  <span>
                    {hudState.summary.onTargetCount > 0
                      ? `Tus anuncios vigilados (${hudState.summary.onTargetCount}) están en meta #${goalRank}.`
                      : hudState.summary.isFilteredByWatch
                      ? `Sin anuncios tuyos en los ${hudState.summary.watchedCount} paneles fijados con campana.`
                      : "Sin anuncios propios en el Top 20 de los filtros activos."}
                  </span>
                </div>
              )}
            </div>
          )}
        </aside>
      )}
    </section>
  );

  if (isExpanded && typeof document !== "undefined") {
    return createPortal(sectionNode, document.body);
  }
  return sectionNode;
}

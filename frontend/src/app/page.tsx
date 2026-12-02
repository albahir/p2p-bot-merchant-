"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { AppShell } from "@/components/app-shell";
import { BankAmountInput } from "@/components/bank-amount-input";
import { BankLogo } from "@/components/bank-logo";
import { BinanceTierBadge } from "@/components/binance-tier-badge";
import { PerspectiveToggle } from "@/components/perspective-toggle";
import { usePerspective } from "@/lib/perspective-context";
import {
  DEFAULT_VES_BASE_MAKER_FEE_PCT,
  MERCHANT_TIERS,
  MerchantTier,
  OrderRole,
  calculateP2PCycle,
  formatFeePct,
} from "@/lib/p2p-calculator";
import { computeBookFlowSummary, dedupeCanonicalBanks } from "@/lib/matrix-utils";
import {
  ArbitrageMatrix,
  BCVRates,
  FilteredOrderbook,
  RateQuote,
  VENEZUELAN_BANK_CATALOG,
  bankMatchesProfile,
  canonicalBankName,
  clearApiCache,
  getArbitrageMatrix,
  getBCVRates,
  getCachedApiResponse,
  getCachedUserBanks,
  getCurrentUser,
  getFilteredOrderbook,
  getUserBanksSettings,
  resolveUserBankBalance,
  saveUserBanksSettings,
} from "@/lib/api";
import { useWebSocket } from "@/lib/useWebSocket";

type ValuationMode = "PARALELO" | "BCV";
type SpreadViewMode = "AMBOS" | "BANCO" | "PRECIO";
type ProfileFilterMode = "MY_BANKS" | "ALL_BANKS";

interface ComputedRoute {
  id: string;
  buyBank: string;
  buyRate: number;
  sellBank: string;
  sellRate: number;
  isSameBank: boolean;
  bankFeePct: number;
  grossSpreadPct: number;
  netRoiPct: number;
  netProfitVes: number;
  netProfitUsdt: number;
  isUserRoute: boolean;
  availableBuyVes: number;
  capitalRequiredVes: number;
  hasSufficientBalance: boolean;
}

function resolveBestExitRoute(params: {
  sourceQuote: RateQuote;
  candidates: RateQuote[];
  amountUsdt: number;
  perspective: OrderRole;
  merchantTier: MerchantTier;
  customMakerFeePct: number;
}): { bestTargetBank: string; bestTargetSellRate: number; bestNetVes: number } {
  const { sourceQuote, candidates, amountUsdt, perspective, merchantTier, customMakerFeePct } = params;
  let bestTargetBank = sourceQuote.bank_name;
  let bestTargetSellRate = sourceQuote.sell_rate;
  let bestNetVes = Number.NEGATIVE_INFINITY;

  if (sourceQuote.buy_rate <= 0) {
    return { bestTargetBank, bestTargetSellRate, bestNetVes };
  }

  for (const candidate of candidates) {
    if (candidate.sell_rate <= 0) continue;
    const same = candidate.bank_name === sourceQuote.bank_name;
    const candidateSim = calculateP2PCycle({
      capitalUsdt: amountUsdt,
      buyRate: sourceQuote.buy_rate,
      sellRate: candidate.sell_rate,
      buyRole: perspective,
      sellRole: perspective,
      cycleDirection: "VES_USDT_VES",
      bankTransferType: same ? "SAME_BANK" : "INTERBANK_PM",
      merchantTier,
      baseMakerFeePct: DEFAULT_VES_BASE_MAKER_FEE_PCT,
      customMakerFeePct,
      cyclesPerDay: 1,
    });
    if (candidateSim.netProfitVes > bestNetVes) {
      bestNetVes = candidateSim.netProfitVes;
      bestTargetBank = candidate.bank_name;
      bestTargetSellRate = candidate.sell_rate;
    }
  }
  return { bestTargetBank, bestTargetSellRate, bestNetVes };
}

const BANK_FILTERS = [
  "Todos",
  "Banesco",
  "Mercantil",
  "Venezuela",
  "Provincial",
  "BNC",
  "Bancamiga",
  "Pago Móvil",
];

const TICKET_PRESETS = [50, 100, 250, 500, 1000];

export default function SpreadMatrixPage() {
  const { perspective, isMaker } = usePerspective();
  const [amountUsdt, setAmountUsdt] = useState<number>(100);
  const [debouncedUsdt, setDebouncedUsdt] = useState<number>(100);
  const [valuationMode, setValuationMode] = useState<ValuationMode>("PARALELO");
  const [spreadViewMode, setSpreadViewMode] = useState<SpreadViewMode>("AMBOS");
  const [selectedBankChip, setSelectedBankChip] = useState<string>("Todos");
  const [merchantOnly, setMerchantOnly] = useState<boolean>(false);
  const [searchQuery, setSearchQuery] = useState<string>("");

  const initialMatrix =
    typeof window !== "undefined"
      ? getCachedApiResponse<ArbitrageMatrix>("/api/spreads/matrix?amount_usdt=100&merchant_only=false")
      : null;
  const initialBcv =
    typeof window !== "undefined"
      ? getCachedApiResponse<BCVRates>("/api/spreads/bcv")
      : null;

  const [userBanks, setUserBanks] = useState<string[]>([]);
  const [userBankBalances, setUserBankBalances] =
    useState<Record<string, number>>({});
  const [profileMode, setProfileMode] = useState<ProfileFilterMode>("ALL_BANKS");
  const [showBankProfilePanel, setShowBankProfilePanel] = useState<boolean>(false);
  const [showMobileFilters, setShowMobileFilters] = useState<boolean>(false);

  const [matrix, setMatrix] = useState<ArbitrageMatrix | null>(initialMatrix);
  const [orderbook, setOrderbook] = useState<FilteredOrderbook | null>(null);
  const [bcv, setBcv] = useState<BCVRates | null>(initialBcv);
  const [loading, setLoading] = useState<boolean>(!initialMatrix);
  const [orderbookLoading, setOrderbookLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [pinnedBanks, setPinnedBanks] = useState<string[]>([]);
  const [merchantTier, setMerchantTier] = useState<MerchantTier>("STANDARD");
  const [customMakerFeePct, setCustomMakerFeePct] = useState<number>(
    DEFAULT_VES_BASE_MAKER_FEE_PCT
  );

  useEffect(() => {
    if (typeof window === "undefined") return;
    try {
      const savedTier = localStorage.getItem("p2p_calc_merchant_tier") as MerchantTier | null;
      if (savedTier && MERCHANT_TIERS.some((t) => t.id === savedTier)) {
        setMerchantTier(savedTier);
      }
      const savedCustom = Number(localStorage.getItem("p2p_calc_custom_maker_pct"));
      if (Number.isFinite(savedCustom) && savedCustom >= 0 && savedCustom <= 5) {
        setCustomMakerFeePct(savedCustom);
      }
    } catch {
      // Ignorar errores de almacenamiento
    }
  }, []);

  function handleChangeMatrixTier(nextTier: MerchantTier) {
    setMerchantTier(nextTier);
    if (typeof window !== "undefined") {
      try {
        localStorage.setItem("p2p_calc_merchant_tier", nextTier);
      } catch {
        // Ignorar errores de almacenamiento
      }
    }
  }

  useEffect(() => {
    const cached = getCachedUserBanks();
    if (cached && cached.preferred_banks && cached.preferred_banks.length > 0) {
      setUserBanks(cached.preferred_banks);
      setUserBankBalances(cached.bank_initial_balances || {});
      setProfileMode("MY_BANKS");
    }
    const current = getCurrentUser();
    if (!current) return;
    getUserBanksSettings()
      .then((res) => {
        if (res && res.preferred_banks && res.preferred_banks.length > 0) {
          setUserBanks(res.preferred_banks);
          setUserBankBalances(res.bank_initial_balances || {});
          setProfileMode("MY_BANKS");
        }
      })
      .catch(() => null);
  }, []);

  function handleToggleMyBank(bankName: string) {
    const canon = canonicalBankName(bankName);
    if (!canon) return;
    const exists = userBanks.includes(canon);
    const nextBanks = exists
      ? userBanks.filter((b) => b !== canon)
      : [...userBanks, canon];
    const nextBals: Record<string, number> = { ...userBankBalances };
    for (const b of nextBanks) {
      if (!(b in nextBals)) nextBals[b] = 0;
    }
    setUserBanks(nextBanks);
    setUserBankBalances(nextBals);
    setProfileMode(nextBanks.length > 0 ? "MY_BANKS" : "ALL_BANKS");
    void saveUserBanksSettings({
      preferred_banks: nextBanks,
      bank_initial_balances: nextBals,
    });
  }

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedUsdt(amountUsdt > 0 ? amountUsdt : 100);
    }, 650);
    return () => clearTimeout(timer);
  }, [amountUsdt]);

  useEffect(() => {
    if (typeof window !== "undefined") {
      try {
        const saved = localStorage.getItem("p2p_pinned_banks");
        if (saved) {
          setPinnedBanks(JSON.parse(saved));
        }
      } catch {
        // Ignorar errores de lectura de localStorage
      }
    }
  }, []);

  function togglePinBank(bankName: string) {
    setPinnedBanks((prev) => {
      const next = prev.includes(bankName)
        ? prev.filter((b) => b !== bankName)
        : [...prev, bankName];
      if (typeof window !== "undefined") {
        try {
          localStorage.setItem("p2p_pinned_banks", JSON.stringify(next));
        } catch {
          // Ignorar errores de escritura en localStorage
        }
      }
      return next;
    });
  }

  // Cargar tasa BCV una sola vez al montar (se reutiliza la caché compartida y la tabla bcv_rate_history)
  useEffect(() => {
    getBCVRates()
      .then((bcvData) => {
        if (bcvData) setBcv(bcvData);
      })
      .catch(() => null);
  }, []);

  const fetchMatrixData = useCallback(async () => {
    setError(null);
    try {
      const matrixData = await getArbitrageMatrix(debouncedUsdt, merchantOnly);
      setMatrix(matrixData);
    } catch (err: any) {
      setError(
        err.message ||
          "No se pudo conectar con el motor de arbitraje FastAPI. Verifica que el backend esté activo."
      );
    } finally {
      setLoading(false);
    }
  }, [debouncedUsdt, merchantOnly]);

  const fetchOrderbookData = useCallback(async () => {
    try {
      const orderbookData = await getFilteredOrderbook({
        amount_usdt: debouncedUsdt,
        bank: selectedBankChip,
        merchant_only: merchantOnly,
        rows: 8,
      });
      if (orderbookData) setOrderbook(orderbookData);
    } catch {
      // Silencioso en fallo parcial de libro de órdenes
    } finally {
      setOrderbookLoading(false);
    }
  }, [debouncedUsdt, merchantOnly, selectedBankChip]);

  const fetchMarketData = useCallback(async () => {
    await Promise.all([fetchMatrixData(), fetchOrderbookData()]);
  }, [fetchMatrixData, fetchOrderbookData]);

  useEffect(() => {
    setLoading(true);
    fetchMatrixData();
    const interval = setInterval(() => fetchMatrixData(), 20000);
    return () => clearInterval(interval);
  }, [fetchMatrixData]);

  useEffect(() => {
    setOrderbookLoading(true);
    fetchOrderbookData();
    const interval = setInterval(() => fetchOrderbookData(), 20000);
    return () => clearInterval(interval);
  }, [fetchOrderbookData]);

  useWebSocket((msg) => {
    if (msg.type === "spread_update" && msg.data) {
      setMatrix((prev) => ({ ...(prev || {}), ...msg.data }));
    } else if (msg.type === "bcv_update" && msg.data) {
      setBcv((prev) => ({ ...(prev || {}), ...msg.data }));
    }
  });

  const bcvUsd = bcv?.usd || matrix?.bcv_official_usd || 0;
  const p2pRef = useMemo(() => {
    if (bcv?.p2p_usdt_ref && bcv.p2p_usdt_ref > 0) return bcv.p2p_usdt_ref;
    if (matrix?.quotes?.length) {
      const avg =
        matrix.quotes.reduce((acc, q) => acc + (q.buy_rate + q.sell_rate) / 2, 0) /
        matrix.quotes.length;
      return avg;
    }
    return 0;
  }, [bcv, matrix]);

  const brechaPct =
    bcv?.brecha_pct ??
    (bcvUsd > 0 && p2pRef > 0 ? ((p2pRef - bcvUsd) / bcvUsd) * 100 : 0);

  // Deduplicación defensiva por nombre de banco + proyección según perspectiva activa (MAKER vs TAKER)
  const uniqueQuotes = useMemo<RateQuote[]>(() => {
    const raw = matrix?.quotes || [];
    const seen = new Set<string>();
    const deduped: RateQuote[] = [];
    for (const q of raw) {
      if (!seen.has(q.bank_name)) {
        seen.add(q.bank_name);
        if (isMaker) {
          deduped.push(q);
        } else {
          // En modo TAKER (Directo): compras pagando la punta de venta Maker (q.sell_rate)
          // y vendes recibiendo la punta de compra Maker (q.buy_rate).
          const takerBuy = q.sell_rate;
          const takerSell = q.buy_rate;
          const hasBoth = takerBuy > 0 && takerSell > 0;
          const spreadVes = hasBoth ? takerSell - takerBuy : 0;
          const spreadPct = hasBoth ? (spreadVes / takerBuy) * 100 : 0;
          deduped.push({
            ...q,
            buy_rate: takerBuy,
            sell_rate: takerSell,
            spread_ves: spreadVes,
            spread_pct: spreadPct,
          });
        }
      }
    }
    return deduped;
  }, [matrix, isMaker]);

  const isMyBanksActive = profileMode === "MY_BANKS" && userBanks.length > 0;
  const activeFilterCount =
    (selectedBankChip !== "Todos" ? 1 : 0) +
    (merchantOnly ? 1 : 0) +
    (searchQuery.trim() ? 1 : 0) +
    (amountUsdt !== 100 ? 1 : 0);

  const filteredQuotes = useMemo<RateQuote[]>(() => {
    const filtered = uniqueQuotes.filter((q) => {
      const nameLower = q.bank_name.toLowerCase();
      const matchesProfile =
        !isMyBanksActive ||
        selectedBankChip !== "Todos" ||
        bankMatchesProfile(q.bank_name, userBanks);
      const matchesChip =
        selectedBankChip === "Todos" ||
        nameLower.includes(selectedBankChip.toLowerCase()) ||
        bankMatchesProfile(q.bank_name, [selectedBankChip]);
      const matchesSearch =
        !searchQuery.trim() ||
        nameLower.includes(searchQuery.trim().toLowerCase());
      return matchesProfile && matchesChip && matchesSearch;
    });
    return [...filtered].sort((a, b) => {
      const aPinned = pinnedBanks.includes(a.bank_name) ? 1 : 0;
      const bPinned = pinnedBanks.includes(b.bank_name) ? 1 : 0;
      if (aPinned !== bPinned) return bPinned - aPinned;
      const aMine = bankMatchesProfile(a.bank_name, userBanks) ? 1 : 0;
      const bMine = bankMatchesProfile(b.bank_name, userBanks) ? 1 : 0;
      if (aMine !== bMine) return bMine - aMine;
      return b.spread_pct - a.spread_pct;
    });
  }, [uniqueQuotes, isMyBanksActive, userBanks, selectedBankChip, searchQuery, pinnedBanks]);

  const negativeSpreadQuotes = useMemo<RateQuote[]>(() => {
    return filteredQuotes.filter(
      (q) => q.buy_rate > 0 && q.sell_rate > 0 && q.sell_rate < q.buy_rate
    );
  }, [filteredQuotes]);

  // Cálculo del Top 3 de rutas cruzadas reales (adaptadas al perfil de bancos del usuario cuando "Mis bancos" está activo)
  const topRoutes = useMemo<ComputedRoute[]>(() => {
    const quotesPool = isMyBanksActive
      ? uniqueQuotes.filter((q) => bankMatchesProfile(q.bank_name, userBanks))
      : uniqueQuotes;
    const effectiveQuotes = quotesPool.length > 0 ? quotesPool : uniqueQuotes;
    if (!effectiveQuotes.length) return [];

    const hasAnyEnteredBalance = Object.values(userBankBalances).some(
      (v) => Number(v) > 0
    );

    const routes: ComputedRoute[] = [];
    for (const buyQ of effectiveQuotes) {
      if (buyQ.buy_rate <= 0) continue;
      for (const sellQ of effectiveQuotes) {
        if (sellQ.sell_rate <= 0) continue;
        const isSameBank = buyQ.bank_name === sellQ.bank_name;
        const bankFeePct = isSameBank ? 0 : 0.3;
        const sim = calculateP2PCycle({
          capitalUsdt: amountUsdt,
          buyRate: buyQ.buy_rate,
          sellRate: sellQ.sell_rate,
          buyRole: perspective,
          sellRole: perspective,
          cycleDirection: "VES_USDT_VES",
          bankTransferType: isSameBank ? "SAME_BANK" : "INTERBANK_PM",
          merchantTier,
          baseMakerFeePct: DEFAULT_VES_BASE_MAKER_FEE_PCT,
          customMakerFeePct,
          cyclesPerDay: 1,
        });
        const capitalVes = sim.totalVesInvested;
        const netProfitVes = sim.netProfitVes;
        const grossSpreadPct = ((sellQ.sell_rate - buyQ.buy_rate) / buyQ.buy_rate) * 100;
        const netRoiPct = sim.netRoiPct;
        const netProfitUsdt = sim.netProfitUsdt;

        const buyIsMine = bankMatchesProfile(buyQ.bank_name, userBanks);
        const sellIsMine = bankMatchesProfile(sellQ.bank_name, userBanks);
        const availableBuyVes = resolveUserBankBalance(buyQ.bank_name, userBankBalances);
        const hasSufficientBalance = availableBuyVes >= capitalVes && capitalVes > 0;

        routes.push({
          id: `${buyQ.bank_name}->${sellQ.bank_name}`,
          buyBank: buyQ.bank_name,
          buyRate: buyQ.buy_rate,
          sellBank: sellQ.bank_name,
          sellRate: sellQ.sell_rate,
          isSameBank,
          bankFeePct,
          grossSpreadPct,
          netRoiPct,
          netProfitVes,
          netProfitUsdt,
          isUserRoute: buyIsMine && sellIsMine,
          availableBuyVes,
          capitalRequiredVes: capitalVes,
          hasSufficientBalance,
        });
      }
    }

    return routes
      .sort((a, b) => {
        if (isMyBanksActive && hasAnyEnteredBalance) {
          if (a.hasSufficientBalance !== b.hasSufficientBalance) {
            return a.hasSufficientBalance ? -1 : 1;
          }
        }
        return b.netRoiPct - a.netRoiPct;
      })
      .slice(0, 3);
  }, [
    uniqueQuotes,
    isMyBanksActive,
    userBanks,
    userBankBalances,
    amountUsdt,
    perspective,
    merchantTier,
    customMakerFeePct,
  ]);

  const optimalRoute = topRoutes[0] || null;

  const optimalUsdValue = useMemo(() => {
    if (!optimalRoute) return 0;
    if (valuationMode === "PARALELO") {
      return optimalRoute.netProfitUsdt;
    }
    return bcvUsd > 0 ? optimalRoute.netProfitVes / bcvUsd : 0;
  }, [optimalRoute, valuationMode, bcvUsd]);

  return (
    <AppShell
      title="Matriz de Bancos"
      subtitle="Tasas en vivo USDT/VES y rutas entre bancos."
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <PerspectiveToggle />
          {/* Selector de Valuación Dual */}
          <div className="p-0.5 rounded-lg bg-surface-container-low border border-[#1e2430] flex items-center text-[11px] font-mono">
            <button
              type="button"
              onClick={() => setValuationMode("PARALELO")}
              className={`px-2.5 py-1 rounded-md transition-colors ${
                valuationMode === "PARALELO"
                  ? "bg-primary-container text-on-primary font-bold"
                  : "text-slate-400 hover:text-white"
              }`}
            >
              USD Paralelo
            </button>
            <button
              type="button"
              onClick={() => setValuationMode("BCV")}
              className={`px-2.5 py-1 rounded-md transition-colors ${
                valuationMode === "BCV"
                  ? "bg-secondary text-on-secondary font-bold"
                  : "text-slate-400 hover:text-white"
              }`}
            >
              USD BCV
            </button>
          </div>

          <button
            type="button"
            onClick={() => {
              clearApiCache("/api/spreads/");
              setLoading(true);
              fetchMarketData();
            }}
            className="px-3 py-1.5 rounded-lg bg-surface-container border border-[#1e2430] hover:border-primary-container/50 text-xs font-mono text-slate-200 flex items-center gap-1.5 transition-colors"
          >
            <span
              className={`material-symbols-outlined text-[16px] text-primary ${
                loading ? "animate-spin" : ""
              }`}
            >
              refresh
            </span>
            <span>Actualizar</span>
          </button>
        </div>
      }
    >
      <div className="space-y-5">
        {error && (
          <div
            role="alert"
            aria-live="polite"
            className="p-3.5 rounded-xl bg-error/10 border border-error/30 flex items-center justify-between gap-3 text-xs text-red-200"
          >
            <div className="flex items-center gap-2.5">
              <span className="material-symbols-outlined text-[18px] text-error">
                warning
              </span>
              <span>{error}</span>
            </div>
            <button
              type="button"
              onClick={() => fetchMarketData()}
              className="px-2.5 py-1 rounded bg-error/20 hover:bg-error/30 text-white font-mono text-[11px] shrink-0"
            >
              Reintentar
            </button>
          </div>
        )}

        {/* Alerta de Cobertura de Riesgo Cambiario (Spread Intrabanco Negativo) */}
        {negativeSpreadQuotes.length > 0 && (
          <div
            role="status"
            aria-live="polite"
            className="p-3.5 rounded-xl bg-error/15 border border-error/40 flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-xs"
          >
            <div className="flex items-start sm:items-center gap-2.5">
              <span className="material-symbols-outlined text-[20px] text-error shrink-0">
                trending_down
              </span>
              <div>
                <div className="font-bold text-white">
                  Margen negativo detectado
                </div>
                <div className="text-slate-300 mt-0.5">
                  Compra &gt; venta en:{" "}
                  <span className="font-mono font-semibold text-error">
                    {negativeSpreadQuotes
                      .map((q) => `${q.bank_name} (${q.spread_pct.toFixed(2)}%)`)
                      .join(", ")}
                  </span>
                </div>
              </div>
            </div>
            <span className="px-2.5 py-1 rounded bg-error/25 border border-error/40 text-error font-mono text-[10px] font-bold uppercase shrink-0">
              Evitar
            </span>
          </div>
        )}

        {/* Fila Bento de 4 KPIs simétricos (2x2 en móvil, 4 cols en desktop) */}
        <section className="grid grid-cols-2 xl:grid-cols-4 gap-2.5 sm:gap-3">
          {/* KPI 1: Tasa Oficial BCV */}
          <div className="p-3 sm:p-4 rounded-xl bg-surface-container-low border border-[#1e2430] min-w-0">
            <div className="flex items-center justify-between gap-1.5 min-w-0 text-[10px] font-mono uppercase tracking-wider text-slate-400">
              <span className="truncate">Dólar BCV</span>
              <span className="material-symbols-outlined text-[15px] sm:text-[16px] text-secondary shrink-0">
                account_balance
              </span>
            </div>
            <div className="mt-1.5 sm:mt-2 text-base sm:text-xl font-mono font-bold text-white tabular-nums truncate">
              {bcvUsd > 0 ? `Bs. ${bcvUsd.toFixed(2)}` : "Bs. --"}
            </div>
            <div className="mt-0.5 sm:mt-1 text-[10px] sm:text-[11px] font-mono text-slate-400 tabular-nums truncate">
              {bcv?.eur ? `EUR: Bs. ${bcv.eur.toFixed(2)}` : "BCV oficial"}
            </div>
          </div>

          {/* KPI 2: Referencia P2P & Brecha */}
          <div className="p-3 sm:p-4 rounded-xl bg-surface-container-low border border-[#1e2430] min-w-0">
            <div className="flex items-center justify-between gap-1.5 min-w-0 text-[10px] font-mono uppercase tracking-wider text-slate-400">
              <span className="truncate">Promedio P2P</span>
              <span className="material-symbols-outlined text-[15px] sm:text-[16px] text-primary shrink-0">
                currency_exchange
              </span>
            </div>
            <div className="mt-1.5 sm:mt-2 text-base sm:text-xl font-mono font-bold text-white tabular-nums truncate">
              {p2pRef > 0 ? `Bs. ${p2pRef.toFixed(2)}` : "Bs. --"}
            </div>
            <div className="mt-0.5 sm:mt-1 text-[10px] sm:text-[11px] font-mono text-primary tabular-nums truncate">
              Brecha: {brechaPct >= 0 ? "+" : ""}
              {brechaPct.toFixed(2)}%
            </div>
          </div>

          {/* KPI 3: Mejor Retorno Neto + Ganancia integrada */}
          <div className="p-3 sm:p-4 rounded-xl bg-surface-container-low border border-[#1e2430] min-w-0">
            <div className="flex items-center justify-between gap-1.5 min-w-0 text-[10px] font-mono uppercase tracking-wider text-slate-400">
              <span className="truncate">Mejor retorno</span>
              <span className="material-symbols-outlined text-[15px] sm:text-[16px] text-tertiary shrink-0">
                trending_up
              </span>
            </div>
            <div className="mt-1.5 sm:mt-2 flex items-baseline gap-1.5 min-w-0">
              <span
                className={`text-base sm:text-xl font-mono font-bold tabular-nums shrink-0 ${
                  optimalRoute && optimalRoute.netRoiPct > 0
                    ? "text-tertiary"
                    : optimalRoute
                    ? "text-error"
                    : "text-slate-400"
                }`}
              >
                {optimalRoute
                  ? `${optimalRoute.netRoiPct >= 0 ? "+" : ""}${optimalRoute.netRoiPct.toFixed(2)}%`
                  : "--"}
              </span>
              {optimalRoute && (
                <span className="text-[11px] sm:text-xs font-mono font-semibold text-slate-300 tabular-nums truncate">
                  {optimalUsdValue >= 0 ? "+" : ""}
                  {optimalUsdValue.toFixed(2)}{" "}
                  {valuationMode === "PARALELO" ? "USDT" : "USD"}
                </span>
              )}
            </div>
            <div className="mt-0.5 sm:mt-1 text-[10px] sm:text-[11px] font-mono text-slate-400 tabular-nums truncate">
              {optimalRoute
                ? `${optimalRoute.netProfitVes >= 0 ? "+" : ""}Bs. ${optimalRoute.netProfitVes.toFixed(0)} • Bruto ${optimalRoute.grossSpreadPct.toFixed(2)}%`
                : "Sin datos"}
            </div>
          </div>

          {/* KPI 4: Ruta Óptima */}
          <div className="p-3 sm:p-4 rounded-xl bg-surface-container border border-primary-container/30 min-w-0">
            <div className="flex items-center justify-between gap-1.5 min-w-0 text-[10px] font-mono uppercase tracking-wider text-primary">
              <span className="truncate">Ruta óptima</span>
              <span className="material-symbols-outlined text-[15px] sm:text-[16px] text-primary shrink-0">
                alt_route
              </span>
            </div>
            <div className="mt-1.5 sm:mt-2 text-xs sm:text-sm font-bold text-white truncate">
              {optimalRoute
                ? `${optimalRoute.buyBank} → ${optimalRoute.sellBank}`
                : "Buscando..."}
            </div>
            <div className="mt-1 sm:mt-1.5 text-[10px] sm:text-[11px] font-mono text-slate-400 tabular-nums truncate">
              {optimalRoute
                ? `C: ${optimalRoute.buyRate.toFixed(2)} | V: ${optimalRoute.sellRate.toFixed(2)}`
                : "--"}
            </div>
          </div>
        </section>

        {/* Filtros compactos */}
        <section className="p-3 sm:p-3.5 rounded-xl bg-surface-container-low border border-[#1e2430] space-y-2.5">
          {/* Fila 1: Selector de Vista + Perfil + Botón Filtros móvil */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 flex-wrap">
              {(
                [
                  { id: "AMBOS", label: "Ambos", icon: "dashboard" },
                  { id: "BANCO", label: "Por banco", icon: "account_balance" },
                  { id: "PRECIO", label: "Por precio", icon: "candlestick_chart" },
                ] as const
              ).map((tab) => {
                const active = spreadViewMode === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setSpreadViewMode(tab.id)}
                    className={`px-2.5 py-1 rounded-lg text-xs font-medium flex items-center gap-1.5 transition-colors cursor-pointer ${
                      active
                        ? "bg-primary-container text-on-primary font-bold"
                        : "bg-surface-container text-slate-300 hover:text-white border border-[#1e2430]"
                    }`}
                  >
                    <span className="material-symbols-outlined text-[15px]">{tab.icon}</span>
                    <span>{tab.label}</span>
                  </button>
                );
              })}
            </div>

            <div className="flex items-center gap-2 flex-wrap">
              {/* Toggle Perfil: Mis Bancos vs Todos */}
              <div
                role="group"
                aria-label="Perfil bancario"
                className="p-0.5 rounded-lg bg-surface-container border border-[#1e2430] flex items-center text-[11px] font-mono"
              >
                <button
                  type="button"
                  aria-pressed={isMyBanksActive}
                  onClick={() => {
                    if (userBanks.length === 0) {
                      setShowBankProfilePanel(true);
                      setShowMobileFilters(true);
                    } else {
                      setProfileMode("MY_BANKS");
                      setSelectedBankChip("Todos");
                    }
                  }}
                  className={`px-2.5 py-1 rounded-md flex items-center gap-1 transition-colors cursor-pointer ${
                    isMyBanksActive
                      ? "bg-primary-container text-on-primary font-bold"
                      : "text-slate-400 hover:text-white"
                  }`}
                >
                  <span>Mis bancos ({userBanks.length})</span>
                </button>
                <button
                  type="button"
                  aria-pressed={!isMyBanksActive}
                  onClick={() => setProfileMode("ALL_BANKS")}
                  className={`px-2.5 py-1 rounded-md transition-colors cursor-pointer ${
                    !isMyBanksActive
                      ? "bg-surface-container-high text-white font-bold"
                      : "text-slate-400 hover:text-white"
                  }`}
                >
                  Todos
                </button>
              </div>

              <button
                type="button"
                aria-expanded={showMobileFilters}
                onClick={() => setShowMobileFilters((prev) => !prev)}
                className={`lg:hidden px-2.5 py-1 rounded-lg text-xs font-mono flex items-center gap-1.5 border transition-colors cursor-pointer ${
                  showMobileFilters || activeFilterCount > 0
                    ? "bg-primary-container/15 border-primary-container/60 text-primary font-bold"
                    : "bg-surface-container border-[#1e2430] text-slate-300 hover:text-white"
                }`}
              >
                <span className="material-symbols-outlined text-[15px]" aria-hidden="true">
                  filter_list
                </span>
                <span>
                  Filtros{activeFilterCount > 0 ? ` (${activeFilterCount})` : ""}
                </span>
              </button>

              <button
                type="button"
                aria-expanded={showBankProfilePanel}
                onClick={() => setShowBankProfilePanel((prev) => !prev)}
                className={`hidden lg:flex px-2.5 py-1 rounded-lg text-xs font-mono items-center gap-1.5 border transition-colors cursor-pointer ${
                  showBankProfilePanel
                    ? "bg-primary-container/20 border-primary-container text-primary font-bold"
                    : "bg-surface-container border-[#1e2430] text-slate-300 hover:text-white"
                }`}
              >
                <span className="material-symbols-outlined text-[15px] text-primary" aria-hidden="true">
                  tune
                </span>
                <span>Mis bancos</span>
              </button>

              <button
                type="button"
                aria-pressed={merchantOnly}
                onClick={() => setMerchantOnly((prev) => !prev)}
                className={`hidden lg:flex px-2.5 py-1 rounded-lg text-xs font-mono items-center gap-1.5 border transition-colors cursor-pointer ${
                  merchantOnly
                    ? "bg-amber-500/20 border-amber-400/50 text-amber-300 font-bold"
                    : "bg-surface-container border-[#1e2430] text-slate-300 hover:text-white"
                }`}
                title="Filtrar solo comerciantes verificados"
              >
                <span className="material-symbols-outlined text-[15px] text-amber-400">
                  verified
                </span>
                <span>Verificados</span>
              </button>
            </div>
          </div>

          <div
            className={
              showMobileFilters
                ? "space-y-2.5 pt-2.5 border-t border-[#1e2430] animate-panel-enter"
                : "hidden lg:block space-y-2.5 pt-2.5 border-t border-[#1e2430]"
            }
          >
            {/* Botones de configuración rápida en móvil */}
            <div className="flex lg:hidden items-center gap-2 flex-wrap">
              <button
                type="button"
                aria-expanded={showBankProfilePanel}
                onClick={() => setShowBankProfilePanel((prev) => !prev)}
                className={`px-2.5 py-1 rounded-lg text-xs font-mono flex items-center gap-1.5 border transition-colors cursor-pointer ${
                  showBankProfilePanel
                    ? "bg-primary-container/20 border-primary-container text-primary font-bold"
                    : "bg-surface-container border-[#1e2430] text-slate-300 hover:text-white"
                }`}
              >
                <span className="material-symbols-outlined text-[15px] text-primary" aria-hidden="true">
                  tune
                </span>
                <span>Elegir bancos</span>
              </button>

              <button
                type="button"
                aria-pressed={merchantOnly}
                onClick={() => setMerchantOnly((prev) => !prev)}
                className={`px-2.5 py-1 rounded-lg text-xs font-mono flex items-center gap-1.5 border transition-colors cursor-pointer ${
                  merchantOnly
                    ? "bg-amber-500/20 border-amber-400/50 text-amber-300 font-bold"
                    : "bg-surface-container border-[#1e2430] text-slate-300 hover:text-white"
                }`}
              >
                <span className="material-symbols-outlined text-[15px] text-amber-400">
                  verified
                </span>
                <span>Verificados</span>
              </button>
            </div>

            {/* Panel Desplegable de Perfil Bancario del Usuario */}
            {showBankProfilePanel && (
              <div className="p-3 rounded-xl bg-surface-container-lowest border border-primary-container/35 space-y-2.5 animate-panel-enter">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="flex items-center gap-1.5 text-white font-semibold">
                    <span className="material-symbols-outlined text-[16px] text-primary" aria-hidden="true">
                      account_balance
                    </span>
                    <span>Selecciona tus bancos:</span>
                  </div>
                  <Link
                    href="/accounting"
                    className="text-[11px] font-mono text-primary hover:underline flex items-center gap-1"
                  >
                    <span>Saldos en Contabilidad</span>
                    <span className="material-symbols-outlined text-[13px]" aria-hidden="true">
                      north_east
                    </span>
                  </Link>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {VENEZUELAN_BANK_CATALOG.map((bankOpt) => {
                    const active = userBanks.includes(bankOpt);
                    const bal = resolveUserBankBalance(bankOpt, userBankBalances);
                    return (
                      <button
                        key={bankOpt}
                        type="button"
                        aria-pressed={active}
                        onClick={() => handleToggleMyBank(bankOpt)}
                        className={`px-2.5 py-1 rounded-lg text-xs font-mono transition-colors flex items-center gap-1.5 cursor-pointer ${
                          active
                            ? "bg-primary-container text-on-primary font-bold"
                            : "bg-surface-container text-slate-400 hover:text-white border border-[#1e2430]"
                        }`}
                      >
                        <span>{active ? "★" : "+"}</span>
                        <BankLogo bankName={bankOpt} size={15} />
                        <span>{bankOpt}</span>
                        {active && bal > 0 && (
                          <span className="px-1.5 py-0.2 rounded bg-black/25 text-[10px] tabular-nums">
                            Bs. {bal.toLocaleString("es-VE", { maximumFractionDigits: 0 })}
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Chips de Bancos + Búsqueda + Monto Operativo en USDT */}
            <div className="flex flex-col xl:flex-row xl:items-center justify-between gap-2.5">
              <div className="flex items-center gap-1.5 flex-wrap">
                {BANK_FILTERS.map((bank) => {
                  const active = selectedBankChip === bank;
                  return (
                    <button
                      key={bank}
                      type="button"
                      onClick={() => setSelectedBankChip(bank)}
                      className={`px-2.5 py-1 rounded-lg text-xs font-medium transition-colors inline-flex items-center gap-1.5 cursor-pointer ${
                        active
                          ? "bg-primary-container text-on-primary font-semibold"
                          : "bg-surface-container text-slate-400 hover:text-white border border-[#1e2430]"
                      }`}
                    >
                      {bank !== "Todos" && <BankLogo bankName={bank} size={15} />}
                      <span>{bank}</span>
                    </button>
                  );
                })}
              </div>

              <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
                <div className="relative w-full sm:w-44">
                  <span className="material-symbols-outlined text-[16px] text-slate-500 absolute left-2.5 top-1/2 -translate-y-1/2">
                    search
                  </span>
                  <input
                    type="text"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Buscar banco..."
                    className="w-full pl-8 pr-3 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-xs text-white placeholder:text-slate-500"
                  />
                </div>

                <div className="flex flex-col sm:flex-row sm:items-center gap-1.5 bg-surface-container p-1.5 sm:p-1 rounded-lg border border-[#1e2430]">
                  <div className="flex items-center justify-between gap-2">
                    <span className="px-1.5 text-[10px] font-mono uppercase text-slate-300 whitespace-nowrap">
                      Monto USDT
                    </span>
                    <BankAmountInput
                      value={amountUsdt}
                      onChange={setAmountUsdt}
                      onCommit={(val) => setDebouncedUsdt(val > 0 ? val : 100)}
                      ariaLabel="Monto Operativo en USDT"
                      className="w-24 px-2 py-0.5 rounded bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-right text-[11px] font-mono font-bold text-primary tabular-nums"
                    />
                  </div>
                  <div className="grid grid-cols-5 sm:flex items-center gap-1">
                    {TICKET_PRESETS.map((preset) => (
                      <button
                        key={preset}
                        type="button"
                        onClick={() => {
                          setAmountUsdt(preset);
                          setDebouncedUsdt(preset);
                        }}
                        className={`px-2 py-0.5 rounded text-[11px] font-mono text-center tabular-nums transition-colors cursor-pointer ${
                          amountUsdt === preset
                            ? "bg-primary-container text-on-primary font-bold"
                            : "text-slate-300 hover:text-white"
                        }`}
                      >
                        {preset}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* SECCIÓN 1: LIBRO DE ANUNCIOS EN VIVO ADAPTADO A LA PERSPECTIVA ACTIVA (MAKER vs TAKER) */}
        {(spreadViewMode === "AMBOS" || spreadViewMode === "PRECIO") && (() => {
          // En Binance P2P:
          // - orderbook.sell_ads (pestaña Vender) = Comerciantes COMPRANDO USDT (Tu Compra Maker / Tu Venta Taker)
          // - orderbook.buy_ads (pestaña Comprar) = Comerciantes VENDIENDO USDT (Tu Venta Maker / Tu Compra Taker)
          const entryAds = isMaker ? orderbook?.sell_ads || [] : orderbook?.buy_ads || [];
          const exitAds = isMaker ? orderbook?.buy_ads || [] : orderbook?.sell_ads || [];
          const entryBestPrice = isMaker
            ? orderbook?.best_sell_price || 0
            : orderbook?.best_buy_price || 0;
          const exitBestPrice = isMaker
            ? orderbook?.best_buy_price || 0
            : orderbook?.best_sell_price || 0;
          const totalEntryAds = isMaker
            ? orderbook?.total_sell_ads ?? entryAds.length
            : orderbook?.total_buy_ads ?? entryAds.length;
          const totalExitAds = isMaker
            ? orderbook?.total_buy_ads ?? exitAds.length
            : orderbook?.total_sell_ads ?? exitAds.length;
          const primarySpreadPct = isMaker
            ? orderbook?.maker_spread_pct ?? 0
            : orderbook?.taker_spread_pct ?? 0;
          const primarySpreadVes = isMaker
            ? orderbook?.maker_spread_ves ?? 0
            : orderbook?.taker_spread_ves ?? 0;
          const secondarySpreadPct = isMaker
            ? orderbook?.taker_spread_pct ?? 0
            : orderbook?.maker_spread_pct ?? 0;
          const secondarySpreadVes = isMaker
            ? orderbook?.taker_spread_ves ?? 0
            : orderbook?.maker_spread_ves ?? 0;

          return (
          <section className="rounded-xl bg-surface-container-low border border-[#1e2430] overflow-hidden space-y-4 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-[#1e2430]">
              <div className="flex items-center gap-2 flex-wrap">
                <span className="material-symbols-outlined text-[19px] text-primary">
                  candlestick_chart
                </span>
                <h2 className="text-sm font-bold text-white flex items-center gap-2 flex-wrap">
                  <span>Libro de anuncios</span>
                  <span className="px-2 py-0.5 rounded bg-primary-container/20 text-primary text-[10px] font-mono inline-flex items-center gap-1.5">
                    {selectedBankChip !== "Todos" && (
                      <BankLogo bankName={selectedBankChip} size={14} />
                    )}
                    <span>
                      {selectedBankChip} • {amountUsdt} USDT
                    </span>
                  </span>
                </h2>
              </div>

              {orderbook && entryBestPrice > 0 && exitBestPrice > 0 && (
                <Link
                  href={`/calculator?buyBank=${encodeURIComponent(
                    selectedBankChip === "Todos" ? "Pago Móvil" : selectedBankChip
                  )}&buyRate=${entryBestPrice.toFixed(2)}&sellBank=${encodeURIComponent(
                    selectedBankChip === "Todos" ? "Pago Móvil" : selectedBankChip
                  )}&sellRate=${exitBestPrice.toFixed(2)}&amount=${amountUsdt}&role=${perspective}`}
                  className="px-3 py-1.5 rounded-lg bg-primary-container text-on-primary text-xs font-mono font-bold flex items-center gap-1.5 hover:brightness-110 transition-[filter] duration-150"
                >
                  <span>Simular</span>
                  <span className="material-symbols-outlined text-[15px]">calculate</span>
                </Link>
              )}
            </div>

            {/* Tarjetas de Puntas y Spread por Precio según perspectiva */}
            {orderbook && (
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5 sm:gap-3">
                <div className="p-3 rounded-lg bg-surface-container border border-[#1e2430] min-w-0">
                  <div className="text-[10px] font-mono uppercase text-slate-400 truncate">
                    {isMaker ? "Tu compra" : "Compra directa"}
                  </div>
                  <div className="mt-1 text-base sm:text-lg font-mono font-bold text-tertiary tabular-nums truncate">
                    {entryBestPrice > 0 ? `Bs. ${entryBestPrice.toFixed(2)}` : "--"}
                  </div>
                  <div className="text-[10px] sm:text-[11px] font-mono text-slate-400 truncate">
                    {entryAds[0]
                      ? `${isMaker ? "Comp: " : ""}${entryAds[0].nick_name} (${entryAds[0].finish_rate_pct}%)`
                      : "Sin anuncios"}
                  </div>
                </div>

                <div className="p-3 rounded-lg bg-surface-container border border-[#1e2430] min-w-0">
                  <div className="text-[10px] font-mono uppercase text-slate-400 truncate">
                    {isMaker ? "Tu venta" : "Venta directa"}
                  </div>
                  <div className="mt-1 text-base sm:text-lg font-mono font-bold text-primary tabular-nums truncate">
                    {exitBestPrice > 0 ? `Bs. ${exitBestPrice.toFixed(2)}` : "--"}
                  </div>
                  <div className="text-[10px] sm:text-[11px] font-mono text-slate-400 truncate">
                    {exitAds[0]
                      ? `${isMaker ? "Comp: " : ""}${exitAds[0].nick_name} (${exitAds[0].finish_rate_pct}%)`
                      : "Sin anuncios"}
                  </div>
                </div>

                <div className="p-3 rounded-lg bg-surface-container border border-primary-container/35 min-w-0">
                  <div className="text-[10px] font-mono uppercase text-primary truncate">
                    {isMaker ? "Margen Maker" : "Margen Taker"}
                  </div>
                  <div
                    className={`mt-1 text-sm sm:text-lg font-mono font-bold tabular-nums truncate ${
                      primarySpreadPct > 0 ? "text-tertiary" : "text-error"
                    }`}
                  >
                    {primarySpreadPct >= 0 ? "+" : ""}
                    {primarySpreadPct.toFixed(2)}% (
                    {primarySpreadVes >= 0 ? "+" : ""}Bs.{" "}
                    {primarySpreadVes.toFixed(2)})
                  </div>
                  <div className="text-[10px] sm:text-[11px] font-mono text-slate-400 tabular-nums truncate">
                    C: {entryBestPrice.toFixed(2)} → V: {exitBestPrice.toFixed(2)}
                  </div>
                </div>

                <div className="p-3 rounded-lg bg-surface-container border border-[#1e2430] min-w-0">
                  <div className="text-[10px] font-mono uppercase text-slate-400 truncate">
                    {isMaker ? "Ref. Taker" : "Ref. Maker"}
                  </div>
                  <div
                    className={`mt-1 text-sm sm:text-lg font-mono font-bold tabular-nums truncate ${
                      secondarySpreadPct > 0 ? "text-tertiary" : "text-error"
                    }`}
                  >
                    {secondarySpreadPct >= 0 ? "+" : ""}
                    {secondarySpreadPct.toFixed(2)}% (
                    {secondarySpreadVes >= 0 ? "+" : ""}Bs.{" "}
                    {secondarySpreadVes.toFixed(2)})
                  </div>
                  <div className="text-[10px] sm:text-[11px] font-mono text-slate-400 tabular-nums truncate">
                    Óptimo:{" "}
                    <strong className={orderbook.net_profit_ves >= 0 ? "text-tertiary" : "text-error"}>
                      {orderbook.net_profit_ves >= 0 ? "+" : ""}Bs.{" "}
                      {orderbook.net_profit_ves.toFixed(2)}
                    </strong>
                  </div>
                </div>
              </div>
            )}

            {/* Comportamiento del Mercado por Banco: Conteo de Órdenes Compra vs Venta */}
            {orderbook && (() => {
              const totalBuy = orderbook.total_buy_ads ?? orderbook.buy_ads.length;
              const totalSell = orderbook.total_sell_ads ?? orderbook.sell_ads.length;
              const flow = computeBookFlowSummary({
                totalBuyAds: totalBuy,
                totalSellAds: totalSell,
                isMaker,
              });
              const pressureBadgeClass =
                flow.tone === "buy"
                  ? "bg-tertiary/15 text-tertiary border-tertiary/30"
                  : flow.tone === "sell"
                  ? "bg-primary-container/15 text-primary border-primary-container/30"
                  : "bg-surface-container text-slate-300 border-[#263042]";

              return (
                <div className="p-3 rounded-lg bg-surface-container-lowest border border-[#1e2430] space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 text-xs">
                      <span className="material-symbols-outlined text-[16px] text-secondary">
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
                      <span className="text-[11px] font-mono tabular-nums text-tertiary font-semibold">
                        {isMaker ? "Comprando" : "Ofertas compra"}:{" "}
                        {flow.totalAds > 0
                          ? `${flow.leftCount.toLocaleString("es-VE")} (${flow.leftPct.toFixed(1)}%)`
                          : "—"}
                      </span>
                      <span className="text-slate-600">•</span>
                      <span className="text-[11px] font-mono tabular-nums text-primary font-semibold">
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
                        className="h-full bg-tertiary transition-[width] duration-300"
                        style={{
                          width: `${Math.min(100, Math.max(0, flow.leftPct))}%`,
                        }}
                      />
                      <div
                        className="h-full bg-primary-container transition-[width] duration-300"
                        style={{
                          width: `${Math.min(100, Math.max(0, flow.rightPct))}%`,
                        }}
                      />
                    </div>
                  )}
                  {(orderbook.buy_month_orders_sum !== undefined ||
                    orderbook.sell_month_orders_sum !== undefined) && (
                    <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono text-slate-400 tabular-nums">
                      <span>
                        {isMaker ? "Comp. compra:" : "Top ofertas:"}{" "}
                        {(isMaker ? orderbook.sell_merchants_count : orderbook.buy_merchants_count) ?? 0} verif. •{" "}
                        {((isMaker ? orderbook.sell_month_orders_sum : orderbook.buy_month_orders_sum) ?? 0).toLocaleString("es-VE")} órds/mes
                      </span>
                      <span>
                        {isMaker ? "Comp. venta:" : "Top demandas:"}{" "}
                        {(isMaker ? orderbook.buy_merchants_count : orderbook.sell_merchants_count) ?? 0} verif. •{" "}
                        {((isMaker ? orderbook.buy_month_orders_sum : orderbook.sell_month_orders_sum) ?? 0).toLocaleString("es-VE")} órds/mes
                      </span>
                    </div>
                  )}
                </div>
              );
            })()}

            {/* Dos Columnas adaptadas a Maker (competencia) o Taker (directo) */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              {/* Columna Izquierda: ENTRADA (COMPRA DE USDT) */}
              <div className="rounded-lg bg-surface-container-lowest border border-[#1e2430] overflow-hidden">
                <div className="px-3.5 py-2.5 bg-tertiary/10 border-b border-[#1e2430] flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="w-2 h-2 rounded-full bg-tertiary shrink-0" />
                    <span className="text-xs font-bold text-white truncate">
                      {isMaker
                        ? "Compra · Competencia"
                        : "Comprar USDT (Ofertas)"}
                    </span>
                  </div>
                  <span className="text-[10px] font-mono text-tertiary tabular-nums shrink-0">
                    {totalEntryAds > entryAds.length
                      ? `${entryAds.length} de ${totalEntryAds.toLocaleString("es-VE")}`
                      : `${totalEntryAds} anunc.`}
                  </span>
                </div>

                <div className="divide-y divide-[#1e2430]/70 max-h-80 overflow-y-auto">
                  {orderbookLoading && !orderbook ? (
                    <div className="p-6 text-center text-xs font-mono text-slate-400">
                      Filtrando libro en Binance P2P...
                    </div>
                  ) : !entryAds.length ? (
                    <div className="p-6 text-center text-xs font-mono text-slate-400">
                      No hay anuncios para {amountUsdt} USDT en {selectedBankChip}.
                    </div>
                  ) : (
                    entryAds.map((ad, i) => (
                      <div
                        key={`entry-${ad.adv_no}-${i}`}
                        className="p-3 hover:bg-surface-container/60 transition-colors flex items-center justify-between gap-3 text-xs"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5">
                            <span className="font-semibold text-white truncate">
                              {ad.nick_name}
                            </span>
                            {ad.is_merchant && (
                              <span
                                className="material-symbols-outlined text-[14px] text-amber-400"
                                title="Comerciante Verificado Binance P2P"
                              >
                                verified
                              </span>
                            )}
                            <span className="text-[10px] font-mono text-slate-400">
                              {ad.month_orders} órds • {ad.finish_rate_pct}%
                            </span>
                          </div>
                          <div className="mt-1 text-[11px] font-mono text-slate-400 tabular-nums">
                            Disp: <strong className="text-slate-200">{ad.surplus_usdt.toFixed(2)} USDT</strong> • Límite:{" "}
                            <span className="text-slate-300">
                              Bs. {ad.min_ves.toLocaleString("es-VE")} – Bs.{" "}
                              {ad.max_ves.toLocaleString("es-VE")}
                            </span>
                          </div>
                          <div className="mt-1 flex items-center gap-1 flex-wrap">
                            {dedupeCanonicalBanks(ad.banks).map((b) => (
                              <span
                                key={`entry-${ad.adv_no}-${b}`}
                                className="px-1.5 py-0.5 rounded bg-surface-container-high text-[10px] font-mono text-slate-300 inline-flex items-center gap-1"
                              >
                                <BankLogo bankName={b} size={13} />
                                <span>{b}</span>
                              </span>
                            ))}
                          </div>
                        </div>

                        <div className="text-right shrink-0">
                          <div className="text-sm font-mono font-bold text-tertiary tabular-nums">
                            Bs. {ad.price.toFixed(2)}
                          </div>
                          <Link
                            href={`/calculator?buyBank=${encodeURIComponent(
                              ad.banks[0] || selectedBankChip
                            )}&buyRate=${ad.price.toFixed(2)}&sellBank=${encodeURIComponent(
                              exitAds[0]?.banks[0] || ad.banks[0] || selectedBankChip
                            )}&sellRate=${(exitBestPrice || ad.price).toFixed(
                              2
                            )}&amount=${amountUsdt}&role=${perspective}`}
                            className="mt-1 inline-flex items-center gap-1 px-2 py-0.5 rounded bg-tertiary/15 hover:bg-tertiary/25 text-tertiary text-[10px] font-mono font-semibold"
                          >
                            {isMaker ? "Fijar compra" : "Comprar"}
                          </Link>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </div>

              {/* Columna Derecha: SALIDA (VENTA DE USDT) */}
              <div className="rounded-lg bg-surface-container-lowest border border-[#1e2430] overflow-hidden">
                <div className="px-3.5 py-2.5 bg-primary-container/10 border-b border-[#1e2430] flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="w-2 h-2 rounded-full bg-primary shrink-0" />
                    <span className="text-xs font-bold text-white truncate">
                      {isMaker
                        ? "Venta · Competencia"
                        : "Vender USDT (Demandas)"}
                    </span>
                  </div>
                  <span className="text-[10px] font-mono text-primary tabular-nums shrink-0">
                    {totalExitAds > exitAds.length
                      ? `${exitAds.length} de ${totalExitAds.toLocaleString("es-VE")}`
                      : `${totalExitAds} anunc.`}
                  </span>
                </div>

                <div className="divide-y divide-[#1e2430]/70 max-h-80 overflow-y-auto">
                  {orderbookLoading && !orderbook ? (
                    <div className="p-6 text-center text-xs font-mono text-slate-400">
                      Filtrando libro en Binance P2P...
                    </div>
                  ) : !exitAds.length ? (
                    <div className="p-6 text-center text-xs font-mono text-slate-400">
                      No hay anuncios para {amountUsdt} USDT en {selectedBankChip}.
                    </div>
                  ) : (
                    exitAds.map((ad, i) => (
                      <div
                        key={`exit-${ad.adv_no}-${i}`}
                        className="p-3 hover:bg-surface-container/60 transition-colors flex items-center justify-between gap-3 text-xs"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5">
                            <span className="font-semibold text-white truncate">
                              {ad.nick_name}
                            </span>
                            {ad.is_merchant && (
                              <span
                                className="material-symbols-outlined text-[14px] text-amber-400"
                                title="Comerciante Verificado Binance P2P"
                              >
                                verified
                              </span>
                            )}
                            <span className="text-[10px] font-mono text-slate-400">
                              {ad.month_orders} órds • {ad.finish_rate_pct}%
                            </span>
                          </div>
                          <div className="mt-1 text-[11px] font-mono text-slate-400 tabular-nums">
                            Disp: <strong className="text-slate-200">{ad.surplus_usdt.toFixed(2)} USDT</strong> • Límite:{" "}
                            <span className="text-slate-300">
                              Bs. {ad.min_ves.toLocaleString("es-VE")} – Bs.{" "}
                              {ad.max_ves.toLocaleString("es-VE")}
                            </span>
                          </div>
                          <div className="mt-1 flex items-center gap-1 flex-wrap">
                            {dedupeCanonicalBanks(ad.banks).map((b) => (
                              <span
                                key={`exit-${ad.adv_no}-${b}`}
                                className="px-1.5 py-0.5 rounded bg-surface-container-high text-[10px] font-mono text-slate-300 inline-flex items-center gap-1"
                              >
                                <BankLogo bankName={b} size={13} />
                                <span>{b}</span>
                              </span>
                            ))}
                          </div>
                        </div>

                        <div className="text-right shrink-0">
                          <div className="text-sm font-mono font-bold text-primary tabular-nums">
                            Bs. {ad.price.toFixed(2)}
                          </div>
                          <Link
                            href={`/calculator?buyBank=${encodeURIComponent(
                              dedupeCanonicalBanks(entryAds[0]?.banks || ad.banks)[0] || selectedBankChip
                            )}&buyRate=${(entryBestPrice || ad.price).toFixed(
                              2
                            )}&sellBank=${encodeURIComponent(
                              dedupeCanonicalBanks(ad.banks)[0] || selectedBankChip
                            )}&sellRate=${ad.price.toFixed(2)}&amount=${amountUsdt}&role=${perspective}`}
                            className="mt-1 inline-flex items-center gap-1 px-2 py-0.5 rounded bg-primary-container/20 hover:bg-primary-container/30 text-primary text-[10px] font-mono font-semibold"
                          >
                            {isMaker ? "Fijar venta" : "Vender"}
                          </Link>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </div>
            </div>
          </section>
          );
        })()}

        {/* SECCIÓN 2: SPREAD POR BANCO (MATRIZ INTERBANCARIA) */}
        {(spreadViewMode === "AMBOS" || spreadViewMode === "BANCO") && (
        <section className="rounded-xl bg-surface-container-low border border-[#1e2430] overflow-hidden">
          <div className="px-4 py-3 border-b border-[#1e2430] flex items-center justify-between flex-wrap gap-2">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="material-symbols-outlined text-[18px] text-primary">
                table_rows
              </span>
              <h2 className="text-sm font-bold text-white">
                Tasas por banco ({amountUsdt} USDT)
              </h2>
            </div>
            <div className="flex items-center gap-2">
              {userBanks.length > 0 && (
                <button
                  type="button"
                  onClick={() =>
                    setProfileMode((prev) => (prev === "MY_BANKS" ? "ALL_BANKS" : "MY_BANKS"))
                  }
                  className="text-[11px] font-mono text-primary hover:underline cursor-pointer"
                >
                  {isMyBanksActive ? "Ver todos" : "Solo mis bancos"}
                </button>
              )}
              <span className="text-[11px] font-mono text-slate-400 tabular-nums">
                {filteredQuotes.length} bancos
              </span>
            </div>
          </div>

          {/* Vista Móvil Compacta (2 bancos por fila sin barra de scroll horizontal ni texto partido en 6 líneas) */}
          <div className="md:hidden p-3">
            {loading && filteredQuotes.length === 0 ? (
              <div className="py-8 text-center text-xs text-slate-400 font-mono">
                Consultando libro de órdenes oficial de Binance P2P...
              </div>
            ) : filteredQuotes.length === 0 ? (
              <div className="py-8 text-center text-xs text-slate-400 font-mono space-y-2">
                <div>No hay cotizaciones para el filtro seleccionado.</div>
                {isMyBanksActive && (
                  <button
                    type="button"
                    onClick={() => setProfileMode("ALL_BANKS")}
                    className="px-3 py-1 rounded-lg bg-primary-container text-on-primary text-xs font-bold"
                  >
                    Ver todos los bancos
                  </button>
                )}
              </div>
            ) : (
              <div className="grid grid-cols-2 gap-2.5">
                {filteredQuotes.map((q) => {
                  const isPinned = pinnedBanks.includes(q.bank_name);
                  const isMyBank = bankMatchesProfile(q.bank_name, userBanks);
                  const myBalanceVes = resolveUserBankBalance(q.bank_name, userBankBalances);
                  const hasBothSides = q.buy_rate > 0 && q.sell_rate > 0;
                  const intraProfitVes = hasBothSides
                    ? (q.sell_rate - q.buy_rate) * amountUsdt
                    : 0;
                  const isPositive = hasBothSides && q.spread_pct > 0;

                  const allQuotes = isMyBanksActive
                    ? filteredQuotes
                    : uniqueQuotes.length
                    ? uniqueQuotes
                    : [q];
                  const { bestTargetBank, bestTargetSellRate } = resolveBestExitRoute({
                    sourceQuote: q,
                    candidates: allQuotes,
                    amountUsdt,
                    perspective: perspective as OrderRole,
                    merchantTier,
                    customMakerFeePct,
                  });

                  const simHref = `/calculator?buyBank=${encodeURIComponent(
                    q.bank_name
                  )}&buyRate=${q.buy_rate.toFixed(2)}&sellBank=${encodeURIComponent(
                    bestTargetBank
                  )}&sellRate=${bestTargetSellRate.toFixed(2)}&amount=${amountUsdt}&role=${perspective}`;

                  return (
                    <article
                      key={`mob-${q.bank_name}`}
                      className={`p-2.5 rounded-xl border min-w-0 flex flex-col justify-between gap-2 ${
                        isPinned || isMyBank
                          ? "bg-primary-container/8 border-primary-container/40"
                          : "bg-surface-container border-[#1e2430]"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-1.5 min-w-0">
                        <div className="flex items-center gap-1.5 min-w-0 flex-1">
                          <BankLogo bankName={q.bank_name} size={20} />
                          <span className="text-[11px] font-bold text-white leading-tight line-clamp-2" title={q.bank_name}>
                            {q.bank_name}
                          </span>
                        </div>
                        <button
                          type="button"
                          onClick={() => togglePinBank(q.bank_name)}
                          aria-label={`Fijar ${q.bank_name}`}
                          className={`p-0.5 rounded shrink-0 cursor-pointer ${
                            isPinned ? "text-primary" : "text-slate-500 hover:text-white"
                          }`}
                        >
                          <span className="material-symbols-outlined text-[14px]">push_pin</span>
                        </button>
                      </div>

                      <div className="flex items-center justify-between gap-1 text-[9px] font-mono min-w-0">
                        {hasBothSides ? (
                          <span
                            className={`px-1.5 py-0.2 rounded text-[10px] font-bold shrink-0 ${
                              isPositive ? "bg-tertiary/15 text-tertiary" : "bg-error/15 text-error"
                            }`}
                          >
                            {q.spread_pct >= 0 ? "+" : ""}
                            {q.spread_pct.toFixed(2)}%
                          </span>
                        ) : (
                          <span className="text-slate-500 shrink-0">1 punta</span>
                        )}
                        {!isMyBanksActive && isMyBank ? (
                          <span className="px-1.5 py-0.2 rounded bg-primary-container/20 text-primary font-bold truncate">
                            ★ Tu banco
                          </span>
                        ) : isMyBank && myBalanceVes > 0 ? (
                          <span className="text-emerald-300 tabular-nums truncate">
                            Bs. {myBalanceVes.toLocaleString("es-VE", { maximumFractionDigits: 0 })}
                          </span>
                        ) : null}
                      </div>

                      <div className="grid grid-cols-2 gap-1.5 p-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-[11px] font-mono tabular-nums">
                        <div className="min-w-0">
                          <div className="text-[9px] text-slate-400 uppercase truncate">
                            {isMaker ? "Compra" : "Compra dir."}
                          </div>
                          <div className="text-slate-200 font-semibold truncate">
                            {q.buy_rate > 0 ? q.buy_rate.toFixed(2) : "--"}
                          </div>
                        </div>
                        <div className="border-l border-[#1e2430] pl-1.5 min-w-0">
                          <div className="text-[9px] text-slate-400 uppercase truncate">
                            {isMaker ? "Venta" : "Venta dir."}
                          </div>
                          <div className="text-primary font-semibold truncate">
                            {q.sell_rate > 0 ? q.sell_rate.toFixed(2) : "--"}
                          </div>
                        </div>
                      </div>

                      <div className="flex items-center justify-between gap-1.5 pt-1 border-t border-[#1e2430]/80 text-[10px] font-mono">
                        <span className="text-slate-400 truncate">
                          {q.total_ads} anunc.
                        </span>
                        <Link
                          href={simHref}
                          className="inline-flex items-center gap-0.5 px-2 py-0.5 rounded bg-surface-container-high hover:bg-primary-container text-slate-200 hover:text-on-primary border border-slate-700 text-[10px] font-semibold shrink-0"
                        >
                          <span>Simular</span>
                          <span className="material-symbols-outlined text-[12px]">north_east</span>
                        </Link>
                      </div>
                    </article>
                  );
                })}
              </div>
            )}
          </div>

          <div
            tabIndex={0}
            role="region"
            aria-label="Tabla de tasas por banco"
            className="hidden md:block overflow-x-auto overscroll-x-contain"
          >
            <table className="w-full text-left border-collapse">
              <thead className="sticky top-0 z-10 bg-surface-container">
                <tr className="border-b border-[#1e2430] bg-surface-container/95 text-[10px] font-mono uppercase tracking-wider text-slate-400">
                  <th scope="col" className="py-3 px-4">Banco</th>
                  <th scope="col" className="py-3 px-4 text-right">
                    {isMaker ? "Compra Maker (Bs)" : "Compra directa (Bs)"}
                  </th>
                  <th scope="col" className="py-3 px-4 text-right">
                    {isMaker ? "Venta Maker (Bs)" : "Venta directa (Bs)"}
                  </th>
                  <th scope="col" className="py-3 px-4 text-right">
                    Margen
                  </th>
                  <th scope="col" className="py-3 px-4 text-right">
                    Ganancia ({amountUsdt} USDT)
                  </th>
                  <th scope="col" className="py-3 px-4">Liquidez</th>
                  <th scope="col" className="py-3 px-4 text-right">Simulador</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1e2430]/70 text-xs">
                {loading && filteredQuotes.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="py-10 text-center text-slate-400 font-mono">
                      Consultando libro de órdenes oficial de Binance P2P...
                    </td>
                  </tr>
                ) : filteredQuotes.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="py-10 text-center text-slate-400 font-mono">
                      No hay cotizaciones para el filtro seleccionado.
                    </td>
                  </tr>
                ) : (
                  filteredQuotes.map((q) => {
                    const isPinned = pinnedBanks.includes(q.bank_name);
                    const isMyBank = bankMatchesProfile(q.bank_name, userBanks);
                    const myBalanceVes = resolveUserBankBalance(q.bank_name, userBankBalances);
                    const hasBothSides = q.buy_rate > 0 && q.sell_rate > 0;
                    const intraProfitVes = hasBothSides
                      ? (q.sell_rate - q.buy_rate) * amountUsdt
                      : 0;
                    const intraProfitUsd = !hasBothSides
                      ? 0
                      : valuationMode === "PARALELO"
                      ? q.sell_rate > 0
                        ? intraProfitVes / q.sell_rate
                        : 0
                      : bcvUsd > 0
                      ? intraProfitVes / bcvUsd
                      : 0;
                    const isPositive = hasBothSides && q.spread_pct > 0;
                    const isNegativeSpread = hasBothSides && q.sell_rate < q.buy_rate;

                    // Acción de 1 Clic (Deep Linking Inteligente):
                    // Pre-selecciona automáticamente el mejor banco destino (dentro de Mis Bancos si el filtro de perfil está activo)
                    const allQuotes = isMyBanksActive
                      ? filteredQuotes
                      : uniqueQuotes.length
                      ? uniqueQuotes
                      : [q];
                    const { bestTargetBank, bestTargetSellRate } = resolveBestExitRoute({
                      sourceQuote: q,
                      candidates: allQuotes,
                      amountUsdt,
                      perspective: perspective as OrderRole,
                      merchantTier,
                      customMakerFeePct,
                    });

                    const simHref = `/calculator?buyBank=${encodeURIComponent(
                      q.bank_name
                    )}&buyRate=${q.buy_rate.toFixed(2)}&sellBank=${encodeURIComponent(
                      bestTargetBank
                    )}&sellRate=${bestTargetSellRate.toFixed(2)}&amount=${amountUsdt}&role=${perspective}`;

                    return (
                      <tr
                        key={q.bank_name}
                        className={`hover:bg-surface-container/70 transition-colors ${
                          isPinned || isMyBank ? "bg-primary-container/5" : ""
                        }`}
                      >
                        <td className="py-3 px-4 font-semibold text-white">
                          <div className="flex items-center gap-2.5">
                            <button
                              type="button"
                              onClick={() => togglePinBank(q.bank_name)}
                              title={
                                isPinned
                                  ? "Desfijar banco de la parte superior"
                                  : "Fijar banco favorito en la parte superior"
                              }
                              className={`p-1 rounded transition-colors cursor-pointer ${
                                isPinned
                                  ? "text-primary bg-primary-container/20 border border-primary-container/40"
                                  : "text-slate-400 hover:text-white hover:bg-surface-container-high"
                              }`}
                            >
                              <span className="material-symbols-outlined text-[15px]">
                                push_pin
                              </span>
                            </button>
                            <BankLogo bankName={q.bank_name} size={28} />
                            <div>
                              <div className="flex items-center gap-1.5 flex-wrap">
                                <span>{q.bank_name}</span>
                                {isMyBank && (
                                  <span className="px-1.5 py-0.2 rounded bg-primary-container/20 text-primary text-[9px] font-mono uppercase font-bold">
                                    ★ Tu banco
                                  </span>
                                )}
                                {isMyBank && myBalanceVes > 0 && (
                                  <span className="px-1.5 py-0.2 rounded bg-tertiary/15 text-tertiary text-[9px] font-mono tabular-nums">
                                    Saldo: Bs. {myBalanceVes.toLocaleString("es-VE", { maximumFractionDigits: 0 })}
                                  </span>
                                )}
                                {isPinned && (
                                  <span className="px-1.5 py-0.2 rounded bg-primary-container/20 text-primary text-[9px] font-mono uppercase">
                                    Fijado
                                  </span>
                                )}
                                {isNegativeSpread && (
                                  <span className="px-1.5 py-0.2 rounded bg-error/20 text-error text-[9px] font-mono uppercase">
                                    Tasa Invertida
                                  </span>
                                )}
                              </div>
                              <div className="text-[11px] font-mono text-slate-300">
                                {bestTargetBank === q.bank_name
                                  ? "Intrabanco 0% comisión"
                                  : `Ruta óptima → ${bestTargetBank} (0,30% PM)`}
                              </div>
                            </div>
                          </div>
                        </td>
                        <td className="py-3 px-4 text-right font-mono tabular-nums text-slate-200">
                          {q.buy_rate > 0 ? (
                            `Bs. ${q.buy_rate.toFixed(2)}`
                          ) : (
                            <span className="text-slate-500 text-[11px]">Sin oferta</span>
                          )}
                        </td>
                        <td className="py-3 px-4 text-right font-mono tabular-nums text-white font-semibold">
                          {q.sell_rate > 0 ? (
                            `Bs. ${q.sell_rate.toFixed(2)}`
                          ) : (
                            <span className="text-slate-500 text-[11px] font-normal">Sin oferta</span>
                          )}
                        </td>
                        <td className="py-3 px-4 text-right font-mono tabular-nums">
                          {hasBothSides ? (
                            <>
                              <span
                                className={`inline-flex items-center px-2 py-0.5 rounded text-[11px] font-semibold ${
                                  isPositive
                                    ? "bg-tertiary/15 text-tertiary"
                                    : "bg-error/15 text-error"
                                }`}
                              >
                                {q.spread_pct >= 0 ? "+" : ""}
                                {q.spread_pct.toFixed(2)}%
                              </span>
                              <div className="text-[11px] text-slate-300 mt-0.5">
                                {q.spread_ves >= 0 ? "+" : ""}Bs. {q.spread_ves.toFixed(2)}
                              </div>
                            </>
                          ) : (
                            <span className="text-slate-500 text-[11px]">1 punta</span>
                          )}
                        </td>
                        <td
                          className={`py-3 px-4 text-right font-mono tabular-nums font-semibold ${
                            intraProfitVes > 0 ? "text-tertiary" : "text-slate-300"
                          }`}
                        >
                          {hasBothSides ? (
                            <>
                              <div>
                                {intraProfitUsd >= 0 ? "+" : ""}
                                {intraProfitUsd.toFixed(2)}{" "}
                                {valuationMode === "PARALELO" ? "USDT" : "USD"}
                              </div>
                              <div className="text-[11px] text-slate-300 font-normal">
                                {intraProfitVes >= 0 ? "+" : ""}Bs. {intraProfitVes.toFixed(2)}
                              </div>
                            </>
                          ) : (
                            <span className="text-slate-500 text-[11px] font-normal">--</span>
                          )}
                        </td>
                        <td className="py-3 px-4">
                          <div className="flex items-center gap-2">
                            <div className="w-20 h-1.5 rounded-full bg-slate-800 overflow-hidden">
                              <div
                                className="h-full bg-secondary rounded-full"
                                style={{
                                  width: `${Math.min(100, Math.max(10, q.liquidity_pct))}%`,
                                }}
                              />
                            </div>
                            <span className="text-[11px] font-mono text-slate-300 tabular-nums">
                              {q.total_ads} anuncios
                            </span>
                          </div>
                        </td>
                        <td className="py-3 px-4 text-right">
                          <Link
                            href={simHref}
                            title={`Simular compra en ${q.bank_name} y venta óptima en ${bestTargetBank}`}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-surface-container-high hover:bg-primary-container text-slate-200 hover:text-on-primary border border-slate-700 hover:border-primary-container text-[11px] font-mono font-semibold transition-colors duration-150 whitespace-nowrap"
                          >
                            <span>Simular</span>
                            <span className="material-symbols-outlined text-[14px]">
                              north_east
                            </span>
                          </Link>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </section>
        )}

        {/* Mejores 3 Rutas (1 columna completa en móvil sin recorte, 3 en escritorio) */}
        <section className="space-y-3 defer-render">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <h2 className="text-sm font-bold text-white flex items-center gap-2 flex-wrap">
              <span className="material-symbols-outlined text-[18px] text-tertiary">
                hub
              </span>
              <span>Mejores 3 rutas</span>
              {isMaker && (
                <div className="inline-flex items-center gap-1 bg-surface-container border border-[#1e2430] rounded-lg px-1.5 py-0.5">
                  <BinanceTierBadge tier={merchantTier} size={15} />
                  <select
                    aria-label="Nivel de comerciante Binance para cálculo de rutas"
                    value={merchantTier}
                    onChange={(e) => handleChangeMatrixTier(e.target.value as MerchantTier)}
                    className="bg-transparent text-[10px] font-mono text-slate-200 focus:outline-none cursor-pointer"
                  >
                    {MERCHANT_TIERS.map((t) => (
                      <option key={t.id} value={t.id} className="bg-[#0a0e13] text-white">
                        {t.shortLabel} ({t.id === "CUSTOM" ? formatFeePct(customMakerFeePct) : formatFeePct(0.25 * (1 - t.discountPct / 100))})
                      </option>
                    ))}
                  </select>
                </div>
              )}
            </h2>
            {userBanks.length > 0 && (
              <button
                type="button"
                onClick={() =>
                  setProfileMode((prev) => (prev === "MY_BANKS" ? "ALL_BANKS" : "MY_BANKS"))
                }
                className="text-xs font-mono text-primary hover:underline cursor-pointer"
              >
                {isMyBanksActive ? "Ver todos" : "Solo mis bancos"}
              </button>
            )}
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-3 gap-3">
            {topRoutes.map((route, idx) => {
              const simUrl = `/calculator?buyBank=${encodeURIComponent(
                route.buyBank
              )}&buyRate=${route.buyRate.toFixed(2)}&sellBank=${encodeURIComponent(
                route.sellBank
              )}&sellRate=${route.sellRate.toFixed(2)}&amount=${amountUsdt}&role=${perspective}`;

              return (
                <article
                  key={route.id}
                  className={`p-3.5 sm:p-4 rounded-xl border min-w-0 flex flex-col justify-between gap-3 sm:gap-4 ${
                    idx === 0
                      ? "bg-surface-container border-primary-container/40"
                      : "bg-surface-container-low border-[#1e2430]"
                  }`}
                >
                  <div className="min-w-0">
                    <div className="flex items-center justify-between gap-1.5 mb-2.5 sm:mb-3 min-w-0">
                      <span
                        className={`px-2 py-0.5 rounded text-[10px] font-mono font-bold uppercase truncate ${
                          idx === 0
                            ? "bg-primary-container text-on-primary"
                            : "bg-surface-container-high text-slate-300"
                        }`}
                      >
                        #{idx + 1} {route.isSameBank ? "Intrabanco 0%" : "Interbanco 0,30%"}
                      </span>
                      <span
                        className={`text-sm font-mono font-bold tabular-nums shrink-0 ${
                          route.netRoiPct > 0 ? "text-tertiary" : "text-error"
                        }`}
                      >
                        {route.netRoiPct >= 0 ? "+" : ""}
                        {route.netRoiPct.toFixed(2)}%
                      </span>
                    </div>

                    {route.availableBuyVes > 0 && (
                      <div
                        className={`mb-2 px-2 py-0.5 rounded text-[10px] font-mono flex items-center justify-between gap-1 truncate ${
                          route.hasSufficientBalance
                            ? "bg-tertiary/15 text-tertiary border border-tertiary/30"
                            : "bg-amber-500/15 text-amber-300 border border-amber-500/30"
                        }`}
                      >
                        <span className="truncate">
                          {route.hasSufficientBalance ? "✓ Capital cubierto" : "Saldo parcial"}
                        </span>
                        <span className="tabular-nums shrink-0">
                          Bs. {route.availableBuyVes.toLocaleString("es-VE", { maximumFractionDigits: 0 })}
                        </span>
                      </div>
                    )}

                    <div className="grid grid-cols-2 gap-2 p-2.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs">
                      <div className="min-w-0">
                        <div className="text-[10px] font-mono text-slate-400 truncate">
                          Compras en
                        </div>
                        <div className="font-semibold text-white truncate mt-0.5 flex items-center gap-1.5">
                          <BankLogo bankName={route.buyBank} size={18} />
                          <span className="truncate">{route.buyBank}</span>
                        </div>
                        <div className="font-mono text-slate-300 tabular-nums truncate">
                          Bs. {route.buyRate.toFixed(2)}
                        </div>
                      </div>
                      <div className="border-l border-[#1e2430] pl-2.5 min-w-0">
                        <div className="text-[10px] font-mono text-slate-400 truncate">
                          Vendes en
                        </div>
                        <div className="font-semibold text-white truncate mt-0.5 flex items-center gap-1.5">
                          <BankLogo bankName={route.sellBank} size={18} />
                          <span className="truncate">{route.sellBank}</span>
                        </div>
                        <div className="font-mono text-primary tabular-nums truncate">
                          Bs. {route.sellRate.toFixed(2)}
                        </div>
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center justify-between gap-2 pt-2 border-t border-[#1e2430] min-w-0">
                    <div className="text-xs font-mono tabular-nums truncate">
                      <span className="text-slate-400">Neto: </span>
                      <span
                        className={`font-bold ${
                          route.netProfitVes > 0 ? "text-tertiary" : "text-error"
                        }`}
                      >
                        {route.netProfitUsdt >= 0 ? "+" : ""}
                        {route.netProfitUsdt.toFixed(2)} USDT
                      </span>
                    </div>
                    <Link
                      href={simUrl}
                      className={`px-3 py-1.5 rounded-lg text-xs font-bold transition-[filter,border-color,color] duration-150 flex items-center gap-1 shrink-0 ${
                        idx === 0
                          ? "bg-primary-container text-on-primary hover:brightness-110"
                          : "bg-surface-container-high border border-slate-700 text-slate-200 hover:border-primary-container/50 hover:text-white"
                      }`}
                    >
                      <span>Simular</span>
                      <span className="material-symbols-outlined text-[14px] sm:text-[15px]">
                        calculate
                      </span>
                    </Link>
                  </div>
                </article>
              );
            })}
          </div>
        </section>
      </div>
    </AppShell>
  );
}

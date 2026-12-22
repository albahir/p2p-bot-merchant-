"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { AppShell } from "@/components/app-shell";
import { BankLogo } from "@/components/bank-logo";
import { CryptoIcon } from "@/components/crypto-icon";
import { StatementImportModal } from "@/components/statement-import-modal";
import { pushAppNotification } from "@/lib/notifications";
import {
  FiscalSummary,
  OrderItem,
  OrderListResponse,
  OrderSortBy,
  StatementCommitResponse,
  StatementPreviewResponse,
  User,
  VENEZUELAN_BANK_CATALOG,
  downloadOrdersAuditCsv,
  downloadOrdersExport,
  getCachedApiResponse,
  getCachedApiResponseByPrefix,
  getCurrentUser,
  getFiscalSummary,
  getOrders,
  getOrdersCalculationAudit,
  type OrdersAuditResponse,
  buildFiscalSummaryPath,
  previewBankStatement,
  reconcileOrphanVouchers,
  syncOrders,
  uploadOrdersFile,
  getCachedApiData,
  setCachedApiData,
} from "@/lib/api";
import { getIslrProjection, type IslrProjection } from "@/lib/api";

type CostMethod = "FIFO" | "AVERAGE";
type TradeFilter = "ALL" | "BUY" | "SELL";
type StatusFilter = "COMPLETED" | "ALL" | "CANCELLED" | "UNPAID";
type DatePreset = "ALL" | "TODAY" | "7D" | "30D" | "90D" | "180D" | "MONTH";

const SYNC_WINDOWS = [
  { label: "7d", days: 7 },
  { label: "30d", days: 30 },
  { label: "90d", days: 90 },
  { label: "180d", days: 180 },
  { label: "365d", days: 365 },
];

const LIVE_POLL_INTERVAL_MS = 30_000;

function formatVetDate(date: Date): string {
  try {
    return new Intl.DateTimeFormat("en-CA", {
      timeZone: "America/Caracas",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(date);
  } catch {
    const vet = new Date(date.getTime() - 4 * 60 * 60 * 1000);
    return vet.toISOString().slice(0, 10);
  }
}

function formatVetTime(date: Date): string {
  try {
    return new Intl.DateTimeFormat("es-VE", {
      timeZone: "America/Caracas",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    }).format(date);
  } catch {
    return date.toTimeString().slice(0, 8);
  }
}

function getVetDatePresetRange(preset: DatePreset): { from: string; to: string } {
  if (preset === "ALL") return { from: "", to: "" };
  const now = new Date();
  const todayStr = formatVetDate(now);
  if (preset === "TODAY") {
    return { from: todayStr, to: todayStr };
  }
  if (preset === "7D") {
    const start = new Date(now.getTime() - 6 * 24 * 60 * 60 * 1000);
    return { from: formatVetDate(start), to: todayStr };
  }
  if (preset === "30D") {
    const start = new Date(now.getTime() - 29 * 24 * 60 * 60 * 1000);
    return { from: formatVetDate(start), to: todayStr };
  }
  if (preset === "90D") {
    const start = new Date(now.getTime() - 89 * 24 * 60 * 60 * 1000);
    return { from: formatVetDate(start), to: todayStr };
  }
  if (preset === "180D") {
    const start = new Date(now.getTime() - 179 * 24 * 60 * 60 * 1000);
    return { from: formatVetDate(start), to: todayStr };
  }
  // MONTH: desde el día 1 del mes actual en hora VET (UTC-4)
  return { from: `${todayStr.slice(0, 7)}-01`, to: todayStr };
}

export default function OrdersPage() {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const statementInputRef = useRef<HTMLInputElement>(null);
  const syncInFlightRef = useRef<boolean>(false);
  const initialUser = null;
  const initialOrdersRes: OrderListResponse | null = null;
  const initialSummary: FiscalSummary | null = null;

  const [user, setUser] = useState<User | null>(initialUser);

  useEffect(() => {
    const cachedU = getCurrentUser();
    if (cachedU) setUser(cachedU);
    const cachedOrders = getCachedApiResponseByPrefix<OrderListResponse>("/api/orders?");
    if (cachedOrders && cachedOrders.items?.length) {
      setOrders(cachedOrders.items);
      setTotalOrders(cachedOrders.total || cachedOrders.items.length);
      setFilteredAvgUnitPrice(cachedOrders.filtered_avg_unit_price ?? null);
    }

  }, []);
  const [orders, setOrders] = useState<OrderItem[]>([]);
  const [totalOrders, setTotalOrders] = useState<number>(0);
  const [filteredAvgUnitPrice, setFilteredAvgUnitPrice] = useState<number | null>(
    null
  );
  const [page, setPage] = useState<number>(1);
  const pageSize = 20;

  const [tradeFilter, setTradeFilter] = useState<TradeFilter>("ALL");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("COMPLETED");
  const [bankFilter, setBankFilter] = useState<string>("");
  const [datePreset, setDatePreset] = useState<DatePreset>("ALL");
  const [showFilters, setShowFilters] = useState<boolean>(false);
  const [dateFrom, setDateFrom] = useState<string>("");
  const [dateTo, setDateTo] = useState<string>("");
  const [minAmount, setMinAmount] = useState<string>("");
  const [maxAmount, setMaxAmount] = useState<string>("");
  const [sortBy, setSortBy] = useState<OrderSortBy>("date_desc");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [bankReconFilter, setBankReconFilter] = useState<"ALL" | "RECONCILED" | "UNRECONCILED">("ALL");
  const [assetFilter, setAssetFilter] = useState<string>("ALL");
  const [costMethod, setCostMethod] = useState<CostMethod>("FIFO");
  const [syncDays, setSyncDays] = useState<number>(30);
  const [includeNonCompletedCsv, setIncludeNonCompletedCsv] = useState<boolean>(true);

  const [fiscalSummary, setFiscalSummary] = useState<FiscalSummary | null>(initialSummary);
  const [islrProjection, setIslrProjection] = useState<IslrProjection | null>(null);

  useEffect(() => {
    const netProfit = fiscalSummary?.net_profit_ves ?? 0;
    if (netProfit <= 0) {
      setIslrProjection(null);
      return;
    }
    let periodDays: number | undefined;
    if (dateFrom && dateTo) {
      const ms = new Date(`${dateTo}T00:00:00Z`).getTime() - new Date(`${dateFrom}T00:00:00Z`).getTime();
      if (Number.isFinite(ms) && ms >= 0) {
        periodDays = Math.max(1, Math.round(ms / 86_400_000) + 1);
      }
    }
    let cancelled = false;
    getIslrProjection({
      net_profit_ves: netProfit,
      taxpayer_type: "NATURAL",
      ut_value_ves: 43,
      missing_cost_basis_qty: fiscalSummary?.uncovered_usdt ?? (fiscalSummary?.has_missing_cost_basis ? 1 : 0),
      bank_reconciled: Boolean((fiscalSummary?.bank_fees_ves ?? 0) > 0),
      period_days: periodDays,
    })
      .then((res) => {
        if (!cancelled) setIslrProjection(res);
      })
      .catch(() => {
        if (!cancelled) setIslrProjection(null);
      });
    return () => {
      cancelled = true;
    };
  }, [
    fiscalSummary?.net_profit_ves,
    fiscalSummary?.has_missing_cost_basis,
    fiscalSummary?.uncovered_usdt,
    fiscalSummary?.bank_fees_ves,
    dateFrom,
    dateTo,
  ]);

  const [loading, setLoading] = useState<boolean>(!initialOrdersRes);
  const [summaryLoading, setSummaryLoading] = useState<boolean>(false);
  const [isSyncing, setIsSyncing] = useState<boolean>(false);
  const [liveMode, setLiveMode] = useState<boolean>(false);
  const [liveSyncing, setLiveSyncing] = useState<boolean>(false);
  const [lastLiveSyncAt, setLastLiveSyncAt] = useState<string | null>(null);
  const [isUploading, setIsUploading] = useState<boolean>(false);
  const [uploadingStatement, setUploadingStatement] = useState<boolean>(false);
  const [statementProgress, setStatementProgress] = useState<string | null>(null);
  const [statementPreview, setStatementPreview] = useState<StatementPreviewResponse | null>(null);
  const [statementSourceFile, setStatementSourceFile] = useState<File | null>(null);
  const [reconcilingBank, setReconcilingBank] = useState<boolean>(false);
  const [showSupportGuideModal, setShowSupportGuideModal] = useState<boolean>(false);
  const [showCalcAuditModal, setShowCalcAuditModal] = useState<boolean>(false);
  const [calcAuditData, setCalcAuditData] = useState<OrdersAuditResponse | null>(null);
  const [loadingCalcAudit, setLoadingCalcAudit] = useState<boolean>(false);
  const [calcAuditPage, setCalcAuditPage] = useState<number>(1);
  const [calcAuditEventKind, setCalcAuditEventKind] = useState<string>("ALL");
  const [calcAuditStatus, setCalcAuditStatus] = useState<string>("ALL");
  const [calcAuditSortOrder, setCalcAuditSortOrder] = useState<"asc" | "desc">("desc");
  const [calcAuditQuery, setCalcAuditQuery] = useState<string>("");
  const [feedback, setFeedback] = useState<{
    type: "success" | "error";
    text: string;
  } | null>(null);

  const hasActiveFilters = useMemo(() => {
    return Boolean(
      tradeFilter !== "ALL" ||
        statusFilter !== "COMPLETED" ||
        bankFilter ||
        dateFrom ||
        dateTo ||
        minAmount.trim() ||
        maxAmount.trim() ||
        sortBy !== "date_desc" ||
        searchQuery.trim() ||
        bankReconFilter !== "ALL"
    );
  }, [
    tradeFilter,
    statusFilter,
    bankFilter,
    dateFrom,
    dateTo,
    minAmount,
    maxAmount,
    sortBy,
    searchQuery,
    bankReconFilter,
  ]);

  function buildOrdersAuditParams(
    targetPage: number = calcAuditPage,
    overrideKind: string = calcAuditEventKind,
    overrideStatus: string = calcAuditStatus,
    overrideSort: "asc" | "desc" = calcAuditSortOrder,
    overrideQuery: string = calcAuditQuery
  ) {
    const cleanMin = minAmount.trim() ? Number(minAmount) : undefined;
    const cleanMax = maxAmount.trim() ? Number(maxAmount) : undefined;
    const cleanSearch = searchQuery.trim() || undefined;
    const isAllTime = !dateFrom && !dateTo;
    return {
      cost_method: costMethod === "AVERAGE" ? "AVG" : "FIFO",
      trade_type: tradeFilter === "ALL" ? undefined : tradeFilter,
      order_status: statusFilter,
      payment_method: bankFilter || undefined,
      date_from: dateFrom || undefined,
      date_to: dateTo || undefined,
      min_amount: cleanMin,
      max_amount: cleanMax,
      search: cleanSearch,
      asset: assetFilter,
      all_time: isAllTime,
      event_kind: overrideKind,
      audit_status: overrideStatus,
      audit_query: overrideQuery.trim() || undefined,
      sort_order: overrideSort,
      page: targetPage,
      page_size: 100,
    };
  }

  async function loadOrdersAuditModal(
    targetPage: number = 1,
    overrideKind: string = calcAuditEventKind,
    overrideStatus: string = calcAuditStatus,
    overrideSort: "asc" | "desc" = calcAuditSortOrder,
    overrideQuery: string = calcAuditQuery
  ) {
    setShowCalcAuditModal(true);
    setLoadingCalcAudit(true);
    setCalcAuditPage(targetPage);
    try {
      const res = await getOrdersCalculationAudit(
        buildOrdersAuditParams(targetPage, overrideKind, overrideStatus, overrideSort, overrideQuery)
      );
      setCalcAuditData(res);
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "No se pudo cargar el auditor de cálculos PEPS y comisiones.",
      });
    } finally {
      setLoadingCalcAudit(false);
    }
  }

  function handleResetFilters() {
    setPage(1);
    setTradeFilter("ALL");
    setStatusFilter("COMPLETED");
    setBankFilter("");
    setDatePreset("ALL");
    setDateFrom("");
    setDateTo("");
    setMinAmount("");
    setMaxAmount("");
    setSortBy("date_desc");
    setSearchQuery("");
    setBankReconFilter("ALL");
  }

  function handleApplyDatePreset(preset: DatePreset) {
    const range = getVetDatePresetRange(preset);
    setPage(1);
    setDatePreset(preset);
    setDateFrom(range.from);
    setDateTo(range.to);
  }

  const latestLoadRef = useRef<number>(0);
  const activeAbortRef = useRef<AbortController | null>(null);

  const loadOrdersAndSummary = useCallback(
    async (opts?: { silent?: boolean; fresh?: boolean }) => {
      const current = getCurrentUser();
      setUser(current);
      if (!current || current.role === "INVITADO") {
        setLoading(false);
        return;
      }

      activeAbortRef.current?.abort();
      const controller = new AbortController();
      activeAbortRef.current = controller;

      const requestId = ++latestLoadRef.current;
      const apiMethod = costMethod === "AVERAGE" ? "AVG" : "FIFO";
      const parsedMin = minAmount.trim() !== "" ? Number(minAmount) : undefined;
      const parsedMax = maxAmount.trim() !== "" ? Number(maxAmount) : undefined;
      const cleanMin =
        parsedMin !== undefined && Number.isFinite(parsedMin) && parsedMin >= 0
          ? parsedMin
          : undefined;
      const cleanMax =
        parsedMax !== undefined && Number.isFinite(parsedMax) && parsedMax >= 0
          ? parsedMax
          : undefined;
      const cleanSearch = searchQuery.trim() || undefined;
      const cleanStatus = statusFilter === "ALL" ? undefined : statusFilter;
      const cleanTrade = tradeFilter === "ALL" ? undefined : tradeFilter;
      const isAllTime = !dateFrom && !dateTo && datePreset === "ALL";
      const sharedFilters = {
        trade_type: cleanTrade,
        order_status: cleanStatus,
        payment_method: bankFilter || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        min_amount: cleanMin,
        max_amount: cleanMax,
        search: cleanSearch,
        asset: assetFilter,
      };
      const summaryCachePath = buildFiscalSummaryPath(undefined, undefined, undefined, apiMethod, {
        ...sharedFilters,
        all_time: isAllTime,
      });
      const cachedSummary = opts?.fresh ? null : getCachedApiResponse<FiscalSummary>(summaryCachePath);
      if (cachedSummary) {
        setFiscalSummary(cachedSummary);
        setSummaryLoading(false);
      } else if (!opts?.silent) {
        setSummaryLoading(true);
      }
      if (!opts?.silent && !cachedSummary) {
        setLoading(true);
      }
      try {
        const ordersPromise = getOrders({
          page,
          page_size: pageSize,
          ...sharedFilters,
          sort_by: sortBy,
          bank_reconciliation: bankReconFilter,
          fresh: opts?.fresh,
          signal: controller.signal,
        }).then((ordersRes) => {
          if (requestId !== latestLoadRef.current || controller.signal.aborted) return;
          setOrders(ordersRes.items || []);
          setTotalOrders(ordersRes.total || 0);
          setFilteredAvgUnitPrice(
            ordersRes.filtered_avg_unit_price !== undefined
              ? ordersRes.filtered_avg_unit_price
              : null
          );
          setLoading(false);
        });

        const summaryPromise = getFiscalSummary(
          undefined,
          undefined,
          undefined,
          apiMethod,
          {
            ...sharedFilters,
            all_time: isAllTime,
          },
          { signal: controller.signal, fresh: opts?.fresh }
        )
          .then((summaryRes) => {
            if (requestId !== latestLoadRef.current || controller.signal.aborted) return;
            setFiscalSummary(summaryRes);
          })
          .catch((err: any) => {
            if (err?.name === "AbortError" || controller.signal.aborted || requestId !== latestLoadRef.current) {
              return;
            }
            setFiscalSummary(null);
            setFeedback({
              type: "error",
              text: "No se pudo actualizar el resumen fiscal para el filtro seleccionado.",
            });
          })
          .finally(() => {
            if (requestId === latestLoadRef.current && !controller.signal.aborted) {
              setSummaryLoading(false);
            }
          });

        await Promise.all([ordersPromise, summaryPromise]);
      } catch (err: any) {
        if (err?.name === "AbortError" || controller.signal.aborted || requestId !== latestLoadRef.current) {
          return;
        }
        setFeedback({
          type: "error",
          text: err.message || "Error consultando historial de órdenes P2P.",
        });
      } finally {
        if (requestId === latestLoadRef.current && !controller.signal.aborted) {
          setLoading(false);
          setSummaryLoading(false);
        }
      }
    },
    [
      page,
      tradeFilter,
      statusFilter,
      bankFilter,
      datePreset,
      dateFrom,
      dateTo,
      minAmount,
      maxAmount,
      sortBy,
      searchQuery,
      bankReconFilter,
      assetFilter,
      costMethod,
    ]
  );

  useEffect(() => {
    loadOrdersAndSummary();
    return () => {
      activeAbortRef.current?.abort();
    };
  }, [loadOrdersAndSummary]);

  const lastPepsNotifKeyRef = useRef<string>("");
  useEffect(() => {
    if (!fiscalSummary || summaryLoading) return;
    const uncoveredAmt = Number(fiscalSummary.uncovered_usdt ?? 0);
    const hasMissing = Boolean(fiscalSummary.has_missing_cost_basis) || uncoveredAmt > 1e-4;
    const pendingDep = Number(fiscalSummary.pending_deposits_count ?? 0);
    const pendingWdr = Number(fiscalSummary.pending_withdrawals_count ?? 0);
    const convShort = Number(fiscalSummary.convert_shortfall_count ?? 0);
    const agedLots = Boolean(fiscalSummary.aged_peps_lots_warning);
    const invWarnings = fiscalSummary.inventory_warnings ?? [];
    const notifKey = `${uncoveredAmt.toFixed(2)}|${fiscalSummary.uncovered_date_from ?? ""}|${fiscalSummary.uncovered_date_to ?? ""}|${pendingDep}|${pendingWdr}|${convShort}|${agedLots ? fiscalSummary.max_consumed_lot_age_days : 0}|${invWarnings.length}`;
    if (notifKey === lastPepsNotifKeyRef.current) return;
    lastPepsNotifKeyRef.current = notifKey;

    if (!hasMissing && pendingDep === 0 && pendingWdr === 0 && convShort === 0 && !agedLots && invWarnings.length === 0) return;

    const details: string[] = [];
    if (hasMissing) {
      const rangeStr =
        fiscalSummary.uncovered_date_from && fiscalSummary.uncovered_date_to
          ? `entre ${fiscalSummary.uncovered_date_from} y ${fiscalSummary.uncovered_date_to} (VET)`
          : "en ventas históricas";
      details.push(
        `Vacío PEPS: ${uncoveredAmt.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 4 })} USDT en ${fiscalSummary.uncovered_orders_count ?? 0} venta(s) ${rangeStr} superaron el inventario acumulado en ese momento.`
      );
    }
    if (pendingDep > 0 || pendingWdr > 0) {
      details.push(
        `Movimientos sin clasificar en Contabilidad → Movimientos USDT: ${pendingDep} depósito(s) (${(fiscalSummary.pending_deposits_crypto ?? 0).toLocaleString("es-VE", { maximumFractionDigits: 2 })} USDT) y ${pendingWdr} retiro(s) (${(fiscalSummary.pending_withdrawals_crypto ?? 0).toLocaleString("es-VE", { maximumFractionDigits: 2 })} USDT). Mientras sigan pendientes, no suman al Kardex.`
      );
    }
    if (convShort > 0) {
      details.push(
        `Convert sin lote previo: ${convShort} conversión(es) (~${(fiscalSummary.convert_shortfall_crypto ?? 0).toLocaleString("es-VE", { maximumFractionDigits: 2 })} USDC/cripto) ocurrieron antes de tener saldo registrado en esa moneda.`
      );
    }
    if (fiscalSummary.needs_csv_over_180d) {
      details.push(
        "No hay compras P2P previas a 180 días en el historial; si operabas antes de esa fecha, sube el CSV (.csv/.xlsx) de Binance Web."
      );
    } else if (hasMissing) {
      details.push(
        `Solución: registra tu Saldo Inicial de USDT al ${fiscalSummary.uncovered_date_from || "inicio del período"} en Contabilidad o clasifica los depósitos pendientes de esas fechas.`
      );
    }
    if (agedLots && !hasMissing) {
      details.push(
        `Cola PEPS envejecida: ${(fiscalSummary.aged_lots_pct ?? 0).toFixed(1)}% de ventas consumió lotes de hasta ${Math.round(fiscalSummary.max_consumed_lot_age_days ?? 0)} días (revisa salidas Pay/on-chain pendientes o fija fecha de corte).`
      );
    }
    for (const w of invWarnings.slice(0, 2)) {
      if (w.includes("inventario insuficiente en PEPS") || w.includes("CONVERT:")) continue;
      if (!details.some((d) => d === w)) details.push(w);
    }

    pushAppNotification({
      id: "orders-peps-diagnostic",
      title: hasMissing
        ? `Faltan ${uncoveredAmt.toLocaleString("es-VE", { maximumFractionDigits: 2 })} USDT de costo base PEPS`
        : agedLots
        ? "Cola PEPS con lotes antiguos (>30d)"
        : "Movimientos cripto pendientes en Kardex",
      message:
        fiscalSummary.uncovered_date_from && fiscalSummary.uncovered_date_to
          ? `Rango afectado: ${fiscalSummary.uncovered_date_from} → ${fiscalSummary.uncovered_date_to}.`
          : agedLots
          ? "La utilidad PEPS incluye devaluación acumulada; revisa el Spread del rango o fija corte en Contabilidad."
          : "Revisa el origen del faltante o clasifica los movimientos pendientes.",
      details,
      tone: "warning",
      status: "pending",
      href: "/accounting",
      showToast: true,
    });
  }, [fiscalSummary, summaryLoading]);

  // Modo En Vivo (30s): sondeo ligero de las últimas 24h (solo 2 peticiones API, peso 2/5000).
  // Se pausa automáticamente en pestañas ocultas y se detiene Fail-Closed si falla Binance.
  useEffect(() => {
    if (!liveMode || !user || user.role === "INVITADO") return;

    let cancelled = false;

    const runLiveCheck = async () => {
      if (cancelled) return;
      if (typeof document !== "undefined" && document.visibilityState !== "visible") {
        return;
      }
      if (syncInFlightRef.current) return;

      syncInFlightRef.current = true;
      setLiveSyncing(true);
      try {
        const res = await syncOrders(1, undefined, undefined, undefined, null, true);
        if (cancelled) return;
        setLastLiveSyncAt(formatVetTime(new Date()));
        const inserted = res.orders_inserted || 0;
        const updated = res.orders_updated || 0;
        if (inserted > 0 || updated > 0) {
          await loadOrdersAndSummary({ silent: true, fresh: true });
          if (!cancelled) {
            setFeedback({
              type: "success",
              text: `En vivo: ${inserted} orden(es) nueva(s)${
                updated > 0 ? ` y ${updated} actualizada(s)` : ""
              } cargadas desde Binance P2P.`,
            });
          }
        }
      } catch (err: any) {
        if (!cancelled) {
          setLiveMode(false);
          setFeedback({
            type: "error",
            text: `Modo En Vivo detenido (Fail-Closed): ${
              err.message || "verifica tus API Keys de Binance en Configuración."
            }`,
          });
        }
      } finally {
        syncInFlightRef.current = false;
        if (!cancelled) setLiveSyncing(false);
      }
    };

    void runLiveCheck();
    const timer = window.setInterval(() => {
      void runLiveCheck();
    }, LIVE_POLL_INTERVAL_MS);

    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        void runLiveCheck();
      }
    };
    document.addEventListener("visibilitychange", onVisibilityChange);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [liveMode, user, loadOrdersAndSummary]);

  async function handleSyncBinance() {
    if (syncInFlightRef.current) return;
    setFeedback(null);
    syncInFlightRef.current = true;
    setIsSyncing(true);
    try {
      const res = await syncOrders(
        syncDays,
        tradeFilter === "ALL" ? undefined : tradeFilter,
        undefined,
        undefined,
        null,
        !includeNonCompletedCsv
      );
      const matchedPreset: DatePreset | null =
        syncDays === 7
          ? "7D"
          : syncDays === 30
          ? "30D"
          : syncDays === 90
          ? "90D"
          : syncDays === 180
          ? "180D"
          : null;
      const targetRange = matchedPreset ? getVetDatePresetRange(matchedPreset) : null;
      const syncMsg =
        res?.message ||
        `Sincronización oficial Binance (${syncDays} días) completada.`;
      setFeedback({
        type: "success",
        text: matchedPreset
          ? `${syncMsg} Vista calculada para los últimos ${syncDays} días.`
          : syncMsg,
      });
      const syncDetails: string[] = [];
      if ((res?.convert_pairs_synced ?? 0) > 0) {
        syncDetails.push(
          `Convert 365d: ${res.convert_pairs_synced} pares sincronizados${res.convert_oldest_at ? ` (desde ${res.convert_oldest_at})` : ""}.`
        );
      }
      if (res?.needs_csv_over_180d || res?.days_clamped) {
        syncDetails.push(
          "Binance API limita P2P a 180 días: si operas desde hace más tiempo, importa el CSV/Excel de Binance Web."
        );
      }
      pushAppNotification({
        id: "orders-sync-latest",
        title: syncDays >= 365 ? "Sincronización 365d (P2P + Convert)" : "Órdenes P2P sincronizadas",
        message: syncMsg,
        details: syncDetails,
        tone: res?.needs_csv_over_180d ? "warning" : "success",
        status: res?.needs_csv_over_180d ? "pending" : "classified",
        href: "/orders",
      });
      if (
        matchedPreset &&
        targetRange &&
        (datePreset !== matchedPreset ||
          dateFrom !== targetRange.from ||
          dateTo !== targetRange.to)
      ) {
        setPage(1);
        setDatePreset(matchedPreset);
        setDateFrom(targetRange.from);
        setDateTo(targetRange.to);
      } else {
        await loadOrdersAndSummary({ fresh: true });
      }
    } catch (err: any) {
      setFeedback({
        type: "error",
        text:
          err.message ||
          "Fallo en ingesta Binance P2P. Verifica tus API Keys en Configuración.",
      });
    } finally {
      syncInFlightRef.current = false;
      setIsSyncing(false);
    }
  }

  async function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setFeedback(null);
    setIsUploading(true);
    try {
      const res = await uploadOrdersFile(file, {
        onlyCompleted: !includeNonCompletedCsv,
      });
      setFeedback({
        type: "success",
        text:
          res?.message ||
          `Archivo "${file.name}" importado exitosamente al motor fiscal.`,
      });
      await loadOrdersAndSummary();
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "Error al importar archivo CSV/Excel de Binance.",
      });
    } finally {
      setIsUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  async function handleUploadBankStatement(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    if (file.size > 50 * 1024 * 1024) {
      setFeedback({
        type: "error",
        text: "El estado de cuenta supera el límite de 50 MB.",
      });
      if (statementInputRef.current) statementInputRef.current.value = "";
      return;
    }
    setFeedback(null);
    setUploadingStatement(true);
    setStatementProgress("Leyendo estado de cuenta...");
    try {
      const previewRes = await previewBankStatement(file, {
        onProgress: (p) => {
          if (p.pagesTotal > 1 && p.pagesDone > 0) {
            setStatementProgress(`${p.stage}: ${p.pagesDone}/${p.pagesTotal}`);
          } else {
            setStatementProgress(`${p.stage}...`);
          }
        },
      });
      setStatementSourceFile(file);
      setStatementPreview(previewRes);
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "No se pudo leer el estado de cuenta bancario.",
      });
    } finally {
      setUploadingStatement(false);
      setStatementProgress(null);
      if (statementInputRef.current) statementInputRef.current.value = "";
    }
  }

  async function handleAutoReconcileOrders() {
    setFeedback(null);
    setReconcilingBank(true);
    try {
      const res = await reconcileOrphanVouchers(48);
      setFeedback({
        type: "success",
        text:
          res?.message ||
          `Auto-conciliación completada: ${res?.reconciled_count ?? 0} comprobante(s) vinculados.`,
      });
      await loadOrdersAndSummary({ fresh: true });
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "Error auto-conciliando comprobantes bancarios.",
      });
    } finally {
      setReconcilingBank(false);
    }
  }

  const avgUnitPrice = useMemo(() => {
    if (filteredAvgUnitPrice !== null) return filteredAvgUnitPrice;
    return fiscalSummary?.avg_unit_price ?? 0;
  }, [filteredAvgUnitPrice, fiscalSummary?.avg_unit_price]);

  const totalPages = Math.max(1, Math.ceil(totalOrders / pageSize));

  if (!user || user.role === "INVITADO") {
    return (
      <AppShell
        title="Órdenes y ganancias"
        badge="ACCESO RESTRINGIDO"
        subtitle="Acceso disponible para comerciantes o administradores."
      >
        <div className="max-w-lg mx-auto my-12 p-6 rounded-2xl bg-surface-container-low border border-[#1e2430] text-center space-y-4">
          <span className="material-symbols-outlined text-[36px] text-primary">
            lock
          </span>
          <h2 className="text-base font-bold text-white">
            Inicia sesión para continuar
          </h2>
          <p className="text-xs text-slate-400">
            Requiere cuenta de comerciante o administrador.
          </p>
          <div className="flex justify-center gap-3 pt-2">
            <Link
              href="/login"
              className="px-4 py-2 rounded-lg bg-primary-container text-on-primary text-xs font-bold"
            >
              Iniciar sesión
            </Link>
            <Link
              href="/register"
              className="px-4 py-2 rounded-lg bg-surface-container border border-[#1e2430] text-xs text-slate-200"
            >
              Crear cuenta
            </Link>
          </div>
        </div>
      </AppShell>
    );
  }

  return (
    <AppShell
      title="Órdenes y ganancias"
      subtitle="Historial de compras, ventas y utilidad neta."
      actions={
        /* Grupo Único de Exportación Autenticada (Bearer sin fuga de JWT en URL) */
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void loadOrdersAuditModal(1)}
            title="Abre la trazabilidad fila por fila del saldo FIFO previo, lotes agregados/consumidos, PEPS acumulado y comisiones acumuladas"
            className="px-3 py-1.5 rounded-lg bg-primary-container/15 border border-primary-container/40 hover:bg-primary-container/25 text-xs font-mono font-semibold text-primary flex items-center gap-1.5 transition-colors cursor-pointer"
          >
            <span className="material-symbols-outlined text-[16px]">fact_check</span>
            <span>Auditor PEPS / Comisiones</span>
          </button>
          <button
            type="button"
            onClick={async () => {
              try {
                await downloadOrdersExport("csv_semicolon", {
                  trade_type: tradeFilter,
                  order_status: statusFilter,
                  payment_method: bankFilter,
                  date_from: dateFrom,
                  date_to: dateTo,
                  search: searchQuery,
                });
              } catch (err: any) {
                setFeedback({
                  type: "error",
                  text: err.message || "No se pudo exportar el CSV de órdenes.",
                });
              }
            }}
            className="px-3 py-1.5 rounded-lg bg-surface-container border border-[#1e2430] hover:border-secondary/50 text-xs font-mono text-slate-200 flex items-center gap-1.5 transition-colors cursor-pointer"
          >
            <span className="material-symbols-outlined text-[16px] text-secondary">
              download
            </span>
            <span>CSV</span>
          </button>
          <button
            type="button"
            onClick={async () => {
              try {
                await downloadOrdersExport("xlsx", {
                  trade_type: tradeFilter,
                  order_status: statusFilter,
                  payment_method: bankFilter,
                  date_from: dateFrom,
                  date_to: dateTo,
                  search: searchQuery,
                });
              } catch (err: any) {
                setFeedback({
                  type: "error",
                  text: err.message || "No se pudo exportar el Excel de órdenes.",
                });
              }
            }}
            className="px-3 py-1.5 rounded-lg bg-tertiary/15 border border-tertiary/35 hover:bg-tertiary/25 text-xs font-mono font-semibold text-tertiary flex items-center gap-1.5 transition-colors cursor-pointer"
          >
            <span className="material-symbols-outlined text-[16px]">table_view</span>
            <span>Excel (.xlsx)</span>
          </button>
        </div>
      }
    >
      <div className="space-y-5">
        {feedback && (
          <div
            role="alert"
            aria-live="polite"
            className={`p-3.5 rounded-xl border flex items-center justify-between gap-3 text-xs ${
              feedback.type === "success"
                ? "bg-tertiary/10 border-tertiary/30 text-emerald-200"
                : "bg-error/10 border-error/30 text-red-200"
            }`}
          >
            <div className="flex items-center gap-2">
              <span className="material-symbols-outlined text-[18px]">
                {feedback.type === "success" ? "check_circle" : "error"}
              </span>
              <span>{feedback.text}</span>
            </div>
            <button
              type="button"
              onClick={() => setFeedback(null)}
              aria-label="Cerrar notificación"
              className="text-slate-400 hover:text-white"
            >
              ✕
            </button>
          </div>
        )}

        {/* Barra de Progreso Condicional (SOLO visible cuando hay sincronización activa) */}
        {isSyncing && (
          <div className="p-3.5 rounded-xl bg-surface-container border border-primary-container/40 space-y-2">
            <div className="flex items-center justify-between text-xs font-mono">
              <span className="text-primary flex items-center gap-2">
                <span className="material-symbols-outlined text-[16px] animate-spin">
                  sync
                </span>
                Sincronizando historial oficial Binance P2P ({syncDays} días)...
              </span>
              <span className="text-slate-400">Monitoreando cuota de peso API</span>
            </div>
            <div className="w-full h-1.5 rounded-full bg-slate-800 overflow-hidden">
              <div className="h-full w-2/3 bg-primary-container animate-pulse rounded-full" />
            </div>
          </div>
        )}

        {/* 4 KPIs (2 por fila en móvil) */}
        <section
          aria-busy={summaryLoading}
          className={`grid grid-cols-2 xl:grid-cols-4 gap-2.5 sm:gap-3 transition-opacity duration-150 ${
            summaryLoading ? "opacity-55 animate-pulse pointer-events-none" : "opacity-100"
          }`}
        >
          <div className="p-3 sm:p-4 rounded-xl bg-surface-container-low border border-[#1e2430] min-w-0">
            <div className="flex items-center justify-between gap-1.5 min-w-0 text-[10px] font-mono uppercase tracking-wider text-slate-400">
              <span className="truncate">Ganancia Bruta ({costMethod === "AVERAGE" ? "Prom." : "PEPS"})</span>
              <span className="material-symbols-outlined text-[15px] sm:text-[16px] text-tertiary shrink-0">
                trending_up
              </span>
            </div>
            <div
              className={`mt-1.5 sm:mt-2 text-base sm:text-xl font-mono font-bold tabular-nums truncate ${
                (fiscalSummary?.gross_peps_profit_ves ?? 0) >= 0
                  ? "text-tertiary"
                  : "text-error"
              }`}
            >
              {summaryLoading
                ? "Calculando…"
                : fiscalSummary
                ? `Bs. ${(fiscalSummary.gross_peps_profit_ves ?? 0).toLocaleString("es-VE", {
                    minimumFractionDigits: 2,
                    maximumFractionDigits: 2,
                  })}`
                : "Bs. 0,00"}
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10px] sm:text-[11px] font-mono tabular-nums">
              <span className="text-slate-400">Utilidad Neta:</span>
              <span
                className={
                  (fiscalSummary?.net_profit_ves ?? 0) >= 0
                    ? "text-emerald-300 font-semibold"
                    : "text-error font-semibold"
                }
              >
                Bs.{" "}
                {(fiscalSummary?.net_profit_ves ?? 0).toLocaleString("es-VE", {
                  minimumFractionDigits: 2,
                  maximumFractionDigits: 2,
                })}
              </span>
              <span className="text-slate-500">
                (≈ ${(fiscalSummary?.net_profit_usd ?? 0).toFixed(2)} USD BCV)
              </span>
            </div>
            <div className="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-[10px] sm:text-[11px] font-mono tabular-nums">
              <span className="text-slate-400">Ganancia Operativa Real:</span>
              <span
                className={
                  (fiscalSummary?.net_operating_profit_usdt ?? 0) >= 0
                    ? "text-tertiary font-semibold"
                    : "text-error font-semibold"
                }
              >
                {(fiscalSummary?.net_operating_profit_usdt ?? 0) >= 0 ? "+" : ""}
                {(fiscalSummary?.net_operating_profit_usdt ?? 0).toLocaleString("es-VE", {
                  minimumFractionDigits: 2,
                  maximumFractionDigits: 4,
                })}{" "}
                USDT
              </span>
            </div>
            {fiscalSummary?.has_period_operating_ref && (
              <div
                className="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-[9px] sm:text-[10px] font-mono tabular-nums cursor-help"
                title={`Referencia gerencial del rango activo usando compras promedio del período (Bs. ${(fiscalSummary.period_buy_avg_price ?? 0).toFixed(2)}) vs ventas promedio (Bs. ${(fiscalSummary.period_sell_avg_price ?? 0).toFixed(2)}) menos deducibles. No sustituye el costo PEPS legal del ISLR (Art. 177 RLISLR).`}
              >
                <span className="text-slate-400">Spread del rango (ref.):</span>
                <span
                  className={
                    (fiscalSummary.period_operating_margin_ves ?? 0) >= 0
                      ? "text-sky-300 font-semibold"
                      : "text-error font-semibold"
                  }
                >
                  Bs.{" "}
                  {(fiscalSummary.period_operating_margin_ves ?? 0).toLocaleString("es-VE", {
                    minimumFractionDigits: 2,
                    maximumFractionDigits: 2,
                  })}{" "}
                  ({(fiscalSummary.period_operating_margin_pct ?? 0) >= 0 ? "+" : ""}
                  {(fiscalSummary.period_operating_margin_pct ?? 0).toFixed(2)}%)
                </span>
              </div>
            )}
            {(fiscalSummary?.orders_count ?? 0) > 0 && (
              <div className="mt-1 flex flex-wrap items-center justify-between gap-1 text-[9px] sm:text-[10px] font-mono tabular-nums">
                <span
                  className={`truncate ${
                    (fiscalSummary?.reconciled_orders_count ?? 0) === 0
                      ? "text-amber-300/90"
                      : (fiscalSummary?.reconciled_orders_count ?? 0) < (fiscalSummary?.orders_count ?? 0)
                      ? "text-slate-300"
                      : "text-tertiary"
                  }`}
                >
                  {(fiscalSummary?.reconciled_orders_count ?? 0) === 0
                    ? "Solo Binance neto · Sin conciliación bancaria"
                    : (fiscalSummary?.reconciled_orders_count ?? 0) < (fiscalSummary?.orders_count ?? 0)
                    ? `Banco conciliado: ${fiscalSummary?.reconciled_orders_count}/${fiscalSummary?.orders_count} órdenes`
                    : `Banco 100% conciliado (${fiscalSummary?.orders_count}/${fiscalSummary?.orders_count})`}
                </span>
                {(fiscalSummary?.has_missing_cost_basis ||
                  fiscalSummary?.aged_peps_lots_warning ||
                  (fiscalSummary?.reconciled_orders_count ?? 0) === 0) && (
                  <button
                    type="button"
                    onClick={() => setShowSupportGuideModal(true)}
                    className="text-[9px] font-mono text-primary hover:underline shrink-0 cursor-pointer pointer-events-auto"
                  >
                    Sin respaldo · Plan 3 pasos
                  </button>
                )}
              </div>
            )}
          </div>

          <div className="p-3 sm:p-4 rounded-xl bg-surface-container-low border border-[#1e2430] min-w-0">
            <div className="flex items-center justify-between gap-1.5 min-w-0 text-[10px] font-mono uppercase tracking-wider text-slate-400">
              <span className="truncate">Volumen</span>
              <span className="material-symbols-outlined text-[15px] sm:text-[16px] text-secondary shrink-0">
                swap_horiz
              </span>
            </div>
            <div className="mt-1.5 sm:mt-2 text-base sm:text-xl font-mono font-bold text-white tabular-nums truncate">
              {(fiscalSummary?.volume_operated ?? 0).toLocaleString("es-VE", {
                minimumFractionDigits: 2,
                maximumFractionDigits: 2,
              })}{" "}
              USDT
            </div>
            <div className="mt-0.5 sm:mt-1 text-[10px] sm:text-[11px] font-mono text-slate-400 tabular-nums truncate">
              Bs.{" "}
              {(fiscalSummary?.volume_operated_ves ?? 0).toLocaleString("es-VE", {
                minimumFractionDigits: 2,
                maximumFractionDigits: 2,
              })}{" "}
              • {fiscalSummary?.orders_count ?? 0} completadas
            </div>
          </div>

          <div className="p-3 sm:p-4 rounded-xl bg-surface-container-low border border-[#1e2430] min-w-0">
            <div className="flex items-center justify-between gap-1.5 min-w-0 text-[10px] font-mono uppercase tracking-wider text-slate-400">
              <span className="truncate">Comisiones</span>
              <span className="material-symbols-outlined text-[15px] sm:text-[16px] text-primary shrink-0">
                percent
              </span>
            </div>
            <div className="mt-1.5 sm:mt-2 text-base sm:text-xl font-mono font-bold text-primary tabular-nums truncate">
              {(fiscalSummary?.total_fees ?? 0).toLocaleString("es-VE", {
                minimumFractionDigits: 2,
                maximumFractionDigits: 4,
              })}{" "}
              USDT
            </div>
            <div className="mt-0.5 sm:mt-1 text-[10px] sm:text-[11px] font-mono text-slate-400 tabular-nums truncate">
              Deducibles (5.1.02+5.2.01): Bs.{" "}
              {(fiscalSummary?.deductible_fees_ves ?? 0).toLocaleString("es-VE", {
                minimumFractionDigits: 2,
                maximumFractionDigits: 2,
              })}
            </div>
            <div className="mt-0.5 text-[9px] sm:text-[10px] font-mono text-slate-400 tabular-nums truncate">
              Binance vta: Bs.{" "}
              {(fiscalSummary?.sell_exchange_fees_ves ?? fiscalSummary?.exchange_fees_ves ?? 0).toLocaleString("es-VE", {
                minimumFractionDigits: 2,
                maximumFractionDigits: 2,
              })}{" "}
              · Banco: Bs.{" "}
              {(fiscalSummary?.bank_fees_ves ?? 0).toLocaleString("es-VE", {
                minimumFractionDigits: 2,
                maximumFractionDigits: 2,
              })}
            </div>
            {(fiscalSummary?.informative_cost_fees_ves ?? 0) > 0 && (
              <div className="mt-0.5 text-[9px] sm:text-[10px] font-mono text-slate-500 tabular-nums truncate">
                Binance compra / red (en precio): Bs.{" "}
                {(fiscalSummary?.informative_cost_fees_ves ?? 0).toLocaleString("es-VE", {
                  minimumFractionDigits: 2,
                  maximumFractionDigits: 2,
                })}
              </div>
            )}
          </div>

          <div className="p-3 sm:p-4 rounded-xl bg-surface-container-low border border-[#1e2430] min-w-0">
            <div className="flex items-center justify-between gap-1.5 min-w-0 text-[10px] font-mono uppercase tracking-wider text-slate-400">
              <span
                className="truncate cursor-help"
                title="Cálculo aproximado de ISLR en Venezuela (Tarifa N.º 1, Persona Natural) sobre tu Utilidad Neta y UT = Bs. 43. Referencial; el monto final lo valida tu contador."
              >
                ISLR estimado (UT)
              </span>
              <span className="material-symbols-outlined text-[15px] sm:text-[16px] text-amber-400 shrink-0">
                account_balance
              </span>
            </div>
            <div className="mt-1.5 sm:mt-2 text-base sm:text-xl font-mono font-bold text-amber-300 tabular-nums truncate">
              {summaryLoading
                ? "Calculando…"
                : islrProjection
                ? `Bs. ${islrProjection.estimated_tax_ves.toLocaleString("es-VE", {
                    minimumFractionDigits: 2,
                    maximumFractionDigits: 2,
                  })}`
                : "Calculando..."}
            </div>
            <div className="mt-1 flex items-center gap-1.5 text-[10px] font-mono text-slate-400 truncate">
              {islrProjection ? (
                <>
                  <span>
                    {islrProjection.estimated_tax_ut.toLocaleString("es-VE", {
                      maximumFractionDigits: 2,
                    })}{" "}
                    UT · {islrProjection.rate_pct}%
                    {islrProjection.annualized_estimated_tax_ves != null &&
                      islrProjection.annualized_estimated_tax_ves > 0 &&
                      islrProjection.estimated_tax_ves === 0 && (
                        <> · Anual ref. Bs. {islrProjection.annualized_estimated_tax_ves.toLocaleString("es-VE", { maximumFractionDigits: 0 })}</>
                      )}
                  </span>
                  {islrProjection.is_preliminary && (
                    <span
                      className="px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 text-[9px] cursor-help"
                      title={islrProjection.warnings.join(" | ")}
                    >
                      Preliminar
                    </span>
                  )}
                </>
              ) : (
                <span>Tarifa N.º 1 · UT Bs. 43</span>
              )}
            </div>
          </div>
        </section>

        {/* Barra de sincronización e importación */}
        <section className="p-3.5 sm:p-4 rounded-xl bg-surface-container-low border border-[#1e2430] space-y-2.5">
          <div className="flex flex-col xl:flex-row xl:items-center justify-between gap-3">
            <div className="flex flex-col sm:flex-row sm:items-center gap-2 w-full xl:w-auto">
              <div className="flex items-center justify-between sm:justify-start gap-2 w-full sm:w-auto">
                <span className="text-xs font-semibold text-white shrink-0">
                  Ventana API:
                </span>
                <div className="flex-1 sm:flex-initial grid grid-cols-5 sm:flex items-center gap-1 bg-surface-container p-1 rounded-lg border border-[#1e2430]">
                  {SYNC_WINDOWS.map((w) => (
                    <button
                      key={w.days}
                      type="button"
                      onClick={() => setSyncDays(w.days)}
                      className={`px-1 sm:px-2 py-1 sm:py-0.5 rounded text-[11px] font-mono text-center whitespace-nowrap transition-colors ${
                        syncDays === w.days
                          ? "bg-primary-container text-on-primary font-bold"
                          : "text-slate-400 hover:text-white"
                      }`}
                    >
                      {w.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="grid grid-cols-2 sm:flex sm:flex-wrap items-center gap-2 w-full sm:w-auto">
                <button
                  type="button"
                  onClick={handleSyncBinance}
                  disabled={isSyncing}
                  className="px-3 py-2 sm:py-1.5 rounded-lg bg-primary-container text-on-primary text-xs font-bold hover:brightness-110 disabled:opacity-50 transition-[filter] flex items-center justify-center gap-1.5 whitespace-nowrap cursor-pointer"
                >
                  <span className="material-symbols-outlined text-[16px]">cloud_sync</span>
                  <span>{isSyncing ? "Sincronizando..." : `Sincronizar (${syncDays}d)`}</span>
                </button>

                {/* Modo En Vivo (30s) */}
                <button
                  type="button"
                  aria-pressed={liveMode}
                  onClick={() => {
                    setFeedback(null);
                    setLiveMode((prev) => !prev);
                  }}
                  className={`px-3 py-2 sm:py-1.5 rounded-lg border text-xs font-mono font-semibold flex items-center justify-center gap-1.5 whitespace-nowrap transition-colors cursor-pointer ${
                    liveMode
                      ? "bg-tertiary/15 border-tertiary/50 text-tertiary hover:bg-tertiary/25"
                      : "bg-surface-container border-[#1e2430] text-slate-300 hover:border-tertiary/40 hover:text-white"
                  }`}
                  title="Activa la consulta ligera cada 30 segundos (últimas 24h) para cargar nuevas órdenes completadas en vivo"
                >
                  <span
                    className={`w-2 h-2 rounded-full ${
                      liveMode
                        ? liveSyncing
                          ? "bg-tertiary animate-ping"
                          : "bg-tertiary animate-pulse"
                        : "bg-slate-500"
                    }`}
                  />
                  <span>{liveMode ? "En vivo (30s)" : "En vivo: OFF"}</span>
                </button>

                {/* Carga Manual de Histórico CSV / XLSX (para 365d+ o >6 meses) */}
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".csv,.xlsx,.xls"
                  onChange={handleFileChange}
                  className="hidden"
                />
                <button
                  type="button"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={isUploading}
                  className="px-3 py-2 sm:py-1.5 rounded-lg bg-surface-container border border-[#1e2430] hover:border-primary-container/50 text-xs font-mono text-slate-200 flex items-center justify-center gap-1.5 whitespace-nowrap transition-colors cursor-pointer"
                >
                  <span className="material-symbols-outlined text-[16px] text-primary">
                    upload_file
                  </span>
                  <span>
                    <span className="sm:hidden">{isUploading ? "Importando..." : "Importar (.csv/.xlsx)"}</span>
                    <span className="hidden sm:inline">{isUploading ? "Importando..." : "Importar (.csv / .xlsx)"}</span>
                  </span>
                </button>

                {/* Importación directa de Estado de Cuenta Bancario para cargar comisiones reales */}
                <input
                  ref={statementInputRef}
                  type="file"
                  accept=".csv,.xlsx,.xls,.pdf,.png,.jpg,.jpeg,.webp"
                  onChange={handleUploadBankStatement}
                  className="hidden"
                />
                <button
                  type="button"
                  onClick={() => statementInputRef.current?.click()}
                  disabled={uploadingStatement}
                  title="Sube tu estado de cuenta bancario (PDF, CSV, Excel o imagen) para cruzar transferencias y sumar las comisiones reales del banco a las órdenes de este período"
                  className="px-3 py-2 sm:py-1.5 rounded-lg bg-surface-container border border-[#283140] hover:border-slate-500 text-xs font-mono font-medium text-slate-200 flex items-center justify-center gap-1.5 whitespace-nowrap transition-colors cursor-pointer"
                >
                  <span className="material-symbols-outlined text-[16px] text-slate-400">account_balance</span>
                  <span>
                    {uploadingStatement
                      ? statementProgress || "Leyendo banco..."
                      : "Conciliar banco (.pdf/.csv)"}
                  </span>
                </button>

                {(fiscalSummary?.unreconciled_orders_count ?? 0) > 0 && (
                  <button
                    type="button"
                    onClick={handleAutoReconcileOrders}
                    disabled={reconcilingBank}
                    title="Cruza automáticamente comprobantes bancarios ya subidos contra las órdenes pendientes del rango (±48h)"
                    className="col-span-2 sm:col-span-1 px-2.5 py-2 sm:py-1.5 rounded-lg bg-surface-container border border-[#242c3b] hover:border-tertiary/40 text-xs font-mono text-slate-300 hover:text-white flex items-center justify-center gap-1 whitespace-nowrap transition-colors cursor-pointer"
                  >
                    <span className="material-symbols-outlined text-[15px] text-tertiary">
                      link
                    </span>
                    <span>{reconcilingBank ? "Conciliando..." : "Auto-conciliar"}</span>
                  </button>
                )}
              </div>
            </div>

            {liveMode && (
              <div className="flex items-center gap-2 text-[11px] font-mono text-tertiary bg-tertiary/10 border border-tertiary/25 rounded-lg px-2.5 py-1.5 shrink-0">
                <span className="material-symbols-outlined text-[15px]">
                  {liveSyncing ? "sync" : "sensors"}
                </span>
                <span>
                  {liveSyncing
                    ? "Consultando Binance..."
                    : lastLiveSyncAt
                    ? `Última revisión: ${lastLiveSyncAt} VET`
                    : "Escuchando nuevas órdenes..."}
                </span>
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
            <span>
              Máx. 180 días por API. Para 365d+ usa Importar CSV/Excel.
            </span>
            <label className="inline-flex items-center gap-1.5 text-slate-300 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={includeNonCompletedCsv}
                onChange={(e) => setIncludeNonCompletedCsv(e.target.checked)}
                className="accent-primary rounded cursor-pointer"
              />
              <span>Incluir canceladas y sin pagar (UNPAID) al sincronizar API o importar CSV/Excel (auditoría de devoluciones)</span>
            </label>
          </div>
        </section>

        {/* Controles: Búsqueda + Filtro COMPRA/VENTA + Filtro Estado + Método Costo + Filtros Avanzados */}
        <section className="p-3.5 rounded-xl bg-surface-container-low border border-[#1e2430] space-y-3">
          <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-2.5 sm:gap-3">
            <div className="flex flex-col sm:flex-row sm:flex-wrap sm:items-center gap-2 w-full lg:w-auto">
              {/* Filtro Tipo Operación */}
              <div className="p-0.5 rounded-lg bg-surface-container border border-[#1e2430] grid grid-cols-3 sm:flex items-center text-xs font-mono w-full sm:w-auto">
                {(
                  [
                    { id: "ALL", label: "TODAS" },
                    { id: "BUY", label: "COMPRAS" },
                    { id: "SELL", label: "VENTAS" },
                  ] as const
                ).map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => {
                      setPage(1);
                      setTradeFilter(tab.id);
                    }}
                    className={`px-2.5 py-1 rounded-md text-center transition-colors ${
                      tradeFilter === tab.id
                        ? tab.id === "BUY"
                          ? "bg-emerald-500 text-black font-bold"
                          : tab.id === "SELL"
                          ? "bg-red-600 text-white font-bold"
                          : "bg-primary-container text-on-primary font-bold"
                        : "text-slate-400 hover:text-white"
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>

              {/* Filtro Estado de Orden (por defecto solo COMPLETADAS para mantener limpia la conciliación) */}
              <div className="p-0.5 rounded-lg bg-surface-container border border-[#1e2430] grid grid-cols-2 sm:flex items-center text-xs font-mono w-full sm:w-auto">
                {(
                  [
                    { id: "COMPLETED", label: "COMPLETADAS" },
                    { id: "ALL", label: "TODOS" },
                    { id: "CANCELLED", label: "CANCELADAS" },
                    { id: "UNPAID", label: "SIN PAGAR" },
                  ] as const
                ).map((st) => (
                  <button
                    key={st.id}
                    type="button"
                    onClick={() => {
                      setPage(1);
                      setStatusFilter(st.id);
                    }}
                    className={`px-2.5 py-1 rounded-md text-center transition-colors ${
                      statusFilter === st.id
                        ? st.id === "CANCELLED"
                          ? "bg-error/25 text-red-200 font-bold"
                          : st.id === "UNPAID"
                          ? "bg-amber-500/20 text-amber-200 font-bold"
                          : "bg-tertiary/20 text-tertiary font-bold"
                        : "text-slate-400 hover:text-white"
                    }`}
                  >
                    {st.label}
                  </button>
                ))}
              </div>

              {/* Selector Estado de Conciliación Bancaria (SPEC-030) */}
              <select
                aria-label="Filtrar por estado de conciliación bancaria"
                value={bankReconFilter}
                onChange={(e) => {
                  setPage(1);
                  setBankReconFilter(e.target.value as "ALL" | "RECONCILED" | "UNRECONCILED");
                }}
                className="px-2.5 py-1.5 rounded-lg bg-surface-container border border-[#1e2430] text-xs font-mono text-slate-200 focus:border-primary-container focus:outline-hidden w-full sm:w-auto"
              >
                <option value="ALL">Conciliación: Todas</option>
                <option value="RECONCILED">Conciliadas con banco</option>
                <option value="UNRECONCILED">Sin conciliar con banco</option>
              </select>

              {/* Selector Criptoactivo (Todos / USDT / USDC / BTC) */}
              <select
                aria-label="Filtrar por criptoactivo"
                value={assetFilter}
                onChange={(e) => {
                  setPage(1);
                  setAssetFilter(e.target.value);
                }}
                className="px-2.5 py-1.5 rounded-lg bg-surface-container border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-xs font-mono text-slate-200 cursor-pointer"
              >
                <option value="ALL">Activo: Todos</option>
                <option value="USDT">USDT</option>
                <option value="USDC">USDC</option>
                <option value="FDUSD">FDUSD</option>
                <option value="BTC">BTC</option>
                <option value="ETH">ETH</option>
                <option value="BNB">BNB</option>
              </select>

              {/* Selector Método Fiscal PEPS / Costo Promedio */}
              <div className="p-0.5 rounded-lg bg-surface-container border border-[#1e2430] grid grid-cols-2 sm:flex items-center text-xs font-mono w-full sm:w-auto">
                <button
                  type="button"
                  onClick={() => setCostMethod("FIFO")}
                  className={`px-2.5 py-1 rounded-md text-center transition-colors ${
                    costMethod === "FIFO"
                      ? "bg-secondary text-on-secondary font-bold"
                      : "text-slate-400 hover:text-white"
                  }`}
                >
                  PEPS
                </button>
                <button
                  type="button"
                  onClick={() => setCostMethod("AVERAGE")}
                  className={`px-2.5 py-1 rounded-md text-center transition-colors ${
                    costMethod === "AVERAGE"
                      ? "bg-secondary text-on-secondary font-bold"
                      : "text-slate-400 hover:text-white"
                  }`}
                >
                  Promedio
                </button>
              </div>
            </div>

            {/* Buscador por Número de Orden, Contraparte o Banco + botón Filtros en móvil */}
            <div className="flex items-center gap-2 w-full lg:w-auto">
              <div className="relative flex-1 lg:w-72">
                <span className="material-symbols-outlined text-[16px] text-slate-500 absolute left-3 top-1/2 -translate-y-1/2">
                  search
                </span>
                <input
                  type="search"
                  enterKeyHint="search"
                  aria-label="Buscar por número de orden, contraparte o banco"
                  value={searchQuery}
                  onChange={(e) => {
                    setPage(1);
                    setSearchQuery(e.target.value);
                  }}
                  placeholder="Buscar orden, alias o banco..."
                  className="w-full pl-9 pr-3 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-xs text-white font-mono placeholder:text-slate-500"
                />
              </div>

              <button
                type="button"
                aria-expanded={showFilters}
                onClick={() => setShowFilters((prev) => !prev)}
                className={`md:hidden px-2.5 py-1.5 rounded-lg border text-xs font-mono flex items-center gap-1.5 shrink-0 transition-colors cursor-pointer ${
                  showFilters || bankFilter || dateFrom || dateTo || minAmount.trim() || maxAmount.trim() || sortBy !== "date_desc"
                    ? "bg-primary-container/15 border-primary-container/50 text-primary font-semibold"
                    : "bg-surface-container border-[#1e2430] text-slate-300"
                }`}
              >
                <span className="material-symbols-outlined text-[15px]">tune</span>
                <span>Filtros</span>
              </button>
            </div>
          </div>

          {/* Fila de Filtros Avanzados: Banco, Fechas (VET), Rango USDT y Ordenamiento */}
          <div
            className={`pt-2.5 border-t border-[#1e2430]/80 flex-wrap items-end gap-2 ${
              showFilters ? "flex animate-panel-enter" : "hidden md:flex"
            }`}
          >
            {/* Banco / Método de Pago */}
            <label className="flex flex-col gap-1 text-[10px] font-mono uppercase tracking-wider text-slate-400 min-w-[155px] flex-1 sm:flex-initial">
              <span>Banco / Método</span>
              <select
                aria-label="Filtrar por banco o método de pago"
                value={bankFilter}
                onChange={(e) => {
                  setPage(1);
                  setBankFilter(e.target.value);
                }}
                className="px-2.5 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-xs text-white font-mono"
              >
                <option value="">Todos los bancos</option>
                {VENEZUELAN_BANK_CATALOG.map((bank) => (
                  <option key={bank} value={bank}>
                    {bank}
                  </option>
                ))}
              </select>
            </label>

            {/* Atajos rápidos de Fecha (VET UTC-4) */}
            <div className="flex flex-col gap-1">
              <span className="text-[10px] font-mono uppercase tracking-wider text-slate-400">
                Período (VET)
              </span>
              <div className="p-0.5 rounded-lg bg-surface-container border border-[#1e2430] flex flex-wrap items-center text-[11px] font-mono">
                {(
                  [
                    { id: "ALL", label: "Todo" },
                    { id: "TODAY", label: "Hoy" },
                    { id: "7D", label: "7d" },
                    { id: "30D", label: "30d" },
                    { id: "90D", label: "90d" },
                    { id: "180D", label: "180d" },
                    { id: "MONTH", label: "Mes" },
                  ] as const
                ).map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => handleApplyDatePreset(p.id)}
                    className={`px-2 py-1 rounded transition-colors ${
                      datePreset === p.id
                        ? "bg-primary-container text-on-primary font-bold"
                        : "text-slate-400 hover:text-white"
                    }`}
                  >
                    {p.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Rango de Fechas Exacto (VET) */}
            <label className="flex flex-col gap-1 text-[10px] font-mono uppercase tracking-wider text-slate-400">
              <span>Desde</span>
              <input
                type="date"
                aria-label="Fecha desde (hora Venezuela)"
                value={dateFrom}
                onChange={(e) => {
                  setPage(1);
                  setDatePreset("ALL");
                  setDateFrom(e.target.value);
                }}
                className="px-2 py-1 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-xs text-white font-mono"
              />
            </label>

            <label className="flex flex-col gap-1 text-[10px] font-mono uppercase tracking-wider text-slate-400">
              <span>Hasta</span>
              <input
                type="date"
                aria-label="Fecha hasta (hora Venezuela)"
                value={dateTo}
                onChange={(e) => {
                  setPage(1);
                  setDatePreset("ALL");
                  setDateTo(e.target.value);
                }}
                className="px-2 py-1 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-xs text-white font-mono"
              />
            </label>

            {/* Rango Monto USDT */}
            <label className="flex flex-col gap-1 text-[10px] font-mono uppercase tracking-wider text-slate-400 w-24">
              <span>Mín USDT</span>
              <input
                type="number"
                min="0"
                step="any"
                inputMode="decimal"
                aria-label="Monto mínimo en USDT"
                value={minAmount}
                onChange={(e) => {
                  setPage(1);
                  setMinAmount(e.target.value);
                }}
                placeholder="0"
                className="px-2 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-xs text-white font-mono tabular-nums placeholder:text-slate-600"
              />
            </label>

            <label className="flex flex-col gap-1 text-[10px] font-mono uppercase tracking-wider text-slate-400 w-24">
              <span>Máx USDT</span>
              <input
                type="number"
                min="0"
                step="any"
                inputMode="decimal"
                aria-label="Monto máximo en USDT"
                value={maxAmount}
                onChange={(e) => {
                  setPage(1);
                  setMaxAmount(e.target.value);
                }}
                placeholder="∞"
                className="px-2 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-xs text-white font-mono tabular-nums placeholder:text-slate-600"
              />
            </label>

            {/* Ordenamiento */}
            <label className="flex flex-col gap-1 text-[10px] font-mono uppercase tracking-wider text-slate-400 min-w-[145px]">
              <span>Ordenar por</span>
              <select
                aria-label="Ordenar listado de órdenes"
                value={sortBy}
                onChange={(e) => {
                  setPage(1);
                  setSortBy(e.target.value as OrderSortBy);
                }}
                className="px-2.5 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-xs text-white font-mono"
              >
                <option value="date_desc">Más recientes</option>
                <option value="date_asc">Más antiguas</option>
                <option value="amount_desc">Mayor USDT</option>
                <option value="amount_asc">Menor USDT</option>
                <option value="price_desc">Mayor tasa Bs.</option>
                <option value="price_asc">Menor tasa Bs.</option>
              </select>
            </label>

            {hasActiveFilters && (
              <button
                type="button"
                onClick={handleResetFilters}
                className="px-2.5 py-1.5 rounded-lg bg-surface-container border border-[#2a3446] hover:border-error/40 hover:text-red-200 text-xs font-mono text-slate-300 flex items-center gap-1 transition-colors cursor-pointer"
              >
                <span className="material-symbols-outlined text-[15px]">filter_alt_off</span>
                <span>Limpiar</span>
              </button>
            )}
          </div>
        </section>

        {statusFilter !== "COMPLETED" && (
          <div className="px-3.5 py-2 rounded-lg bg-surface-container border border-[#1e2430] text-[11px] text-slate-400 flex items-center gap-2">
            <span className="material-symbols-outlined text-[15px] text-secondary shrink-0">info</span>
            <span>
              Las órdenes <strong className="text-slate-200">canceladas y sin pagar (UNPAID)</strong> son solo informativas y para auditar posibles devoluciones bancarias: quedan excluidas automáticamente de tu ganancia neta, volumen fiscal y Libro Diario.
            </span>
          </div>
        )}

        {/* Lista Compacta en Móvil + Tabla Densa en Escritorio */}
        <section className="rounded-xl bg-surface-container-low border border-[#1e2430] overflow-hidden defer-render">
          <div className="md:hidden divide-y divide-[#1e2430]/70 text-xs">
            {loading ? (
              <div className="py-10 text-center text-slate-400 font-mono">
                Cargando libro de órdenes P2P...
              </div>
            ) : orders.length === 0 ? (
              <div className="py-10 px-4 text-center text-slate-400 font-mono">
                No se encontraron órdenes. Usa &ldquo;Sincronizar&rdquo; o importa tu CSV/Excel de Binance.
              </div>
            ) : (
              orders.map((o) => {
                const isBuy = o.trade_type === "BUY";
                const isCancelled =
                  o.order_status === "CANCELLED" ||
                  o.order_status === "CANCELLED_BY_SYSTEM";
                const isUnpaid = o.order_status === "UNPAID";
                const statusTxt =
                  o.order_status === "COMPLETED"
                    ? "COMPLETADA"
                    : o.order_status === "CANCELLED_BY_SYSTEM"
                    ? "CANCELADA (SISTEMA)"
                    : o.order_status === "CANCELLED"
                    ? "CANCELADA"
                    : isUnpaid
                    ? "SIN PAGAR"
                    : o.order_status === "PENDING"
                    ? "PENDIENTE"
                    : o.order_status;
                return (
                  <div key={`mob-${o.order_number}`} className="p-3.5 space-y-2">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span className="font-mono font-bold text-white">
                            #{o.order_number.slice(-8)}
                          </span>
                          <span
                            className={`px-1.5 py-0.5 rounded text-[9px] font-mono font-bold uppercase ${
                              isBuy
                                ? "bg-emerald-500 text-black border border-emerald-400"
                                : "bg-red-600 text-white border border-red-500"
                            }`}
                          >
                            {isBuy ? "COMPRA" : "VENTA"}
                          </span>
                        </div>
                        <div className="text-xs text-slate-200 truncate mt-1">
                          {o.counterparty_name || "Contraparte P2P"}
                        </div>
                        {o.payment_method && (
                          <span className="mt-1 inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-surface-container-high border border-[#242c3b] text-[11px] font-mono text-secondary">
                            <BankLogo bankName={o.payment_method} size={14} />
                            <span>{o.payment_method}</span>
                          </span>
                        )}
                      </div>
                      <div className="text-right shrink-0">
                        <span
                          className={`px-2 py-0.5 rounded text-[11px] font-mono ${
                            isCancelled
                              ? "bg-error/15 text-red-300 border border-error/30"
                              : isUnpaid
                              ? "bg-amber-500/15 text-amber-300 border border-amber-400/35"
                              : "bg-surface-container-high text-slate-200"
                          }`}
                        >
                          {statusTxt}
                        </span>
                        <div className="text-[11px] font-mono text-slate-400 mt-1">
                          {o.created_at?.slice(0, 16).replace("T", " ")}
                        </div>
                      </div>
                    </div>

                    <div className="grid grid-cols-3 gap-2 pt-2 border-t border-[#1e2430]/50 font-mono tabular-nums text-xs">
                      <div>
                        <div className="text-[10px] text-slate-400 uppercase">Cantidad</div>
                        <div className="text-sm text-white font-semibold inline-flex items-center justify-end gap-1">
                          <CryptoIcon asset={o.asset} size={14} />
                          <span>{o.crypto_amount.toFixed(2)} {o.asset}</span>
                        </div>
                        <div className="text-[11px] text-slate-300">
                          @ Bs. {o.unit_price.toFixed(2)}
                        </div>
                        {o.fee_crypto > 0 &&
                          o.effective_unit_price &&
                          Math.abs(o.effective_unit_price - o.unit_price) > 0.005 && (
                            <div className="text-[11px] text-primary">
                              Efec. Bs. {o.effective_unit_price.toFixed(2)}
                            </div>
                          )}
                      </div>
                      <div>
                        <div className="text-[10px] text-slate-400 uppercase">Total VES</div>
                        <div className="text-sm text-white font-bold">
                          Bs.{" "}
                          {o.fiat_amount.toLocaleString("es-VE", {
                            minimumFractionDigits: 2,
                            maximumFractionDigits: 2,
                          })}
                        </div>
                        <div className="text-[11px] text-secondary">
                          BCV {o.bcv_rate > 0 ? o.bcv_rate.toFixed(2) : "--"}
                        </div>
                      </div>
                      <div className="text-right">
                        <div className="text-[10px] text-slate-400 uppercase">Comisión</div>
                        <div className="text-slate-200 font-medium">
                          {o.fee_crypto > 0
                            ? `${o.fee_crypto.toFixed(3)} ${o.asset}`
                            : o.fee_fiat > 0
                            ? `Bs. ${o.fee_fiat.toFixed(2)}`
                            : `0.000 ${o.asset} (0%)`}
                        </div>
                        <div
                          className={`text-[11px] mt-0.5 ${
                            o.bank_reconciled ? "text-tertiary" : "text-slate-400"
                          }`}
                        >
                          {o.bank_reconciled
                            ? `Banco: Bs. ${(o.bank_fee_ves ?? 0).toFixed(2)}`
                            : "Banco: sin conciliar"}
                        </div>
                      </div>
                    </div>
                  </div>
                );
              })
            )}
          </div>

          <div className="hidden md:block overflow-x-auto overscroll-x-contain">
            <table className="w-full text-left border-collapse">
              <thead className="sticky top-0 z-10 bg-surface-container">
                <tr className="border-b border-[#1e2430] bg-surface-container/95 text-xs font-mono uppercase tracking-wider text-slate-300">
                  <th scope="col" className="py-3.5 px-4">Fecha / Nº Orden</th>
                  <th scope="col" className="py-3.5 px-4">Tipo</th>
                  <th scope="col" className="py-3.5 px-4">Contraparte / Banco</th>
                  <th scope="col" className="py-3.5 px-4 text-right">Cantidad USDT</th>
                  <th scope="col" className="py-3.5 px-4 text-right">Precio Unit.</th>
                  <th scope="col" className="py-3.5 px-4 text-right">Total VES</th>
                  <th scope="col" className="py-3.5 px-4 text-right">BCV Hist.</th>
                  <th scope="col" className="py-3.5 px-4 text-right">Comisión</th>
                  <th scope="col" className="py-3.5 px-4 text-right">Estado</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1e2430]/75 text-[13px]">
                {loading ? (
                  <tr>
                    <td colSpan={9} className="py-12 text-center text-sm text-slate-400 font-mono">
                      Cargando libro de órdenes P2P...
                    </td>
                  </tr>
                ) : orders.length === 0 ? (
                  <tr>
                    <td colSpan={9} className="py-12 text-center text-sm text-slate-400 font-mono">
                      No se encontraron órdenes. Usa &ldquo;Sincronizar&rdquo; o importa tu CSV/Excel de Binance.
                    </td>
                  </tr>
                ) : (
                  orders.map((o) => {
                    const isBuy = o.trade_type === "BUY";
                    return (
                      <tr
                        key={o.order_number}
                        className="hover:bg-surface-container/70 transition-colors"
                      >
                        <td className="py-3.5 px-4 font-mono tabular-nums whitespace-nowrap">
                          <div className="text-sm text-white font-semibold">
                            #{o.order_number.slice(-8)}
                          </div>
                          <div className="text-xs text-slate-400 mt-0.5">
                            {o.created_at?.slice(0, 16).replace("T", " ")}
                          </div>
                        </td>
                        <td className="py-3.5 px-4 whitespace-nowrap">
                          <span
                            className={`px-2.5 py-1 rounded text-[11px] font-mono font-bold uppercase ${
                              isBuy
                                ? "bg-emerald-500 text-black border border-emerald-400"
                                : "bg-red-600 text-white border border-red-500"
                            }`}
                          >
                            {isBuy ? "COMPRA" : "VENTA"}
                          </span>
                        </td>
                        <td className="py-3.5 px-4 max-w-[230px]">
                          <div className="text-sm text-slate-200 font-medium truncate">
                            {o.counterparty_name || "Contraparte P2P"}
                          </div>
                          {o.payment_method && (
                            <span className="mt-1 inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-surface-container-high border border-[#242c3b] text-xs font-mono text-secondary max-w-[220px]">
                              <BankLogo bankName={o.payment_method} size={15} />
                              <span className="truncate">{o.payment_method}</span>
                            </span>
                          )}
                        </td>
                        <td className="py-3.5 px-4 text-right font-mono tabular-nums text-sm text-white font-semibold whitespace-nowrap">
                          <span className="inline-flex items-center justify-end gap-1.5">
                            <CryptoIcon asset={o.asset} size={15} />
                            <span>{o.crypto_amount.toFixed(2)} {o.asset}</span>
                          </span>
                        </td>
                        <td className="py-3.5 px-4 text-right font-mono tabular-nums text-slate-200 whitespace-nowrap">
                          <div className="text-sm font-medium">Bs. {o.unit_price.toFixed(2)}</div>
                          {o.fee_crypto > 0 &&
                            o.effective_unit_price &&
                            Math.abs(o.effective_unit_price - o.unit_price) > 0.005 && (
                              <div className="text-xs text-primary mt-0.5">
                                Efec. Bs. {o.effective_unit_price.toFixed(2)}
                              </div>
                            )}
                        </td>
                        <td className="py-3.5 px-4 text-right font-mono tabular-nums text-sm text-white font-bold whitespace-nowrap">
                          Bs.{" "}
                          {o.fiat_amount.toLocaleString("es-VE", {
                            minimumFractionDigits: 2,
                            maximumFractionDigits: 2,
                          })}
                        </td>
                        <td className="py-3.5 px-4 text-right font-mono tabular-nums text-[13px] font-medium text-secondary whitespace-nowrap">
                          {o.bcv_rate > 0 ? `Bs. ${o.bcv_rate.toFixed(2)}` : "--"}
                        </td>
                        <td className="py-3.5 px-4 text-right font-mono tabular-nums text-slate-300 whitespace-nowrap">
                          <div className="text-[13px]">
                            {o.fee_crypto > 0
                              ? `${o.fee_crypto.toFixed(3)} ${o.asset}`
                              : o.fee_fiat > 0
                              ? `Bs. ${o.fee_fiat.toFixed(2)}`
                              : `0.000 ${o.asset} (0%)`}
                          </div>
                          <div
                            className={`text-xs mt-0.5 ${
                              o.bank_reconciled ? "text-tertiary" : "text-slate-400"
                            }`}
                          >
                            {o.bank_reconciled
                              ? `Banco: Bs. ${(o.bank_fee_ves ?? 0).toFixed(2)}`
                              : "Sin conciliar"}
                          </div>
                        </td>
                        <td className="py-3.5 px-4 text-right whitespace-nowrap">
                          <span
                            className={`px-2.5 py-1 rounded text-[11px] font-mono ${
                              o.order_status === "CANCELLED" ||
                              o.order_status === "CANCELLED_BY_SYSTEM"
                                ? "bg-error/15 text-red-300 border border-error/30"
                                : o.order_status === "UNPAID"
                                ? "bg-amber-500/15 text-amber-300 border border-amber-400/35"
                                : "bg-surface-container-high text-slate-200"
                            }`}
                          >
                            {o.order_status === "COMPLETED"
                              ? "COMPLETADA"
                              : o.order_status === "CANCELLED_BY_SYSTEM"
                              ? "CANCELADA (SISTEMA)"
                              : o.order_status === "CANCELLED"
                              ? "CANCELADA"
                              : o.order_status === "UNPAID"
                              ? "SIN PAGAR"
                              : o.order_status === "PENDING"
                              ? "PENDIENTE"
                              : o.order_status}
                          </span>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>

          {/* Paginación */}
          <div className="px-4 py-3 border-t border-[#1e2430] flex items-center justify-between text-xs font-mono text-slate-400">
            <span>
              Página {page} de {totalPages} ({totalOrders} registros)
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                className="px-2.5 py-1 rounded bg-surface-container border border-[#1e2430] disabled:opacity-40 hover:text-white"
              >
                Anterior
              </button>
              <button
                type="button"
                disabled={page >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                className="px-2.5 py-1 rounded bg-surface-container border border-[#1e2430] disabled:opacity-40 hover:text-white"
              >
                Siguiente
              </button>
            </div>
          </div>
        </section>
      </div>

      <StatementImportModal
        configuredUserBanks={user?.preferred_banks}
        isOpen={Boolean(statementPreview)}
        preview={statementPreview}
        sourceFile={statementSourceFile}
        onClose={() => {
          setStatementPreview(null);
          setStatementSourceFile(null);
        }}
        onPreviewUpdated={(updated) => setStatementPreview(updated)}
        onCommitted={async (res: StatementCommitResponse) => {
          setStatementPreview(null);
          setStatementSourceFile(null);
          setFeedback({
            type: "success",
            text: `Estado bancario (${res.bank_name}) conciliado: ${res.matched_orders} orden(es) Binance vinculada(s) y ${res.bank_fees_recorded} comisión(es) cargada(s) a tus ganancias.`,
          });
          await loadOrdersAndSummary({ fresh: true });
        }}
        onError={(msg) => setFeedback({ type: "error", text: msg })}
      />

      {showSupportGuideModal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Plan para regularizar contabilidad sin respaldo previo"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4"
        >
          <div className="w-full max-w-xl rounded-2xl bg-[#10141d] border border-[#2a3345] p-5 space-y-4 shadow-2xl">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="text-sm font-bold text-white">
                  Plan para regularizar cuentas sin respaldo previo
                </h3>
                <p className="text-xs text-slate-400 mt-0.5">
                  Cómo poner tu Kardex PEPS al día sin inventar costos ni inflar el ISLR (SENIAT / LISLR Art. 177).
                </p>
              </div>
              <button
                type="button"
                onClick={() => setShowSupportGuideModal(false)}
                className="text-slate-400 hover:text-white text-sm px-2 py-0.5"
                aria-label="Cerrar guía"
              >
                ✕
              </button>
            </div>

            <div className="space-y-2.5 text-xs text-slate-200">
              <div className="p-3 rounded-xl bg-surface-container border border-[#1e2430] space-y-1">
                <div className="font-semibold text-primary">
                  1. No recuerdas tu saldo inicial ni tienes historia completa
                </div>
                <p className="text-slate-300 leading-relaxed">
                  Entra a <strong>Contabilidad</strong>, elige una <strong>Fecha de corte limpia</strong> (día 1 del mes en curso) y coloca en <strong>Inicial USDT</strong> tu saldo real en Binance (Funding + Spot), valorado a tasa oficial BCV del día. Si prefieres reconstruir el año, usa <strong>Ventana API 365d</strong> e importa el CSV/Excel histórico de Binance Web.
                </p>
              </div>

              <div className="p-3 rounded-xl bg-surface-container border border-[#1e2430] space-y-1">
                <div className="font-semibold text-amber-300">
                  2. Pagos o salidas sin soporte por Binance Pay / retiros / Convert
                </div>
                <p className="text-slate-300 leading-relaxed">
                  Las salidas no registradas dejan lotes viejos baratos atascados al frente del PEPS e inflan tu ganancia diaria. Clasifica tus salidas personales no documentadas como <strong>Retiro del dueño (3.1.02)</strong>: descarga el inventario PEPS sin crear gastos deducibles falsos (5.2.03) ni IGTF en Ordinarios.
                </p>
              </div>

              <div className="p-3 rounded-xl bg-surface-container border border-[#1e2430] space-y-1">
                <div className="font-semibold text-tertiary">
                  3. Rebaja el ISLR real conciliando comisiones bancarias (5.2.01) y hábito semanal
                </div>
                <p className="text-slate-300 leading-relaxed">
                  Sube tu extracto PDF/CSV en <strong>Conciliar banco</strong> para deducir el 0,30% real. Rutina recomendada cada viernes: (a) Sincronizar órdenes y Pay/Convert, (b) Clasificar pendientes, (c) Conciliar banco y revisar que el Arqueo USDT cuadre antes de cerrar mes.
                </p>
              </div>
            </div>

            <div className="flex items-center justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setShowSupportGuideModal(false)}
                className="px-3 py-1.5 rounded-lg bg-surface-container border border-[#2a3345] text-xs text-slate-300 hover:text-white"
              >
                Cerrar
              </button>
              <Link
                href="/accounting"
                onClick={() => setShowSupportGuideModal(false)}
                className="px-3.5 py-1.5 rounded-lg bg-primary-container text-on-primary text-xs font-bold"
              >
                Ir a Contabilidad
              </Link>
            </div>
          </div>
        </div>
      )}

      {showCalcAuditModal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Auditoría cronológica PEPS FIFO y Comisiones"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-1.5 sm:p-3"
        >
          <div className="w-[97vw] max-w-[1640px] max-h-[94vh] flex flex-col rounded-2xl bg-[#10141d] border border-[#2a3345] shadow-2xl overflow-hidden">
            <div className="px-6 py-4 border-b border-[#1e2430] flex flex-wrap items-start justify-between gap-3">
              <div>
                <h3 className="text-lg sm:text-xl font-bold text-white tracking-tight">
                  Auditoría Cronológica PEPS / FIFO y Acumulado de Comisiones
                </h3>
                <p className="text-xs sm:text-sm text-slate-300 mt-1 max-w-5xl leading-relaxed">
                  Muestra paso a paso el saldo FIFO que venía en cola (lleva), lo que agrega o consume cada orden/movimiento, el saldo resultante, la ganancia PEPS acumulada y las comisiones acumuladas (Binance 5.1.02 + Banco 5.2.01).
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={!calcAuditData || calcAuditData.total_filtered === 0}
                  onClick={() => {
                    void downloadOrdersAuditCsv(buildOrdersAuditParams(1)).catch((err: any) =>
                      setFeedback({
                        type: "error",
                        text: err.message || "Error al exportar CSV del auditor.",
                      })
                    );
                  }}
                  className="px-3 py-1.5 rounded-lg bg-surface-container-high border border-[#324055] text-xs font-mono text-slate-100 hover:border-slate-400 disabled:opacity-40 cursor-pointer"
                >
                  CSV Contador
                </button>
                <button
                  type="button"
                  onClick={() => setShowCalcAuditModal(false)}
                  aria-label="Cerrar auditor PEPS y comisiones"
                  className="text-slate-400 hover:text-white text-base px-2.5 py-1 rounded-lg hover:bg-surface-container cursor-pointer"
                >
                  ✕
                </button>
              </div>
            </div>

            {calcAuditData && (
              <div className="px-6 py-3.5 bg-surface-container/60 border-b border-[#1e2430] flex flex-wrap items-center gap-x-6 gap-y-2 text-xs sm:text-[13px] font-mono tabular-nums">
                <span className="text-slate-300">
                  Alcance: <strong className="text-white">{calcAuditData.summary.period_scope}</strong> ({calcAuditData.summary.cost_method})
                </span>
                <span className="text-slate-300">
                  Eventos: <strong className="text-white">{calcAuditData.total_filtered}</strong> ({calcAuditData.summary.total_orders_in_scope} órd. / {calcAuditData.summary.total_movements_in_scope} movs.)
                </span>
                <span className="text-tertiary">
                  PEPS Acum.:{" "}
                  <strong>
                    Bs. {calcAuditData.summary.scoped_gross_peps_ves.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                  </strong>
                </span>
                <span className="text-primary">
                  Com. Binance Acum.:{" "}
                  <strong>{calcAuditData.summary.scoped_binance_fees_crypto.toFixed(4)} USDT</strong>
                </span>
                <span className="text-slate-200">
                  Deducibles (5.1.02 + 5.2.01):{" "}
                  <strong>
                    Bs. {calcAuditData.summary.scoped_deductible_fees_ves.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                  </strong>
                </span>
                <span className="text-white">
                  Utilidad Neta:{" "}
                  <strong className={calcAuditData.summary.scoped_net_profit_ves >= 0 ? "text-tertiary" : "text-red-300"}>
                    Bs. {calcAuditData.summary.scoped_net_profit_ves.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                  </strong>
                </span>
                {calcAuditData.summary.scoped_uncovered_crypto > 1e-6 && (
                  <span className="text-amber-300">
                    Sin lote base: <strong>{calcAuditData.summary.scoped_uncovered_crypto.toFixed(4)} USDT</strong>
                  </span>
                )}
                <span className="text-secondary">
                  FIFO cierre:{" "}
                  <strong>
                    {calcAuditData.summary.closing_fifo_qty.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} USDT
                  </strong>
                </span>
              </div>
            )}

            {/* Filtros del Auditor */}
            <div className="px-5 py-3 bg-[#0d1119] border-b border-[#1e2430] flex flex-wrap items-center gap-2.5 text-xs font-mono">
              <input
                type="text"
                value={calcAuditQuery}
                onChange={(e) => setCalcAuditQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void loadOrdersAuditModal(1);
                }}
                placeholder="Buscar #orden, txid, contraparte o banco…"
                aria-label="Buscar en auditoría PEPS"
                className="w-full sm:w-64 px-3 py-1.5 rounded-lg bg-surface-container-lowest border border-[#2a3345] text-xs text-white placeholder:text-slate-500"
              />
              <select
                aria-label="Filtrar auditor por tipo de evento"
                value={calcAuditEventKind}
                onChange={(e) => {
                  const v = e.target.value;
                  setCalcAuditEventKind(v);
                  void loadOrdersAuditModal(1, v, calcAuditStatus, calcAuditSortOrder, calcAuditQuery);
                }}
                className="px-2.5 py-1.5 rounded-lg bg-surface-container-lowest border border-[#2a3345] text-xs text-slate-100"
              >
                <option value="ALL">Tipo: Todos</option>
                <option value="BUY">Compras P2P (Agregan FIFO)</option>
                <option value="SELL">Ventas P2P (Consumen PEPS)</option>
                <option value="DEPOSIT">Depósitos / Convert IN</option>
                <option value="WITHDRAWAL">Retiros / Salidas</option>
              </select>
              <select
                aria-label="Filtrar auditor por estado PEPS"
                value={calcAuditStatus}
                onChange={(e) => {
                  const v = e.target.value;
                  setCalcAuditStatus(v);
                  void loadOrdersAuditModal(1, calcAuditEventKind, v, calcAuditSortOrder, calcAuditQuery);
                }}
                className="px-2.5 py-1.5 rounded-lg bg-surface-container-lowest border border-[#2a3345] text-xs text-slate-100"
              >
                <option value="ALL">Estado PEPS: Todos</option>
                <option value="SIN_COSTO_PEPS">Sin costo base (Faltante)</option>
                <option value="LOTE_ENVEJECIDO">Lote envejecido (≥30d)</option>
                <option value="MARGEN_NEGATIVO">Ganancia negativa</option>
                <option value="OK">Cuadrado / OK</option>
              </select>
              <select
                aria-label="Orden cronológico del auditor"
                value={calcAuditSortOrder}
                onChange={(e) => {
                  const v = e.target.value as "asc" | "desc";
                  setCalcAuditSortOrder(v);
                  void loadOrdersAuditModal(1, calcAuditEventKind, calcAuditStatus, v, calcAuditQuery);
                }}
                className="px-2.5 py-1.5 rounded-lg bg-surface-container-lowest border border-[#2a3345] text-xs text-slate-100"
              >
                <option value="desc">Orden: Más recientes primero</option>
                <option value="asc">Orden: Cronológico (1 → N)</option>
              </select>
              <button
                type="button"
                onClick={() => void loadOrdersAuditModal(1)}
                className="px-3 py-1.5 rounded-lg bg-primary-container text-on-primary text-xs font-bold cursor-pointer"
              >
                Aplicar
              </button>
              {(calcAuditEventKind !== "ALL" || calcAuditStatus !== "ALL" || calcAuditQuery.trim() !== "") && (
                <button
                  type="button"
                  onClick={() => {
                    setCalcAuditEventKind("ALL");
                    setCalcAuditStatus("ALL");
                    setCalcAuditQuery("");
                    void loadOrdersAuditModal(1, "ALL", "ALL", calcAuditSortOrder, "");
                  }}
                  className="px-2.5 py-1.5 rounded-lg bg-surface-container border border-[#324055] text-xs text-slate-200 hover:text-white cursor-pointer"
                >
                  Limpiar
                </button>
              )}
            </div>

            <div className="flex-1 overflow-auto p-4 sm:p-5">
              {loadingCalcAudit ? (
                <div className="py-16 text-center text-sm font-mono text-slate-300">
                  Reconstruyendo cola FIFO cronológica, lotes PEPS y acumulado de comisiones…
                </div>
              ) : !calcAuditData || calcAuditData.items.length === 0 ? (
                <div className="py-16 text-center text-sm font-mono text-slate-400">
                  No hay registros en este alcance/filtro.
                </div>
              ) : (
                <table className="w-full min-w-[1320px] text-left border-collapse text-[13px] font-mono tabular-nums">
                  <thead className="sticky top-0 z-10 bg-[#10141d]">
                    <tr className="border-b border-[#243044] text-xs font-semibold uppercase tracking-wider text-slate-300">
                      <th className="py-3 pr-4"># / Fecha VET / BCV</th>
                      <th className="py-3 pr-4">Operación / Banco</th>
                      <th className="py-3 pr-4 text-right">FIFO Previo (Lleva)</th>
                      <th className="py-3 pr-4 text-right">Agrega / Consume (±)</th>
                      <th className="py-3 pr-4 text-right">FIFO Post. (Queda)</th>
                      <th className="py-3 pr-4 text-right">PEPS Fila / Acum. PEPS</th>
                      <th className="py-3 pr-4 text-right">Comisión / Acum. Comis.</th>
                      <th className="py-3 text-right">Estado</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#1e2430]/80">
                    {calcAuditData.items.map((r) => {
                      const isIn = r.delta_qty > 0;
                      const badgeLabel =
                        r.event_kind === "BUY"
                          ? "COMPRA P2P"
                          : r.event_kind === "SELL"
                          ? "VENTA P2P"
                          : r.event_kind === "DEPOSIT"
                          ? "DEPÓSITO / IN"
                          : "RETIRO / OUT";
                      const badgeCls =
                        r.event_kind === "BUY" || r.event_kind === "DEPOSIT"
                          ? "bg-emerald-500 border-emerald-400 text-black font-bold"
                          : "bg-red-600 border-red-500 text-white font-bold";
                      const statusBadge =
                        r.audit_status === "SIN_COSTO_PEPS"
                          ? { cls: "bg-amber-500/15 border-amber-500/35 text-amber-300", txt: `Sin costo (${r.uncovered_crypto.toFixed(2)})` }
                          : r.audit_status === "LOTE_ENVEJECIDO"
                          ? { cls: "bg-amber-500/15 border-amber-500/35 text-amber-200", txt: `Lote ${r.max_lot_age_days.toFixed(0)}d` }
                          : r.audit_status === "MARGEN_NEGATIVO"
                          ? { cls: "bg-error/15 border-error/35 text-red-300", txt: "Margen neg." }
                          : r.audit_status === "MOV_CARGA"
                          ? { cls: "bg-surface-container-high border-[#2c384b] text-slate-200", txt: "Carga FIFO" }
                          : r.audit_status === "MOV_SALIDA"
                          ? { cls: "bg-surface-container-high border-[#2c384b] text-slate-200", txt: "Salida FIFO" }
                          : { cls: "bg-tertiary/15 border-tertiary/35 text-tertiary", txt: "OK" };

                      return (
                        <tr key={`${r.seq}-${r.reference}`} className="hover:bg-surface-container/60 transition-colors">
                          <td className="py-3.5 pr-4 whitespace-nowrap align-top">
                            <div className="text-sm font-semibold text-white">
                              #{r.seq} · {r.timestamp_vet}
                            </div>
                            <div className="text-xs text-slate-300 mt-0.5">
                              BCV: Bs. {r.bcv_rate > 0 ? r.bcv_rate.toFixed(2) : "--"} · {r.asset}
                            </div>
                          </td>
                          <td className="py-3.5 pr-4 align-top max-w-[230px]">
                            <div className="flex items-center gap-2">
                              <span className={`px-2 py-0.5 rounded border text-[11px] font-bold ${badgeCls}`}>
                                {badgeLabel}
                              </span>
                              <span className="text-xs text-slate-200 truncate">
                                #{r.reference.slice(-10)}
                              </span>
                            </div>
                            <div className="text-xs text-slate-300 truncate mt-1">
                              {r.payment_method} · {r.counterparty}
                            </div>
                          </td>
                          <td className="py-3.5 pr-4 text-right whitespace-nowrap align-top">
                            <div className="text-sm font-semibold text-slate-100">
                              {r.fifo_qty_before.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} {r.asset}
                            </div>
                            <div className="text-xs text-slate-400 mt-0.5">
                              Bs. {r.fifo_cost_before_ves.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                            </div>
                          </td>
                          <td className="py-3.5 pr-4 text-right whitespace-nowrap align-top">
                            <div className={`text-sm font-bold ${isIn ? "text-tertiary" : "text-primary"}`}>
                              {isIn ? "+" : ""}
                              {r.delta_qty.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} {r.asset}
                            </div>
                            <div className="text-xs text-slate-300 mt-0.5">
                              {r.delta_cost_ves >= 0 ? "+" : ""}Bs.{" "}
                              {r.delta_cost_ves.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} (@ {r.effective_unit_price_ves.toFixed(2)})
                            </div>
                          </td>
                          <td className="py-3.5 pr-4 text-right whitespace-nowrap align-top">
                            <div className="text-sm font-bold text-white">
                              {r.fifo_qty_after.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} {r.asset}
                            </div>
                            <div className="text-xs text-slate-400 mt-0.5">
                              Bs. {r.fifo_cost_after_ves.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                            </div>
                          </td>
                          <td className="py-3.5 pr-4 text-right whitespace-nowrap align-top">
                            <div className={`text-sm font-semibold ${r.order_gross_peps_ves > 0 ? "text-tertiary" : r.order_gross_peps_ves < 0 ? "text-red-300" : "text-slate-400"}`}>
                              {r.event_kind === "SELL"
                                ? `${r.order_gross_peps_ves >= 0 ? "+" : ""}Bs. ${r.order_gross_peps_ves.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
                                : "--"}
                            </div>
                            <div className="text-xs text-slate-200 mt-0.5">
                              Acum. PEPS: Bs. {r.cum_gross_peps_ves.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                            </div>
                            <div className="text-[11px] text-slate-400">
                              Acum. Neta: Bs. {r.cum_net_profit_ves.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                            </div>
                          </td>
                          <td className="py-3.5 pr-4 text-right whitespace-nowrap align-top">
                            <div className="text-sm text-primary font-semibold">
                              {r.fee_binance_crypto > 0 ? `${r.fee_binance_crypto.toFixed(4)} ${r.asset}` : "0.0000"}
                              {r.fee_bank_ves > 0 ? ` + Bs. ${r.fee_bank_ves.toFixed(2)} bco` : ""}
                            </div>
                            <div className="text-xs text-slate-200 mt-0.5">
                              Acum. Bin: {r.cum_fee_binance_crypto.toFixed(4)} USDT
                            </div>
                            <div className="text-[11px] text-slate-400">
                              Deduc. acum.: Bs. {r.cum_deductible_fees_ves.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                            </div>
                          </td>
                          <td className="py-3.5 text-right whitespace-nowrap align-top">
                            <span className={`inline-block px-2.5 py-1 rounded-md border text-xs font-semibold ${statusBadge.cls}`}>
                              {statusBadge.txt}
                            </span>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </div>

            {calcAuditData && calcAuditData.total_pages > 1 && (
              <div className="px-5 py-3 border-t border-[#1e2430] flex items-center justify-between text-xs font-mono text-slate-300">
                <span>
                  Página {calcAuditData.page} de {calcAuditData.total_pages} ({calcAuditData.total_filtered} registros)
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={calcAuditPage <= 1 || loadingCalcAudit}
                    onClick={() => void loadOrdersAuditModal(Math.max(1, calcAuditPage - 1))}
                    className="px-3 py-1 rounded bg-surface-container border border-[#2a3345] disabled:opacity-40 hover:text-white cursor-pointer"
                  >
                    Anterior
                  </button>
                  <button
                    type="button"
                    disabled={calcAuditPage >= calcAuditData.total_pages || loadingCalcAudit}
                    onClick={() => void loadOrdersAuditModal(Math.min(calcAuditData.total_pages, calcAuditPage + 1))}
                    className="px-3 py-1 rounded bg-surface-container border border-[#2a3345] disabled:opacity-40 hover:text-white cursor-pointer"
                  >
                    Siguiente
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </AppShell>
  );
}

"use client";

import React, { Fragment, useEffect, useMemo, useState } from "react";
import {
  StatementAction,
  StatementAvailableOrder,
  StatementCommitRowPayload,
  StatementCommitResponse,
  StatementPreviewResponse,
  StatementPreviewRow,
  commitBankStatement,
  previewBankStatement,
} from "@/lib/api";
import {
  applyActionToFilteredStatementRows,
  countActiveExtraFilters,
  createDefaultStatementFilters,
  extractStatementDateBounds,
  extractStatementPaymentMethods,
  filterAndSortStatementRows,
  formatStatementPaymentMethod,
  hasAnyActiveFilter,
  summarizeStatementRows,
  type StatementActionFilter,
  type StatementFilterTab,
  type StatementFiltersState,
  type StatementMovementFilter,
  type StatementSortOrder,
} from "@/lib/statement-filters";

function parseVetDateDays(dateStr: string): number | null {
  if (!dateStr || dateStr.length < 10) return null;
  const parts = dateStr.slice(0, 10).split("-");
  if (parts.length !== 3) return null;
  const y = Number(parts[0]);
  const m = Number(parts[1]);
  const d = Number(parts[2]);
  if (!Number.isFinite(y) || !Number.isFinite(m) || !Number.isFinite(d)) return null;
  return Math.floor(Date.UTC(y, m - 1, d) / 86400000);
}

interface IndexedAvailableOrders {
  byNumber: Map<string, StatementAvailableOrder>;
  byTradeDay: Map<string, Array<{ ord: StatementAvailableOrder; dayInt: number }>>;
}

function buildAvailableOrdersIndex(
  availableOrders: StatementAvailableOrder[] | undefined
): IndexedAvailableOrders {
  const byNumber = new Map<string, StatementAvailableOrder>();
  const byTradeDay = new Map<string, Array<{ ord: StatementAvailableOrder; dayInt: number }>>();
  if (!availableOrders) return { byNumber, byTradeDay };

  for (const ord of availableOrders) {
    byNumber.set(ord.order_number, ord);
    const dayInt = parseVetDateDays(ord.date_vet);
    if (dayInt === null) continue;
    const key = `${String(ord.trade_type || "").toUpperCase()}:${dayInt}`;
    let list = byTradeDay.get(key);
    if (!list) {
      list = [];
      byTradeDay.set(key, list);
    }
    list.push({ ord, dayInt });
  }
  return { byNumber, byTradeDay };
}

function getCandidateOrdersForRow(
  r: EditableRow,
  index: IndexedAvailableOrders
): {
  exactMatches: StatementAvailableOrder[];
  nearbyDateMatches: StatementAvailableOrder[];
} {
  const expectedTrade = r.movement_type === "DEBIT" ? "BUY" : "SELL";
  const rowDays = parseVetDateDays(r.date_vet);
  const exactMatches: Array<{ ord: StatementAvailableOrder; amtDiff: number; dayDiff: number }> = [];
  const nearbyDateMatches: Array<{ ord: StatementAvailableOrder; amtDiff: number; dayDiff: number }> = [];
  const seen = new Set<string>();

  const currentOrdNum = (r.selectedOrder || r.matched_order_number || "").trim();
  if (currentOrdNum) {
    const found = index.byNumber.get(currentOrdNum);
    const pinned: StatementAvailableOrder = found || {
      order_number: currentOrdNum,
      trade_type: r.matched_order_type || expectedTrade,
      fiat_amount: r.matched_order_fiat ?? r.amount_ves,
      crypto_amount: r.matched_order_crypto ?? 0,
      date_vet: r.date_vet,
    };
    seen.add(currentOrdNum);
    exactMatches.push({ ord: pinned, amtDiff: 0, dayDiff: 0 });
  }

  const amtTol = Math.max(1.0, r.amount_ves * 0.005);
  if (rowDays !== null) {
    for (let offset = -4; offset <= 4; offset += 1) {
      const targetDay = rowDays + offset;
      const bucket = index.byTradeDay.get(`${expectedTrade}:${targetDay}`);
      if (!bucket) continue;
      const dayDiff = Math.abs(offset);
      for (const item of bucket) {
        const { ord } = item;
        if (seen.has(ord.order_number)) continue;
        const amtDiff = Math.abs(ord.fiat_amount - r.amount_ves);
        if (amtDiff <= amtTol) {
          seen.add(ord.order_number);
          exactMatches.push({ ord, amtDiff, dayDiff });
        } else if (dayDiff <= 2 && nearbyDateMatches.length < 40) {
          seen.add(ord.order_number);
          nearbyDateMatches.push({ ord, amtDiff, dayDiff });
        }
      }
    }
  }

  exactMatches.sort((a, b) => a.amtDiff - b.amtDiff || a.dayDiff - b.dayDiff);
  nearbyDateMatches.sort((a, b) => a.amtDiff - b.amtDiff || a.dayDiff - b.dayDiff);

  return {
    exactMatches: exactMatches.map((x) => x.ord),
    nearbyDateMatches: nearbyDateMatches.slice(0, 20).map((x) => x.ord),
  };
}

interface EditableRow extends StatementPreviewRow {
  selectedAction: StatementAction;
  selectedOrder: string;
}

interface StatementImportModalProps {
  isOpen: boolean;
  preview: StatementPreviewResponse | null;
  sourceFile: File | null;
  onClose: () => void;
  onPreviewUpdated: (updated: StatementPreviewResponse) => void;
  onCommitted: (res: StatementCommitResponse) => void;
  onError: (msg: string) => void;
  configuredUserBanks?: string[];
}

export function StatementImportModal({
  isOpen,
  preview,
  sourceFile,
  onClose,
  onPreviewUpdated,
  onCommitted,
  onError,
  configuredUserBanks,
}: StatementImportModalProps) {
  const [bankName, setBankName] = useState<string>("");
  const [rows, setRows] = useState<EditableRow[]>([]);
  const [colMap, setColMap] = useState<Record<string, string>>({});
  const [reloadingMap, setReloadingMap] = useState<boolean>(false);
  const [committing, setCommitting] = useState<boolean>(false);
  const [confirmUnconfiguredBank, setConfirmUnconfiguredBank] = useState<boolean>(false);
  const [filters, setFilters] = useState<StatementFiltersState>(() =>
    createDefaultStatementFilters()
  );
  const [showFilters, setShowFilters] = useState<boolean>(false);
  const [bulkAction, setBulkAction] = useState<StatementAction>("IGNORE");
  const [selectedRowIds, setSelectedRowIds] = useState<number[]>([]);
  const [splitTargetOrder, setSplitTargetOrder] = useState<string>("");
  const [page, setPage] = useState<number>(1);
  const [viewMode, setViewMode] = useState<"MOVES" | "AUDIT">("MOVES");
  const [auditStageFilter, setAuditStageFilter] = useState<
    "ALL" | StatementAction | "ROUNDED" | "CANCELLED_REFUND" | "OWN_TRANSFER_SUSPECT"
  >("ALL");
  const [auditPage, setAuditPage] = useState<number>(1);
  const [expandedAuditRows, setExpandedAuditRows] = useState<Set<number>>(() => new Set());
  const [auditInspectRowIndex, setAuditInspectRowIndex] = useState<number | null>(null);
  const [expandedDailyDate, setExpandedDailyDate] = useState<string | null>(null);
  const [dailyPendingOnly, setDailyPendingOnly] = useState<boolean>(false);
  const PAGE_SIZE = 50;

  useEffect(() => {
    if (!preview) return;
    setBankName(preview.bank_name || "");
    setConfirmUnconfiguredBank(false);
    setRows(
      preview.rows.map((r) => ({
        ...r,
        selectedAction: r.suggested_action,
        selectedOrder: r.matched_order_number || "",
      }))
    );
    setColMap({});
    setFilters(createDefaultStatementFilters());
    setSelectedRowIds([]);
    setSplitTargetOrder("");
    setShowFilters(false);
    setPage(1);
    setViewMode("MOVES");
    setAuditStageFilter("ALL");
    setAuditPage(1);
    setExpandedAuditRows(new Set());
    setExpandedDailyDate(null);
    setDailyPendingOnly(false);
    setAuditInspectRowIndex(null);
  }, [preview]);

  const paymentMethodOptions = useMemo(
    () => extractStatementPaymentMethods(rows),
    [rows]
  );
  const dateBounds = useMemo(() => extractStatementDateBounds(rows), [rows]);
  const extraFilterCount = useMemo(
    () => countActiveExtraFilters(filters),
    [filters]
  );
  const anyFilterActive = hasAnyActiveFilter(filters);
  const filteredRows = useMemo(
    () => filterAndSortStatementRows(rows, filters),
    [rows, filters]
  );
  const filteredSummary = useMemo(
    () => summarizeStatementRows(filteredRows),
    [filteredRows]
  );
  const rowStats = useMemo(() => {
    let activeCount = 0;
    let matchedCount = 0;
    let unmatchedCount = 0;
    let feesCount = 0;
    let transfersCount = 0;
    let mismatchCount = 0;
    let thirdPartyAlertCount = 0;
    let roundedMatchCount = 0;
    let cancelledOrderAlertCount = 0;
    let ownTransferSuspectCount = 0;

    for (const r of rows) {
      if (r.selectedAction !== "IGNORE" && r.selectedAction !== "DUPLICATE_EXISTING") {
        activeCount += 1;
      }
      if (r.selectedAction === "P2P_MATCH") {
        matchedCount += 1;
        if (
          r.matched_order_fiat !== null &&
          r.matched_order_fiat !== undefined &&
          Math.round(Math.abs(r.matched_order_fiat - r.amount_ves) * 100) > 5
        ) {
          roundedMatchCount += 1;
        }
      } else if (r.selectedAction === "P2P_UNMATCHED") {
        unmatchedCount += 1;
      } else if (r.selectedAction === "BANK_FEE") {
        feesCount += 1;
      } else if (r.selectedAction === "INTERNAL_TRANSFER") {
        transfersCount += 1;
      }
      if (r.balance_ok === false) mismatchCount += 1;
      if (r.third_party_alert) thirdPartyAlertCount += 1;
      if (r.match_audit?.cancelled_order_match) cancelledOrderAlertCount += 1;
      if (r.match_audit?.own_transfer_suspect) ownTransferSuspectCount += 1;
    }

    return {
      activeCount,
      matchedCount,
      unmatchedCount,
      feesCount,
      transfersCount,
      mismatchCount,
      thirdPartyAlertCount,
      roundedMatchCount,
      cancelledOrderAlertCount,
      ownTransferSuspectCount,
      ignoredOrDupCount: rows.length - activeCount,
    };
  }, [rows]);

  const {
    activeCount,
    matchedCount,
    unmatchedCount,
    feesCount,
    transfersCount,
    mismatchCount,
    thirdPartyAlertCount,
    roundedMatchCount,
    cancelledOrderAlertCount,
    ownTransferSuspectCount,
    ignoredOrDupCount,
  } = rowStats;

  const totalPages = Math.max(1, Math.ceil(filteredRows.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);

  useEffect(() => {
    setPage((prev) => (prev > totalPages ? totalPages : prev));
  }, [totalPages]);

  const pageStart = (safePage - 1) * PAGE_SIZE;
  const visibleRows = useMemo(
    () => filteredRows.slice(pageStart, pageStart + PAGE_SIZE),
    [filteredRows, pageStart]
  );

  const discardedRows = useMemo(
    () => preview?.discarded_rows ?? [],
    [preview?.discarded_rows]
  );
  const discardSummary = useMemo(
    () => preview?.discard_summary ?? {},
    [preview?.discard_summary]
  );
  const totalDiscardedCount = useMemo(() => {
    const sumFromSummary = Object.values(discardSummary).reduce((acc, v) => acc + Number(v || 0), 0);
    return sumFromSummary > 0 ? sumFromSummary : discardedRows.length;
  }, [discardSummary, discardedRows.length]);

  const auditFilteredRows = useMemo(() => {
    if (auditStageFilter === "ALL") return rows;
    if (auditStageFilter === "CANCELLED_REFUND") {
      return rows.filter((r) => Boolean(r.match_audit?.cancelled_order_match));
    }
    if (auditStageFilter === "OWN_TRANSFER_SUSPECT") {
      return rows.filter((r) => Boolean(r.match_audit?.own_transfer_suspect));
    }
    if (auditStageFilter === "ROUNDED") {
      return rows.filter(
        (r) =>
          (r.match_audit?.stage || r.suggested_action) === "P2P_MATCH" &&
          ((r.match_audit?.score_breakdown?.amt_diff_ves ?? 0) > 0.05 ||
            (r.matched_order_fiat !== null &&
              r.matched_order_fiat !== undefined &&
              Math.round(Math.abs(r.matched_order_fiat - r.amount_ves) * 100) > 5))
      );
    }
    return rows.filter(
      (r) => (r.match_audit?.stage || r.suggested_action) === auditStageFilter
    );
  }, [rows, auditStageFilter]);

  const auditTotalPages = Math.max(1, Math.ceil(auditFilteredRows.length / PAGE_SIZE));
  const safeAuditPage = Math.min(auditPage, auditTotalPages);
  const auditVisibleRows = useMemo(() => {
    const start = (safeAuditPage - 1) * PAGE_SIZE;
    return auditFilteredRows.slice(start, start + PAGE_SIZE);
  }, [auditFilteredRows, safeAuditPage]);
  const availableOrders = preview?.available_orders;
  const availableOrdersIndex = useMemo(
    () => buildAvailableOrdersIndex(availableOrders),
    [availableOrders]
  );
  const candidateOrdersByRow = useMemo(() => {
    const map = new Map<number, ReturnType<typeof getCandidateOrdersForRow>>();
    if (!availableOrders) return map;
    for (const row of visibleRows) {
      if (row.selectedAction === "P2P_MATCH") {
        map.set(row.row_index, getCandidateOrdersForRow(row, availableOrdersIndex));
      }
    }
    return map;
  }, [visibleRows, availableOrders, availableOrdersIndex]);

  const bankNotInUserProfile = useMemo(() => {
    if (!configuredUserBanks || configuredUserBanks.length === 0) return false;
    const normDetected = (bankName || "").toLowerCase().trim();
    if (!normDetected || normDetected.includes("desconocido")) return false;
    return !configuredUserBanks.some((b) => {
      const nb = b.toLowerCase().trim();
      return nb === normDetected || nb.includes(normDetected) || normDetected.includes(nb);
    });
  }, [bankName, configuredUserBanks]);

  const selectedRowsForSplit = useMemo(() => {
    if (selectedRowIds.length === 0) return [];
    const idSet = new Set(selectedRowIds);
    return rows.filter((r) => idSet.has(r.row_index));
  }, [rows, selectedRowIds]);

  const selectedSplitSumVes = useMemo(
    () =>
      Math.round(
        selectedRowsForSplit.reduce((acc, r) => acc + Number(r.amount_ves || 0), 0) * 100
      ) / 100,
    [selectedRowsForSplit]
  );

  const selectedSplitDirection = useMemo(
    () =>
      selectedRowsForSplit.length > 0 &&
      selectedRowsForSplit.every((r) => r.movement_type === selectedRowsForSplit[0].movement_type)
        ? selectedRowsForSplit[0].movement_type
        : null,
    [selectedRowsForSplit]
  );

  const splitCandidateOrders = useMemo(() => {
    if (!selectedSplitDirection || !availableOrders) return [];
    const exp = selectedSplitDirection === "DEBIT" ? "BUY" : "SELL";
    return availableOrders.filter(
      (o) => String(o.trade_type || "").toUpperCase() === exp
    );
  }, [availableOrders, selectedSplitDirection]);

  const isViewingExcluded = filters.tab === "DUPLICATES" || filters.action === "IGNORE";
  const bulkTargetRows = useMemo(
    () =>
      filteredRows.filter(
        (r) =>
          r.selectedAction !== "DUPLICATE_EXISTING" &&
          (isViewingExcluded || r.selectedAction !== "IGNORE")
      ),
    [filteredRows, isViewingExcluded]
  );

  if (!isOpen || !preview) return null;

  function toggleRowSelection(rowIdx: number) {
    setSelectedRowIds((prev) =>
      prev.includes(rowIdx) ? prev.filter((id) => id !== rowIdx) : [...prev, rowIdx]
    );
  }

  function handleApplyNto1Match() {
    if (selectedRowIds.length < 2 || !splitTargetOrder.trim()) return;
    const idSet = new Set(selectedRowIds);
    const chosenOrder = splitTargetOrder.trim();
    setRows((prev) =>
      prev.map((r) =>
        idSet.has(r.row_index)
          ? {
              ...r,
              selectedAction: "P2P_MATCH",
              selectedOrder: chosenOrder,
              notes: `Cruce fraccionado N-a-1 (${selectedRowIds.length} pagos) -> Orden ${chosenOrder}`,
            }
          : r
      )
    );
    setSelectedRowIds([]);
    setSplitTargetOrder("");
  }

  function updateFilters(patch: Partial<StatementFiltersState>) {
    setFilters((prev) => ({ ...prev, ...patch }));
    setPage(1);
  }

  function handleResetFilters() {
    setFilters(createDefaultStatementFilters());
    setPage(1);
  }

  function handleApplyBulkToFiltered() {
    if (committing || bulkTargetRows.length === 0) return;
    const targetIds = new Set(bulkTargetRows.map((r) => r.row_index));
    setRows((prev) =>
      applyActionToFilteredStatementRows(prev, targetIds, bulkAction, {
        preserveDuplicates: true,
        preserveIgnored: !isViewingExcluded,
      })
    );
  }

  function handleExportDailyBinanceCsv() {
    const daily = preview?.audit_summary?.daily_binance_reconciliation ?? [];
    if (daily.length === 0) return;
    const esc = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const fmtNum = (n: number) => Number(n || 0).toFixed(2).replace(".", ",");
    const header = [
      "Fecha VET",
      "Primera Hora VET",
      "Ultima Hora VET",
      "Total Ordenes",
      "Compras BUY",
      "Salidas BUY Bs",
      "Ventas SELL",
      "Entradas SELL Bs",
      "Conciliadas PDF",
      "Conciliadas PDF Bs",
      "Conciliadas Previas",
      "Conciliadas Previas Bs",
      "Pendientes",
      "Pendientes Bs",
      "Cobertura %",
    ];
    const lines = [header.map(esc).join(";")];
    for (const d of daily) {
      const mNowVes = d.matched_now_buy_ves + d.matched_now_sell_ves;
      const mPrevVes = d.matched_prev_buy_ves + d.matched_prev_sell_ves;
      const pendVes = d.pending_buy_ves + d.pending_sell_ves;
      lines.push(
        [
          d.date_vet,
          d.first_time_vet,
          d.last_time_vet,
          d.total_orders,
          d.buy_count,
          fmtNum(d.buy_ves),
          d.sell_count,
          fmtNum(d.sell_ves),
          d.matched_now_count,
          fmtNum(mNowVes),
          d.matched_prev_count,
          fmtNum(mPrevVes),
          d.pending_count,
          fmtNum(pendVes),
          fmtNum(d.coverage_pct),
        ]
          .map(esc)
          .join(";")
      );
    }
    const blob = new Blob(["\uFEFF" + lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `cuadre_diario_binance_${(preview?.bank_name || "banco").toLowerCase().replace(/\s+/g, "_")}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  }

  function handleIgnoreUnknownConcept(conceptPattern: string, movementType: "DEBIT" | "CREDIT") {
    if (committing) return;
    const normTarget = conceptPattern.replace(/[^A-Z0-9]+/gi, " ").trim().toUpperCase();
    const targetIds = new Set(
      rows
        .filter((r) => {
          if (r.selectedAction !== "P2P_UNMATCHED" || r.movement_type !== movementType) return false;
          const normRow = (r.concept || "")
            .normalize("NFD")
            .replace(/[\u0300-\u036f]/g, "")
            .toUpperCase()
            .replace(/[^A-Z0-9]+/g, " ")
            .trim();
          return normRow.startsWith(normTarget);
        })
        .map((r) => r.row_index)
    );
    if (targetIds.size === 0) return;
    setRows((prev) =>
      applyActionToFilteredStatementRows(prev, targetIds, "IGNORE", {
        preserveDuplicates: true,
        preserveIgnored: true,
      })
    );
  }

  function renderActionSelect(r: EditableRow, isMobile: boolean) {
    return (
      <select
        aria-label={`${isMobile ? "Acción móvil fila" : "Acción fila"} ${r.row_index}`}
        disabled={committing}
        value={r.selectedAction}
        onChange={(e) =>
          updateRowAction(r.row_index, e.target.value as StatementAction)
        }
        className={`px-2 py-1.5 md:py-1 rounded bg-surface-container-lowest border border-[#1e2430] text-[11px] text-white font-mono disabled:opacity-50 ${
          isMobile ? "w-full" : "w-full max-w-[145px] lg:max-w-[168px]"
        }`}
      >
        <option value="P2P_MATCH">Orden P2P</option>
        <option value="P2P_UNMATCHED">P2P sin orden</option>
        <option value="BANK_FEE">Comisión bancaria</option>
        <option value="INTERNAL_TRANSFER">Capital / traspaso propio</option>
        <option value="DUPLICATE_EXISTING">Duplicado (omitir)</option>
        <option value="IGNORE">Ignorar (gasto personal)</option>
      </select>
    );
  }

  function renderOrderOrNoteControl(r: EditableRow, isMobile: boolean) {
    const auditButton = r.match_audit ? (
      <button
        type="button"
        onClick={() => openRowInAuditView(r.row_index)}
        title={r.match_audit.decision_reason || "Ver desglose de puntaje y candidatas"}
        className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-surface-container border border-[#2a3140] hover:border-primary-container/50 text-[9px] font-mono text-slate-300 hover:text-white cursor-pointer"
      >
        {r.match_audit.score_breakdown
          ? `Score ${r.match_audit.score_breakdown.total_score.toFixed(0)} · Ver`
          : `Auditoría (${r.match_audit.candidates_checked})`}
      </button>
    ) : null;

    if (r.selectedAction !== "P2P_MATCH") {
      return (
        <div className="space-y-1">
          <span className="block text-[10px] font-mono text-slate-500 break-words">
            {r.notes || (isMobile ? "Sin orden vinculada" : "-")}
          </span>
          {r.match_audit?.cancelled_order_match && (
          <div className="flex flex-wrap items-center gap-1">
            <span
              title={r.match_audit.decision_reason || r.notes || ""}
              className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-orange-500/15 border border-orange-400/40 text-[9px] font-mono text-orange-200"
            >
              {r.match_audit.cancelled_order_match.refund_pair_detected ? "⚠ Devol." : "⚠"}{" "}
              {r.match_audit.cancelled_order_match.order_status === "UNPAID"
                ? "SIN PAGAR"
                : "CANCELADA"}{" "}
              #{r.match_audit.cancelled_order_match.order_number.slice(-6)}
            </span>
            {r.selectedAction === "P2P_UNMATCHED" && (
              <button
                type="button"
                disabled={committing}
                onClick={() => updateRowAction(r.row_index, "IGNORE")}
                className="text-[9px] font-mono text-orange-200 underline hover:text-white cursor-pointer"
              >
                Excluir
              </button>
            )}
          </div>
        )}
        {r.match_audit?.own_transfer_suspect && (
          <div className="flex flex-wrap items-center gap-1.5 p-1.5 rounded bg-sky-500/10 border border-sky-400/35 text-[9px] font-mono text-sky-200">
            <span>
              ? Cédula propia ({r.match_audit.own_transfer_suspect.matched_tax_id}
              {r.match_audit.own_transfer_suspect.account_hints?.length
                ? ` · Cta ***${r.match_audit.own_transfer_suspect.account_hints.join(", ***")}`
                : ""}
              ) — ¿Es traspaso propio?
            </span>
            {r.selectedAction === "P2P_UNMATCHED" && (
              <>
                <button
                  type="button"
                  disabled={committing}
                  onClick={() => updateRowAction(r.row_index, "INTERNAL_TRANSFER")}
                  className="px-1.5 py-0.5 rounded bg-sky-500/20 border border-sky-400/50 text-sky-100 hover:bg-sky-500/35 cursor-pointer"
                >
                  Confirmar propio
                </button>
                <button
                  type="button"
                  disabled={committing}
                  onClick={() => updateRowAction(r.row_index, "IGNORE")}
                  className="px-1.5 py-0.5 rounded bg-surface-container border border-[#2a3140] text-slate-300 hover:text-white cursor-pointer"
                >
                  No es propio
                </button>
              </>
            )}
          </div>
        )}
        {auditButton}
        </div>
      );
    }
    const { exactMatches, nearbyDateMatches } = candidateOrdersByRow.get(
      r.row_index
    ) ?? {
      exactMatches: [],
      nearbyDateMatches: [],
    };
    const expectedTrade = r.movement_type === "DEBIT" ? "BUY" : "SELL";
    const roundingDiffVes =
      r.matched_order_fiat !== null && r.matched_order_fiat !== undefined
        ? Math.round((r.matched_order_fiat - r.amount_ves) * 100) / 100
        : r.match_audit?.score_breakdown?.amt_diff_ves ?? 0;
    const hasRoundingDiff = Math.abs(roundingDiffVes) > 0.05;
    return (
      <div className="space-y-1">
        <select
          aria-label={`${isMobile ? "Orden P2P móvil fila" : "Orden P2P fila"} ${r.row_index}`}
          disabled={committing}
          value={r.selectedOrder}
          onChange={(e) => updateRowOrder(r.row_index, e.target.value)}
          className={`px-2 py-1.5 md:py-1 rounded bg-surface-container-lowest border border-[#1e2430] text-[11px] font-mono text-secondary disabled:opacity-50 ${
            isMobile ? "w-full" : "w-full max-w-[165px] lg:max-w-[205px]"
          }`}
        >
          <option value="">
            {exactMatches.length === 0 && nearbyDateMatches.length === 0
              ? `-- Sin orden ${expectedTrade} (${r.date_vet}) --`
              : "-- Elegir orden --"}
          </option>
          {exactMatches.length > 0 && (
            <optgroup label="✓ Coincidencia de monto y fecha">
              {exactMatches.map((ord) => (
                <option key={ord.order_number} value={ord.order_number}>
                  {ord.order_number.slice(-8)} ({ord.trade_type} Bs.{ord.fiat_amount.toFixed(2)} • {ord.date_vet})
                </option>
              ))}
            </optgroup>
          )}
          {nearbyDateMatches.length > 0 && (
            <optgroup label={`Otras ${expectedTrade} del día (${r.date_vet} ±2d)`}>
              {nearbyDateMatches.map((ord) => (
                <option key={ord.order_number} value={ord.order_number}>
                  {ord.order_number.slice(-8)} ({ord.trade_type} Bs.{ord.fiat_amount.toFixed(2)} • {ord.date_vet})
                </option>
              ))}
            </optgroup>
          )}
        </select>
        {hasRoundingDiff && (
          <span
            title={`Cruce por redondeo bancario: orden Bs. ${(r.matched_order_fiat ?? r.amount_ves).toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} vs banco Bs. ${r.amount_ves.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`}
            className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-sky-500/15 border border-sky-400/40 text-[9px] font-mono text-sky-200 tabular-nums"
          >
            Redondeo {roundingDiffVes >= 0 ? "+" : ""}Bs.{" "}
            {roundingDiffVes.toLocaleString("es-VE", {
              minimumFractionDigits: 2,
              maximumFractionDigits: 2,
            })}
          </span>
        )}
        {r.third_party_alert && (
          <span
            title={
              r.third_party_detail ||
              "Titular bancario distinto a contraparte Binance (LOCDOFT / UNIF)"
            }
            className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-amber-500/10 border border-amber-500/30 text-[9px] font-mono text-amber-300"
          >
            ⚠ Posible tercero
            {isMobile && r.third_party_detail ? `: ${r.third_party_detail}` : ""}
          </span>
        )}
        {auditButton}
      </div>
    );
  }

  function openRowInAuditView(rowIndex: number) {
    setAuditStageFilter("ALL");
    const targetPos = rows.findIndex((item) => item.row_index === rowIndex);
    if (targetPos >= 0) {
      setAuditPage(Math.floor(targetPos / PAGE_SIZE) + 1);
    }
    setAuditInspectRowIndex(rowIndex);
    setExpandedAuditRows((prev) => {
      const next = new Set(prev);
      next.add(rowIndex);
      return next;
    });
    setViewMode("AUDIT");
  }

  function toggleAuditRowExpanded(rowIndex: number) {
    setExpandedAuditRows((prev) => {
      const next = new Set(prev);
      if (next.has(rowIndex)) {
        next.delete(rowIndex);
      } else {
        next.add(rowIndex);
      }
      return next;
    });
  }

  function safeCsvCell(raw: unknown): string {
    const str = String(raw ?? "").replace(/[\r\n\t]+/g, " ").trim();
    const neutralized =
      /^[=+@-]/.test(str) && !/^[-+]\d+([.,]\d+)?$/.test(str) ? `'${str}` : str;
    if (/[;"\n]/.test(neutralized)) {
      return `"${neutralized.replace(/"/g, '""')}"`;
    }
    return neutralized;
  }

  function formatEsVeNumber(val: number | null | undefined, digits = 2): string {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "";
    return Number(val).toFixed(digits).replace(".", ",");
  }

  function handleExportAuditCsv() {
    if (!preview) return;
    const header = [
      "Fila",
      "Fecha VET",
      "Referencia",
      "Tipo",
      "Monto Bs",
      "Banco / Método",
      "Etapa Cruce",
      "Acción Sugerida",
      "Orden Cruzada",
      "Confianza %",
      "Pts Fecha",
      "Pts Banco",
      "Pts Hora",
      "Pts Titular",
      "Pts Ref",
      "Pts Monto",
      "Dif. Redondeo (Bs.)",
      "Puntaje Total",
      "Candidatas Evaluadas",
      "Top Candidatas",
      "Motivo Decisión",
    ];
    const lines: string[] = [header.map(safeCsvCell).join(";")];
    for (const r of rows) {
      const ma = r.match_audit;
      const sb = ma?.score_breakdown;
      const topSummary = (ma?.top_candidates ?? [])
        .map(
          (c) =>
            `${c.order_number} (${c.payment_method || "S/B"} | ${c.total_score}pts | ${c.rejection_note})`
        )
        .join(" || ");
      lines.push(
        [
          r.row_index + 1,
          r.date_vet,
          r.reference_number,
          r.movement_type === "CREDIT" ? "INGRESO" : "EGRESO",
          formatEsVeNumber(r.amount_ves, 2),
          r.payment_method,
          ma?.stage || r.suggested_action,
          r.suggested_action,
          r.matched_order_number || "",
          formatEsVeNumber(r.match_confidence, 1),
          sb ? formatEsVeNumber(sb.date_pts, 1) : "",
          sb ? formatEsVeNumber(sb.bank_pts, 1) : "",
          sb ? formatEsVeNumber(sb.time_pts, 1) : "",
          sb ? formatEsVeNumber(sb.counterparty_pts, 1) : "",
          sb ? formatEsVeNumber(sb.ref_pts, 1) : "",
          sb && sb.amount_pts !== undefined ? formatEsVeNumber(sb.amount_pts, 1) : "",
          sb && sb.amt_diff_ves !== undefined ? formatEsVeNumber(sb.amt_diff_ves, 2) : "",
          sb ? formatEsVeNumber(sb.total_score, 1) : "",
          ma?.candidates_checked ?? 0,
          topSummary,
          ma?.decision_reason || r.notes || "",
        ]
          .map(safeCsvCell)
          .join(";")
      );
    }
    if (discardedRows.length > 0) {
      lines.push("");
      lines.push(
        ["--- FILAS DESCARTADAS EN PARSEO ---", "Línea / Pág.", "Motivo", "Detalle", "Contenido Crudo"]
          .map(safeCsvCell)
          .join(";")
      );
      for (const d of discardedRows) {
        lines.push(
          [
            "DESCARTADA",
            `${d.line ? `L${d.line}` : "-"}${d.page ? ` Pág.${d.page}` : ""}`,
            d.reason,
            d.detail,
            d.raw_text,
          ]
            .map(safeCsvCell)
            .join(";")
        );
      }
    }
    const blob = new Blob(["\ufeff" + lines.join("\r\n")], {
      type: "text/csv;charset=utf-8;",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `auditoria_conciliacion_${(bankName || preview.bank_name || "banco")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  }

  function updateRowAction(rowIndex: number, action: StatementAction) {
    setRows((prev) =>
      prev.map((r) => {
        if (r.row_index !== rowIndex) return r;
        let nextOrder =
          action === "P2P_MATCH" ? r.selectedOrder || r.matched_order_number || "" : "";
        if (action === "P2P_MATCH" && !nextOrder) {
          const cands = getCandidateOrdersForRow(r, availableOrdersIndex);
          if (cands.exactMatches.length > 0) {
            nextOrder = cands.exactMatches[0].order_number;
          }
        }
        return {
          ...r,
          selectedAction: action,
          selectedOrder: nextOrder,
        };
      })
    );
  }

  function updateRowOrder(rowIndex: number, orderNum: string) {
    setRows((prev) =>
      prev.map((r) =>
        r.row_index === rowIndex
          ? {
              ...r,
              selectedOrder: orderNum,
              selectedAction: orderNum ? "P2P_MATCH" : r.selectedAction,
            }
          : r
      )
    );
  }

  function handleIgnoreAllUnmatched() {
    setRows((prev) =>
      prev.map((r) =>
        r.selectedAction === "P2P_UNMATCHED"
          ? { ...r, selectedAction: "IGNORE" }
          : r
      )
    );
  }

  async function handleApplyMapping(e: React.FormEvent) {
    e.preventDefault();
    if (!sourceFile) return;
    setReloadingMap(true);
    try {
      const updated = await previewBankStatement(sourceFile, {
        bank_name: bankName.trim() || undefined,
        column_mapping: colMap,
      });
      onPreviewUpdated(updated);
    } catch (err: any) {
      onError(err.message || "No se pudo aplicar el mapeo de columnas.");
    } finally {
      setReloadingMap(false);
    }
  }

  async function handleConfirmCommit() {
    if (!bankName.trim()) {
      onError("Indica el nombre del banco antes de confirmar.");
      return;
    }
    setCommitting(true);
    try {
      const payloadRows: StatementCommitRowPayload[] = rows.map((r) => ({
        row_index: r.row_index,
        date_vet: r.date_vet,
        reference_number: r.reference_number,
        concept: r.concept,
        movement_type: r.movement_type,
        amount_ves: r.amount_ves,
        payment_method: r.payment_method,
        action: r.selectedAction,
        order_number:
          r.selectedAction === "P2P_MATCH" && r.selectedOrder.trim()
            ? r.selectedOrder.trim()
            : null,
        bank_fee_ves: r.selectedAction === "BANK_FEE" ? r.amount_ves : r.bank_fee_ves,
      }));
      const res = await commitBankStatement({
        bank_name: bankName.trim(),
        rows: payloadRows,
      });
      onCommitted(res);
    } catch (err: any) {
      onError(err.message || "No se pudo guardar el estado de cuenta.");
    } finally {
      setCommitting(false);
    }
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Previsualización Universal de Estado de Cuenta"
      className="fixed inset-0 z-50 bg-black/80 backdrop-blur-xs flex items-center justify-center p-1.5 sm:p-3 overscroll-contain"
    >
      <div className="w-[97vw] max-w-6xl xl:max-w-7xl 2xl:max-w-[1620px] rounded-2xl bg-surface-container-low border border-[#1e2430] shadow-2xl flex flex-col max-h-[94vh] overflow-hidden animate-panel-enter">
        {/* Cabecera */}
        <div className="px-4 sm:px-5 py-3 sm:py-4 border-b border-[#1e2430] flex flex-wrap items-center justify-between gap-2.5 sm:gap-3 shrink-0">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="material-symbols-outlined text-[20px] text-secondary shrink-0">
                account_balance
              </span>
              <h3 className="text-sm sm:text-base font-bold text-white">
                Estado de cuenta ({preview.file_type})
              </h3>
              <span
                className={`px-2 py-0.5 rounded text-[10px] font-mono border whitespace-nowrap ${
                  preview.balance_verified
                    ? "bg-tertiary/15 border-tertiary/30 text-tertiary"
                    : "bg-primary-container/15 border-primary-container/35 text-primary"
                }`}
              >
                {preview.balance_verified
                  ? "✓ Saldo verificado"
                  : preview.balance_mismatch_count > 0
                  ? `⚠ ${preview.balance_mismatch_count} fila(s) con diferencia`
                  : "Sin columna saldo verificable"}
              </span>
            </div>
            <p className="text-[11px] text-slate-400 mt-0.5 font-mono tabular-nums">
              Método: {preview.extraction_method} • Orden: {preview.detected_order}
              {preview.opening_balance !== null && preview.opening_balance !== undefined
                ? ` • Saldo inicial: Bs. ${preview.opening_balance.toFixed(2)}`
                : ""}
              {preview.closing_balance !== null && preview.closing_balance !== undefined
                ? ` • Final: Bs. ${preview.closing_balance.toFixed(2)}`
                : ""}
            </p>
          </div>

          <div className="w-full sm:w-auto flex items-center gap-2">
            <label htmlFor="stmt-bank-input" className="sr-only">
              Banco del estado de cuenta
            </label>
            <input
              id="stmt-bank-input"
              type="text"
              value={bankName}
              onChange={(e) => setBankName(e.target.value)}
              placeholder="Nombre del banco"
              className="px-3 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs font-mono text-white flex-1 min-w-0 sm:flex-initial sm:w-48"
            />
            <button
              type="button"
              onClick={onClose}
              className="p-1.5 rounded-lg bg-surface-container hover:bg-surface-container-high text-slate-400 hover:text-white cursor-pointer"
              aria-label="Cerrar previsualización"
            >
              <span className="material-symbols-outlined text-[18px]">close</span>
            </button>
          </div>
        </div>

        {/* Alertas */}
        {preview.warnings.length > 0 && (
          <div className="px-5 py-2.5 bg-primary-container/10 border-b border-primary-container/25 text-xs text-amber-200 space-y-0.5">
            {preview.warnings.map((w, i) => (
              <div key={i}>• {w}</div>
            ))}
          </div>
        )}

        {/* Mapeador manual de columnas para CSV/Excel atípicos */}
        {preview.needs_column_mapping && preview.detected_columns.length > 0 && (
          <form
            onSubmit={handleApplyMapping}
            className="px-5 py-4 bg-surface-container border-b border-[#1e2430] space-y-3"
          >
            <div className="text-xs font-bold text-white">
              Asigna las columnas de tu archivo para este banco:
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2.5">
              {[
                { key: "date", label: "Fecha *" },
                { key: "concept", label: "Concepto" },
                { key: "reference", label: "Referencia" },
                { key: "debit", label: "Débito / Cargo" },
                { key: "credit", label: "Crédito / Abono" },
                { key: "amount", label: "Monto único" },
                { key: "balance", label: "Saldo" },
              ].map((field) => (
                <div key={field.key}>
                  <label className="block text-[10px] font-mono text-slate-400 mb-1">
                    {field.label}
                  </label>
                  <select
                    value={colMap[field.key] || ""}
                    onChange={(e) =>
                      setColMap((prev) => ({ ...prev, [field.key]: e.target.value }))
                    }
                    className="w-full px-2 py-1.5 rounded bg-surface-container-lowest border border-[#1e2430] text-[11px] text-white"
                  >
                    <option value="">(Omitir)</option>
                    {preview.detected_columns.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </div>
              ))}
            </div>
            <button
              type="submit"
              disabled={reloadingMap}
              className="px-3.5 py-1.5 rounded-lg bg-primary-container text-on-primary text-xs font-bold cursor-pointer"
            >
              {reloadingMap ? "Aplicando..." : "Aplicar mapeo"}
            </button>
          </form>
        )}

        {/* Barra de Filtros, Búsqueda y Paginación para alto volumen */}
        {rows.length > 0 && (
          <div className="px-4 sm:px-5 py-2.5 bg-surface-container/60 border-b border-[#1e2430] text-[11px] font-mono shrink-0">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                {(
                  [
                    { id: "ALL", label: `Todos (${rows.length})` },
                    { id: "MATCHED", label: `Conciliados P2P (${matchedCount})` },
                    { id: "UNMATCHED", label: `Sin orden (${unmatchedCount})` },
                    { id: "FEES", label: `Comisiones (${feesCount})` },
                    { id: "TRANSFERS", label: `Traspasos propios (${transfersCount})` },
                    ...(mismatchCount > 0
                      ? [{ id: "MISMATCH" as StatementFilterTab, label: `Descuadres (${mismatchCount})` }]
                      : []),
                    { id: "DUPLICATES", label: `Excluidas (${ignoredOrDupCount})` },
                  ] as Array<{ id: StatementFilterTab; label: string }>
                ).map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => updateFilters({ tab: tab.id })}
                    className={`px-2.5 py-1 rounded-md border transition-colors cursor-pointer shrink-0 ${
                      filters.tab === tab.id
                        ? "bg-surface-container-high border-slate-500 text-white font-semibold"
                        : "bg-surface-container border-[#1e2430] text-slate-400 hover:text-white"
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => setViewMode((m) => (m === "AUDIT" ? "MOVES" : "AUDIT"))}
                  aria-pressed={viewMode === "AUDIT"}
                  className={`px-2.5 py-1 rounded-md border transition-colors cursor-pointer shrink-0 inline-flex items-center gap-1 ${
                    viewMode === "AUDIT"
                      ? "bg-primary-container/20 border-primary-container/60 text-primary font-semibold"
                      : "bg-surface-container border-[#2a3140] text-amber-300 hover:text-white"
                  }`}
                >
                  <span className="material-symbols-outlined text-[13px]">fact_check</span>
                  Auditoría de Cruce ({totalDiscardedCount} desc. · {unmatchedCount} sin cruce
                  {roundedMatchCount > 0 ? ` · ${roundedMatchCount} red.` : ""}
                  {cancelledOrderAlertCount > 0 ? ` · ${cancelledOrderAlertCount} canc./dev.` : ""}
                  {ownTransferSuspectCount > 0 ? ` · ${ownTransferSuspectCount} céd. propia` : ""})
                </button>
                <button
                  type="button"
                  onClick={handleExportAuditCsv}
                  className="px-2.5 py-1 rounded-md bg-surface-container border border-[#2a3140] text-slate-300 hover:text-white hover:border-slate-500 transition-colors cursor-pointer shrink-0 inline-flex items-center gap-1"
                  title="Descargar trazabilidad completa (puntajes, descartes y candidatas) en CSV es-VE"
                >
                  <span className="material-symbols-outlined text-[13px]">download</span>
                  CSV Auditoría
                </button>
              </div>

              <div className="w-full md:w-auto flex flex-wrap items-center gap-2">
                <input
                  type="search"
                  aria-label="Filtrar movimientos por referencia, concepto o monto"
                  value={filters.query}
                  onChange={(e) => updateFilters({ query: e.target.value })}
                  placeholder="Buscar ref, concepto o monto"
                  className="px-2.5 py-1 rounded-md bg-surface-container-lowest border border-[#1e2430] text-[11px] text-white flex-1 min-w-[160px] sm:flex-initial sm:w-56"
                />
                <button
                  type="button"
                  onClick={() => setShowFilters((v) => !v)}
                  aria-expanded={showFilters}
                  className={`md:hidden px-2.5 py-1 rounded-md border text-[11px] inline-flex items-center gap-1 cursor-pointer whitespace-nowrap ${
                    showFilters || extraFilterCount > 0
                      ? "bg-primary-container/15 border-primary-container/40 text-primary font-semibold"
                      : "bg-surface-container border-[#1e2430] text-slate-300 hover:text-white"
                  }`}
                >
                  <span className="material-symbols-outlined text-[14px]">tune</span>
                  Filtros{extraFilterCount > 0 ? ` (${extraFilterCount})` : ""}
                </button>
                {anyFilterActive && (
                  <button
                    type="button"
                    onClick={handleResetFilters}
                    className="px-2.5 py-1 rounded-md bg-surface-container border border-[#2a3140] text-slate-300 hover:text-white cursor-pointer whitespace-nowrap"
                  >
                    Limpiar
                  </button>
                )}
                {totalPages > 1 && (
                  <div className="flex items-center gap-1 text-slate-300 tabular-nums ml-auto md:ml-0">
                    <button
                      type="button"
                      disabled={safePage <= 1}
                      onClick={() => setPage((p) => Math.max(1, Math.min(p, totalPages) - 1))}
                      className="px-2 py-1 rounded bg-surface-container border border-[#1e2430] disabled:opacity-40 cursor-pointer"
                    >
                      ‹
                    </button>
                    <span className="px-1.5">
                      {safePage}/{totalPages}
                    </span>
                    <button
                      type="button"
                      disabled={safePage >= totalPages}
                      onClick={() => setPage((p) => Math.min(totalPages, Math.min(p, totalPages) + 1))}
                      className="px-2 py-1 rounded bg-surface-container border border-[#1e2430] disabled:opacity-40 cursor-pointer"
                    >
                      ›
                    </button>
                  </div>
                )}
              </div>
            </div>

            {/* Filtros avanzados: siempre visibles en escritorio (md+), plegables en móvil */}
            <div
              className={`${
                showFilters ? "grid animate-panel-enter" : "hidden md:flex"
              } grid-cols-2 md:flex md:flex-wrap items-center gap-1.5 sm:gap-2 pt-2 mt-2 border-t border-[#1e2430]/70 w-full max-h-[34vh] overflow-y-auto md:max-h-none md:overflow-visible`}
            >
              <div
                className="col-span-2 md:col-span-auto inline-flex items-center justify-self-start rounded-md bg-surface-container-lowest border border-[#1e2430] p-0.5 shrink-0"
                role="group"
                aria-label="Filtrar por tipo de movimiento"
              >
                {(
                  [
                    { id: "ALL", label: "Todos" },
                    { id: "CREDIT", label: "Ingresos" },
                    { id: "DEBIT", label: "Egresos" },
                  ] as Array<{ id: StatementMovementFilter; label: string }>
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => updateFilters({ movementType: opt.id })}
                    className={`px-2 py-0.5 rounded text-[10px] cursor-pointer whitespace-nowrap ${
                      filters.movementType === opt.id
                        ? opt.id === "CREDIT"
                          ? "bg-tertiary/20 text-tertiary font-semibold"
                          : opt.id === "DEBIT"
                          ? "bg-red-500/20 text-red-300 font-semibold"
                          : "bg-surface-container-high text-white font-semibold"
                        : "text-slate-400 hover:text-white"
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>

              <select
                aria-label="Filtrar por método de pago"
                value={filters.paymentMethod}
                onChange={(e) => updateFilters({ paymentMethod: e.target.value })}
                className="px-2 py-1 rounded-md bg-surface-container-lowest border border-[#1e2430] text-[10px] text-white w-full md:w-auto md:max-w-[165px]"
              >
                <option value="ALL">Método: Todos</option>
                {paymentMethodOptions.map((method) => (
                  <option key={method} value={method}>
                    {formatStatementPaymentMethod(method)}
                  </option>
                ))}
              </select>

              <select
                aria-label="Filtrar por banco"
                value={filters.bank || "ALL"}
                onChange={(e) => updateFilters({ bank: e.target.value })}
                className="px-2 py-1 rounded-md bg-surface-container-lowest border border-[#1e2430] text-[10px] text-white w-full md:w-auto md:max-w-[165px]"
              >
                <option value="ALL">Banco: Todos</option>
                <option value="Banco de Venezuela">Banco de Venezuela</option>
                <option value="Mercantil">Mercantil</option>
                <option value="Banesco">Banesco</option>
              </select>

              <select
                aria-label="Filtrar por clasificación"
                value={filters.action}
                onChange={(e) =>
                  updateFilters({ action: e.target.value as StatementActionFilter })
                }
                className="px-2 py-1 rounded-md bg-surface-container-lowest border border-[#1e2430] text-[10px] text-white w-full md:w-auto md:max-w-[175px]"
              >
                <option value="ALL">Clasificación: Todas</option>
                <option value="P2P_MATCH">P2P con orden</option>
                <option value="P2P_UNMATCHED">P2P sin orden</option>
                <option value="BANK_FEE">Comisión banco</option>
                <option value="INTERNAL_TRANSFER">Traspaso interno</option>
                <option value="DUPLICATE_EXISTING">Duplicado</option>
                <option value="IGNORE">Excluir / Ignorar</option>
              </select>

              <div className="col-span-2 md:col-span-auto flex items-center gap-1.5 w-full md:w-auto">
                <input
                  type="date"
                  aria-label="Fecha desde (VET)"
                  min={dateBounds?.minDate}
                  max={filters.dateTo || dateBounds?.maxDate}
                  value={filters.dateFrom}
                  onChange={(e) => updateFilters({ dateFrom: e.target.value })}
                  className="px-2 py-1 rounded-md bg-surface-container-lowest border border-[#1e2430] text-[10px] text-white flex-1 min-w-0 md:flex-initial [color-scheme:dark]"
                />
                <span className="text-slate-500 text-[10px]">a</span>
                <input
                  type="date"
                  aria-label="Fecha hasta (VET)"
                  min={filters.dateFrom || dateBounds?.minDate}
                  max={dateBounds?.maxDate}
                  value={filters.dateTo}
                  onChange={(e) => updateFilters({ dateTo: e.target.value })}
                  className="px-2 py-1 rounded-md bg-surface-container-lowest border border-[#1e2430] text-[10px] text-white flex-1 min-w-0 md:flex-initial [color-scheme:dark]"
                />
              </div>

              <input
                type="number"
                min="0"
                step="0.01"
                aria-label="Monto mínimo en bolívares"
                placeholder="Mín Bs."
                value={filters.minAmount}
                onChange={(e) => updateFilters({ minAmount: e.target.value })}
                className="px-2 py-1 rounded-md bg-surface-container-lowest border border-[#1e2430] text-[10px] text-white w-full md:w-24 tabular-nums"
              />
              <input
                type="number"
                min="0"
                step="0.01"
                aria-label="Monto máximo en bolívares"
                placeholder="Máx Bs."
                value={filters.maxAmount}
                onChange={(e) => updateFilters({ maxAmount: e.target.value })}
                className="px-2 py-1 rounded-md bg-surface-container-lowest border border-[#1e2430] text-[10px] text-white w-full md:w-24 tabular-nums"
              />

              <select
                aria-label="Ordenar movimientos"
                value={filters.sortOrder}
                onChange={(e) =>
                  updateFilters({ sortOrder: e.target.value as StatementSortOrder })
                }
                className={`px-2 py-1 rounded-md bg-surface-container-lowest border border-[#1e2430] text-[10px] text-white w-full md:w-auto ${
                  thirdPartyAlertCount === 0 ? "col-span-2 md:col-span-auto" : ""
                }`}
              >
                <option value="ORIGINAL">Orden original</option>
                <option value="DATE_DESC">Fecha reciente</option>
                <option value="DATE_ASC">Fecha antigua</option>
                <option value="AMOUNT_DESC">Mayor monto</option>
                <option value="AMOUNT_ASC">Menor monto</option>
              </select>

              {thirdPartyAlertCount > 0 && (
                <button
                  type="button"
                  onClick={() =>
                    updateFilters({ onlyThirdPartyAlerts: !filters.onlyThirdPartyAlerts })
                  }
                  aria-pressed={filters.onlyThirdPartyAlerts}
                  className={`px-2 py-1 rounded-md border text-[10px] cursor-pointer whitespace-nowrap w-full md:w-auto ${
                    filters.onlyThirdPartyAlerts
                      ? "bg-amber-500/20 border-amber-400/50 text-amber-200 font-semibold"
                      : "bg-surface-container-lowest border-[#1e2430] text-amber-300/80 hover:text-amber-200"
                  }`}
                >
                  ⚠ Terceros ({thirdPartyAlertCount})
                </button>
              )}
            </div>

            {/* Resumen del subconjunto filtrado y clasificación en lote sobre filas filtradas */}
            <div className="pt-2 mt-2 border-t border-[#1e2430]/50 w-full flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-400 tabular-nums">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span>
                  Mostrando <strong className="text-white">{filteredSummary.count}</strong> de{" "}
                  <strong className="text-slate-300">{rows.length}</strong>
                </span>
                {filteredSummary.creditCount > 0 && (
                  <span className="text-tertiary">
                    +Bs.{" "}
                    {filteredSummary.creditTotalVes.toLocaleString("es-VE", {
                      minimumFractionDigits: 2,
                      maximumFractionDigits: 2,
                    })}{" "}
                    ({filteredSummary.creditCount})
                  </span>
                )}
                {filteredSummary.debitCount > 0 && (
                  <span className="text-red-300">
                    -Bs.{" "}
                    {filteredSummary.debitTotalVes.toLocaleString("es-VE", {
                      minimumFractionDigits: 2,
                      maximumFractionDigits: 2,
                    })}{" "}
                    ({filteredSummary.debitCount})
                  </span>
                )}
              </div>

              {anyFilterActive && bulkTargetRows.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <label htmlFor="stmt-bulk-action" className="text-slate-400">
                    Lote filtradas:
                  </label>
                  <select
                    id="stmt-bulk-action"
                    aria-label="Clasificación en lote para filas filtradas"
                    disabled={committing}
                    value={bulkAction}
                    onChange={(e) => setBulkAction(e.target.value as StatementAction)}
                    className="px-2 py-0.5 rounded bg-surface-container-lowest border border-[#1e2430] text-[10px] text-white disabled:opacity-50"
                  >
                    <option value="P2P_UNMATCHED">P2P sin orden</option>
                    <option value="BANK_FEE">Comisión banco</option>
                    <option value="INTERNAL_TRANSFER">Traspaso interno</option>
                    <option value="IGNORE">Excluir / Ignorar</option>
                  </select>
                  <button
                    type="button"
                    disabled={committing}
                    onClick={handleApplyBulkToFiltered}
                    className="px-2 py-0.5 rounded bg-primary-container/15 border border-primary-container/40 hover:border-primary-container/70 text-[10px] text-primary font-semibold disabled:opacity-50 cursor-pointer whitespace-nowrap"
                  >
                    Aplicar a {bulkTargetRows.length}
                  </button>
                </div>
              )}
            </div>
          </div>
        )}

        {/* Tabla de Movimientos o Vista de Auditoría de Cruce */}
        <div className="flex-1 min-h-0 overflow-auto overscroll-x-contain p-3 sm:p-4">
          {viewMode === "AUDIT" ? (
            <div className="space-y-4">
              {/* 1. Resumen de lectura, columnas y pool de órdenes */}
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
                <div className="p-4 rounded-xl bg-surface-container border border-[#1e2430] space-y-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <h4 className="text-xs sm:text-sm font-mono uppercase tracking-wider text-white font-bold">
                      1. Campos Leídos y Columnas Ignoradas
                    </h4>
                    <span className="text-xs font-mono text-slate-300">
                      {preview.audit_summary?.extraction_method || preview.extraction_method}
                    </span>
                  </div>
                  {preview.audit_summary?.column_role_map &&
                  Object.keys(preview.audit_summary.column_role_map).length > 0 ? (
                    <div className="flex flex-wrap gap-1.5 text-xs font-mono">
                      {Object.entries(preview.audit_summary.column_role_map).map(([role, col]) => (
                        <span
                          key={role}
                          className="px-2 py-0.5 rounded bg-tertiary/10 border border-tertiary/30 text-tertiary"
                        >
                          {role} ← &quot;{col}&quot;
                        </span>
                      ))}
                    </div>
                  ) : (
                    <p className="text-[10px] font-mono text-slate-400">
                      Extracción geométrica PDF/OCR por bandas de coordenadas (Fecha, Ref, Concepto, Débito/Crédito, Saldo).
                    </p>
                  )}
                  {(preview.audit_summary?.unmapped_columns?.length ?? 0) > 0 && (
                    <div className="pt-1 border-t border-[#1e2430]/70 flex flex-wrap items-center gap-1.5 text-[10px] font-mono">
                      <span className="text-slate-400">Columnas no usadas:</span>
                      {preview.audit_summary!.unmapped_columns!.map((col) => (
                        <span
                          key={col}
                          className="px-2 py-0.5 rounded bg-amber-500/10 border border-amber-500/30 text-amber-300"
                        >
                          {col}
                        </span>
                      ))}
                    </div>
                  )}
                </div>

                <div className="p-4 rounded-xl bg-surface-container border border-[#1e2430] space-y-2.5">
                  <h4 className="text-xs sm:text-sm font-mono uppercase tracking-wider text-white font-bold">
                    2. Universo de Órdenes Evaluadas (±4 días VET)
                  </h4>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-xs font-mono tabular-nums">
                    <div className="p-2.5 rounded-lg bg-surface-container-lowest border border-[#1e2430]">
                      <div className="text-slate-400">Órdenes libres</div>
                      <div className="text-base font-bold text-white mt-0.5">
                        {preview.audit_summary?.orders_in_window ?? preview.available_orders.length}
                      </div>
                    </div>
                    <div className="p-2.5 rounded-lg bg-surface-container-lowest border border-[#1e2430]">
                      <div className="text-slate-400">Ya conciliadas</div>
                      <div className="text-base font-bold text-slate-200 mt-0.5">
                        {preview.audit_summary?.already_matched_orders_count ?? 0}
                      </div>
                    </div>
                    <div className="p-2.5 rounded-lg bg-surface-container-lowest border border-[#1e2430]">
                      <div className="text-slate-400">Recibos previos</div>
                      <div className="text-base font-bold text-slate-200 mt-0.5">
                        {preview.audit_summary?.existing_vouchers_in_window ?? 0}
                      </div>
                    </div>
                    <div className="p-2.5 rounded-lg bg-surface-container-lowest border border-[#1e2430]">
                      <div className="text-slate-400">Enriq. Binance API</div>
                      <div className="text-base font-bold text-primary mt-0.5">
                        {preview.audit_summary?.enriched_orders_count ?? 0}
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              {/* 2. Líneas descartadas durante parseo / deduplicación */}
              <div className="p-4 rounded-xl bg-surface-container border border-[#1e2430] space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h4 className="text-xs sm:text-sm font-mono uppercase tracking-wider text-white font-bold">
                    3. Líneas Saltadas o Descartadas del Archivo ({totalDiscardedCount})
                  </h4>
                  <div className="flex flex-wrap gap-1.5 text-xs font-mono">
                    {Object.entries(discardSummary).map(([reason, cnt]) => (
                      <span
                        key={reason}
                        className="px-2 py-0.5 rounded bg-amber-500/10 border border-amber-500/30 text-amber-200 tabular-nums"
                      >
                        {reason}: {cnt}
                      </span>
                    ))}
                  </div>
                </div>
                {discardedRows.length === 0 ? (
                  <p className="text-[10px] font-mono text-slate-400">
                    No se descartaron líneas de movimientos en el parseo de este archivo.
                  </p>
                ) : (
                  <div className="max-h-56 overflow-auto rounded border border-[#1e2430] bg-surface-container-lowest">
                    <table className="w-full text-left border-collapse text-[10px] font-mono">
                      <thead>
                        <tr className="border-b border-[#1e2430] text-slate-400 uppercase bg-surface-container">
                          <th className="py-1.5 px-2">Línea / Pág.</th>
                          <th className="py-1.5 px-2">Motivo</th>
                          <th className="py-1.5 px-2">Detalle</th>
                          <th className="py-1.5 px-2">Contenido Crudo</th>
                        </tr>
                      </thead>
                      <tbody>
                        {discardedRows.map((d, idx) => (
                          <tr key={`${d.reason}-${d.line ?? idx}-${idx}`} className="border-b border-[#1e2430]/50">
                            <td className="py-1.5 px-2 text-slate-300 whitespace-nowrap tabular-nums">
                              {d.line ? `L${d.line}` : "-"}
                              {d.page ? ` · Pág.${d.page}` : ""}
                            </td>
                            <td className="py-1.5 px-2 text-amber-300 whitespace-nowrap font-semibold">
                              {d.reason}
                            </td>
                            <td className="py-1.5 px-2 text-slate-200">{d.detail}</td>
                            <td className="py-1.5 px-2 text-slate-400 max-w-md truncate" title={d.raw_text}>
                              {d.raw_text || "-"}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>

              {(preview.audit_summary?.unmatched_unknown_concepts?.length ?? 0) > 0 && (
                <div className="p-4 rounded-xl bg-surface-container border border-amber-500/30 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h4 className="text-xs sm:text-sm font-mono uppercase tracking-wider text-amber-300 font-bold">
                      3b. Conceptos No Estándar Sin Cruce ({preview.audit_summary!.unmatched_unknown_concepts!.length})
                    </h4>
                    <span className="text-[10px] font-mono text-slate-400">
                      Detectados automáticamente fuera de giros P2P habituales para excluirlos con 1 clic
                    </span>
                  </div>
                  <div className="max-h-52 overflow-auto rounded border border-[#1e2430] bg-surface-container-lowest">
                    <table className="w-full text-left border-collapse text-[11px] font-mono">
                      <thead>
                        <tr className="border-b border-[#1e2430] text-slate-400 uppercase bg-surface-container">
                          <th className="py-1.5 px-2">Concepto detectado</th>
                          <th className="py-1.5 px-2">Tipo</th>
                          <th className="py-1.5 px-2 text-right">Filas</th>
                          <th className="py-1.5 px-2 text-right">Total (Bs.)</th>
                          <th className="py-1.5 px-2 text-right">Acción</th>
                        </tr>
                      </thead>
                      <tbody>
                        {preview.audit_summary!.unmatched_unknown_concepts!.map((uc) => (
                          <tr key={`${uc.movement_type}-${uc.concept}`} className="border-b border-[#1e2430]/50">
                            <td className="py-1.5 px-2 text-white font-semibold" title={uc.sample_raw || uc.concept}>
                              {uc.concept}
                            </td>
                            <td className="py-1.5 px-2 text-slate-300">
                              {uc.movement_type === "CREDIT" ? "INGRESO" : "EGRESO"}
                            </td>
                            <td className="py-1.5 px-2 text-right text-amber-300 tabular-nums">{uc.count}</td>
                            <td className="py-1.5 px-2 text-right text-slate-200 tabular-nums">
                              Bs. {Number(uc.total_ves || 0).toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                            </td>
                            <td className="py-1.5 px-2 text-right">
                              <button
                                type="button"
                                disabled={committing}
                                onClick={() => handleIgnoreUnknownConcept(uc.concept, uc.movement_type)}
                                className="px-2 py-0.5 rounded bg-amber-500/15 border border-amber-500/40 text-amber-200 hover:bg-amber-500/25 disabled:opacity-50"
                              >
                                Excluir ({uc.count})
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* 3. Trazabilidad de puntajes fila por fila */}
              <div className="p-3 rounded-lg bg-surface-container border border-[#1e2430] space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h4 className="text-[11px] font-mono uppercase tracking-wider text-white font-semibold">
                    4. Trazabilidad de Cruce y Puntajes ({auditFilteredRows.length} filas)
                  </h4>
                  <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-mono">
                    {(
                      [
                        { id: "ALL", label: "Todas" },
                        { id: "P2P_MATCH", label: "P2P Match" },
                        ...(roundedMatchCount > 0
                          ? [{ id: "ROUNDED" as const, label: `Redondeos (${roundedMatchCount})` }]
                          : []),
                        ...(cancelledOrderAlertCount > 0
                          ? [
                              {
                                id: "CANCELLED_REFUND" as const,
                                label: `Canceladas/Devol. (${cancelledOrderAlertCount})`,
                              },
                            ]
                          : []),
                        ...(ownTransferSuspectCount > 0
                          ? [
                              {
                                id: "OWN_TRANSFER_SUSPECT" as const,
                                label: `Posible propio (${ownTransferSuspectCount})`,
                              },
                            ]
                          : []),
                        { id: "P2P_UNMATCHED", label: "Sin cruce" },
                        { id: "DUPLICATE_EXISTING", label: "Duplicadas" },
                        { id: "BANK_FEE", label: "Comisiones" },
                        { id: "INTERNAL_TRANSFER", label: "Traspasos" },
                        { id: "IGNORE", label: "Ignoradas" },
                      ] as Array<{
                        id: "ALL" | StatementAction | "ROUNDED" | "CANCELLED_REFUND" | "OWN_TRANSFER_SUSPECT";
                        label: string;
                      }>
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => {
                          setAuditStageFilter(opt.id);
                          setAuditPage(1);
                        }}
                        className={`px-2 py-0.5 rounded border cursor-pointer ${
                          auditStageFilter === opt.id
                            ? "bg-surface-container-high border-slate-500 text-white font-semibold"
                            : "bg-surface-container-lowest border-[#1e2430] text-slate-400 hover:text-white"
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                    {auditTotalPages > 1 && (
                      <span className="ml-2 inline-flex items-center gap-1 text-slate-300 tabular-nums">
                          <button
                            type="button"
                            disabled={safeAuditPage <= 1}
                            onClick={() => setAuditPage((p) => Math.max(1, Math.min(p, auditTotalPages) - 1))}
                            className="px-2 py-0.5 rounded bg-surface-container-lowest border border-[#1e2430] disabled:opacity-40 cursor-pointer"
                          >
                            ‹
                          </button>
                          <span>
                            {safeAuditPage}/{auditTotalPages}
                          </span>
                          <button
                            type="button"
                            disabled={safeAuditPage >= auditTotalPages}
                            onClick={() =>
                              setAuditPage((p) => Math.min(auditTotalPages, Math.min(p, auditTotalPages) + 1))
                            }
                            className="px-2 py-0.5 rounded bg-surface-container-lowest border border-[#1e2430] disabled:opacity-40 cursor-pointer"
                          >
                          ›
                        </button>
                      </span>
                    )}
                  </div>
                </div>

                <div className="space-y-2">
                  {auditVisibleRows.map((r) => {
                    const ma = r.match_audit;
                    const sb = ma?.score_breakdown;
                    const cands = ma?.top_candidates ?? [];
                    const isExpanded = expandedAuditRows.has(r.row_index);
                    const isInspected = auditInspectRowIndex === r.row_index;
                    const stage = ma?.stage || r.suggested_action;
                    return (
                      <div
                        key={`aud-${r.row_index}`}
                        className={`p-2.5 rounded-lg bg-surface-container-lowest border text-[11px] font-mono space-y-1.5 ${
                          isInspected ? "border-primary-container/70" : "border-[#1e2430]"
                        }`}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-slate-500 tabular-nums">#{r.row_index + 1}</span>
                            <span className="text-slate-300 tabular-nums">{r.date_vet}</span>
                            <span className="text-slate-400">Ref {r.reference_number}</span>
                            <span
                              className={
                                r.movement_type === "CREDIT" ? "text-tertiary font-semibold" : "text-primary font-semibold"
                              }
                            >
                              {r.movement_type === "CREDIT" ? "+" : "-"}Bs.{" "}
                              {r.amount_ves.toLocaleString("es-VE", {
                                minimumFractionDigits: 2,
                                maximumFractionDigits: 2,
                              })}
                            </span>
                            <span
                              className={`px-1.5 py-0.5 rounded text-[10px] border ${
                                stage === "P2P_MATCH"
                                  ? "bg-tertiary/10 border-tertiary/40 text-tertiary"
                                  : stage === "P2P_UNMATCHED"
                                  ? "bg-amber-500/10 border-amber-500/40 text-amber-300"
                                  : "bg-surface-container border-[#2a3140] text-slate-300"
                              }`}
                            >
                              {stage}
                            </span>
                            {ma?.cancelled_order_match && (
                              <span className="px-1.5 py-0.5 rounded text-[10px] bg-orange-500/15 border border-orange-400/40 text-orange-200">
                                {ma.cancelled_order_match.refund_pair_detected
                                  ? "Par devolución +/-"
                                  : `Orden ${ma.cancelled_order_match.order_status}`}{" "}
                                · #{ma.cancelled_order_match.order_number.slice(-8)}
                              </span>
                            )}
                            {ma?.own_transfer_suspect && (
                              <span className="px-1.5 py-0.5 rounded text-[10px] bg-sky-500/15 border border-sky-400/40 text-sky-200">
                                ? Cédula propia {ma.own_transfer_suspect.matched_tax_id}
                                {ma.own_transfer_suspect.account_hints?.length
                                  ? ` · ***${ma.own_transfer_suspect.account_hints.join("/")}`
                                  : ""}
                              </span>
                            )}
                          </div>
                          {cands.length > 0 && (
                            <button
                              type="button"
                              onClick={() => toggleAuditRowExpanded(r.row_index)}
                              className="px-2 py-0.5 rounded bg-surface-container border border-[#2a3140] hover:border-slate-500 text-[10px] text-slate-200 cursor-pointer"
                            >
                              {isExpanded ? "Ocultar" : "Ver"} {cands.length} candidata(s)
                            </button>
                          )}
                        </div>

                        <div className="text-[10px] text-slate-300 truncate" title={r.concept}>
                          {r.concept}
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-2 text-[10px]">
                          <span className="text-slate-300">
                            {ma?.decision_reason || r.notes || "Sin detalle de auditoría"}
                          </span>
                          {sb && (
                            <div className="flex flex-wrap items-center gap-1 tabular-nums">
                              <span className="px-1.5 py-0.5 rounded bg-surface-container border border-[#1e2430] text-slate-300">
                                Fecha {sb.date_pts >= 0 ? `+${sb.date_pts}` : sb.date_pts}
                              </span>
                              <span
                                className={`px-1.5 py-0.5 rounded border ${
                                  sb.bank_pts > 0
                                    ? "bg-tertiary/10 border-tertiary/30 text-tertiary"
                                    : sb.bank_pts < 0
                                    ? "bg-red-500/10 border-red-500/30 text-red-300"
                                    : "bg-surface-container border-[#1e2430] text-slate-400"
                                }`}
                              >
                                Banco {sb.bank_pts >= 0 ? `+${sb.bank_pts}` : sb.bank_pts}
                              </span>
                              <span className="px-1.5 py-0.5 rounded bg-surface-container border border-[#1e2430] text-slate-300">
                                Hora {sb.time_pts >= 0 ? `+${sb.time_pts}` : sb.time_pts}
                              </span>
                              <span className="px-1.5 py-0.5 rounded bg-surface-container border border-[#1e2430] text-slate-300">
                                Titular +{sb.counterparty_pts}
                              </span>
                              <span className="px-1.5 py-0.5 rounded bg-surface-container border border-[#1e2430] text-slate-300">
                                Ref +{sb.ref_pts}
                              </span>
                              {(sb.amount_pts !== undefined && sb.amount_pts !== 0) || (sb.amt_diff_ves ?? 0) > 0.05 ? (
                                <span className="px-1.5 py-0.5 rounded bg-sky-500/15 border border-sky-400/40 text-sky-200">
                                  Redondeo ±Bs. {(sb.amt_diff_ves ?? 0).toFixed(2)} ({sb.amount_pts ?? 0})
                                </span>
                              ) : null}
                              <span className="px-1.5 py-0.5 rounded bg-primary-container/15 border border-primary-container/40 text-primary font-bold">
                                Total {sb.total_score}
                              </span>
                            </div>
                          )}
                        </div>

                        {isExpanded && cands.length > 0 && (
                          <div className="mt-2 pt-2 border-t border-[#1e2430] overflow-x-auto">
                            <table className="w-full text-left border-collapse text-[10px]">
                              <thead>
                                <tr className="text-slate-500 border-b border-[#1e2430]">
                                  <th className="py-1 pr-2">Orden</th>
                                  <th className="py-1 px-2">Fecha VET</th>
                                  <th className="py-1 px-2 text-right">Monto Orden</th>
                                  <th className="py-1 px-2">Banco Binance</th>
                                  <th className="py-1 px-2">Contraparte</th>
                                  <th className="py-1 px-2 text-right">Pts (F / B / H / T / R / M)</th>
                                  <th className="py-1 px-2 text-right">Total</th>
                                  <th className="py-1 pl-2">Resultado</th>
                                </tr>
                              </thead>
                              <tbody>
                                {cands.map((c) => (
                                  <tr
                                    key={`${r.row_index}-${c.order_number}`}
                                    className={`border-b border-[#1e2430]/40 ${
                                      c.selected ? "text-white bg-tertiary/5" : "text-slate-400"
                                    }`}
                                  >
                                    <td className="py-1 pr-2 font-semibold whitespace-nowrap">
                                      {c.selected ? "✓ " : ""}
                                      {c.order_number}
                                    </td>
                                    <td className="py-1 px-2 whitespace-nowrap tabular-nums">{c.date_vet}</td>
                                    <td className="py-1 px-2 text-right whitespace-nowrap tabular-nums">
                                      Bs. {c.fiat_amount.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                                      {(c.amt_diff_ves ?? 0) > 0.05 && (
                                        <span className="ml-1 text-[9px] text-sky-300">
                                          (±{Number(c.amt_diff_ves).toFixed(2)})
                                        </span>
                                      )}
                                    </td>
                                    <td className="py-1 px-2 whitespace-nowrap">
                                      {c.payment_method || <span className="text-slate-500">Sin especificar</span>}
                                    </td>
                                    <td className="py-1 px-2 whitespace-nowrap">{c.counterparty_name || "-"}</td>
                                    <td className="py-1 px-2 text-right whitespace-nowrap tabular-nums">
                                      {c.date_pts}/{c.bank_pts}/{c.time_pts}/{c.counterparty_pts}/{c.ref_pts}/{c.amount_pts ?? 0}
                                    </td>
                                    <td className="py-1 px-2 text-right font-bold whitespace-nowrap tabular-nums">
                                      {c.total_score}
                                    </td>
                                    <td className="py-1 pl-2">{c.rejection_note}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* 5. Cuadre Diario por Hora Binance vs Conciliación Bancaria */}
              {(preview.audit_summary?.daily_binance_reconciliation?.length ?? 0) > 0 && (() => {
                const allDays = preview.audit_summary!.daily_binance_reconciliation!;
                const shownDays = dailyPendingOnly ? allDays.filter((d) => d.pending_count > 0) : allDays;
                const totOrders = allDays.reduce((s, d) => s + d.total_orders, 0);
                const totBuyVes = allDays.reduce((s, d) => s + d.buy_ves, 0);
                const totSellVes = allDays.reduce((s, d) => s + d.sell_ves, 0);
                const totMatched = allDays.reduce((s, d) => s + d.matched_now_count + d.matched_prev_count, 0);
                const totPending = allDays.reduce((s, d) => s + d.pending_count, 0);
                const totPendingVes = allDays.reduce((s, d) => s + d.pending_buy_ves + d.pending_sell_ves, 0);
                return (
                  <div className="p-4 rounded-xl bg-surface-container border border-[#1e2430] space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h4 className="text-xs sm:text-sm font-mono uppercase tracking-wider text-white font-bold">
                          5. Cuadre Diario por Hora Binance vs Conciliación ({allDays.length} días)
                        </h4>
                        <p className="text-[10px] font-mono text-slate-400">
                          Total Binance: <span className="text-white">{totOrders} órd.</span> · Entradas SELL:{" "}
                          <span className="text-tertiary">
                            Bs. {totSellVes.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                          </span>{" "}
                          · Salidas BUY:{" "}
                          <span className="text-red-300">
                            Bs. {totBuyVes.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                          </span>{" "}
                          · Cubiertas: <span className="text-tertiary">{totMatched}/{totOrders}</span> · Pendientes:{" "}
                          <span className="text-amber-300">
                            {totPending} (Bs. {totPendingVes.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })})
                          </span>
                        </p>
                      </div>
                      <div className="flex items-center gap-2 text-[10px] font-mono">
                        <button
                          type="button"
                          onClick={() => setDailyPendingOnly((v) => !v)}
                          className={`px-2.5 py-1 rounded border cursor-pointer ${
                            dailyPendingOnly
                              ? "bg-amber-500/20 border-amber-500/40 text-amber-200"
                              : "bg-surface-container-lowest border-[#1e2430] text-slate-300 hover:text-white"
                          }`}
                        >
                          {dailyPendingOnly ? "Mostrando con pendientes" : "Solo con pendientes"}
                        </button>
                        <button
                          type="button"
                          onClick={handleExportDailyBinanceCsv}
                          className="px-2.5 py-1 rounded bg-surface-container-lowest border border-[#1e2430] text-slate-200 hover:border-primary-container/40 cursor-pointer"
                        >
                          CSV Cuadre Diario
                        </button>
                      </div>
                    </div>

                    <div className="max-h-96 overflow-auto rounded border border-[#1e2430] bg-surface-container-lowest">
                      <table className="w-full text-left border-collapse text-[11px] font-mono">
                        <thead className="sticky top-0 z-10 bg-surface-container border-b border-[#1e2430] text-slate-400 uppercase text-[10px]">
                          <tr>
                            <th className="py-2 px-2">Fecha VET</th>
                            <th className="py-2 px-2">Horario Binance (VET)</th>
                            <th className="py-2 px-2 text-right">Compras BUY (Salidas)</th>
                            <th className="py-2 px-2 text-right">Ventas SELL (Entradas)</th>
                            <th className="py-2 px-2 text-right">Conciliadas (PDF + Prev.)</th>
                            <th className="py-2 px-2 text-right">Pendientes</th>
                            <th className="py-2 px-2 text-right">Cob.</th>
                          </tr>
                        </thead>
                        <tbody>
                          {shownDays.map((d) => {
                            const isOpen = expandedDailyDate === d.date_vet;
                            const mCount = d.matched_now_count + d.matched_prev_count;
                            const mVes = d.matched_now_buy_ves + d.matched_now_sell_ves + d.matched_prev_buy_ves + d.matched_prev_sell_ves;
                            const pVes = d.pending_buy_ves + d.pending_sell_ves;
                            return (
                              <Fragment key={d.date_vet}>
                                <tr
                                  onClick={() => setExpandedDailyDate(isOpen ? null : d.date_vet)}
                                  className="border-b border-[#1e2430]/60 hover:bg-white/[0.03] cursor-pointer"
                                >
                                  <td className="py-2 px-2 font-semibold text-white whitespace-nowrap">
                                    {isOpen ? "▾ " : "▸ "}
                                    {d.date_vet}
                                  </td>
                                  <td className="py-2 px-2 text-slate-300 whitespace-nowrap tabular-nums">
                                    {d.first_time_vet} → {d.last_time_vet}{" "}
                                    <span className="text-slate-500">({d.total_orders})</span>
                                  </td>
                                  <td className="py-2 px-2 text-right text-red-300 whitespace-nowrap tabular-nums">
                                    {d.buy_count} · Bs.{" "}
                                    {d.buy_ves.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                                  </td>
                                  <td className="py-2 px-2 text-right text-tertiary whitespace-nowrap tabular-nums">
                                    {d.sell_count} · Bs.{" "}
                                    {d.sell_ves.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                                  </td>
                                  <td className="py-2 px-2 text-right text-slate-200 whitespace-nowrap tabular-nums">
                                    {mCount} · Bs.{" "}
                                    {mVes.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                                  </td>
                                  <td
                                    className={`py-2 px-2 text-right whitespace-nowrap tabular-nums ${
                                      d.pending_count > 0 ? "text-amber-300 font-semibold" : "text-slate-500"
                                    }`}
                                  >
                                    {d.pending_count} · Bs.{" "}
                                    {pVes.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                                  </td>
                                  <td className="py-2 px-2 text-right whitespace-nowrap tabular-nums">
                                    <span
                                      className={`px-1.5 py-0.5 rounded text-[10px] ${
                                        d.coverage_pct >= 99.9
                                          ? "bg-tertiary/15 text-tertiary"
                                          : d.coverage_pct >= 70
                                          ? "bg-amber-500/15 text-amber-300"
                                          : "bg-red-500/15 text-red-300"
                                      }`}
                                    >
                                      {d.coverage_pct.toFixed(1)}%
                                    </span>
                                  </td>
                                </tr>
                                {isOpen && d.orders.length > 0 && (
                                  <tr className="bg-black/30 border-b border-[#1e2430]">
                                    <td colSpan={7} className="p-2.5">
                                      <div className="max-h-64 overflow-auto rounded border border-[#1e2430]">
                                        <table className="w-full text-left border-collapse text-[10px] font-mono">
                                          <thead>
                                            <tr className="bg-surface-container text-slate-400 border-b border-[#1e2430]">
                                              <th className="py-1 px-2">Hora VET</th>
                                              <th className="py-1 px-2">Orden Binance</th>
                                              <th className="py-1 px-2">Tipo</th>
                                              <th className="py-1 px-2 text-right">Monto Bs.</th>
                                              <th className="py-1 px-2">Banco Binance</th>
                                              <th className="py-1 px-2">Contraparte</th>
                                              <th className="py-1 px-2">Estado Conciliación</th>
                                            </tr>
                                          </thead>
                                          <tbody>
                                            {d.orders.map((ord) => (
                                              <tr key={ord.order_number} className="border-b border-[#1e2430]/40">
                                                <td className="py-1 px-2 text-slate-300 tabular-nums whitespace-nowrap">
                                                  {ord.time_vet}
                                                </td>
                                                <td className="py-1 px-2 text-white whitespace-nowrap">{ord.order_number}</td>
                                                <td className="py-1 px-2 whitespace-nowrap">
                                                  <span
                                                    className={`px-1.5 py-0.5 rounded font-bold ${
                                                      ord.trade_type === "BUY"
                                                        ? "bg-emerald-500 text-black"
                                                        : "bg-red-600 text-white"
                                                    }`}
                                                  >
                                                    {ord.trade_type === "BUY" ? "COMPRA" : "VENTA"}
                                                  </span>
                                                </td>
                                                <td className="py-1 px-2 text-right text-slate-200 tabular-nums whitespace-nowrap">
                                                  Bs. {ord.fiat_amount.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                                                </td>
                                                <td className="py-1 px-2 text-slate-300 whitespace-nowrap">
                                                  {ord.payment_method || "S/B"}
                                                </td>
                                                <td className="py-1 px-2 text-slate-300 whitespace-nowrap">
                                                  {ord.counterparty_name || "-"}
                                                </td>
                                                <td className="py-1 px-2 whitespace-nowrap">
                                                  {ord.status === "MATCHED_NOW" ? (
                                                    <span className="text-tertiary">
                                                      ✓ PDF ({ord.bank_date_vet} · Ref {ord.bank_ref})
                                                    </span>
                                                  ) : ord.status === "MATCHED_PREV" ? (
                                                    <span className="text-sky-300">✓ Conciliada previa</span>
                                                  ) : (
                                                    <span className="text-amber-300">Pendiente</span>
                                                  )}
                                                </td>
                                              </tr>
                                            ))}
                                          </tbody>
                                        </table>
                                      </div>
                                    </td>
                                  </tr>
                                )}
                              </Fragment>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  </div>
                );
              })()}
            </div>
          ) : rows.length === 0 ? (
            <div className="py-12 text-center text-xs text-slate-400">
              No se extrajeron movimientos en este archivo. Revisa el formato o asigna las columnas arriba.
            </div>
          ) : visibleRows.length === 0 ? (
            <div className="py-12 text-center text-xs text-slate-400 space-y-3">
              <p>Ningún movimiento coincide con el filtro actual.</p>
              {anyFilterActive && (
                <button
                  type="button"
                  onClick={handleResetFilters}
                  className="px-3 py-1.5 rounded-md bg-surface-container border border-[#2a3140] text-[11px] font-mono text-white hover:border-primary-container/50 cursor-pointer"
                >
                  Limpiar filtros
                </button>
              )}
            </div>
          ) : (
            <>
              {/* Tarjetas Apiladas para Teléfono (< md) */}
              <div className="md:hidden space-y-2.5">
                {visibleRows.map((r) => (
                  <div
                    key={`mob-${r.row_index}`}
                    className={`p-3 rounded-xl border border-[#1e2430] bg-surface-container/45 space-y-2 ${
                      r.selectedAction === "IGNORE" || r.selectedAction === "DUPLICATE_EXISTING"
                        ? "opacity-55"
                        : ""
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span
                            className={`px-1.5 py-0.5 rounded text-[9px] font-mono font-bold uppercase border ${
                              r.movement_type === "CREDIT"
                                ? "bg-tertiary/15 border-tertiary/30 text-tertiary"
                                : "bg-primary-container/15 border-primary-container/30 text-primary"
                            }`}
                          >
                            {r.movement_type === "CREDIT" ? "INGRESO" : "EGRESO"}
                          </span>
                          <span className="font-mono text-[10px] text-slate-400">
                            Ref {r.reference_number || "-"}
                          </span>
                          {r.payment_method && (
                            <span className="px-1.5 py-0.5 rounded bg-surface-container-high border border-[#242c3b] text-[9px] font-mono text-slate-300">
                              {formatStatementPaymentMethod(r.payment_method)}
                            </span>
                          )}
                          {r.third_party_alert && (
                            <span className="px-1.5 py-0.5 rounded bg-amber-500/15 border border-amber-400/40 text-[9px] font-mono text-amber-300">
                              ⚠ Tercero
                            </span>
                          )}
                        </div>
                        <div className="text-[10px] font-mono text-slate-400 mt-1 tabular-nums">
                          {r.date_vet}
                        </div>
                      </div>

                      <div className="text-right shrink-0 font-mono tabular-nums">
                        <div
                          className={`text-sm font-bold ${
                            r.movement_type === "CREDIT" ? "text-tertiary" : "text-white"
                          }`}
                        >
                          {r.movement_type === "CREDIT" ? "+" : "-"}Bs.{" "}
                          {r.amount_ves.toLocaleString("es-VE", {
                            minimumFractionDigits: 2,
                            maximumFractionDigits: 2,
                          })}
                        </div>
                        {r.balance_ves !== null && r.balance_ves !== undefined && (
                          <div
                            className={`text-[10px] ${
                              r.balance_ok === false ? "text-error font-bold" : "text-slate-400"
                            }`}
                          >
                            Saldo: Bs.{" "}
                            {r.balance_ves.toLocaleString("es-VE", {
                              minimumFractionDigits: 2,
                              maximumFractionDigits: 2,
                            })}
                            {r.balance_ok === false ? " ⚠" : ""}
                          </div>
                        )}
                      </div>
                    </div>

                    <div className="text-xs text-slate-200 leading-snug break-words">
                      {r.concept}
                    </div>

                    <div className="grid grid-cols-1 gap-1.5 pt-1.5 border-t border-[#1e2430]/60">
                      {renderActionSelect(r, true)}
                      {renderOrderOrNoteControl(r, true)}
                    </div>
                  </div>
                ))}
              </div>

              {/* Barra de Cruce Bancario N-a-1 (Pagos fraccionados contra 1 orden P2P) */}
              {selectedRowIds.length >= 2 && (
                <div className="mb-3 p-2.5 rounded-lg bg-secondary/10 border border-secondary/35 flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono">
                  <div className="text-slate-200">
                    <strong className="text-secondary">Cruce N-a-1 ({selectedRowIds.length} filas)</strong>
                    {" · "}Suma:{" "}
                    <strong className="text-white tabular-nums">
                      Bs.{" "}
                      {selectedSplitSumVes.toLocaleString("es-VE", {
                        minimumFractionDigits: 2,
                        maximumFractionDigits: 2,
                      })}
                    </strong>
                    {!selectedSplitDirection && (
                      <span className="ml-2 text-amber-300">
                        (Selecciona solo ingresos o solo egresos)
                      </span>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <select
                      aria-label="Orden P2P destino para cruce N-a-1"
                      value={splitTargetOrder}
                      disabled={!selectedSplitDirection}
                      onChange={(e) => setSplitTargetOrder(e.target.value)}
                      className="px-2 py-1 rounded-md bg-surface-container-lowest border border-[#2a3140] text-[11px] text-white max-w-[260px]"
                    >
                      <option value="">Selecciona orden P2P...</option>
                      {splitCandidateOrders.map((ord) => {
                        const diff = Math.abs(ord.fiat_amount - selectedSplitSumVes);
                        const matchMark = diff <= Math.max(1.0, ord.fiat_amount * 0.005) ? "✓ " : "";
                        return (
                          <option key={ord.order_number} value={ord.order_number}>
                            {matchMark}
                            {ord.order_number} · Bs.{" "}
                            {ord.fiat_amount.toLocaleString("es-VE", {
                              minimumFractionDigits: 2,
                              maximumFractionDigits: 2,
                            })}
                          </option>
                        );
                      })}
                    </select>
                    <button
                      type="button"
                      disabled={!selectedSplitDirection || !splitTargetOrder}
                      onClick={handleApplyNto1Match}
                      className="px-2.5 py-1 rounded-md bg-secondary text-on-secondary font-bold disabled:opacity-40 cursor-pointer"
                    >
                      Vincular N-a-1
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedRowIds([]);
                        setSplitTargetOrder("");
                      }}
                      className="px-2 py-1 rounded-md bg-surface-container border border-[#2a3140] text-slate-300 hover:text-white cursor-pointer"
                    >
                      Cancelar
                    </button>
                  </div>
                </div>
              )}

              {/* Tabla Densa para Laptop y Escritorio (md+) */}
              <div className="hidden md:block">
                <table className="w-full text-left border-collapse text-xs">
                  <thead className="sticky top-0 z-10 bg-surface-container text-[10px] font-mono uppercase text-slate-400 border-b border-[#1e2430]">
                    <tr>
                      <th scope="col" className="py-2 px-2 w-7" title="Seleccionar varias filas para cruce N-a-1">
                        N-1
                      </th>
                      <th scope="col" className="py-2 px-2">Fecha (VET)</th>
                      <th scope="col" className="py-2 px-2">Ref</th>
                      <th scope="col" className="py-2 px-2">Concepto</th>
                      <th scope="col" className="py-2 px-2">Tipo</th>
                      <th scope="col" className="py-2 px-2 text-right">Monto (Bs.)</th>
                      <th scope="col" className="py-2 px-2 text-right">Saldo (Bs.)</th>
                      <th scope="col" className="py-2 px-2">Clasificación</th>
                      <th scope="col" className="py-2 px-2">Orden Binance</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#1e2430]/70">
                    {visibleRows.map((r) => (
                      <tr
                        key={r.row_index}
                        className={`${
                          r.selectedAction === "IGNORE" || r.selectedAction === "DUPLICATE_EXISTING"
                            ? "opacity-50"
                            : "hover:bg-surface-container/50"
                        }`}
                      >
                        <td className="py-2 px-2 text-center">
                          <input
                            type="checkbox"
                            aria-label={`Seleccionar fila ${r.row_index} para cruce N-a-1`}
                            checked={selectedRowIds.includes(r.row_index)}
                            disabled={r.selectedAction === "DUPLICATE_EXISTING"}
                            onChange={() => toggleRowSelection(r.row_index)}
                            className="accent-secondary cursor-pointer"
                          />
                        </td>
                        <td className="py-2 px-2 font-mono text-[11px] text-slate-300 whitespace-nowrap tabular-nums">
                          {r.date_vet}
                        </td>
                        <td className="py-2 px-2 font-mono text-[11px] text-slate-400 whitespace-nowrap">
                          {r.reference_number}
                        </td>
                        <td
                          className="py-2 px-2 text-slate-200 max-w-[165px] lg:max-w-[220px] xl:max-w-[280px]"
                          title={r.concept}
                        >
                          <div className="truncate">{r.concept}</div>
                          {r.transfer_badge && (
                            <div className="mt-0.5 flex items-center gap-1.5 flex-wrap">
                              <span className="px-1.5 py-0.5 rounded bg-sky-500/15 border border-sky-400/35 text-[9px] font-mono text-sky-300">
                                {r.transfer_badge}
                              </span>
                              {r.selectedAction !== "INTERNAL_TRANSFER" && (
                                <button
                                  type="button"
                                  onClick={() =>
                                    setRows((prev) =>
                                      prev.map((item) =>
                                        item.row_index === r.row_index
                                          ? { ...item, selectedAction: "INTERNAL_TRANSFER", selectedOrder: "" }
                                          : item
                                      )
                                    )
                                  }
                                  className="text-[9px] font-mono text-sky-200 underline cursor-pointer"
                                >
                                  Confirmar 1 clic
                                </button>
                              )}
                            </div>
                          )}
                        </td>
                        <td className="py-2 px-2 font-mono text-[11px] whitespace-nowrap">
                          <span
                            className={
                              r.movement_type === "CREDIT" ? "text-tertiary" : "text-primary"
                            }
                          >
                            {r.movement_type === "CREDIT" ? "INGRESO" : "EGRESO"}
                          </span>
                        </td>
                        <td className="py-2 px-2 font-mono font-semibold text-white text-right tabular-nums whitespace-nowrap">
                          {r.amount_ves.toLocaleString("es-VE", {
                            minimumFractionDigits: 2,
                            maximumFractionDigits: 2,
                          })}
                        </td>
                        <td className="py-2 px-2 font-mono text-right tabular-nums whitespace-nowrap">
                          {r.balance_ves !== null && r.balance_ves !== undefined ? (
                            <span
                              className={
                                r.balance_ok === false ? "text-error font-bold" : "text-slate-400"
                              }
                              title={
                                r.balance_ok === false
                                  ? `Diferencia de saldo: Bs. ${r.balance_discrepancy.toFixed(2)}`
                                  : "Cuadre verificado"
                              }
                            >
                              {r.balance_ves.toLocaleString("es-VE", {
                                minimumFractionDigits: 2,
                                maximumFractionDigits: 2,
                              })}{" "}
                              {r.balance_ok === false ? "⚠" : ""}
                            </span>
                          ) : (
                            <span className="text-slate-600">-</span>
                          )}
                        </td>
                        <td className="py-2 px-2">{renderActionSelect(r, false)}</td>
                        <td className="py-2 px-2">{renderOrderOrNoteControl(r, false)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>

        {/* Footer */}
        <div className="px-4 sm:px-5 py-3 sm:py-3.5 border-t border-[#1e2430] bg-surface-container flex flex-wrap items-center justify-between gap-2.5 sm:gap-3 shrink-0">
          <div className="flex flex-wrap items-center gap-3 text-[11px] font-mono text-slate-300 tabular-nums">
            <span>A importar: <strong className="text-white">{activeCount}</strong></span>
            <span>P2P: <strong className="text-secondary">{matchedCount}</strong></span>
            <span>Comisiones: <strong className="text-tertiary">{feesCount}</strong></span>
            <span>Excluidas: <strong className="text-slate-400">{ignoredOrDupCount}</strong></span>
            {rows.some((r) => r.selectedAction === "P2P_UNMATCHED") && (
              <button
                type="button"
                disabled={committing}
                onClick={handleIgnoreAllUnmatched}
                className="px-2.5 py-1 rounded bg-surface-container-high border border-[#1e2430] hover:border-primary-container/50 text-[10px] text-amber-300 disabled:opacity-50 cursor-pointer"
              >
                Excluir no conciliados
              </button>
            )}
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="px-3.5 py-2 rounded-lg bg-surface-container-high text-xs text-slate-300 hover:text-white cursor-pointer"
            >
              Cancelar
            </button>
            <button
              type="button"
              disabled={committing || activeCount === 0 || (bankNotInUserProfile && !confirmUnconfiguredBank)}
              onClick={handleConfirmCommit}
              className="px-4 py-2 rounded-lg bg-primary-container text-on-primary text-xs font-bold hover:brightness-110 disabled:opacity-45 cursor-pointer"
            >
              {committing ? "Guardando..." : `Importar ${activeCount} movimiento(s)`}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

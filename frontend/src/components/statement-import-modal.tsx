"use client";

import React, { useEffect, useMemo, useState } from "react";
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

function getCandidateOrdersForRow(
  r: EditableRow,
  availableOrders: StatementAvailableOrder[]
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
    const found = availableOrders.find((o) => o.order_number === currentOrdNum);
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

  for (const ord of availableOrders) {
    if (seen.has(ord.order_number)) continue;
    if (String(ord.trade_type || "").toUpperCase() !== expectedTrade) continue;

    const amtDiff = Math.abs(ord.fiat_amount - r.amount_ves);
    const ordDays = parseVetDateDays(ord.date_vet);
    const dayDiff =
      rowDays !== null && ordDays !== null ? Math.abs(rowDays - ordDays) : 0;

    if (amtDiff <= amtTol && dayDiff <= 4) {
      seen.add(ord.order_number);
      exactMatches.push({ ord, amtDiff, dayDiff });
    } else if (dayDiff <= 2) {
      seen.add(ord.order_number);
      nearbyDateMatches.push({ ord, amtDiff, dayDiff });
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
  const [bulkAction, setBulkAction] = useState<StatementAction>("INTERNAL_TRANSFER");
  const [selectedRowIds, setSelectedRowIds] = useState<number[]>([]);
  const [splitTargetOrder, setSplitTargetOrder] = useState<string>("");
  const [page, setPage] = useState<number>(1);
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
  const thirdPartyAlertCount = useMemo(
    () => rows.filter((r) => Boolean(r.third_party_alert)).length,
    [rows]
  );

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
  const availableOrders = preview?.available_orders;
  const candidateOrdersByRow = useMemo(() => {
    const map = new Map<number, ReturnType<typeof getCandidateOrdersForRow>>();
    if (!availableOrders) return map;
    for (const row of visibleRows) {
      if (row.selectedAction === "P2P_MATCH") {
        map.set(row.row_index, getCandidateOrdersForRow(row, availableOrders));
      }
    }
    return map;
  }, [visibleRows, availableOrders]);

  const bankNotInUserProfile = useMemo(() => {
    if (!configuredUserBanks || configuredUserBanks.length === 0) return false;
    const normDetected = (bankName || "").toLowerCase().trim();
    if (!normDetected || normDetected.includes("desconocido")) return false;
    return !configuredUserBanks.some((b) => {
      const nb = b.toLowerCase().trim();
      return nb === normDetected || nb.includes(normDetected) || normDetected.includes(nb);
    });
  }, [bankName, configuredUserBanks]);

  if (!isOpen || !preview) return null;

  const activeRows = rows.filter(
    (r) => r.selectedAction !== "IGNORE" && r.selectedAction !== "DUPLICATE_EXISTING"
  );
  const matchedCount = rows.filter((r) => r.selectedAction === "P2P_MATCH").length;
  const unmatchedCount = rows.filter((r) => r.selectedAction === "P2P_UNMATCHED").length;
  const feesCount = rows.filter((r) => r.selectedAction === "BANK_FEE").length;
  const transfersCount = rows.filter((r) => r.selectedAction === "INTERNAL_TRANSFER").length;
  const mismatchCount = rows.filter((r) => r.balance_ok === false).length;
  const ignoredOrDupCount = rows.length - activeRows.length;

  const selectedRowsForSplit = rows.filter((r) => selectedRowIds.includes(r.row_index));
  const selectedSplitSumVes = Math.round(
    selectedRowsForSplit.reduce((acc, r) => acc + Number(r.amount_ves || 0), 0) * 100
  ) / 100;
  const selectedSplitDirection =
    selectedRowsForSplit.length > 0 &&
    selectedRowsForSplit.every((r) => r.movement_type === selectedRowsForSplit[0].movement_type)
      ? selectedRowsForSplit[0].movement_type
      : null;
  const splitCandidateOrders = (availableOrders || []).filter((o) => {
    if (!selectedSplitDirection) return false;
    const exp = selectedSplitDirection === "DEBIT" ? "BUY" : "SELL";
    return String(o.trade_type || "").toUpperCase() === exp;
  });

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
  const isViewingExcluded = filters.tab === "DUPLICATES" || filters.action === "IGNORE";
  const bulkTargetRows = filteredRows.filter(
    (r) =>
      r.selectedAction !== "DUPLICATE_EXISTING" &&
      (isViewingExcluded || r.selectedAction !== "IGNORE")
  );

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
    if (r.selectedAction !== "P2P_MATCH") {
      return (
        <span className="text-[10px] font-mono text-slate-500 break-words">
          {r.notes || (isMobile ? "Sin orden vinculada" : "-")}
        </span>
      );
    }
    const { exactMatches, nearbyDateMatches } = candidateOrdersByRow.get(
      r.row_index
    ) ?? {
      exactMatches: [],
      nearbyDateMatches: [],
    };
    const expectedTrade = r.movement_type === "DEBIT" ? "BUY" : "SELL";
    return (
      <div className="space-y-1">
        {bankNotInUserProfile && (
          <div className="mx-6 mt-3 rounded-xl border border-rose-500/50 bg-rose-500/15 p-3.5 text-xs text-rose-200 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
            <div>
              <p className="font-bold text-rose-300">
                ⚠ Banco no configurado en tu perfil: {bankName}
              </p>
              <p className="mt-0.5 text-rose-200/90">
                Tu perfil solo tiene configurado{" "}
                <span className="font-semibold text-white">
                  {(configuredUserBanks || []).join(", ")}
                </span>
                . Subir un extracto de otro banco puede conciliar operaciones por monto coincidente y descuadrar tus saldos.
              </p>
            </div>
            <label className="inline-flex items-center gap-2 shrink-0 cursor-pointer rounded-lg border border-rose-400/40 bg-rose-950/60 px-3 py-2 font-semibold text-rose-100">
              <input
                type="checkbox"
                checked={confirmUnconfiguredBank}
                onChange={(e) => setConfirmUnconfiguredBank(e.target.checked)}
                className="rounded border-rose-400 text-rose-500 focus:ring-rose-500"
              />
              Confirmo que este extracto es mío
            </label>
          </div>
        )}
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
      </div>
    );
  }

  function updateRowAction(rowIndex: number, action: StatementAction) {
    setRows((prev) =>
      prev.map((r) => {
        if (r.row_index !== rowIndex) return r;
        let nextOrder =
          action === "P2P_MATCH" ? r.selectedOrder || r.matched_order_number || "" : "";
        if (action === "P2P_MATCH" && !nextOrder && preview) {
          const cands = getCandidateOrdersForRow(r, preview.available_orders);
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
      className="fixed inset-0 z-50 bg-black/80 backdrop-blur-xs flex items-center justify-center p-3 sm:p-5 overscroll-contain"
    >
      <div className="w-full max-w-6xl xl:max-w-7xl rounded-2xl bg-surface-container-low border border-[#1e2430] shadow-2xl flex flex-col max-h-[92vh] overflow-hidden animate-panel-enter">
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

        {/* Tabla de Movimientos (Paginada 50/pág para fluidez con 6,000–25,000 filas) */}
        <div className="flex-1 min-h-0 overflow-auto overscroll-x-contain p-3 sm:p-4">
          {rows.length === 0 ? (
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
            <span>A importar: <strong className="text-white">{activeRows.length}</strong></span>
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
              disabled={committing || activeRows.length === 0 || (bankNotInUserProfile && !confirmUnconfiguredBank)}
              onClick={handleConfirmCommit}
              className="px-4 py-2 rounded-lg bg-primary-container text-on-primary text-xs font-bold hover:brightness-110 disabled:opacity-45 cursor-pointer"
            >
              {committing ? "Guardando..." : `Importar ${activeRows.length} movimiento(s)`}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

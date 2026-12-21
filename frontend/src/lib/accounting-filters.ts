import type { ConvertAuditItem, ConvertPurposeType, JournalEntryItem, WalletMovementItem } from "./api";

export type JournalAccountFilter =
  | "ALL"
  | "1.1.01"
  | "1.1.05"
  | "4.1.01"
  | "6.1.01"
  | "5.1.02"
  | "5.2.01"
  | "CRYPTO_EXPENSES"
  | "EQUITY"
  | "UNIDENTIFIED";

export interface JournalFiltersState {
  query: string;
  accountFilter: JournalAccountFilter;
  bankFilter: string;
  dateFrom: string;
  dateTo: string;
}

export interface JournalFilterSummary {
  linesCount: number;
  entriesCount: number;
  totalDebit: number;
  totalCredit: number;
}

export interface PaginatedJournalResult {
  items: JournalEntryItem[];
  page: number;
  pageSize: number;
  totalEntriesCount: number;
  totalLinesCount: number;
  totalPages: number;
}

export type WalletStatusFilter = "ALL" | "PENDING" | "CLASSIFIED";
export type WalletDirectionFilter = "ALL" | "DEPOSIT" | "WITHDRAWAL";
export type WalletChannelFilter = "ALL" | "BINANCE_PAY" | "ONCHAIN" | "MANUAL";

export interface WalletFiltersState {
  query: string;
  status: WalletStatusFilter;
  direction: WalletDirectionFilter;
  channel: WalletChannelFilter;
}

function normalizeText(raw: string): string {
  return (raw || "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .trim();
}

export function createDefaultJournalFilters(): JournalFiltersState {
  return {
    query: "",
    accountFilter: "ALL",
    bankFilter: "ALL",
    dateFrom: "",
    dateTo: "",
  };
}

export function createDefaultWalletFilters(): WalletFiltersState {
  return {
    query: "",
    status: "ALL",
    direction: "ALL",
    channel: "ALL",
  };
}

function matchesAccountFilter(
  code: string,
  filter: JournalAccountFilter
): boolean {
  const clean = (code || "").trim();
  switch (filter) {
    case "ALL":
      return true;
    case "CRYPTO_EXPENSES":
      return clean === "5.2.03" || clean === "5.2.04";
    case "EQUITY":
      return clean === "3.1.01" || clean === "3.1.02";
    case "UNIDENTIFIED":
      return clean === "2.1.09" || clean === "1.1.09" || clean === "5.2.02";
    default:
      return clean === filter;
  }
}

function matchesBankFilter(entry: JournalEntryItem, bankFilter: string): boolean {
  if (!bankFilter || bankFilter === "ALL") return true;
  const hay = normalizeText(`${entry.account_name} ${entry.description} ${entry.reference}`);
  const target = normalizeText(bankFilter);
  if (target.includes("venezuela") || target === "bdv") {
    return hay.includes("venezuela") || hay.includes("bdv");
  }
  return hay.includes(target);
}

/** Filtra asientos del Libro Diario por texto, cuenta, banco y rango VET. */
export function filterJournalEntries(
  entries: readonly JournalEntryItem[],
  filters: JournalFiltersState
): JournalEntryItem[] {
  const qRaw = (filters.query || "").trim();
  const qNorm = normalizeText(qRaw.replace(/^#/, ""));
  const isHashNumber = qRaw.startsWith("#") && /^\d+$/.test(qRaw.slice(1).trim());
  const dateFrom = (filters.dateFrom || "").trim();
  const dateTo = (filters.dateTo || "").trim();

  // Si filtra por banco, mantener coherencia por asiento completo si el banco aparece en alguna línea del asiento
  let bankMatchingSeatNumbers: Set<number> | null = null;
  if (filters.bankFilter && filters.bankFilter !== "ALL") {
    bankMatchingSeatNumbers = new Set<number>();
    for (const e of entries) {
      if (matchesBankFilter(e, filters.bankFilter)) {
        bankMatchingSeatNumbers.add(e.entry_number);
      }
    }
  }

  return entries.filter((e) => {
    if (!matchesAccountFilter(e.account_code, filters.accountFilter)) {
      return false;
    }
    if (bankMatchingSeatNumbers !== null && !bankMatchingSeatNumbers.has(e.entry_number)) {
      return false;
    }
    if (dateFrom || dateTo) {
      const isoDate = (e.date_time || "").slice(0, 10);
      if (!isoDate || isoDate === "-") return false;
      if (dateFrom && isoDate < dateFrom) return false;
      if (dateTo && isoDate > dateTo) return false;
    }
    if (qNorm) {
      if (isHashNumber) {
        return String(e.entry_number) === qRaw.slice(1).trim();
      }
      const hay = normalizeText(
        `#${e.entry_number} ${e.entry_number} ${e.account_code} ${e.account_name} ${e.reference} ${e.description} ${e.order_number || ""}`
      );
      if (!hay.includes(qNorm)) {
        return false;
      }
    }
    return true;
  });
}

/** Suma líneas, asientos distintos, Debe y Haber de la vista filtrada. */
export function summarizeJournalEntries(
  entries: readonly JournalEntryItem[]
): JournalFilterSummary {
  const seatNums = new Set<number>();
  let totalDebit = 0;
  let totalCredit = 0;
  for (const e of entries) {
    seatNums.add(e.entry_number);
    totalDebit += Number(e.debit || 0);
    totalCredit += Number(e.credit || 0);
  }
  return {
    linesCount: entries.length,
    entriesCount: seatNums.size,
    totalDebit: Math.round(totalDebit * 100) / 100,
    totalCredit: Math.round(totalCredit * 100) / 100,
  };
}

/** Pagina por asientos completos (entry_number) de 50 en 50 sin dividir Debe/Haber. */
export function paginateJournalGroups(
  entries: readonly JournalEntryItem[],
  page: number,
  pageSize = 50
): PaginatedJournalResult {
  const safeSize = Math.max(1, pageSize);
  const orderedSeatNums: number[] = [];
  const seen = new Set<number>();
  for (const e of entries) {
    if (!seen.has(e.entry_number)) {
      seen.add(e.entry_number);
      orderedSeatNums.push(e.entry_number);
    }
  }
  const totalEntriesCount = orderedSeatNums.length;
  const totalPages = Math.max(1, Math.ceil(totalEntriesCount / safeSize));
  const safePage = Math.min(Math.max(1, page), totalPages);
  const startIdx = (safePage - 1) * safeSize;
  const pageSeatSet = new Set(orderedSeatNums.slice(startIdx, startIdx + safeSize));
  const items = entries.filter((e) => pageSeatSet.has(e.entry_number));

  return {
    items,
    page: safePage,
    pageSize: safeSize,
    totalEntriesCount,
    totalLinesCount: entries.length,
    totalPages,
  };
}

function classifyWalletChannel(item: WalletMovementItem): WalletChannelFilter {
  const ch = normalizeText(item.channel || "");
  if (ch.includes("pay")) return "BINANCE_PAY";
  if (ch.includes("manual")) return "MANUAL";
  if (ch.includes("trc") || ch.includes("bsc") || ch.includes("erc") || ch.includes("sol") || ch.includes("arb") || ch.includes("matic") || ch.includes("ton") || ch.includes("chain")) {
    return "ONCHAIN";
  }
  return ch ? "ONCHAIN" : "MANUAL";
}

/** Filtra Movimientos USDT por estado fiscal, sentido, canal y búsqueda de texto. */
export function filterWalletMovements(
  items: readonly WalletMovementItem[],
  filters: WalletFiltersState
): WalletMovementItem[] {
  const qNorm = normalizeText(filters.query || "");
  return items.filter((item) => {
    const cls = (item.classification_status || "CLASSIFIED").toUpperCase();
    if (filters.status !== "ALL" && cls !== filters.status) {
      return false;
    }
    if (filters.direction !== "ALL" && item.movement_type !== filters.direction) {
      return false;
    }
    if (filters.channel !== "ALL" && classifyWalletChannel(item) !== filters.channel) {
      return false;
    }
    if (qNorm) {
      const hay = normalizeText(
        `${item.counterparty || ""} ${item.note || ""} ${item.txid || ""} ${item.channel || ""} ${item.fiscal_category || ""}`
      );
      if (!hay.includes(qNorm)) return false;
    }
    return true;
  });
}

export type ConvertAuditStatusFilter = "ALL" | ConvertAuditItem["audit_status"];
export type ConvertAuditPurposeFilter = "ALL" | ConvertPurposeType;

export interface ConvertAuditFiltersState {
  query: string;
  status: ConvertAuditStatusFilter;
  purpose: ConvertAuditPurposeFilter;
  fromAsset: string;
  onlyWithPostSales: boolean;
  dateFrom: string;
  dateTo: string;
}

export interface ConvertAuditFilteredSummary {
  count: number;
  workP2pCount: number;
  nonP2pCount: number;
  squaredCount: number;
  bcvFallbackCount: number;
  postDeficitCount: number;
  totalToAmount: number;
  totalCostVes: number;
  totalPostSalesUsdt: number;
}

export function createDefaultConvertAuditFilters(): ConvertAuditFiltersState {
  return {
    query: "",
    status: "ALL",
    purpose: "ALL",
    fromAsset: "ALL",
    onlyWithPostSales: false,
    dateFrom: "",
    dateTo: "",
  };
}

/** Filtra filas de Auditoría Cronológica Convert ↔ FIFO por estado, propósito, activo, fechas, ventas posteriores y búsqueda. */
export function filterConvertAuditItems(
  items: readonly ConvertAuditItem[],
  filters: ConvertAuditFiltersState
): ConvertAuditItem[] {
  const qNorm = normalizeText(filters.query || "");
  const assetFilter = (filters.fromAsset || "ALL").trim().toUpperCase();
  const dateFrom = (filters.dateFrom || "").trim();
  const dateTo = (filters.dateTo || "").trim();

  return items.filter((item) => {
    if (filters.status !== "ALL" && item.audit_status !== filters.status) {
      return false;
    }
    if (filters.purpose !== "ALL" && item.purpose !== filters.purpose) {
      return false;
    }
    if (assetFilter && assetFilter !== "ALL" && (item.from_asset || "").toUpperCase() !== assetFilter) {
      return false;
    }
    if (filters.onlyWithPostSales && Number(item.usdt_sold_after || 0) <= 1e-8) {
      return false;
    }
    if (dateFrom || dateTo) {
      const d = (item.date_vet || item.timestamp_vet || "").slice(0, 10);
      if (!d) return false;
      if (dateFrom && d < dateFrom) return false;
      if (dateTo && d > dateTo) return false;
    }
    if (qNorm) {
      const hay = normalizeText(
        `${item.timestamp_vet} ${item.txid_base || ""} ${item.from_asset} ${item.to_asset} ${item.from_amount} ${item.to_amount} ${item.convert_total_cost_ves} ${item.audit_status} ${item.purpose}`
      );
      if (!hay.includes(qNorm)) return false;
    }
    return true;
  });
}

/** Resume totales de la vista filtrada de Auditoría Convert ↔ FIFO. */
export function summarizeConvertAuditItems(
  items: readonly ConvertAuditItem[]
): ConvertAuditFilteredSummary {
  let workP2pCount = 0;
  let nonP2pCount = 0;
  let squaredCount = 0;
  let bcvFallbackCount = 0;
  let postDeficitCount = 0;
  let totalToAmount = 0;
  let totalCostVes = 0;
  let totalPostSalesUsdt = 0;

  for (const it of items) {
    if (it.purpose === "WORK_P2P") workP2pCount += 1;
    else nonP2pCount += 1;
    if (it.audit_status === "CUADRADO") squaredCount += 1;
    else if (it.audit_status === "SIN_ORIGEN_SRC_BCV") bcvFallbackCount += 1;
    else if (it.audit_status === "DEFICIT_POST_CONVERT") postDeficitCount += 1;
    totalToAmount += Number(it.to_amount || 0);
    totalCostVes += Number(it.convert_total_cost_ves || 0);
    totalPostSalesUsdt += Number(it.usdt_sold_after || 0);
  }

  return {
    count: items.length,
    workP2pCount,
    nonP2pCount,
    squaredCount,
    bcvFallbackCount,
    postDeficitCount,
    totalToAmount: Math.round(totalToAmount * 10000) / 10000,
    totalCostVes: Math.round(totalCostVes * 100) / 100,
    totalPostSalesUsdt: Math.round(totalPostSalesUsdt * 10000) / 10000,
  };
}

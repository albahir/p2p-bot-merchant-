import type { JournalEntryItem, WalletMovementItem } from "./api";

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

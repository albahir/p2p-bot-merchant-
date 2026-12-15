import type { StatementAction, StatementPreviewRow } from "./api";

export type StatementFilterTab =
  | "ALL"
  | "UNMATCHED"
  | "MATCHED"
  | "FEES"
  | "TRANSFERS"
  | "MISMATCH"
  | "DUPLICATES";

export type StatementMovementFilter = "ALL" | "CREDIT" | "DEBIT";
export type StatementActionFilter = "ALL" | StatementAction;
export type StatementSortOrder =
  | "ORIGINAL"
  | "DATE_DESC"
  | "DATE_ASC"
  | "AMOUNT_DESC"
  | "AMOUNT_ASC";

export interface StatementFilterableRow extends StatementPreviewRow {
  selectedAction: StatementAction;
  selectedOrder: string;
}

export interface StatementFiltersState {
  tab: StatementFilterTab;
  query: string;
  movementType: StatementMovementFilter;
  paymentMethod: string;
  bank?: string;
  action: StatementActionFilter;
  dateFrom: string;
  dateTo: string;
  minAmount: string;
  maxAmount: string;
  onlyThirdPartyAlerts: boolean;
  sortOrder: StatementSortOrder;
}

export interface StatementRowsSummary {
  count: number;
  creditCount: number;
  debitCount: number;
  creditTotalVes: number;
  debitTotalVes: number;
  netTotalVes: number;
  grossTotalVes: number;
}

const PAYMENT_METHOD_LABELS: Record<string, string> = {
  PAGO_MOVIL: "Pago Móvil",
  TRANSFER: "Transferencia",
  INTERBANK: "Interbancario",
  CREDITO_INMEDIATO: "Crédito Inmediato",
  DEBITO_INMEDIATO: "Débito Inmediato",
  BANK_FEE: "Comisión Bancaria",
  DOMICILIACION: "Domiciliación",
  CHEQUE: "Cheque",
  EFECTIVO: "Efectivo",
  UNKNOWN: "Otro / Sin método",
  OTHER: "Otro / Sin método",
};

const ISO_DATE_PREFIX_RE = /^\d{4}-\d{2}-\d{2}$/;

/** Create a clean initial filter state for statement preview inspection. */
export function createDefaultStatementFilters(): StatementFiltersState {
  return {
    tab: "ALL",
    query: "",
    movementType: "ALL",
    paymentMethod: "ALL",
    bank: "ALL",
    action: "ALL",
    dateFrom: "",
    dateTo: "",
    minAmount: "",
    maxAmount: "",
    onlyThirdPartyAlerts: false,
    sortOrder: "ORIGINAL",
  };
}

function normalizeSearchText(value: string): string {
  return value
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .trim();
}

function parseAmountFilter(raw: string): number | null {
  const cleaned = raw.trim().replace(/\s+/g, "");
  if (!cleaned || !/^\d+([.,]\d+)?([eE][+-]?\d+)?$/.test(cleaned)) {
    return null;
  }
  const parsed = Number(cleaned.replace(",", "."));
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : null;
}

function roundVes(value: number): number {
  return Math.round(value * 100) / 100;
}

/** Format a raw statement payment_method code into a concise Spanish label. */
export function formatStatementPaymentMethod(method: string): string {
  const clean = (method || "").trim();
  if (!clean) return "Sin método";
  const upper = clean.toUpperCase();
  if (PAYMENT_METHOD_LABELS[upper]) {
    return PAYMENT_METHOD_LABELS[upper];
  }
  return clean
    .replace(/_/g, " ")
    .toLowerCase()
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

/** Extract sorted unique payment methods present in statement rows. */
export function extractStatementPaymentMethods(
  rows: readonly Pick<StatementPreviewRow, "payment_method">[]
): string[] {
  const unique = new Set<string>();
  for (const row of rows) {
    const method = (row.payment_method || "").trim();
    if (method) {
      unique.add(method);
    }
  }
  return Array.from(unique).sort((a, b) => a.localeCompare(b, "es"));
}

/** Extract minimum and maximum YYYY-MM-DD VET dates present in rows. */
export function extractStatementDateBounds(
  rows: readonly Pick<StatementPreviewRow, "date_vet">[]
): { minDate: string; maxDate: string } | null {
  let minDate = "";
  let maxDate = "";
  for (const row of rows) {
    const isoDate = (row.date_vet || "").trim().slice(0, 10);
    if (!ISO_DATE_PREFIX_RE.test(isoDate)) continue;
    if (!minDate || isoDate < minDate) minDate = isoDate;
    if (!maxDate || isoDate > maxDate) maxDate = isoDate;
  }
  return minDate ? { minDate, maxDate } : null;
}

/** Count active non-default secondary filter and sort criteria. */
export function countActiveExtraFilters(filters: StatementFiltersState): number {
  let count = 0;
  if (filters.movementType !== "ALL") count += 1;
  if (filters.paymentMethod !== "ALL") count += 1;
  if (filters.bank && filters.bank !== "ALL") count += 1;
  if (filters.action !== "ALL") count += 1;
  if (filters.dateFrom.trim() !== "") count += 1;
  if (filters.dateTo.trim() !== "") count += 1;
  if (parseAmountFilter(filters.minAmount) !== null) count += 1;
  if (parseAmountFilter(filters.maxAmount) !== null) count += 1;
  if (filters.onlyThirdPartyAlerts) count += 1;
  if (filters.sortOrder !== "ORIGINAL") count += 1;
  return count;
}

/** Return true if any tab, search query, or extra filter/sort is active. */
export function hasAnyActiveFilter(filters: StatementFiltersState): boolean {
  return (
    filters.tab !== "ALL" ||
    filters.query.trim() !== "" ||
    countActiveExtraFilters(filters) > 0
  );
}

function matchesFilterTab(
  row: Pick<StatementFilterableRow, "selectedAction" | "balance_ok">,
  tab: StatementFilterTab
): boolean {
  switch (tab) {
    case "UNMATCHED":
      return row.selectedAction === "P2P_UNMATCHED";
    case "MATCHED":
      return row.selectedAction === "P2P_MATCH";
    case "FEES":
      return row.selectedAction === "BANK_FEE";
    case "TRANSFERS":
      return row.selectedAction === "INTERNAL_TRANSFER";
    case "MISMATCH":
      return row.balance_ok === false;
    case "DUPLICATES":
      return (
        row.selectedAction === "DUPLICATE_EXISTING" ||
        row.selectedAction === "IGNORE"
      );
    case "ALL":
    default:
      return true;
  }
}

function buildSearchHaystack(row: StatementFilterableRow): string {
  const fixedAmount = row.amount_ves.toFixed(2);
  const commaAmount = fixedAmount.replace(".", ",");
  const localizedAmount = row.amount_ves.toLocaleString("es-VE", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return normalizeSearchText(
    [
      row.date_vet,
      row.reference_number,
      row.concept,
      fixedAmount,
      commaAmount,
      localizedAmount,
      row.payment_method,
      formatStatementPaymentMethod(row.payment_method),
      row.selectedOrder,
      row.third_party_detail || "",
      row.matched_transfer_bank || "",
      row.transfer_badge || "",
      row.notes || "",
    ].join(" ")
  );
}

/** Filter and sort statement preview rows without mutating the source array. */
export function filterAndSortStatementRows<T extends StatementFilterableRow>(
  rows: readonly T[],
  filters: StatementFiltersState
): T[] {
  const queryNorm = normalizeSearchText(filters.query);
  const tokens = queryNorm ? queryNorm.split(/\s+/).filter(Boolean) : [];
  const minAmt = parseAmountFilter(filters.minAmount);
  const maxAmt = parseAmountFilter(filters.maxAmount);
  const dateFrom = filters.dateFrom.trim();
  const dateTo = filters.dateTo.trim();

  const filtered = rows.filter((row) => {
    if (!matchesFilterTab(row, filters.tab)) return false;
    if (
      filters.movementType !== "ALL" &&
      row.movement_type !== filters.movementType
    ) {
      return false;
    }
    if (
      filters.paymentMethod !== "ALL" &&
      (row.payment_method || "").trim() !== filters.paymentMethod
    ) {
      return false;
    }
    if (filters.action !== "ALL" && row.selectedAction !== filters.action) {
      return false;
    }
    if (filters.bank && filters.bank !== "ALL") {
      const bankNeedle = normalizeSearchText(filters.bank);
      const rowBankHay = normalizeSearchText(
        `${row.matched_transfer_bank || ""} ${row.transfer_badge || ""} ${row.concept} ${row.notes || ""}`
      );
      const isBdv = bankNeedle.includes("venezuela") || bankNeedle === "bdv";
      if (isBdv ? !(rowBankHay.includes("venezuela") || rowBankHay.includes("bdv")) : !rowBankHay.includes(bankNeedle)) {
        return false;
      }
    }
    if (dateFrom || dateTo) {
      const isoDate = (row.date_vet || "").trim().slice(0, 10);
      if (!isoDate) return false;
      if (dateFrom && isoDate < dateFrom) return false;
      if (dateTo && isoDate > dateTo) return false;
    }
    if (minAmt !== null && row.amount_ves < minAmt) return false;
    if (maxAmt !== null && row.amount_ves > maxAmt) return false;
    if (filters.onlyThirdPartyAlerts && !row.third_party_alert) return false;
    if (tokens.length > 0) {
      const haystack = buildSearchHaystack(row);
      for (const token of tokens) {
        if (!haystack.includes(token)) return false;
      }
    }
    return true;
  });

  if (filters.sortOrder === "ORIGINAL") {
    return filtered;
  }

  return [...filtered].sort((a, b) => {
    switch (filters.sortOrder) {
      case "DATE_DESC":
        return (
          (b.date_vet || "").localeCompare(a.date_vet || "") ||
          a.row_index - b.row_index
        );
      case "DATE_ASC":
        return (
          (a.date_vet || "").localeCompare(b.date_vet || "") ||
          a.row_index - b.row_index
        );
      case "AMOUNT_DESC":
        return b.amount_ves - a.amount_ves || a.row_index - b.row_index;
      case "AMOUNT_ASC":
        return a.amount_ves - b.amount_ves || a.row_index - b.row_index;
      default:
        return a.row_index - b.row_index;
    }
  });
}

/** Summarize movement counts and VES totals for a set of statement rows. */
export function summarizeStatementRows(
  rows: readonly Pick<StatementFilterableRow, "movement_type" | "amount_ves">[]
): StatementRowsSummary {
  let creditCount = 0;
  let debitCount = 0;
  let creditTotalVes = 0;
  let debitTotalVes = 0;

  for (const row of rows) {
    const absAmount = Math.abs(row.amount_ves || 0);
    if (row.movement_type === "CREDIT") {
      creditCount += 1;
      creditTotalVes += absAmount;
    } else {
      debitCount += 1;
      debitTotalVes += absAmount;
    }
  }

  const roundedCredit = roundVes(creditTotalVes);
  const roundedDebit = roundVes(debitTotalVes);

  return {
    count: rows.length,
    creditCount,
    debitCount,
    creditTotalVes: roundedCredit,
    debitTotalVes: roundedDebit,
    netTotalVes: roundVes(roundedCredit - roundedDebit),
    grossTotalVes: roundVes(roundedCredit + roundedDebit),
  };
}

/** Apply a bulk action to targeted rows while protecting duplicates (and optionally ignored rows). */
export function applyActionToFilteredStatementRows<T extends StatementFilterableRow>(
  allRows: readonly T[],
  targetRowIndices: ReadonlySet<number>,
  action: StatementAction,
  options: { preserveDuplicates?: boolean; preserveIgnored?: boolean } = {}
): T[] {
  const preserveDuplicates = options.preserveDuplicates ?? true;
  const preserveIgnored = options.preserveIgnored ?? false;
  if (targetRowIndices.size === 0) {
    return [...allRows];
  }

  return allRows.map((row) => {
    if (!targetRowIndices.has(row.row_index)) {
      return row;
    }
    if (preserveDuplicates && row.selectedAction === "DUPLICATE_EXISTING") {
      return row;
    }
    if (preserveIgnored && row.selectedAction === "IGNORE") {
      return row;
    }
    return {
      ...row,
      selectedAction: action,
      selectedOrder: action === "P2P_MATCH" ? row.selectedOrder : "",
    };
  });
}

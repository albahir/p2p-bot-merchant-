import test from "node:test";
import assert from "node:assert/strict";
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
  type StatementFilterableRow,
} from "../src/lib/statement-filters";

function makeRow(overrides: Partial<StatementFilterableRow>): StatementFilterableRow {
  return {
    row_index: 0,
    date_vet: "2026-10-01 10:00:00",
    reference_number: "REF-0001",
    concept: "OPERACION DE CREDITO INMEDIATO",
    movement_type: "CREDIT",
    amount_ves: 1000,
    bank_fee_ves: 0,
    balance_ves: null,
    balance_ok: null,
    balance_discrepancy: 0,
    payment_method: "CREDITO_INMEDIATO",
    suggested_action: "P2P_UNMATCHED",
    matched_order_number: null,
    matched_order_type: null,
    matched_order_crypto: null,
    matched_order_fiat: null,
    match_confidence: 0,
    notes: "",
    third_party_alert: false,
    third_party_detail: null,
    selectedAction: "P2P_UNMATCHED",
    selectedOrder: "",
    ...overrides,
  };
}

const SAMPLE_ROWS: StatementFilterableRow[] = [
  makeRow({
    row_index: 1,
    date_vet: "2026-10-01 09:15:00",
    reference_number: "32338973",
    concept: "OPERACION DE CREDITO INMEDIATO - TRANSF. PRE.",
    movement_type: "DEBIT",
    amount_ves: 9400,
    payment_method: "CREDITO_INMEDIATO",
    suggested_action: "P2P_UNMATCHED",
    selectedAction: "P2P_UNMATCHED",
  }),
  makeRow({
    row_index: 2,
    date_vet: "2026-10-02 14:30:00",
    reference_number: "99887766",
    concept: "PAGO MOVIL RECIBIDO CLIENTE CARLOS",
    movement_type: "CREDIT",
    amount_ves: 12293.5,
    payment_method: "PAGO_MOVIL",
    suggested_action: "P2P_MATCH",
    matched_order_number: "206789012345",
    selectedAction: "P2P_MATCH",
    selectedOrder: "206789012345",
  }),
  makeRow({
    row_index: 3,
    date_vet: "2026-10-02 18:45:00",
    reference_number: "FEE-001",
    concept: "COMISION PAGO MOVIL IGTF / BANCO",
    movement_type: "DEBIT",
    amount_ves: 45.2,
    bank_fee_ves: 45.2,
    payment_method: "BANK_FEE",
    suggested_action: "BANK_FEE",
    selectedAction: "BANK_FEE",
  }),
  makeRow({
    row_index: 4,
    date_vet: "2026-10-05 11:05:00",
    reference_number: "INT-7788",
    concept: "TRASPASO PROPIO A CUENTA BANESCO",
    movement_type: "DEBIT",
    amount_ves: 28000,
    payment_method: "TRANSFER",
    suggested_action: "INTERNAL_TRANSFER",
    selectedAction: "INTERNAL_TRANSFER",
    balance_ok: false,
    balance_discrepancy: 50,
  }),
  makeRow({
    row_index: 5,
    date_vet: "2026-10-07 16:20:00",
    reference_number: "3P-4411",
    concept: "TRANSFERENCIA ENVIADA A TERCERO JUAN PEREZ",
    movement_type: "DEBIT",
    amount_ves: 5000,
    payment_method: "TRANSFER",
    suggested_action: "P2P_UNMATCHED",
    selectedAction: "P2P_UNMATCHED",
    third_party_alert: true,
    third_party_detail: "Titular distinto: Juan Perez V-12345678",
  }),
  makeRow({
    row_index: 6,
    date_vet: "2026-10-07 17:00:00",
    reference_number: "DUP-009",
    concept: "MOVIMIENTO YA IMPORTADO ANTERIORMENTE",
    movement_type: "CREDIT",
    amount_ves: 1500,
    payment_method: "PAGO_MOVIL",
    suggested_action: "DUPLICATE_EXISTING",
    selectedAction: "DUPLICATE_EXISTING",
  }),
];

test("createDefaultStatementFilters resets all criteria and keeps ORIGINAL order", () => {
  const defaults = createDefaultStatementFilters();
  assert.equal(defaults.tab, "ALL");
  assert.equal(defaults.movementType, "ALL");
  assert.equal(defaults.paymentMethod, "ALL");
  assert.equal(defaults.action, "ALL");
  assert.equal(defaults.sortOrder, "ORIGINAL");
  assert.equal(defaults.onlyThirdPartyAlerts, false);
  assert.equal(countActiveExtraFilters(defaults), 0);
  assert.equal(hasAnyActiveFilter(defaults), false);
});

test("extractStatementPaymentMethods and formatStatementPaymentMethod normalize methods deterministically", () => {
  const methods = extractStatementPaymentMethods(SAMPLE_ROWS);
  assert.deepEqual(methods, ["BANK_FEE", "CREDITO_INMEDIATO", "PAGO_MOVIL", "TRANSFER"]);
  assert.equal(formatStatementPaymentMethod("PAGO_MOVIL"), "Pago Móvil");
  assert.equal(formatStatementPaymentMethod("TRANSFER"), "Transferencia");
  assert.equal(formatStatementPaymentMethod("CREDITO_INMEDIATO"), "Crédito Inmediato");
  assert.equal(formatStatementPaymentMethod("BANK_FEE"), "Comisión Bancaria");
});

test("extractStatementDateBounds computes VET min and max YYYY-MM-DD", () => {
  assert.deepEqual(extractStatementDateBounds(SAMPLE_ROWS), {
    minDate: "2026-10-01",
    maxDate: "2026-10-07",
  });
  assert.equal(extractStatementDateBounds([]), null);
});

test("filterAndSortStatementRows filters by movementType, paymentMethod, action, date range, amount range, and alerts", () => {
  const base = createDefaultStatementFilters();

  const credits = filterAndSortStatementRows(SAMPLE_ROWS, { ...base, movementType: "CREDIT" });
  assert.deepEqual(
    credits.map((r) => r.row_index),
    [2, 6]
  );

  const transfers = filterAndSortStatementRows(SAMPLE_ROWS, { ...base, paymentMethod: "TRANSFER" });
  assert.deepEqual(
    transfers.map((r) => r.row_index),
    [4, 5]
  );

  const internalOnly = filterAndSortStatementRows(SAMPLE_ROWS, { ...base, action: "INTERNAL_TRANSFER" });
  assert.deepEqual(
    internalOnly.map((r) => r.row_index),
    [4]
  );

  const dateWindow = filterAndSortStatementRows(SAMPLE_ROWS, {
    ...base,
    dateFrom: "2026-10-02",
    dateTo: "2026-10-05",
  });
  assert.deepEqual(
    dateWindow.map((r) => r.row_index),
    [2, 3, 4]
  );

  const amountRange = filterAndSortStatementRows(SAMPLE_ROWS, {
    ...base,
    minAmount: "5000",
    maxAmount: "12293,50",
  });
  assert.deepEqual(
    amountRange.map((r) => r.row_index),
    [1, 2, 5]
  );

  const alertsOnly = filterAndSortStatementRows(SAMPLE_ROWS, {
    ...base,
    onlyThirdPartyAlerts: true,
  });
  assert.deepEqual(
    alertsOnly.map((r) => r.row_index),
    [5]
  );
});

test("filterAndSortStatementRows supports diacritic-insensitive multi-token search across concept, order, and detail", () => {
  const base = createDefaultStatementFilters();

  const diacriticMatch = filterAndSortStatementRows(SAMPLE_ROWS, {
    ...base,
    query: "comisión pago móvil",
  });
  assert.deepEqual(
    diacriticMatch.map((r) => r.row_index),
    [3]
  );

  const orderMatch = filterAndSortStatementRows(SAMPLE_ROWS, {
    ...base,
    query: "206789012345",
  });
  assert.deepEqual(
    orderMatch.map((r) => r.row_index),
    [2]
  );

  const alertDetailMatch = filterAndSortStatementRows(SAMPLE_ROWS, {
    ...base,
    query: "v-12345678 juan",
  });
  assert.deepEqual(
    alertDetailMatch.map((r) => r.row_index),
    [5]
  );
});

test("filterAndSortStatementRows sorts by date and amount in ascending and descending order", () => {
  const base = createDefaultStatementFilters();

  const amountDesc = filterAndSortStatementRows(SAMPLE_ROWS, { ...base, sortOrder: "AMOUNT_DESC" });
  assert.deepEqual(
    amountDesc.map((r) => r.row_index),
    [4, 2, 1, 5, 6, 3]
  );

  const amountAsc = filterAndSortStatementRows(SAMPLE_ROWS, { ...base, sortOrder: "AMOUNT_ASC" });
  assert.deepEqual(
    amountAsc.map((r) => r.row_index),
    [3, 6, 5, 1, 2, 4]
  );

  const dateDesc = filterAndSortStatementRows(SAMPLE_ROWS, { ...base, sortOrder: "DATE_DESC" });
  assert.deepEqual(
    dateDesc.map((r) => r.row_index),
    [6, 5, 4, 3, 2, 1]
  );

  const dateAsc = filterAndSortStatementRows(SAMPLE_ROWS, { ...base, sortOrder: "DATE_ASC" });
  assert.deepEqual(
    dateAsc.map((r) => r.row_index),
    [1, 2, 3, 4, 5, 6]
  );
});

test("summarizeStatementRows aggregates credit, debit, net, and gross totals accurately", () => {
  const summary = summarizeStatementRows(SAMPLE_ROWS);
  assert.equal(summary.count, 6);
  assert.equal(summary.creditCount, 2);
  assert.equal(summary.debitCount, 4);
  assert.equal(Number(summary.creditTotalVes.toFixed(2)), 13793.5);
  assert.equal(Number(summary.debitTotalVes.toFixed(2)), 42445.2);
  assert.equal(Number(summary.netTotalVes.toFixed(2)), -28651.7);
  assert.equal(Number(summary.grossTotalVes.toFixed(2)), 56238.7);
});

test("countActiveExtraFilters tracks non-default criteria and applyActionToFilteredStatementRows protects duplicates by default", () => {
  const active = {
    ...createDefaultStatementFilters(),
    movementType: "DEBIT" as const,
    dateFrom: "2026-10-01",
    minAmount: "100",
    sortOrder: "AMOUNT_DESC" as const,
  };
  assert.equal(countActiveExtraFilters(active), 4);
  assert.equal(hasAnyActiveFilter(active), true);

  // Applying a bulk action on rows [2, 5, 6] must clear selectedOrder on row 2 (matched)
  // and keep row 6 as DUPLICATE_EXISTING by default
  const updated = applyActionToFilteredStatementRows(SAMPLE_ROWS, new Set([2, 5, 6]), "INTERNAL_TRANSFER");
  assert.equal(updated.find((r) => r.row_index === 2)?.selectedAction, "INTERNAL_TRANSFER");
  assert.equal(updated.find((r) => r.row_index === 2)?.selectedOrder, "");
  assert.equal(updated.find((r) => r.row_index === 5)?.selectedAction, "INTERNAL_TRANSFER");
  assert.equal(updated.find((r) => r.row_index === 6)?.selectedAction, "DUPLICATE_EXISTING");
  assert.equal(updated.find((r) => r.row_index === 1)?.selectedAction, "P2P_UNMATCHED");

  // With preserveIgnored: true, IGNORE rows remain excluded during mixed-view bulk edits
  const withIgnored = SAMPLE_ROWS.map((r) =>
    r.row_index === 1 ? { ...r, selectedAction: "IGNORE" as const } : r
  );
  const protectedIgnored = applyActionToFilteredStatementRows(
    withIgnored,
    new Set([1, 5]),
    "BANK_FEE",
    { preserveIgnored: true }
  );
  assert.equal(protectedIgnored.find((r) => r.row_index === 1)?.selectedAction, "IGNORE");
  assert.equal(protectedIgnored.find((r) => r.row_index === 5)?.selectedAction, "BANK_FEE");
});

test("filterAndSortStatementRows supports exponential amount bounds and es-VE localized search", () => {
  const base = createDefaultStatementFilters();

  const sciMin = filterAndSortStatementRows(SAMPLE_ROWS, { ...base, minAmount: "1e3" });
  assert.deepEqual(
    sciMin.map((r) => r.row_index),
    [1, 2, 4, 5, 6]
  );
  assert.equal(countActiveExtraFilters({ ...base, minAmount: "1e3" }), 1);

  const sciRange = filterAndSortStatementRows(SAMPLE_ROWS, {
    ...base,
    minAmount: "1.2e+4",
    maxAmount: "2,8e+4",
  });
  assert.deepEqual(
    sciRange.map((r) => r.row_index),
    [2, 4]
  );

  // Invalid numeric input remains distinct from valid bounds and does not count as active
  assert.equal(countActiveExtraFilters({ ...base, minAmount: "abc", maxAmount: "1e+" }), 0);
  assert.equal(filterAndSortStatementRows(SAMPLE_ROWS, { ...base, minAmount: "abc" }).length, 6);

  // Localized es-VE amount ("12.293,50") matches alongside raw dot and comma forms
  for (const amountQuery of ["12.293,50", "12293.50", "12293,50"]) {
    const matched = filterAndSortStatementRows(SAMPLE_ROWS, { ...base, query: amountQuery });
    assert.deepEqual(
      matched.map((r) => r.row_index),
      [2],
      `Expected query ${amountQuery} to match row 2`
    );
  }
});

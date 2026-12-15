import assert from "node:assert/strict";
import test from "node:test";

import {
  createDefaultJournalFilters,
  createDefaultWalletFilters,
  filterJournalEntries,
  filterWalletMovements,
  paginateJournalGroups,
  summarizeJournalEntries,
} from "../src/lib/accounting-filters.js";
import type { JournalEntryItem, WalletMovementItem } from "../src/lib/api.js";

function makeJournalEntry(
  entryNumber: number,
  accountCode: string,
  accountName: string,
  debit: number,
  credit: number,
  dateTime: string,
  reference = "REF-1",
  description = "Operación P2P Mercantil"
): JournalEntryItem {
  return {
    id: entryNumber * 10 + (debit > 0 ? 1 : 2),
    entry_number: entryNumber,
    date_time: dateTime,
    account_code: accountCode,
    account_name: accountName,
    debit,
    credit,
    reference,
    description,
    voucher_id: null,
    order_number: null,
    entry_hash: `hash-${entryNumber}`,
  };
}

test("filterJournalEntries supports text search, account, pending shortcut (2.1.09/1.1.09/5.2.02), bank and date range", () => {
  const entries: JournalEntryItem[] = [
    makeJournalEntry(1545, "1.1.01", "Banco Nacional VES - Mercantil", 15000, 0, "2026-12-05 10:00:00", "00501234", "Venta P2P Juan Pérez - Banco: Mercantil"),
    makeJournalEntry(1545, "4.1.01", "Ingresos Brutos P2P (Ventas USDT)", 0, 15000, "2026-12-05 10:00:00", "00501234", "Venta P2P Mercantil"),
    makeJournalEntry(1546, "1.1.09", "Egresos Bancarios por Conciliar", 8000, 0, "2026-12-08 14:30:00", "u1:PAY:991", "Débito BDV sin identificar"),
    makeJournalEntry(1546, "1.1.01", "Banco Nacional VES - Banco de Venezuela", 0, 8000, "2026-12-08 14:30:00", "u1:PAY:991", "Egreso Banco de Venezuela"),
    makeJournalEntry(1547, "5.2.02", "Egresos Bancarios por Identificar", 3000, 0, "2026-12-10 09:00:00", "OLD-5202", "Histórico Banesco"),
    makeJournalEntry(1548, "1.1.01", "Banco Nacional VES - Banesco", 4500, 0, "2026-12-12 11:00:00", "BAN-77", "Ingreso por identificar Banesco"),
    makeJournalEntry(1548, "2.1.09", "Pasivos / Créditos Bancarios por Conciliar", 0, 4500, "2026-12-12 11:00:00", "BAN-77", "Depósito no conciliado"),
  ];

  // Buscador por número de asiento #1545
  const byNum = filterJournalEntries(entries, {
    ...createDefaultJournalFilters(),
    query: "#1545",
  });
  assert.equal(byNum.length, 2);
  assert.equal(summarizeJournalEntries(byNum).totalDebit, 15000);
  assert.equal(summarizeJournalEntries(byNum).totalCredit, 15000);

  // Atajo rápido Partidas por identificar (2.1.09 / 1.1.09 / 5.2.02)
  const pendingOnly = filterJournalEntries(entries, {
    ...createDefaultJournalFilters(),
    accountFilter: "UNIDENTIFIED",
  });
  assert.deepEqual(
    pendingOnly.map((e) => e.account_code),
    ["1.1.09", "5.2.02", "2.1.09"]
  );

  // Filtro por Banco + rango de fechas
  const bdvDec = filterJournalEntries(entries, {
    ...createDefaultJournalFilters(),
    bankFilter: "Banco de Venezuela",
    dateFrom: "2026-12-08",
    dateTo: "2026-12-08",
  });
  assert.equal(bdvDec.length, 2);
});

test("paginateJournalGroups slices 50 complete entry_numbers per page without splitting balanced seats", () => {
  const entries: JournalEntryItem[] = [];
  for (let n = 1; n <= 55; n += 1) {
    entries.push(makeJournalEntry(n, "1.1.01", "Bancos", 100 * n, 0, "2026-12-01 12:00:00"));
    entries.push(makeJournalEntry(n, "4.1.01", "Ingresos", 0, 100 * n, "2026-12-01 12:00:00"));
  }

  const page1 = paginateJournalGroups(entries, 1, 50);
  assert.equal(page1.totalEntriesCount, 55);
  assert.equal(page1.totalPages, 2);
  assert.equal(page1.items.length, 100);

  const page2 = paginateJournalGroups(entries, 2, 50);
  assert.equal(page2.items.length, 10);
  assert.equal(page2.items[0].entry_number, 51);
});

test("filterWalletMovements filters by classification status, direction, channel and query", () => {
  const items: WalletMovementItem[] = [
    {
      id: 1,
      movement_type: "DEPOSIT",
      asset: "USDT",
      amount: 19.42,
      fee: 0,
      channel: "BINANCE_PAY",
      txid: "PAY-1001",
      counterparty: "Carlos Ruiz",
      note: "Pago cliente",
      status: "COMPLETED",
      classification_status: "PENDING",
      fiscal_category: null,
      igtf_applicable: false,
      unit_cost_ves: null,
      date_vet: "2026-12-04 10:00",
    },
    {
      id: 2,
      movement_type: "WITHDRAWAL",
      asset: "USDT",
      amount: 21.07,
      fee: 1.0,
      channel: "TRC20",
      txid: "0xabc123",
      counterparty: "TXWallet...",
      note: "Traspaso wallet propia",
      status: "COMPLETED",
      classification_status: "CLASSIFIED",
      fiscal_category: "OWN_TRANSFER",
      igtf_applicable: false,
      unit_cost_ves: 900,
      date_vet: "2026-12-05 12:00",
    },
  ];

  assert.equal(
    filterWalletMovements(items, { ...createDefaultWalletFilters(), status: "PENDING" }).length,
    1
  );
  assert.equal(
    filterWalletMovements(items, { ...createDefaultWalletFilters(), direction: "WITHDRAWAL", channel: "ONCHAIN" }).length,
    1
  );
  assert.equal(
    filterWalletMovements(items, { ...createDefaultWalletFilters(), query: "Carlos" }).length,
    1
  );
});

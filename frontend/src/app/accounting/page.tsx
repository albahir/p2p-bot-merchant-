"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { AppShell } from "@/components/app-shell";
import { BankAmountInput } from "@/components/bank-amount-input";
import { BankLogo } from "@/components/bank-logo";
import { CryptoIcon } from "@/components/crypto-icon";
import { StatementImportModal } from "@/components/statement-import-modal";
import { pushAppNotification } from "@/lib/notifications";
import {
  AccountingPeriodConfig,
  BinanceSyncScope,
  ConvertAuditResponse,
  ConvertPurposeType,
  FiscalSummary,
  JournalEntryItem,
  LedgerSummaryItem,
  OpeningDiagnosticResponse,
  StatementCommitResponse,
  StatementPreviewResponse,
  UploadVoucherResponse,
  User,
  VENEZUELAN_BANK_CATALOG,
  WalletFiscalCategory,
  WalletMovementItem,
  IntegrityAuditReport,
  adjustRetroactiveSellCosts,
  bankMatchesProfile,
  canonicalBankName,
  classifyWalletMovement,
  classifyWalletMovementsBulk,
  closeFiscalPeriod,
  createManualVoucher,
  createWalletMovement,
  convertCryptoMovement,
  deleteWalletMovement,
  downloadAccountingExcel,
  downloadAccountingPdf,
  downloadIntegrityAuditCsv,
  getAccountingPeriodConfig,
  getCachedApiResponse,
  getCachedApiResponseByPrefix,
  getCachedUserBanks,
  getConvertAudit,
  getCurrentUser,
  getFiscalSnapshot,
  getFiscalSummary,
  importBinanceConvertFile,
  getJournalEntries,
  getLedgerSummaries,
  getLiveBalance,
  getMyProfile,
  getOpeningDiagnostic,
  getUserBanksSettings,
  listWalletMovements,
  matchVoucherWithOrder,
  previewBankStatement,
  recomputeConvertCosts,
  reconcileOrphanVouchers,
  runIntegrityAuditJob,
  saveAccountingPeriodConfig,
  saveUserBanksSettings,
  syncBinancePayMovements,
  syncOrders,
  syncSheetsNow,
  updateConvertPurpose,
  uploadVoucherFile,
  getCachedApiData,
  setCachedApiData,
  importWalletHistoryFile,
} from "@/lib/api";
import {
  createDefaultConvertAuditFilters,
  createDefaultJournalFilters,
  createDefaultWalletFilters,
  filterConvertAuditItems,
  filterJournalEntries,
  filterWalletMovements,
  paginateJournalGroups,
  summarizeConvertAuditItems,
  summarizeJournalEntries,
  type ConvertAuditFiltersState,
  type ConvertAuditPurposeFilter,
  type ConvertAuditStatusFilter,
  type JournalAccountFilter,
  type JournalFiltersState,
  type WalletChannelFilter,
  type WalletDirectionFilter,
  type WalletFiltersState,
  type WalletStatusFilter,
} from "@/lib/accounting-filters";

type AccountingTab = "JOURNAL" | "LEDGER" | "FISCAL_6" | "WALLET";

interface BankBreakdownItem {
  bank_name: string;
  initial_ves: number;
  inflows_ves: number;
  outflows_ves: number;
  theoretical_ves: number;
}

interface LiveBalanceState {
  year: number;
  month: number;
  initial_usdt: number;
  inflow_usdt: number;
  outflow_usdt: number;
  other_inflow_usdt?: number;
  other_outflow_usdt?: number;
  p2p_fee_usdt?: number;
  theoretical_usdt: number;
  total_initial_ves: number;
  total_inflows_ves: number;
  total_outflows_ves: number;
  total_theoretical_ves: number;
  bank_breakdown: BankBreakdownItem[];
}

const MONTHS = [
  { value: 1, label: "Enero" },
  { value: 2, label: "Febrero" },
  { value: 3, label: "Marzo" },
  { value: 4, label: "Abril" },
  { value: 5, label: "Mayo" },
  { value: 6, label: "Junio" },
  { value: 7, label: "Julio" },
  { value: 8, label: "Agosto" },
  { value: 9, label: "Septiembre" },
  { value: 10, label: "Octubre" },
  { value: 11, label: "Noviembre" },
  { value: 12, label: "Diciembre" },
];

const WALLET_CHANNEL_LABELS: Record<string, string> = {
  BINANCE_PAY: "Binance Pay",
  BINANCE_ID: "Binance ID",
  TRC20: "Red TRC20",
  BSC: "Red BSC",
  INTERNAL: "Interno",
};

const WALLET_DEPOSIT_OPTIONS: Array<{
  value: WalletFiscalCategory;
  label: string;
  desc: string;
  accountHint: string;
}> = [
  {
    value: "OWN_TRANSFER",
    label: "Traspaso wallet propia",
    desc: "Fondos tuyos movidos desde otra billetera o exchange.",
    accountHint: "3.1.01 · 0% IGTF · Lote FIFO",
  },
  {
    value: "CAPITAL_CONTRIBUTION",
    label: "Aporte de capital",
    desc: "Inyección directa de capital propio al negocio P2P.",
    accountHint: "3.1.01 · 0% IGTF · Lote FIFO",
  },
  {
    value: "LOAN_RECEIVED",
    label: "Préstamo recibido (Capital trabajo)",
    desc: "Préstamo en cripto (TRC20/Binance Pay) para operar sin tributar ISLR como ganancia.",
    accountHint: "2.1.04 · Pasivo · 0% IGTF · Lote FIFO",
  },
  {
    value: "DIRECT_INCOME",
    label: "Cobro / Ingreso directo (ISLR)",
    desc: "Cobro recibido en USDT por venta o servicio fuera de P2P.",
    accountHint: "4.1.01 · Gravable ISLR · Lote FIFO",
  },
];

const WALLET_WITHDRAWAL_OPTIONS: Array<{
  value: WalletFiscalCategory;
  label: string;
  desc: string;
  accountHint: string;
  allowsIgtf?: boolean;
}> = [
  {
    value: "OWN_TRANSFER",
    label: "Traspaso wallet propia",
    desc: "Envío a otra cuenta o billetera de tu misma titularidad.",
    accountHint: "3.1.01 · 0% IGTF",
  },
  {
    value: "BUSINESS_EXPENSE",
    label: "Gasto operativo / Proveedor",
    desc: "Pago en USDT de gastos deducibles del negocio (VPS, servicios).",
    accountHint: "5.2.03 · Deducible ISLR",
    allowsIgtf: true,
  },
  {
    value: "THIRD_PARTY_PAYMENT",
    label: "Pago a tercero en divisas/cripto",
    desc: "Pago comercial o cancelación a un tercero (no afecta margen P2P).",
    accountHint: "5.2.04 · No afecta utilidad P2P",
    allowsIgtf: true,
  },
  {
    value: "LOAN_REPAYMENT",
    label: "Devolución / Pago de préstamo",
    desc: "Devolución de préstamo de capital de trabajo recibido previamente.",
    accountHint: "2.1.04 · Cancela Pasivo · 0% IGTF",
  },
  {
    value: "OWNER_DRAW",
    label: "Retiro personal del dueño",
    desc: "Uso personal del socio; separado de gastos y margen P2P.",
    accountHint: "3.1.02 · Patrimonio · 0% IGTF",
  },
  {
    value: "NON_DEDUCTIBLE_PENALTY",
    label: "Multa / Sanción fiscal (No deducible)",
    desc: "Multas SENIAT o reparos legales; cuadra salida sin deducir ISLR.",
    accountHint: "5.2.05 · No deducible ISLR (Art. 27)",
    allowsIgtf: true,
  },
];

const WALLET_CATEGORY_BADGE: Record<WalletFiscalCategory, { label: string; cls: string }> = {
  OWN_TRANSFER: {
    label: "Traspaso propio",
    cls: "bg-tertiary/10 border-tertiary/30 text-tertiary",
  },
  CAPITAL_CONTRIBUTION: {
    label: "Aporte capital",
    cls: "bg-tertiary/10 border-tertiary/30 text-tertiary",
  },
  LOAN_RECEIVED: {
    label: "Préstamo 2.1.04",
    cls: "bg-sky-500/15 border-sky-500/40 text-sky-300",
  },
  DIRECT_INCOME: {
    label: "Ingreso 4.1.01",
    cls: "bg-emerald-500/15 border-emerald-500/40 text-emerald-300",
  },
  BUSINESS_EXPENSE: {
    label: "Gasto 5.2.03",
    cls: "bg-cyan-500/10 border-cyan-500/35 text-cyan-300",
  },
  THIRD_PARTY_PAYMENT: {
    label: "Pago tercero 5.2.04",
    cls: "bg-amber-500/10 border-amber-500/30 text-amber-300",
  },
  LOAN_REPAYMENT: {
    label: "Pago préstamo 2.1.04",
    cls: "bg-sky-500/15 border-sky-500/40 text-sky-300",
  },
  OWNER_DRAW: {
    label: "Retiro socio 3.1.02",
    cls: "bg-purple-500/10 border-purple-500/35 text-purple-300",
  },
  NON_DEDUCTIBLE_PENALTY: {
    label: "Multa 5.2.05 (No ded.)",
    cls: "bg-rose-500/10 border-rose-500/35 text-rose-300",
  },
};

function renderAssetBadge(assetRaw: string) {
  const a = (assetRaw || "USDT").toUpperCase();
  const cls =
    a === "USDC"
      ? "bg-sky-500/15 border-sky-500/40 text-sky-300"
      : a === "FDUSD"
      ? "bg-cyan-500/15 border-cyan-500/40 text-cyan-300"
      : a === "BTC"
      ? "bg-amber-500/15 border-amber-500/40 text-amber-300"
      : a === "ETH"
      ? "bg-indigo-500/15 border-indigo-500/40 text-indigo-300"
      : a === "BNB"
      ? "bg-yellow-500/15 border-yellow-500/40 text-yellow-300"
      : "bg-emerald-500/15 border-emerald-500/35 text-emerald-300";
  return (
    <span className={`inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-mono font-bold border ${cls}`}>
      {a}
    </span>
  );
}

export default function AccountingPage() {
  const voucherInputRef = useRef<HTMLInputElement>(null);
  const statementInputRef = useRef<HTMLInputElement>(null);
  const defaultBanksList = ["Banco de Venezuela", "Mercantil"];
  const defaultBankBalances: Record<string, number> = {
    "Banco de Venezuela": 0,
    Mercantil: 0,
  };

  const initialBalance: LiveBalanceState | null = null;
  const initialJournal: JournalEntryItem[] | null = null;

  const [clientReady, setClientReady] = useState<boolean>(false);
  const [hydratedPeriodKey, setHydratedPeriodKey] = useState<string | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [year, setYear] = useState<number>(2026);
  const [month, setMonth] = useState<number>(12);
  const [userBanks, setUserBanks] = useState<string[]>(defaultBanksList);
  const [bankInitialMap, setBankInitialMap] = useState<Record<string, number>>(defaultBankBalances);
  const [committedBankMap, setCommittedBankMap] = useState<Record<string, number>>(defaultBankBalances);
  const [showBankSelector, setShowBankSelector] = useState<boolean>(false);
  const [initialUsdt, setInitialUsdt] = useState<number>(0);
  const [committedUsdt, setCommittedUsdt] = useState<number>(0);
  const [initialUsdtCostVes, setInitialUsdtCostVes] = useState<number>(0);
  const [periodConfig, setPeriodConfig] = useState<AccountingPeriodConfig | null>(null);
  const [openingDiagnostic, setOpeningDiagnostic] = useState<OpeningDiagnosticResponse | null>(null);
  const [binanceSyncScope, setBinanceSyncScope] = useState<BinanceSyncScope>("month");
  const [cutoffStartDate, setCutoffStartDate] = useState<string>("");
  const [syncingPeriodOrders, setSyncingPeriodOrders] = useState<boolean>(false);
  const [syncingBinancePay, setSyncingBinancePay] = useState<boolean>(false);
  const [showConvertModal, setShowConvertModal] = useState<boolean>(false);
  const [convFromAsset, setConvFromAsset] = useState<string>("USDC");
  const [convToAsset, setConvToAsset] = useState<string>("USDT");
  const [convFromAmount, setConvFromAmount] = useState<string>("");
  const [convToAmount, setConvToAmount] = useState<string>("");
  const [convTimestampVet, setConvTimestampVet] = useState<string>("");
  const [convNote, setConvNote] = useState<string>("");
  const [savingConvert, setSavingConvert] = useState<boolean>(false);
  const [syncingSheets, setSyncingSheets] = useState<boolean>(false);
  const [walletMovements, setWalletMovements] = useState<WalletMovementItem[]>([]);
  const [showWalletModal, setShowWalletModal] = useState<boolean>(false);
  const [savingWallet, setSavingWallet] = useState<boolean>(false);
  const [wmType, setWmType] = useState<"DEPOSIT" | "WITHDRAWAL">("DEPOSIT");
  const [wmChannel, setWmChannel] = useState<
    "BINANCE_PAY" | "BINANCE_ID" | "TRC20" | "BSC" | "INTERNAL" | "MANUAL"
  >("BINANCE_PAY");
  const [wmAmount, setWmAmount] = useState<number>(0);
  const [wmFee, setWmFee] = useState<number>(0);
  const [wmCounterparty, setWmCounterparty] = useState<string>("");
  const [wmNote, setWmNote] = useState<string>("");
  const [wmTransferScope, setWmTransferScope] = useState<
    "SELF_TRANSFER" | "THIRD_PARTY_PAYMENT"
  >("SELF_TRANSFER");
  const [wmFiscalCategory, setWmFiscalCategory] =
    useState<WalletFiscalCategory>("OWN_TRANSFER");
  const [wmIgtfApplicable, setWmIgtfApplicable] = useState<boolean>(false);
  const [wmUnitCostVes, setWmUnitCostVes] = useState<number>(0);

  // SPEC-029: Modal de Clasificación Fiscal (PENDING -> CLASSIFIED)
  const [classifyTarget, setClassifyTarget] = useState<WalletMovementItem | null>(null);
  const [classifyCategory, setClassifyCategory] =
    useState<WalletFiscalCategory>("OWN_TRANSFER");
  const [classifyIgtf, setClassifyIgtf] = useState<boolean>(false);
  const [classifyUnitCostVes, setClassifyUnitCostVes] = useState<string>("");
  const [classifyNote, setClassifyNote] = useState<string>("");
  const [savingClassify, setSavingClassify] = useState<boolean>(false);
  const [adjustingCosts, setAdjustingCosts] = useState<boolean>(false);
  const [wmDateVet, setWmDateVet] = useState<string>("");
  const [closeActualUsdt, setCloseActualUsdt] = useState<number>(0);
  const [closeActualBanks, setCloseActualBanks] = useState<Record<string, number>>({});
  const reqSeqRef = useRef<number>(0);
  const periodHydratingRef = useRef<boolean>(false);
  const banksSyncedRef = useRef<boolean>(false);
  const [activeTab, setActiveTab] = useState<AccountingTab>("JOURNAL");

  const initialVes = userBanks.reduce(
    (sum, b) => sum + (Number(bankInitialMap[b]) || 0),
    0
  );
  const committedVes = userBanks.reduce(
    (sum, b) => sum + (Number(committedBankMap[b]) || 0),
    0
  );

  const periodPrefix = `${year}-${String(month).padStart(2, "0")}`;
  const periodLastDay = new Date(year, month, 0).getDate();
  const minCutoffDate = `${periodPrefix}-01`;
  const maxCutoffDate = `${periodPrefix}-${String(periodLastDay).padStart(2, "0")}`;
  const effectiveCutoffDisplay =
    cutoffStartDate && cutoffStartDate.startsWith(periodPrefix)
      ? cutoffStartDate
      : minCutoffDate;
  const currentJournalScopeKey = `${periodPrefix}|${effectiveCutoffDisplay}`;

  const [liveBalance, setLiveBalance] = useState<LiveBalanceState | null>(initialBalance);
  const [rawJournalEntries, setRawJournalEntries] = useState<JournalEntryItem[]>(
    initialJournal || []
  );
  const [journalStatus, setJournalStatus] = useState<"unknown" | "verified" | "error">(
    "unknown"
  );
  const [journalScopeKey, setJournalScopeKey] = useState<string | null>(null);
  const [ledgerSummaries, setLedgerSummaries] = useState<LedgerSummaryItem[]>([]);
  const [fiscalSummary, setFiscalSummary] = useState<FiscalSummary | null>(null);
  const [costMethod, setCostMethod] = useState<"FIFO" | "AVG">("FIFO");
  const isJournalVerifiedForSelection =
    journalStatus === "verified" && journalScopeKey === currentJournalScopeKey;
  const journalEntries =
    journalScopeKey === currentJournalScopeKey ? rawJournalEntries : [];
  const [journalFilters, setJournalFilters] = useState<JournalFiltersState>(() =>
    createDefaultJournalFilters()
  );
  const [journalPage, setJournalPage] = useState<number>(1);
  const [walletFilters, setWalletFilters] = useState<WalletFiltersState>(() =>
    createDefaultWalletFilters()
  );
  const filteredJournalEntries = filterJournalEntries(journalEntries, journalFilters);
  const journalFilterSummary = summarizeJournalEntries(filteredJournalEntries);
  const paginatedJournal = paginateJournalGroups(filteredJournalEntries, journalPage, 50);
  const hasJournalFilters = Boolean(
    journalFilters.query.trim() ||
      journalFilters.accountFilter !== "ALL" ||
      journalFilters.bankFilter !== "ALL" ||
      journalFilters.dateFrom ||
      journalFilters.dateTo
  );
  const filteredWalletMovements = filterWalletMovements(walletMovements, walletFilters);
  const hasWalletFilters = Boolean(
    walletFilters.query.trim() ||
      walletFilters.status !== "ALL" ||
      walletFilters.direction !== "ALL" ||
      walletFilters.channel !== "ALL"
  );
  const hasSealedJournal = !isJournalVerifiedForSelection || journalEntries.length > 0;
  const loadAccountingDataRef = useRef<(cutoffOverride?: string) => Promise<void>>(async () => {});

  useEffect(() => {
    if (hasSealedJournal && costMethod !== "FIFO") {
      setCostMethod("FIFO");
    }
  }, [hasSealedJournal, costMethod]);

  const [lastVoucher, setLastVoucher] = useState<UploadVoucherResponse | null>(null);
  const [manualOrderNumber, setManualOrderNumber] = useState<string>("");

  const [loading, setLoading] = useState<boolean>(!initialJournal && !initialBalance);
  const [loadingEntries, setLoadingEntries] = useState<boolean>(!initialJournal);
  const [uploadingOcr, setUploadingOcr] = useState<boolean>(false);
  const [uploadingStatement, setUploadingStatement] = useState<boolean>(false);
  const [statementProgress, setStatementProgress] = useState<string | null>(null);
  const [statementPreview, setStatementPreview] = useState<StatementPreviewResponse | null>(null);
  const [statementSourceFile, setStatementSourceFile] = useState<File | null>(null);
  const [reconciling, setReconciling] = useState<boolean>(false);
  const [showCloseModal, setShowCloseModal] = useState<boolean>(false);
  const [closeConfirmText, setCloseConfirmText] = useState<string>("");
  const [periodClosed, setPeriodClosed] = useState<boolean>(false);
  const [showConvertAuditModal, setShowConvertAuditModal] = useState<boolean>(false);
  const [convertAuditAllTime, setConvertAuditAllTime] = useState<boolean>(false);
  const [convertAuditData, setConvertAuditData] = useState<ConvertAuditResponse | null>(null);
  const [convertFilters, setConvertFilters] = useState<ConvertAuditFiltersState>(
    createDefaultConvertAuditFilters
  );
  const [loadingConvertAudit, setLoadingConvertAudit] = useState<boolean>(false);
  const [updatingConvertId, setUpdatingConvertId] = useState<number | null>(null);
  const [recomputingConvert, setRecomputingConvert] = useState<boolean>(false);
  const [showIntegrityAuditModal, setShowIntegrityAuditModal] = useState<boolean>(false);
  const [integrityAuditData, setIntegrityAuditData] = useState<IntegrityAuditReport | null>(null);
  const [loadingIntegrityAudit, setLoadingIntegrityAudit] = useState<boolean>(false);
  const [integrityAuditProgress, setIntegrityAuditProgress] = useState<{ stage: string; pct: number }>({
    stage: "Listo",
    pct: 0,
  });
  const [integritySeverityFilter, setIntegritySeverityFilter] = useState<string>("ALL");

  const convertOriginAssets = Array.from(
    new Set((convertAuditData?.items ?? []).map((it) => (it.from_asset || "").toUpperCase()).filter(Boolean))
  ).sort();
  const filteredConvertItems = filterConvertAuditItems(convertAuditData?.items ?? [], convertFilters);
  const filteredConvertSummary = summarizeConvertAuditItems(filteredConvertItems);
  const hasConvertFilters = Boolean(
    convertFilters.query.trim() ||
      convertFilters.status !== "ALL" ||
      convertFilters.purpose !== "ALL" ||
      convertFilters.fromAsset !== "ALL" ||
      convertFilters.onlyWithPostSales ||
      convertFilters.dateFrom ||
      convertFilters.dateTo
  );
  const [savingBulkClassify, setSavingBulkClassify] = useState<boolean>(false);

  // Flujo de Conciliación Manual Ultrarrápido (<5s con atajo Alt+N)
  const [showManualModal, setShowManualModal] = useState<boolean>(false);
  const [savingManual, setSavingManual] = useState<boolean>(false);
  const [manualBank, setManualBank] = useState<string>("Banesco");
  const [manualRef, setManualRef] = useState<string>("");
  const [manualAmountVes, setManualAmountVes] = useState<number>(0);
  const [manualMovementType, setManualMovementType] = useState<"DEBIT" | "CREDIT">("DEBIT");
  const [manualPaymentMethod, setManualPaymentMethod] = useState<
    "PAGO_MOVIL" | "TRANSFER" | "INTERBANK"
  >("PAGO_MOVIL");
  const [manualOrderLink, setManualOrderLink] = useState<string>("");
  const [manualDateVet, setManualDateVet] = useState<string>("");
  const [manualAction, setManualAction] = useState<"P2P" | "BANK_FEE" | "INTERNAL_TRANSFER" | "TAX_PENALTY">("P2P");
  const [manualFeeVes, setManualFeeVes] = useState<string>("");

  const [feedback, setFeedback] = useState<{
    type: "success" | "warning" | "error";
    text: string;
  } | null>(null);

  // Hidratación post-mount (evita React #418 SSR vs cliente y restaura fechas/bancos reales del navegador)
  useEffect(() => {
    const now = new Date();
    const vetStr = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(
      now.getDate()
    ).padStart(2, "0")}`;
    setYear(now.getFullYear());
    setMonth(now.getMonth() + 1);
    setWmDateVet((prev) => prev || vetStr);
    setManualDateVet((prev) => prev || vetStr);

    const cachedBanks = getCachedUserBanks();
    if (cachedBanks && cachedBanks.preferred_banks.length > 0) {
      const nextMap: Record<string, number> = {};
      for (const b of cachedBanks.preferred_banks) {
        nextMap[b] = Number(cachedBanks.bank_initial_balances?.[b] ?? 0);
      }
      setUserBanks(cachedBanks.preferred_banks);
      setBankInitialMap(nextMap);
      setCommittedBankMap(nextMap);
      setManualBank(cachedBanks.preferred_banks[0]);
    }
    const cachedBal = getCachedApiResponseByPrefix<LiveBalanceState>("/api/accounting/balances/live?");
    if (cachedBal) setLiveBalance(cachedBal);
    const cachedJ = getCachedApiResponseByPrefix<JournalEntryItem[]>("/api/accounting/journal?");
    if (cachedJ && cachedJ.length > 0) setRawJournalEntries(cachedJ);
    const cachedL = getCachedApiResponseByPrefix<LedgerSummaryItem[]>("/api/accounting/ledger?");
    if (cachedL && cachedL.length > 0) setLedgerSummaries(cachedL);
    const cachedW = getCachedApiResponseByPrefix<WalletMovementItem[]>("/api/accounting/wallet-movements?");
    if (cachedW && cachedW.length > 0) setWalletMovements(cachedW);
    const cachedF = getCachedApiResponseByPrefix<FiscalSummary>("/api/fiscal/summary?");
    if (cachedF) setFiscalSummary(cachedF);
    setClientReady(true);
  }, []);

  // Sincronizar bancos y perfil fiscal (SPE vs Ordinario) del usuario al montar
  useEffect(() => {
    if (!clientReady) return;
    const cached = getCurrentUser();
    setUser(cached);
    if (cached && cached.role !== "INVITADO") {
      getMyProfile(true)
        .then((freshUser) => {
          if (freshUser) setUser(freshUser);
        })
        .catch(() => null);
    }
    if (banksSyncedRef.current) return;
    banksSyncedRef.current = true;
    getUserBanksSettings()
      .then((res) => {
        if (res && res.preferred_banks && res.preferred_banks.length > 0) {
          setUserBanks(res.preferred_banks);
          setManualBank(res.preferred_banks[0]);
        }
      })
      .catch(() => null);
  }, [clientReady]);

  // Cargar apertura, arqueo y diagnóstico mínimo en una única pasada por período (elimina doble ola)
  useEffect(() => {
    if (!clientReady) return;
    const current = getCurrentUser();
    if (!current || current.role === "INVITADO") {
      setLoading(false);
      return;
    }
    let cancelled = false;
    const targetPeriodKey = `${year}-${month}`;
    periodHydratingRef.current = true;
    setHydratedPeriodKey(null);
    Promise.all([
      getAccountingPeriodConfig(year, month),
      getOpeningDiagnostic(year, month).catch(() => null),
    ])
      .then(([cfg, diag]) => {
        if (cancelled) return;
        setPeriodConfig(cfg);
        setOpeningDiagnostic(diag);
        setCutoffStartDate(cfg.cutoff_start_date || "");
        setBankInitialMap(cfg.initial_banks || {});
        setCommittedBankMap(cfg.initial_banks || {});
        setInitialUsdt(cfg.initial_usdt || 0);
        setCommittedUsdt(cfg.initial_usdt || 0);
        setInitialUsdtCostVes(cfg.initial_usdt_cost_ves || 0);
        setPeriodClosed(Boolean(cfg.is_closed));
        setHydratedPeriodKey(targetPeriodKey);
      })
      .catch(() => {
        if (!cancelled) setHydratedPeriodKey(targetPeriodKey);
      })
      .finally(() => {
        if (!cancelled) {
          setTimeout(() => {
            periodHydratingRef.current = false;
          }, 150);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [clientReady, year, month]);

  const persistCurrentPeriodOpening = useCallback(
    (
      nextBanks: Record<string, number>,
      nextUsdt: number,
      nextCostVes?: number,
      nextCutoff?: string | null
    ) => {
      if (periodHydratingRef.current) return;
      const bcvDay1 = periodConfig?.bcv_day1_rate || 0;
      const effCost =
        nextCostVes !== undefined
          ? nextCostVes
          : initialUsdtCostVes > 0
          ? initialUsdtCostVes
          : nextUsdt > 0 && bcvDay1 > 0
          ? Number((nextUsdt * bcvDay1).toFixed(2))
          : 0;
      const effCutoff = nextCutoff !== undefined ? nextCutoff : cutoffStartDate || null;
      void saveAccountingPeriodConfig({
        year,
        month,
        cutoff_start_date: effCutoff,
        initial_usdt: nextUsdt,
        initial_usdt_cost_ves: effCost,
        initial_banks: nextBanks,
      })
        .then((saved) => {
          setPeriodConfig(saved);
          setCutoffStartDate(saved.cutoff_start_date || "");
        })
        .catch(() => null);
    },
    [year, month, initialUsdtCostVes, periodConfig?.bcv_day1_rate, cutoffStartDate]
  );

  // Debounce de 750ms para saldos iniciales por banco aislados al período actual
  useEffect(() => {
    if (periodHydratingRef.current) return;
    const timer = setTimeout(() => {
      setCommittedBankMap((prev) => {
        const prevJson = JSON.stringify(prev);
        const nextJson = JSON.stringify(bankInitialMap);
        if (prevJson === nextJson) return prev;
        persistCurrentPeriodOpening(bankInitialMap, initialUsdt);
        return { ...bankInitialMap };
      });
    }, 750);
    return () => clearTimeout(timer);
  }, [bankInitialMap, initialUsdt, persistCurrentPeriodOpening]);

  useEffect(() => {
    if (periodHydratingRef.current) return;
    const timer = setTimeout(() => {
      setCommittedUsdt((prev) => {
        if (prev === initialUsdt) return prev;
        const bcvDay1 = periodConfig?.bcv_day1_rate || 0;
        const autoCost = initialUsdt > 0 && bcvDay1 > 0 ? Number((initialUsdt * bcvDay1).toFixed(2)) : 0;
        setInitialUsdtCostVes(autoCost);
        persistCurrentPeriodOpening(bankInitialMap, initialUsdt, autoCost);
        return initialUsdt;
      });
    }, 750);
    return () => clearTimeout(timer);
  }, [initialUsdt, bankInitialMap, periodConfig?.bcv_day1_rate, persistCurrentPeriodOpening]);

  function handleUpdateBankInitial(bankName: string, amount: number) {
    setBankInitialMap((prev) => ({
      ...prev,
      [bankName]: amount,
    }));
  }

  function handleCommitBankInitial(bankName: string, amount: number) {
    const nextMap = {
      ...bankInitialMap,
      [bankName]: amount,
    };
    setBankInitialMap(nextMap);
    setCommittedBankMap((prev) => {
      if (JSON.stringify(prev) === JSON.stringify(nextMap)) return prev;
      persistCurrentPeriodOpening(nextMap, initialUsdt);
      return nextMap;
    });
  }

  async function handleChangeCutoffDate(nextVal: string) {
    const periodPrefix = `${year}-${String(month).padStart(2, "0")}`;
    const cleaned = nextVal && nextVal.startsWith(periodPrefix) ? nextVal : "";
    setCutoffStartDate(cleaned);
    try {
      const saved = await saveAccountingPeriodConfig({
        year,
        month,
        cutoff_start_date: cleaned || null,
        initial_usdt: initialUsdt,
        initial_usdt_cost_ves: initialUsdtCostVes,
        initial_banks: bankInitialMap,
      });
      setPeriodConfig(saved);
      setCutoffStartDate(saved.cutoff_start_date || "");
      setFeedback({
        type: "success",
        text: saved.cutoff_start_date
          ? `Fecha de corte ajustada al ${saved.cutoff_start_date}. Solo se contabilizan y sincronizan operaciones desde esa fecha.`
          : `Corte restablecido al mes completo (${periodPrefix}-01).`,
      });
      await loadAccountingData(saved.cutoff_start_date || "");
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "No se pudo guardar la fecha de inicio de corte.",
      });
    }
  }

  async function handleSyncPeriodOrders() {
    setFeedback(null);
    setSyncingPeriodOrders(true);
    const mLabel = MONTHS.find((m) => m.value === month)?.label || String(month);
    try {
      const res = await syncOrders(31, undefined, year, month, cutoffStartDate || null);
      setFeedback({
        type: "success",
        text:
          res?.message ||
          `Órdenes de ${mLabel} ${year} sincronizadas con tasa BCV histórica.`,
      });
      const cfg = await getAccountingPeriodConfig(year, month).catch(() => null);
      if (cfg) setPeriodConfig(cfg);
      await loadAccountingData();
    } catch (err: any) {
      setFeedback({
        type: "error",
        text:
          err.message ||
          `No se pudo sincronizar ${mLabel} ${year} desde Binance API. Verifica tu API Key o sube el Excel en Órdenes.`,
      });
    } finally {
      setSyncingPeriodOrders(false);
    }
  }

  async function handleSyncBinancePay(scopeOverride?: BinanceSyncScope) {
    const scope = scopeOverride ?? binanceSyncScope;
    setFeedback(null);
    setSyncingBinancePay(true);
    try {
      const res = await syncBinancePayMovements(year, month, true, scope);
      if (res.convert_oldest_at !== undefined) {
        setPeriodConfig((prev) =>
          prev
            ? {
                ...prev,
                convert_oldest_at: res.convert_oldest_at,
                convert_newest_at: res.convert_newest_at,
                convert_total_pairs: res.convert_total_pairs ?? prev.convert_total_pairs,
              }
            : prev
        );
      }
      setFeedback({
        type: res.warnings && res.warnings.length > 0 ? "warning" : "success",
        text: res.message,
      });
      const pendingClsCount = res.pending_classification_count ?? 0;
      pushAppNotification({
        id: pendingClsCount > 0 ? "accounting-pending-crypto" : "accounting-sync-latest",
        title:
          pendingClsCount > 0
            ? `${pendingClsCount} movimientos cripto pendientes`
            : "Sincronización Binance completada",
        message: res.message,
        tone: pendingClsCount > 0 ? "warning" : "success",
        status: pendingClsCount > 0 ? "pending" : "classified",
        href: "/accounting",
      });
      await loadAccountingData();
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "No se pudo sincronizar Binance.",
      });
    } finally {
      setSyncingBinancePay(false);
    }
  }

  async function handleCreateWalletMovement(e: React.FormEvent) {
    e.preventDefault();
    if (!wmAmount || wmAmount <= 0) {
      setFeedback({
        type: "error",
        text: "Ingresa un monto mayor a 0 USDT.",
      });
      return;
    }
    setFeedback(null);
    setSavingWallet(true);
    try {
      await createWalletMovement({
        movement_type: wmType,
        asset: "USDT",
        amount: wmAmount,
        fee: wmType === "WITHDRAWAL" ? wmFee : 0,
        channel: wmChannel,
        counterparty: wmCounterparty.trim() || undefined,
        note: wmNote.trim() || undefined,
        date_vet: wmDateVet || undefined,
        transfer_scope: wmTransferScope,
        unit_cost_ves:
          wmType === "DEPOSIT" && wmUnitCostVes > 0 ? wmUnitCostVes : undefined,
        fiscal_category: wmFiscalCategory,
        igtf_applicable:
          isUserSpe &&
          (wmFiscalCategory === "THIRD_PARTY_PAYMENT" ||
            wmFiscalCategory === "BUSINESS_EXPENSE" ||
            wmFiscalCategory === "NON_DEDUCTIBLE_PENALTY")
            ? wmIgtfApplicable
            : false,
      });
      setShowWalletModal(false);
      setWmAmount(0);
      setWmFee(0);
      setWmUnitCostVes(0);
      setWmCounterparty("");
      setWmNote("");
      setWmTransferScope("SELF_TRANSFER");
      setWmFiscalCategory("OWN_TRANSFER");
      setWmIgtfApplicable(false);
      setFeedback({
        type: "success",
        text: `Movimiento USDT (${wmType === "DEPOSIT" ? "Entrada" : "Salida"} · ${wmAmount.toFixed(
          2
        )} USDT) registrado en el Kardex.`,
      });
      await loadAccountingData();
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "Error al registrar movimiento USDT.",
      });
    } finally {
      setSavingWallet(false);
    }
  }

  async function handleAdjustRetroactiveCosts() {
    setFeedback(null);
    setAdjustingCosts(true);
    try {
      const res = await adjustRetroactiveSellCosts(year, month);
      setFeedback({
        type: "success",
        text: res.message || `Ajuste retroactivo completado (${res.adjusted_entries} asiento(s)).`,
      });
      await loadAccountingDataRef.current();
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "No se pudo ejecutar el ajuste retroactivo PEPS.",
      });
    } finally {
      setAdjustingCosts(false);
    }
  }

  async function handleDeleteWalletMovement(id: number) {
    setFeedback(null);
    try {
      await deleteWalletMovement(id);
      setFeedback({
        type: "success",
        text: "Movimiento USDT eliminado del período.",
      });
      await loadAccountingData();
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "No se pudo eliminar el movimiento.",
      });
    }
  }

  function openClassifyModal(wm: WalletMovementItem) {
    setClassifyTarget(wm);
    setClassifyCategory("OWN_TRANSFER");
    setClassifyIgtf(false);
    setClassifyUnitCostVes(
      wm.unit_cost_ves && wm.unit_cost_ves > 0 ? String(wm.unit_cost_ves) : ""
    );
    setClassifyNote(wm.note || "");
  }

  async function handleSubmitClassify(e: React.FormEvent) {
    e.preventDefault();
    if (!classifyTarget) return;
    setFeedback(null);
    setSavingClassify(true);
    try {
      const parsedCost =
        classifyTarget.movement_type === "DEPOSIT" && classifyUnitCostVes.trim() !== ""
          ? Number(classifyUnitCostVes.replace(",", "."))
          : undefined;
      if (parsedCost !== undefined && (Number.isNaN(parsedCost) || parsedCost <= 0)) {
        setFeedback({
          type: "error",
          text: "El costo unitario real debe ser mayor a 0,00 Bs./USDT (o déjalo vacío para usar BCV).",
        });
        setSavingClassify(false);
        return;
      }
      const allowIgtf =
        isUserSpe &&
        (classifyCategory === "THIRD_PARTY_PAYMENT" ||
          classifyCategory === "BUSINESS_EXPENSE" ||
          classifyCategory === "NON_DEDUCTIBLE_PENALTY");
      await classifyWalletMovement(classifyTarget.id, {
        fiscal_category: classifyCategory,
        igtf_applicable: allowIgtf ? classifyIgtf : false,
        unit_cost_ves: parsedCost,
        note: classifyNote.trim() || undefined,
      });
      setClassifyTarget(null);
      setClassifyUnitCostVes("");
      setClassifyNote("");
      setClassifyIgtf(false);
      setFeedback({
        type: "success",
        text: "Movimiento USDT clasificado y asentado en el Libro Diario SHA-256.",
      });
      await loadAccountingData();
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "No se pudo clasificar el movimiento USDT.",
      });
    } finally {
      setSavingClassify(false);
    }
  }

  async function loadConvertAuditModal(useAllTime: boolean = convertAuditAllTime) {
    setShowConvertAuditModal(true);
    setConvertAuditAllTime(useAllTime);
    setLoadingConvertAudit(true);
    try {
      const data = await getConvertAudit(
        useAllTime ? undefined : year,
        useAllTime ? undefined : month
      );
      setConvertAuditData(data);
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "No se pudo cargar la auditoría cronológica de Binance Convert.",
      });
    } finally {
      setLoadingConvertAudit(false);
    }
  }

  async function handleOpenIntegrityAuditModal(force: boolean = false) {
    setShowIntegrityAuditModal(true);
    setLoadingIntegrityAudit(true);
    setIntegrityAuditProgress({ stage: "Lanzando 4 hilos de auditoría...", pct: 8 });
    try {
      const rep = await runIntegrityAuditJob(costMethod, force, (stage, pct) => {
        setIntegrityAuditProgress({ stage, pct });
      });
      setIntegrityAuditData(rep);
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "No se pudo ejecutar el Auditor Contable Integral.",
      });
    } finally {
      setLoadingIntegrityAudit(false);
    }
  }

  async function handleUpdateConvertPurpose(movementInId: number, purpose: ConvertPurposeType) {
    setUpdatingConvertId(movementInId);
    setFeedback(null);
    try {
      await updateConvertPurpose({ movement_in_id: movementInId, purpose });
      await Promise.all([loadConvertAuditModal(convertAuditAllTime), loadAccountingData()]);
      setFeedback({
        type: "success",
        text:
          purpose === "WORK_P2P"
            ? "Conversión marcada como capital operativo P2P (1.1.05) mediante asiento SHA-256."
            : "Conversión marcada fuera de P2P con asiento compensatorio append-only SHA-256.",
      });
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "No se pudo actualizar el propósito de la conversión.",
      });
    } finally {
      setUpdatingConvertId(null);
    }
  }

  async function handleRecomputeConvertCosts() {
    setRecomputingConvert(true);
    setFeedback(null);
    try {
      const res = await recomputeConvertCosts();
      await Promise.all([loadConvertAuditModal(convertAuditAllTime), loadAccountingData()]);
      setFeedback({
        type: "success",
        text: `Recálculo BCV/FIFO completado: ${res.updated_pairs} de ${res.checked_pairs} pares Convert actualizados.`,
      });
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "No se pudo recalcular los costos BCV/FIFO de Convert.",
      });
    } finally {
      setRecomputingConvert(false);
    }
  }

  function handleExportConvertAuditCsv() {
    if (!convertAuditData || filteredConvertItems.length === 0) return;
    const esc = (v: unknown) => {
      let s = String(v ?? "").replace(/"/g, '""');
      if (s.length > 1 && /^[=+\-@]/.test(s) && !/^[-+]\d/.test(s)) {
        s = `'${s}`;
      }
      return `"${s}"`;
    };
    const headers = [
      "Fecha_Hora_VET",
      "Tasa_BCV_Dia_VES",
      "Origen",
      "Cant_Origen",
      "Destino",
      "Cant_Destino",
      "FIFO_Origen_Previo",
      "Cubierto_FIFO",
      "Sin_Origen_BCV_Est",
      "FIFO_USDT_Previo",
      "Costo_FIFO_USDT_Previo_VES",
      "Costo_Convert_VES",
      "Costo_Unit_Convert_VES",
      "Ventas_USDT_Posteriores",
      "Deficit_Post_Convert",
      "FIFO_USDT_Posterior",
      "Proposito",
      "Estado_Auditoria",
    ];
    const rows = filteredConvertItems.map((it) =>
      [
        it.timestamp_vet,
        it.bcv_rate_day.toFixed(4),
        it.from_asset,
        it.from_amount.toFixed(6),
        it.to_asset,
        it.to_amount.toFixed(6),
        it.src_fifo_before.toFixed(4),
        it.src_fifo_covered.toFixed(4),
        it.src_shortfall_bcv.toFixed(4),
        it.usdt_fifo_before.toFixed(4),
        it.usdt_fifo_before_cost_ves.toFixed(2),
        it.convert_total_cost_ves.toFixed(2),
        it.convert_unit_cost_ves.toFixed(4),
        it.usdt_sold_after.toFixed(4),
        it.post_convert_deficit.toFixed(4),
        it.usdt_fifo_after.toFixed(4),
        it.purpose,
        it.audit_status,
      ]
        .map(esc)
        .join(";")
    );
    const csvContent = "\uFEFF" + [headers.join(";"), ...rows].join("\r\n");
    const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    const scopeSlug = convertAuditAllTime ? "historico" : `${year}-${String(month).padStart(2, "0")}`;
    a.download = `auditoria-convert-fifo-${scopeSlug}${hasConvertFilters ? "-filtrado" : ""}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  }

  async function handleBulkClassifyPending(direction: "DEPOSIT" | "WITHDRAWAL", category: WalletFiscalCategory) {
    const targets = pendingWalletMovements.filter((m) => m.movement_type === direction);
    if (targets.length === 0) return;
    setSavingBulkClassify(true);
    setFeedback(null);
    try {
      const res = await classifyWalletMovementsBulk({
        movement_ids: targets.map((m) => m.id),
        fiscal_category: category,
        igtf_applicable: false,
        note:
          category === "OWNER_DRAW"
            ? "Clasificación en bloque: Retiro personal del dueño (3.1.02)"
            : "Clasificación en bloque: Traspaso/capital propio P2P (3.1.01)",
      });
      setFeedback({
        type: "success",
        text: `${res.classified_count} movimiento(s) clasificado(s) en bloque y asentado(s) en Libro Diario SHA-256.`,
      });
      await loadAccountingData();
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "Error al clasificar movimientos en bloque.",
      });
    } finally {
      setSavingBulkClassify(false);
    }
  }

  function handleToggleUserBank(rawBank: string) {
    const canon = canonicalBankName(rawBank);
    if (!canon) return;
    const exists = userBanks.includes(canon);
    if (exists && userBanks.length <= 1) {
      setFeedback({
        type: "error",
        text: "Debes mantener al menos 1 banco activo en tu perfil contable.",
      });
      return;
    }
    const nextBanks = exists
      ? userBanks.filter((b) => b !== canon)
      : [...userBanks, canon];
    const nextBals: Record<string, number> = {};
    for (const b of nextBanks) {
      nextBals[b] = Number(bankInitialMap[b] ?? 0);
    }
    setUserBanks(nextBanks);
    setBankInitialMap(nextBals);
    setCommittedBankMap(nextBals);
    void saveUserBanksSettings({
      preferred_banks: nextBanks,
      bank_initial_balances: nextBals,
    });
  }

  const convertFileInputRef = useRef<HTMLInputElement | null>(null);
  const [importingWalletHistory, setImportingWalletHistory] = useState(false);
  const walletHistoryInputRef = useRef<HTMLInputElement | null>(null);
  const handleImportWalletHistory = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setFeedback(null);
    setImportingWalletHistory(true);
    try {
      const res = await importWalletHistoryFile(file);
      const label = res.detected_type ? ` [${res.detected_type}]` : "";
      const warnSuffix =
        res.warnings && res.warnings.length > 0 ? ` · ${res.warnings.join(" ")}` : "";
      setFeedback({
        type: res.warnings && res.warnings.length > 0 ? "warning" : "success",
        text: `Historial importado${label}: ${res.imported_movements} nuevos (${res.skipped_duplicates} duplicados, ${res.skipped_invalid} omitidos)${warnSuffix}.`,
      });
      window.dispatchEvent(new Event("focus"));
      await loadAccountingDataRef.current();
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err?.message || "Error importando historial de Binance.",
      });
    } finally {
      setImportingWalletHistory(false);
      e.target.value = "";
    }
  };
  const [importingConvert, setImportingConvert] = useState<boolean>(false);

  const handleImportConvertFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setImportingConvert(true);
    try {
      const res = await importBinanceConvertFile(file);
      setFeedback({
        type: "success",
        text: `Binance Convert importado: ${res.imported_conversions} conversiones nuevas (${res.skipped_duplicates} duplicadas omitidas).`,
      });
      await loadAccountingData();
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "Error importando archivo de Binance Convert.";
      setFeedback({ type: "error", text: msg });
    } finally {
      setImportingConvert(false);
    }
  };

  const loadAccountingData = useCallback(
    async (cutoffOverride?: string) => {
      const current = getCurrentUser();
      setUser(current);
      if (!current || current.role === "INVITADO") {
        setLoading(false);
        return;
      }

      const seq = ++reqSeqRef.current;
      setLoading(true);
      setLoadingEntries(true);
      const periodStr = `${year}-${String(month).padStart(2, "0")}`;
      const effCutoff = cutoffOverride !== undefined ? cutoffOverride : cutoffStartDate;
      const startDate =
        effCutoff && effCutoff.startsWith(periodStr) ? effCutoff : `${periodStr}-01`;
      const lastDay = new Date(year, month, 0).getDate();
      const endDate = `${periodStr}-${String(lastDay).padStart(2, "0")}T23:59:59`;
      const targetScopeKey = `${periodStr}|${startDate}`;

      try {
        await Promise.all([
          getJournalEntries(startDate, endDate)
            .then((journalRes) => {
              if (seq !== reqSeqRef.current) return;
              setRawJournalEntries(journalRes || []);
              setJournalStatus("verified");
              setJournalScopeKey(targetScopeKey);
            })
            .catch(() => {
              if (seq !== reqSeqRef.current) return;
              setJournalStatus("error");
              setJournalScopeKey(null);
              setFeedback({
                type: "error",
                text: "No se pudo verificar el Libro Diario; el método PEPS y las exportaciones permanecen bloqueados por seguridad.",
              });
            })
            .finally(() => {
              if (seq === reqSeqRef.current) {
                setLoadingEntries(false);
              }
            }),
          getLiveBalance(year, month, committedUsdt, committedVes, committedBankMap)
            .then((liveRes) => {
              if (seq !== reqSeqRef.current || !liveRes) return;
              setLiveBalance(liveRes);
            })
            .catch(() => null),
          getLedgerSummaries(year, month, undefined, committedVes)
            .then((ledgerRes) => {
              if (seq !== reqSeqRef.current) return;
              setLedgerSummaries(ledgerRes || []);
            })
            .catch(() => {
              if (seq === reqSeqRef.current) setLedgerSummaries([]);
            }),
          getFiscalSummary(periodStr, committedUsdt, undefined, costMethod)
            .then((fiscalRes) => {
              if (seq !== reqSeqRef.current || !fiscalRes) return;
              setFiscalSummary(fiscalRes);
            })
            .catch(() => null),
          getFiscalSnapshot(periodStr)
            .then((snapshotRes) => {
              if (seq !== reqSeqRef.current) return;
              setPeriodClosed(Boolean(snapshotRes?.is_closed));
            })
            .catch(() => {
              if (seq === reqSeqRef.current) setPeriodClosed(false);
            }),
          listWalletMovements(year, month)
            .then((wmRes) => {
              if (seq !== reqSeqRef.current) return;
              setWalletMovements(wmRes || []);
            })
            .catch(() => {
              if (seq === reqSeqRef.current) setWalletMovements([]);
            }),
        ]);
      } catch (err: any) {
        if (seq !== reqSeqRef.current) return;
        setJournalStatus("error");
        setJournalScopeKey(null);
        setFeedback({
          type: "error",
          text: err.message || "Error al consultar el motor contable SENIAT.",
        });
      } finally {
        if (seq === reqSeqRef.current) {
          setLoading(false);
          setLoadingEntries(false);
        }
      }
    },
    [year, month, committedUsdt, committedVes, committedBankMap, cutoffStartDate, costMethod]
  );

  useEffect(() => {
    loadAccountingDataRef.current = loadAccountingData;
    if (!clientReady || hydratedPeriodKey !== `${year}-${month}`) return;
    loadAccountingData();
  }, [clientReady, hydratedPeriodKey, year, month, loadAccountingData]);

  // Atajo de teclado global Alt+N para abrir el Asiento Manual Ultrarrápido en <5s
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.altKey && e.key.toLowerCase() === "n") {
        e.preventDefault();
        if (!periodClosed) {
          setShowManualModal((prev) => !prev);
        }
      } else if (e.key === "Escape" && classifyTarget && !savingClassify) {
        setClassifyTarget(null);
      } else if (e.key === "Escape" && showManualModal) {
        setShowManualModal(false);
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [periodClosed, showManualModal, classifyTarget, savingClassify]);

  // Mantener la fecha del modal manual dentro del mes/año seleccionado
  useEffect(() => {
    const pfx = `${year}-${String(month).padStart(2, "0")}`;
    setManualDateVet((prev) => {
      if (prev && prev.startsWith(pfx)) return prev;
      const today = new Date();
      if (today.getFullYear() === year && today.getMonth() + 1 === month) {
        return `${pfx}-${String(today.getDate()).padStart(2, "0")}`;
      }
      const lastD = new Date(year, month, 0).getDate();
      return `${pfx}-${String(lastD).padStart(2, "0")}`;
    });
  }, [year, month]);

  const lastAccNotifRef = useRef<string>("");
  useEffect(() => {
    if (!clientReady || loading || !user || user.role === "INVITADO") return;
    const pendingMovs = walletMovements.filter((m) => m.classification_status === "PENDING");
    const pendingCnt = Math.max(
      pendingMovs.length,
      Number(fiscalSummary?.pending_classification_count ?? 0),
      Number(periodConfig?.pending_classification_count ?? 0)
    );
    const tcmvRate = Number(fiscalSummary?.tcmv_rate_ves ?? 0);
    const speLim = tcmvRate > 0 ? 50000 * tcmvRate : 0;
    const spePct = speLim > 0 ? ((fiscalSummary?.gross_revenue_ves ?? 0) / speLim) * 100 : 0;
    const alertsCount =
      (fiscalSummary?.inventory_warnings?.length ?? 0) +
      (fiscalSummary?.ledger_drift_warning ? 1 : 0) +
      (fiscalSummary?.spe_regime_warning ? 1 : 0) +
      (spePct >= 75 ? 1 : 0);
    const uncoveredAmt = Number(fiscalSummary?.uncovered_usdt ?? 0);
    const convShort = Number(fiscalSummary?.convert_shortfall_count ?? 0);
    const diagDef = Boolean(openingDiagnostic?.has_deficit);
    const sig = `${year}-${month}|${pendingCnt}|${uncoveredAmt.toFixed(2)}|${convShort}|${diagDef ? openingDiagnostic?.suggested_min_initial_usdt : 0}|${alertsCount}`;
    if (sig === lastAccNotifRef.current) return;
    lastAccNotifRef.current = sig;

    if (pendingCnt === 0 && !diagDef && uncoveredAmt <= 1e-4 && convShort === 0 && alertsCount === 0) {
      return;
    }

    const details: string[] = [];
    if (pendingCnt > 0) {
      details.push(
        `Clasificación pendiente: ${pendingCnt} movimiento(s) cripto excluidos del Kardex/IGTF hasta clasificar.`
      );
    }
    if (diagDef && openingDiagnostic) {
      const dr =
        openingDiagnostic.deficit_date_from && openingDiagnostic.deficit_date_to
          ? `entre ${openingDiagnostic.deficit_date_from} y ${openingDiagnostic.deficit_date_to}`
          : `desde ${openingDiagnostic.first_deficit_date_vet || periodConfig?.period}`;
      details.push(
        `Déficit de apertura: ${openingDiagnostic.suggested_min_initial_usdt.toFixed(2)} USDT (${dr}).`
      );
    }
    if (uncoveredAmt > 1e-4) {
      const rStr =
        fiscalSummary?.uncovered_date_from && fiscalSummary?.uncovered_date_to
          ? ` (${fiscalSummary.uncovered_date_from} → ${fiscalSummary.uncovered_date_to})`
          : "";
      details.push(`Lote sin costo base: ${uncoveredAmt.toFixed(2)} USDT${rStr}.`);
    }
    if (convShort > 0) {
      details.push(
        `Convert sin lote previo: ${convShort} salida(s) (~${(fiscalSummary?.convert_shortfall_crypto ?? 0).toFixed(2)} USDC).`
      );
    }
    if (openingDiagnostic?.needs_csv_over_180d || fiscalSummary?.needs_csv_over_180d) {
      details.push("Se recomienda importar CSV histórico (>180d) de Binance Web para completar lotes previos.");
    }

    pushAppNotification({
      id: `acc-audit-${year}-${month}`,
      title: pendingCnt > 0
        ? `${pendingCnt} movimientos cripto por clasificar`
        : "Diagnóstico contable del período",
      message: `${MONTHS.find((m) => m.value === month)?.label ?? ""} ${year} · Revisa origen y fechas del inventario.`,
      details,
      tone: "warning",
      status: "pending",
      href: "/accounting",
      showToast: true,
    });
  }, [clientReady, loading, user, year, month, walletMovements, openingDiagnostic, fiscalSummary, periodConfig]);

  async function handleCreateManualVoucher(e: React.FormEvent) {
    e.preventDefault();
    const amountNum = Number(manualAmountVes);
    if (!manualRef.trim() || !amountNum || amountNum <= 0) {
      setFeedback({
        type: "error",
        text: "Ingresa una referencia bancaria válida y un monto mayor a 0,00 VES.",
      });
      return;
    }

    setFeedback(null);
    setSavingManual(true);
    try {
      const parsedFee = manualFeeVes.trim() !== "" ? Number(manualFeeVes.replace(",", ".")) : undefined;
      const res = await createManualVoucher({
        bank_name: manualBank,
        reference_number: manualRef.trim(),
        amount_ves: amountNum,
        movement_type:
          manualAction === "BANK_FEE" || manualAction === "TAX_PENALTY"
            ? "DEBIT"
            : manualMovementType,
        payment_method: manualPaymentMethod,
        order_number: manualAction === "P2P" && manualOrderLink.trim() ? manualOrderLink.trim() : undefined,
        date_vet: manualDateVet || undefined,
        action: manualAction,
        bank_fee_ves: parsedFee !== undefined && !Number.isNaN(parsedFee) && parsedFee >= 0 ? parsedFee : undefined,
      });
      setShowManualModal(false);
      setManualRef("");
      setManualAmountVes(0);
      setManualOrderLink("");
      setManualFeeVes("");
      setManualAction("P2P");
      setFeedback({
        type: "success",
        text: `Pago manual #${res.reference_number} (${res.bank_name} • Bs. ${res.amount_ves.toFixed(
          2
        )}) asentado (${res.verification_status}).`,
      });
      await loadAccountingData();
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "Error al registrar el comprobante manual.",
      });
    } finally {
      setSavingManual(false);
    }
  }

  async function handleUploadReceipt(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    if (file.size > 15 * 1024 * 1024) {
      setFeedback({
        type: "error",
        text: "El comprobante supera el límite de 15 MB. Comprímelo o recorta la captura antes de subirlo.",
      });
      if (voucherInputRef.current) voucherInputRef.current.value = "";
      return;
    }
    setFeedback(null);
    setUploadingOcr(true);
    try {
      const res = await uploadVoucherFile(file);
      setLastVoucher(res);
      setFeedback({
        type: "success",
        text: `Comprobante OCR #${res.reference_number} (${res.bank_name} • Bs. ${res.amount_ves.toFixed(
          2
        )}) procesado.`,
      });
      await loadAccountingData();
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "No se pudo extraer el recibo bancario mediante OCR.",
      });
    } finally {
      setUploadingOcr(false);
      if (voucherInputRef.current) voucherInputRef.current.value = "";
    }
  }

  async function handleUploadStatement(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    if (file.size > 50 * 1024 * 1024) {
      setFeedback({
        type: "error",
        text: "El estado de cuenta supera el límite de 50 MB. Divide el período o sube el PDF/captura optimizada.",
      });
      if (statementInputRef.current) statementInputRef.current.value = "";
      return;
    }
    setFeedback(null);
    setUploadingStatement(true);
    setStatementProgress("Subiendo archivo...");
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

  async function handleAutoReconcile() {
    setFeedback(null);
    setReconciling(true);
    try {
      const res = await reconcileOrphanVouchers(48);
      setFeedback({
        type: "success",
        text:
          res?.message ||
          `Auto-conciliación ejecutada (${res?.matched_count ?? 0} recibos vinculados).`,
      });
      await loadAccountingData();
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "Error al auto-conciliar comprobantes huérfanos.",
      });
    } finally {
      setReconciling(false);
    }
  }

  async function handleManualMatch(e: React.FormEvent) {
    e.preventDefault();
    if (!lastVoucher || !manualOrderNumber.trim()) return;
    try {
      await matchVoucherWithOrder(lastVoucher.voucher_id, manualOrderNumber.trim());
      setFeedback({
        type: "success",
        text: `Comprobante #${lastVoucher.reference_number} vinculado con orden ${manualOrderNumber.trim()}.`,
      });
      setManualOrderNumber("");
      setLastVoucher(null);
      await loadAccountingData();
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err.message || "No se pudo vincular el comprobante a la orden.",
      });
    }
  }

  if (!user || user.role === "INVITADO") {
    return (
      <AppShell
        title="Contabilidad y Libro Diario SENIAT"
        badge="ACCESO RESTRINGIDO"
        subtitle="Módulo contable en partida doble reservado para operadores Comerciante y Administrador."
      >
        <div className="max-w-lg mx-auto my-12 p-6 rounded-2xl bg-surface-container-low border border-[#1e2430] text-center space-y-4">
          <span className="material-symbols-outlined text-[36px] text-primary">
            menu_book
          </span>
          <h2 className="text-base font-bold text-white">
            Inicia sesión con rol Comerciante o Administrador
          </h2>
          <p className="text-xs text-slate-400">
            Accede al Libro Diario encadenado con SHA-256, Libro Mayor mensual y conciliación OCR de recibos bancarios.
          </p>
          <Link
            href="/login"
            className="inline-block px-4 py-2 rounded-lg bg-primary-container text-on-primary text-xs font-bold"
          >
            Ir al Inicio de Sesión
          </Link>
        </div>
      </AppShell>
    );
  }

  const netFlowVes =
    (liveBalance?.total_inflows_ves ?? 0) - (liveBalance?.total_outflows_ves ?? 0);
  const extraReadOnlyInitialVes = (liveBalance?.bank_breakdown ?? []).reduce(
    (sum, b) => (userBanks.includes(b.bank_name) ? sum : sum + (Number(b.initial_ves) || 0)),
    0
  );
  const effectiveInitialVes =
    liveBalance?.total_initial_ves !== undefined && liveBalance?.total_initial_ves !== null
      ? Number(liveBalance.total_initial_ves)
      : initialVes + extraReadOnlyInitialVes;
  const displayedTheoreticalVes =
    liveBalance?.total_theoretical_ves !== undefined && liveBalance?.total_theoretical_ves !== null
      ? Number(liveBalance.total_theoretical_ves)
      : effectiveInitialVes + netFlowVes;

  const otherInflowUsdt = liveBalance?.other_inflow_usdt ?? 0;
  const otherOutflowUsdt = liveBalance?.other_outflow_usdt ?? 0;
  const p2pFeeUsdt = liveBalance?.p2p_fee_usdt ?? 0;
  const netFlowUsdt =
    (liveBalance?.inflow_usdt ?? 0) +
    otherInflowUsdt -
    (liveBalance?.outflow_usdt ?? 0) -
    otherOutflowUsdt -
    p2pFeeUsdt;
  const displayedTheoreticalUsdt = initialUsdt + netFlowUsdt;

  const detectedFormCode =
    fiscalSummary?.form_code ||
    (user?.tax_id?.trim().toUpperCase().startsWith("J") ? "DPJ-99026" : "DPN-99025");
  const isUserSpe =
    typeof user?.spe_qualified === "boolean"
      ? user.spe_qualified
      : typeof user?.is_special_taxpayer === "boolean"
      ? user.is_special_taxpayer
      : typeof fiscalSummary?.spe_advance_applicable === "boolean"
      ? fiscalSummary.spe_advance_applicable
      : String(user?.tax_id || "").trim().toUpperCase().startsWith("J") ||
        String(user?.tax_id || "").trim().toUpperCase().startsWith("G");
  const pendingWalletMovements = walletMovements.filter(
    (m) => m.classification_status === "PENDING"
  );
  const pendingWalletCount = Math.max(
    pendingWalletMovements.length,
    Number(fiscalSummary?.pending_classification_count ?? 0),
    Number(periodConfig?.pending_classification_count ?? 0)
  );
  const suggestedBcvRate =
    Number(fiscalSummary?.tcmv_rate_ves ?? 0) > 0
      ? Number(fiscalSummary?.tcmv_rate_ves)
      : Number(periodConfig?.bcv_day1_rate ?? 0);
  const speInteriorLim =
    (fiscalSummary?.tcmv_rate_ves ?? 0) > 0 ? 50000 * (fiscalSummary?.tcmv_rate_ves ?? 0) : 0;
  const speInteriorPct =
    speInteriorLim > 0
      ? ((fiscalSummary?.gross_revenue_ves ?? 0) / speInteriorLim) * 100
      : 0;
  const discreetAlerts: string[] = [
    ...(fiscalSummary?.inventory_warnings || []),
    ...(fiscalSummary?.ledger_drift_warning ? [fiscalSummary.ledger_drift_warning] : []),
    ...(fiscalSummary?.spe_regime_warning ? [fiscalSummary.spe_regime_warning] : []),
    ...(speInteriorPct >= 75
      ? [
          `Ingreso real en ${speInteriorPct.toFixed(1)}% del límite mensual SPE Interior (SNAT/2026/00099). Recuerda distinguir el capital rotado en bancos.`,
        ]
      : []),
  ];

  // Subcajas dinámicas por cada banco del usuario + bancos con movimientos no asignados todavía
  const bankBoxes: BankBreakdownItem[] = [
    ...userBanks.map((bName) => {
      const matched = (liveBalance?.bank_breakdown || []).find((item) =>
        bankMatchesProfile(item.bank_name, [bName])
      );
      const initVal = Number(bankInitialMap[bName]) || 0;
      const inflows = matched?.inflows_ves ?? 0;
      const outflows = matched?.outflows_ves ?? 0;
      return {
        bank_name: bName,
        initial_ves: initVal,
        inflows_ves: inflows,
        outflows_ves: outflows,
        theoretical_ves: initVal + inflows - outflows,
      };
    }),
    ...(liveBalance?.bank_breakdown || []).filter((item) => {
      if (bankMatchesProfile(item.bank_name, userBanks)) return false;
      if (userBanks.length > 0 && item.bank_name === "Banco Principal") {
        return (
          Math.abs(item.inflows_ves) > 0.01 ||
          Math.abs(item.outflows_ves) > 0.01
        );
      }
      return (
        Math.abs(item.initial_ves) > 0.01 ||
        Math.abs(item.inflows_ves) > 0.01 ||
        Math.abs(item.outflows_ves) > 0.01 ||
        Math.abs(item.theoretical_ves) > 0.01
      );
    }),
  ];

  return (
    <AppShell
      title="Contabilidad"
      badge={periodClosed ? "CERRADO" : undefined}
      subtitle="Libros, saldos y conciliación de pagos."
      actions={
        <div className="flex flex-col sm:flex-row sm:items-center gap-2 w-full sm:w-auto">
          {/* Selector de Período Mes / Año */}
          <div className="flex items-center justify-between sm:justify-start gap-2 bg-surface-container px-3 sm:px-2 py-1.5 sm:py-1 rounded-lg border border-[#1e2430] text-xs font-mono w-full sm:w-auto">
            <select
              aria-label="Seleccionar mes contable"
              value={month}
              onChange={(e) => setMonth(Number(e.target.value))}
              className="bg-transparent text-white focus:outline-hidden flex-1 sm:flex-initial"
            >
              {MONTHS.map((m) => (
                <option key={m.value} value={m.value} className="bg-[#141920]">
                  {m.label}
                </option>
              ))}
            </select>
            <select
              aria-label="Seleccionar año contable"
              value={year}
              onChange={(e) => setYear(Number(e.target.value))}
              className="bg-transparent text-primary font-bold focus:outline-hidden"
            >
              {Array.from(
                { length: Math.min(2100, Math.max(2028, year + 2)) - 2020 + 1 },
                (_, idx) => 2020 + idx
              ).map((y) => (
                <option key={y} value={y} className="bg-[#141920]">
                  {y}
                </option>
              ))}
            </select>
          </div>

          <div className="grid grid-cols-2 sm:flex items-center gap-2 w-full sm:w-auto">
            <button
              type="button"
              disabled={!isJournalVerifiedForSelection}
              title={
                !isJournalVerifiedForSelection
                  ? "Esperando verificación del Libro Diario antes de exportar."
                  : undefined
              }
              onClick={async () => {
                try {
                  await downloadAccountingExcel(year, month, costMethod);
                } catch (err: any) {
                  setFeedback({
                    type: "error",
                    text: err.message || "Error al descargar el libro contable en Excel.",
                  });
                }
              }}
              className="px-2.5 sm:px-3 py-1.5 rounded-lg bg-surface-container border border-[#283140] hover:border-slate-500 text-slate-200 text-xs font-mono font-medium flex items-center justify-center gap-1.5 whitespace-nowrap transition-colors cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
            >
              <span className="material-symbols-outlined text-[15px] text-slate-400">grid_on</span>
              <span>Excel</span>
            </button>

            <button
              type="button"
              disabled={!isJournalVerifiedForSelection}
              title={
                !isJournalVerifiedForSelection
                  ? "Esperando verificación del Libro Diario antes de exportar."
                  : undefined
              }
              onClick={async () => {
                try {
                  await downloadAccountingPdf(year, month, costMethod);
                } catch (err: any) {
                  setFeedback({
                    type: "error",
                    text: err.message || "Error al descargar el informe contable en PDF.",
                  });
                }
              }}
              className="px-2.5 sm:px-3 py-1.5 rounded-lg bg-surface-container border border-[#283140] hover:border-slate-500 text-slate-200 text-xs font-mono font-medium flex items-center justify-center gap-1.5 whitespace-nowrap transition-colors cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
            >
              <span className="material-symbols-outlined text-[15px] text-slate-400">
                picture_as_pdf
              </span>
              <span>PDF</span>
            </button>

            <button
              type="button"
              disabled={syncingSheets || !isJournalVerifiedForSelection}
              onClick={async () => {
                if (!isJournalVerifiedForSelection) {
                  setFeedback({
                    type: "error",
                    text: "Esperando verificación del Libro Diario para el período seleccionado antes de sincronizar con Google Sheets.",
                  });
                  return;
                }
                setSyncingSheets(true);
                try {
                  const res = await syncSheetsNow({
                    year,
                    month,
                    cost_method: costMethod,
                  });
                  setFeedback({
                    type: res.success ? "success" : "error",
                    text: res.message,
                  });
                } catch (err: any) {
                  setFeedback({
                    type: "error",
                    text: err.message || "Error al sincronizar el período con Google Sheets.",
                  });
                } finally {
                  setSyncingSheets(false);
                }
              }}
              className="px-2.5 sm:px-3 py-1.5 rounded-lg bg-surface-container border border-[#283140] hover:border-tertiary/60 text-slate-200 text-xs font-mono font-medium flex items-center justify-center gap-1.5 whitespace-nowrap transition-colors cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
              title={
                !isJournalVerifiedForSelection
                  ? "Esperando verificación del Libro Diario antes de sincronizar con Google Sheets."
                  : "Sincronizar este período contable con formato Venezuela (es_VE) a tu hoja vinculada"
              }
            >
              <span className={`material-symbols-outlined text-[15px] text-emerald-400 ${syncingSheets ? "animate-spin" : ""}`}>
                cloud_upload
              </span>
              <span>{syncingSheets ? "Sheets..." : "Sheets"}</span>
            </button>

            <button
              type="button"
              onClick={() => void handleOpenIntegrityAuditModal(false)}
              title="Ejecutar Auditor Contable Integral en segundo plano (tasas BCV, SHA-256, Convert, PENDING y continuidad mensual)"
              className="px-2.5 sm:px-3 py-1.5 rounded-lg bg-surface-container border border-[#283140] hover:border-cyan-400/60 text-slate-200 text-xs font-mono font-medium flex items-center justify-center gap-1.5 whitespace-nowrap transition-colors cursor-pointer"
            >
              <span className="material-symbols-outlined text-[15px] text-cyan-400">fact_check</span>
              <span>Auditoría</span>
            </button>

            <button
              type="button"
              onClick={() => void loadConvertAuditModal(false)}
              title="Ver auditoría cronológica PEPS / FIFO de conversiones, fechas VET, tasa BCV y saldo acumulado"
              className="px-2.5 sm:px-3 py-1.5 rounded-lg bg-surface-container border border-[#283140] hover:border-sky-400/60 text-slate-200 text-xs font-mono font-medium flex items-center justify-center gap-1.5 whitespace-nowrap transition-colors cursor-pointer"
            >
              <span className="material-symbols-outlined text-[15px] text-sky-400">manage_search</span>
              <span>Auditar FIFO</span>
            </button>

            <button
              type="button"
              onClick={() => {
                const initActualBanks: Record<string, number> = {};
                for (const b of bankBoxes) {
                  initActualBanks[b.bank_name] =
                    periodConfig?.actual_final_banks?.[b.bank_name] ??
                    Number(b.theoretical_ves.toFixed(2));
                }
                setCloseActualBanks(initActualBanks);
                setCloseActualUsdt(
                  periodConfig?.actual_final_usdt ??
                    Number(
                      (
                        fiscalSummary?.calculated_final_balance ??
                        displayedTheoreticalUsdt
                      ).toFixed(4)
                    )
                );
                setShowCloseModal(true);
              }}
              className="px-2.5 sm:px-3 py-1.5 rounded-lg bg-primary-container text-on-primary text-xs font-bold hover:brightness-110 flex items-center justify-center gap-1 whitespace-nowrap cursor-pointer"
            >
              <span className="material-symbols-outlined text-[15px]">lock_clock</span>
              <span>Cerrar mes</span>
            </button>
          </div>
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
                : feedback.type === "warning"
                  ? "bg-amber-500/10 border-amber-500/30 text-amber-200"
                  : "bg-error/10 border-error/30 text-red-200"
            }`}
          >
            <div className="flex items-center gap-2">
              <span className="material-symbols-outlined text-[18px]">
                {feedback.type === "success"
                  ? "task_alt"
                  : feedback.type === "warning"
                    ? "warning"
                    : "error"}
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

        {/* Barra compacta de Modo del Período (Histórico vs En vivo) + Fecha de Corte + Flujo en 4 Pasos */}
        <section className="p-3 sm:p-3.5 rounded-xl bg-surface-container-low border border-[#1e2430] space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 flex-wrap">
              <span
                title={`${MONTHS.find((m) => m.value === month)?.label ?? ""} ${year}`}
                className="px-2 py-0.5 rounded-md text-[10px] font-mono font-medium bg-surface-container border border-[#283140] text-slate-200 flex items-center gap-1.5"
              >
                <span
                  className={`w-1.5 h-1.5 rounded-full ${
                    periodConfig?.is_historical_month ? "bg-secondary" : "bg-tertiary"
                  }`}
                />
                {periodConfig?.is_historical_month ? "HISTÓRICO" : "EN CURSO"}
              </span>
              {periodConfig?.source === "carried_over" && periodConfig.carried_from && (
                <span className="text-[10px] font-mono text-secondary bg-secondary/10 border border-secondary/35 px-2 py-0.5 rounded-md">
                  Arrastrado de {periodConfig.carried_from}
                </span>
              )}
              {periodConfig && periodConfig.bcv_day1_rate > 0 && (
                <span className="text-[10px] font-mono text-slate-400">
                  {cutoffStartDate ? "BCV corte:" : "BCV día 1:"} Bs.{" "}
                  {periodConfig.bcv_day1_rate.toFixed(4)}
                </span>
              )}
              <span
                className="text-[10px] font-mono text-slate-400 bg-surface-container border border-[#1e2430] px-2 py-0.5 rounded-md"
                title={
                  detectedFormCode === "DPJ-99026"
                    ? "Persona Jurídica (Tarifa N° 2 LISLR · Art. 52)"
                    : "Persona Natural Residente (Tarifa N° 1 LISLR · Art. 50)"
                }
              >
                {detectedFormCode}
              </span>
              <span
                className="text-[10px] font-mono px-2 py-0.5 rounded-md border text-slate-300 bg-surface-container border-[#1e2430]"
                title={
                  isUserSpe
                    ? "Sujeto Pasivo Especial (SPE · aplica 3% IGTF a pagos en divisas/cripto a terceros)"
                    : "Contribuyente Ordinario (0% IGTF)"
                }
              >
                {isUserSpe ? "SPE · IGTF 3%" : "Contribuyente Ordinario · IGTF 0%"}
              </span>
            </div>

            <div className="flex items-center gap-2 flex-wrap">
              <label
                htmlFor="cutoff-start-date"
                className="flex items-center gap-1.5 px-2 py-1 rounded-lg bg-surface-container border border-[#283140] text-[10px] font-mono text-slate-400"
                title="Si empiezas a mitad de mes, elige desde qué fecha contar órdenes y saldos"
              >
                <span>Corte desde:</span>
                <input
                  id="cutoff-start-date"
                  type="date"
                  min={minCutoffDate}
                  max={maxCutoffDate}
                  value={effectiveCutoffDisplay}
                  disabled={periodClosed}
                  onChange={(e) => void handleChangeCutoffDate(e.target.value)}
                  className="bg-transparent text-slate-100 font-mono text-[11px] focus:outline-hidden cursor-pointer disabled:opacity-50"
                />
              </label>

              <button
                type="button"
                onClick={handleSyncPeriodOrders}
                disabled={syncingPeriodOrders}
                className="px-2.5 py-1 rounded-lg text-[11px] font-mono font-medium border border-[#283140] bg-surface-container text-slate-200 hover:border-slate-500 flex items-center gap-1.5 transition-colors cursor-pointer disabled:opacity-50"
              >
                <span
                  className={`material-symbols-outlined text-[14px] text-slate-400 ${
                    syncingPeriodOrders ? "animate-spin" : ""
                  }`}
                >
                  cloud_sync
                </span>
                <span>
                  {syncingPeriodOrders
                    ? "Sincronizando..."
                    : `Sincronizar (${periodConfig?.orders_count_in_period ?? 0} órd.)`}
                </span>
              </button>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-x-3.5 gap-y-1.5 pt-2 border-t border-[#1e2430]/70 text-[10px] font-mono">
            {[
              {
                n: "1",
                label: "Apertura (Bs + USDT)",
                done: periodConfig?.source === "saved" || periodConfig?.source === "carried_over" || Math.abs(effectiveInitialVes) > 0.01 || initialUsdt > 0,
              },
              {
                n: "2",
                label: "Órdenes y Pagos",
                done: (periodConfig?.orders_count_in_period ?? 0) > 0 || journalEntries.length > 0,
              },
              {
                n: "3",
                label: "Arqueo Final Real",
                done: periodConfig?.actual_final_usdt !== null && periodConfig?.actual_final_usdt !== undefined,
              },
              {
                n: "4",
                label: "Cerrar y Descargar",
                done: periodClosed,
              },
            ].map((s) => (
              <div
                key={s.n}
                className={`flex items-center gap-1 ${
                  s.done ? "text-slate-200" : "text-slate-500"
                }`}
              >
                <span className={`font-bold ${s.done ? "text-tertiary" : "text-slate-500"}`}>
                  {s.done ? "✓" : `${s.n}.`}
                </span>
                <span>{s.label}</span>
              </div>
            ))}
          </div>
        </section>

        {/* 3 Tarjetas Bento de Saldos y Conciliación OCR */}
        <section className="grid grid-cols-2 lg:grid-cols-12 gap-2.5 sm:gap-4">
          {/* Card 1: Saldo Bancario Desglosado por los Bancos del Usuario */}
          <div className="col-span-2 lg:col-span-6 xl:col-span-4 p-3 sm:p-4 rounded-xl bg-surface-container-low border border-[#1e2430] min-w-0 flex flex-col justify-between gap-2.5 sm:gap-3.5">
            <div className="flex items-start justify-between gap-2 min-w-0">
              <div className="min-w-0">
                <div className="text-[10px] font-mono uppercase tracking-wider text-slate-400 truncate">
                  Saldo bancos (VES)
                </div>
                <div className="mt-0.5 sm:mt-1 text-base sm:text-xl font-mono font-bold text-white tabular-nums truncate">
                  Bs.{" "}
                  {displayedTheoreticalVes.toLocaleString("es-VE", {
                    minimumFractionDigits: 2,
                    maximumFractionDigits: 2,
                  })}
                </div>
                <div className="text-[10px] font-mono text-slate-400 tabular-nums truncate">
                  Inicial sumado: Bs.{" "}
                  {effectiveInitialVes.toLocaleString("es-VE", {
                    minimumFractionDigits: 2,
                    maximumFractionDigits: 2,
                  })}
                </div>
              </div>
              <button
                type="button"
                onClick={() => setShowBankSelector((prev) => !prev)}
                aria-expanded={showBankSelector}
                className={`px-2.5 py-1.5 rounded-lg text-[11px] font-mono font-medium flex items-center gap-1.5 border transition-colors shrink-0 cursor-pointer ${
                  showBankSelector
                    ? "bg-surface-container-high text-white border-slate-500"
                    : "bg-surface-container border-[#283140] text-slate-200 hover:border-slate-500"
                }`}
              >
                <span className="material-symbols-outlined text-[15px] text-slate-400" aria-hidden="true">
                  account_balance
                </span>
                <span>Mis bancos ({userBanks.length})</span>
              </button>
            </div>

            {showBankSelector && (
              <div className="p-2.5 rounded-xl bg-surface-container-lowest border border-[#283140] space-y-2">
                <div className="flex items-center justify-between gap-2 text-[10px] font-mono text-slate-300">
                  <span>Selecciona los bancos con los que trabajas:</span>
                  <span className="text-slate-400">{userBanks.length} activos</span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {VENEZUELAN_BANK_CATALOG.map((bankOpt) => {
                    const active = userBanks.includes(bankOpt);
                    return (
                      <button
                        key={bankOpt}
                        type="button"
                        onClick={() => handleToggleUserBank(bankOpt)}
                        aria-pressed={active}
                        className={`px-2.5 py-1 rounded-lg text-[11px] font-mono transition-colors flex items-center gap-1 cursor-pointer ${
                          active
                            ? "bg-surface-container-high text-white border border-slate-500 font-semibold"
                            : "bg-surface-container text-slate-400 hover:text-white border border-[#1e2430]"
                        }`}
                      >
                        <span className={active ? "text-tertiary" : ""}>{active ? "✓" : "+"}</span>
                        <BankLogo bankName={bankOpt} size={15} />
                        <span>{bankOpt}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Subcajas por Banco con su propio campo de Saldo Inicial VES */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {bankBoxes.map((b) => {
                const inputId = `bank-init-${b.bank_name.replace(/\s+/g, "-").toLowerCase()}`;
                return (
                  <div
                    key={b.bank_name}
                    className="p-2.5 rounded-lg bg-surface-container border border-[#1e2430] min-w-0 flex flex-col justify-between gap-1.5"
                  >
                    <div className="flex items-center justify-between gap-1 min-w-0">
                      <span
                        className="text-[10px] font-mono uppercase text-slate-300 truncate font-semibold inline-flex items-center gap-1.5 min-w-0"
                        title={b.bank_name}
                      >
                        <BankLogo bankName={b.bank_name} size={16} />
                        <span className="truncate">{b.bank_name}</span>
                      </span>
                      <span className="text-[9px] font-mono text-slate-500 tabular-nums shrink-0">
                        +{b.inflows_ves.toFixed(0)} / -{b.outflows_ves.toFixed(0)}
                      </span>
                    </div>

                    <div className="text-xs sm:text-sm font-mono font-bold text-white tabular-nums truncate">
                      Bs.{" "}
                      {b.theoretical_ves.toLocaleString("es-VE", {
                        minimumFractionDigits: 2,
                        maximumFractionDigits: 2,
                      })}
                    </div>

                    <div className="pt-1 border-t border-[#1e2430]/80 flex items-center justify-between gap-1.5">
                      {bankMatchesProfile(b.bank_name, userBanks) ? (
                        <>
                          <label
                            htmlFor={inputId}
                            className="text-[9px] font-mono uppercase text-slate-400 shrink-0"
                          >
                            Inicial:
                          </label>
                          <BankAmountInput
                            id={inputId}
                            value={b.initial_ves}
                            onChange={(val) => handleUpdateBankInitial(b.bank_name, val)}
                            onCommit={(val) => handleCommitBankInitial(b.bank_name, val)}
                            ariaLabel={`Saldo inicial en ${b.bank_name} (VES)`}
                            className="w-full max-w-[125px] px-2 py-0.5 rounded bg-surface-container-lowest border border-[#1e2430] focus:border-slate-500 focus:outline-hidden text-right text-[11px] font-mono text-slate-100 tabular-nums"
                          />
                        </>
                      ) : (
                        <span
                          className="text-[9px] font-mono text-slate-400 truncate"
                          title="Este banco proviene de movimientos importados. Actívalo en 'Mis bancos' para fijar saldo inicial."
                        >
                          Solo lectura (movimientos · actívalo en Mis bancos)
                        </span>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Card 2: Saldo USDT (P2P + Binance Pay / Depósitos / Retiros) */}
          <div className="col-span-2 lg:col-span-6 xl:col-span-4 p-3 sm:p-4 rounded-xl bg-surface-container-low border border-[#1e2430] min-w-0 flex flex-col justify-between gap-2.5 sm:gap-3">
            <div className="flex flex-col sm:flex-row sm:flex-wrap sm:items-start justify-between gap-2 min-w-0">
              <div className="min-w-0 max-w-full">
                <div className="text-[10px] font-mono uppercase tracking-wider text-slate-400 truncate flex items-center gap-1.5">
                  <CryptoIcon asset="USDT" size={13} />
                  <span>Saldo USDT</span>
                </div>
                <div className="mt-0.5 sm:mt-1 text-base sm:text-lg xl:text-xl font-mono font-bold text-white tabular-nums whitespace-nowrap">
                  {displayedTheoreticalUsdt.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} USDT
                </div>
              </div>
              <div className="w-full sm:w-auto sm:text-right shrink-0">
                <label className="block text-[9px] font-mono uppercase text-slate-400">
                  Inicial USDT
                </label>
                <BankAmountInput
                  value={initialUsdt}
                  onChange={setInitialUsdt}
                  onCommit={setCommittedUsdt}
                  ariaLabel="Saldo Inicial USDT"
                  className="w-full sm:w-20 mt-0.5 px-2 py-1 rounded bg-surface-container-lowest border border-[#1e2430] focus:border-slate-500 focus:outline-hidden text-right text-xs font-mono text-slate-100 tabular-nums"
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <div className="grid grid-cols-2 gap-1.5 text-[11px] sm:text-xs font-mono tabular-nums">
                <div className="p-2 rounded-lg bg-surface-container border border-[#1e2430] min-w-0">
                  <div className="text-[9px] text-slate-400 uppercase truncate">Compras P2P</div>
                  <div className="text-tertiary font-semibold mt-0.5 truncate">
                    +{(liveBalance?.inflow_usdt ?? 0).toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                  </div>
                </div>
                <div className="p-2 rounded-lg bg-surface-container border border-[#1e2430] min-w-0">
                  <div className="text-[9px] text-slate-400 uppercase truncate">Ventas P2P</div>
                  <div className="text-slate-200 font-semibold mt-0.5 truncate">
                    -{(liveBalance?.outflow_usdt ?? 0).toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                  </div>
                </div>
                <div
                  className="p-2 rounded-lg bg-surface-container border border-[#1e2430] min-w-0"
                  title="Entradas por Binance Pay, Binance ID o depósitos de red"
                >
                  <div className="text-[9px] text-slate-400 uppercase truncate">
                    Pay / Depósitos
                  </div>
                  <div className="text-tertiary font-semibold mt-0.5 truncate">
                    +{otherInflowUsdt.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                  </div>
                </div>
                <div
                  className="p-2 rounded-lg bg-surface-container border border-[#1e2430] min-w-0"
                  title="Salidas en Binance (Pay enviados, retiros de red y comisiones)"
                >
                  <div className="text-[9px] text-slate-400 uppercase truncate">
                    Salidas Binance
                  </div>
                  <div
                    className={`font-semibold mt-0.5 truncate ${
                      otherOutflowUsdt > 0 ? "text-amber-300" : "text-slate-200"
                    }`}
                  >
                    -{otherOutflowUsdt.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                  </div>
                </div>
              </div>

              {p2pFeeUsdt > 0 && (
                <div
                  className="p-2.5 rounded-lg bg-surface-container border border-[#1e2430] flex items-center justify-between gap-2 font-mono tabular-nums"
                  title="Comisiones retenidas por Binance en órdenes P2P del período (Cuenta 5.1.02 · deducible ISLR)"
                >
                  <div className="min-w-0">
                    <div className="text-[9px] text-slate-400 uppercase tracking-wider truncate">
                      Comisiones P2P Binance (5.1.02)
                    </div>
                    <div className="text-[10px] text-slate-500 mt-0.5 truncate">
                      Costo operativo deducible del mes
                    </div>
                  </div>
                  <div className="text-xs sm:text-sm font-bold text-amber-300 whitespace-nowrap shrink-0">
                    -{p2pFeeUsdt.toLocaleString("es-VE", { minimumFractionDigits: 4, maximumFractionDigits: 4 })} USDT
                  </div>
                </div>
              )}

              {(periodConfig?.convert_total_pairs ?? 0) > 0 && (
                <div
                  className="px-2.5 py-1.5 rounded-lg bg-surface-container border border-[#1e2430] flex items-center justify-between gap-2 text-[11px] font-mono text-slate-300 tabular-nums"
                  title="Cobertura histórica de conversiones sincronizadas (usa 'Auditar FIFO' en la barra superior para el detalle completo)"
                >
                  <span className="truncate text-slate-400">
                    Convert:{" "}
                    <span className="text-slate-200">
                      {periodConfig?.convert_oldest_at || "-"} → {periodConfig?.convert_newest_at || "-"}
                    </span>
                  </span>
                  <span className="font-semibold text-white shrink-0">
                    {periodConfig?.convert_total_pairs} op.
                  </span>
                </div>
              )}

              {!periodClosed &&
                openingDiagnostic?.has_deficit &&
                displayedTheoreticalUsdt < 0 && (
                  <div className="px-2 py-1.5 rounded-lg bg-surface-container border border-[#283140] text-[10px] font-mono text-slate-300 flex items-center justify-between gap-2">
                    <span className="truncate">
                      Sugerencia apertura: <strong className="text-white">{openingDiagnostic.suggested_min_initial_usdt.toFixed(2)} USDT</strong>
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        setInitialUsdt(openingDiagnostic.suggested_min_initial_usdt);
                        setCommittedUsdt(openingDiagnostic.suggested_min_initial_usdt);
                      }}
                      className="px-2 py-0.5 rounded bg-surface-container-high border border-[#364256] text-slate-100 hover:border-slate-400 cursor-pointer shrink-0"
                    >
                      Aplicar sugerencia
                    </button>
                  </div>
                )}

              <div className="space-y-1.5 text-[10px] font-mono">
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <div className="flex items-center gap-1.5 min-w-0 flex-1">
                    <span className="text-[11px] font-sans font-semibold text-white shrink-0">
                      Ventana API:
                    </span>
                    <div
                      role="group"
                      aria-label="Alcance de sincronización Binance"
                      className="flex-1 sm:flex-initial grid grid-cols-3 sm:flex items-center gap-1 bg-surface-container p-1 rounded-lg border border-[#1e2430]"
                    >
                      {(
                        [
                          {
                            id: "month" as BinanceSyncScope,
                            label: "Mes",
                            title: "Mes actual (Pay · Spot · Convert)",
                          },
                          {
                            id: "convert_180d" as BinanceSyncScope,
                            label: "180d",
                            title: "Convert API: últimos 180 días",
                          },
                          {
                            id: "convert_prev_180d" as BinanceSyncScope,
                            label: "+180d prev.",
                            title: `Convert API: +180d previos${
                              periodConfig?.convert_oldest_at
                                ? ` (antes de ${periodConfig.convert_oldest_at})`
                                : ""
                            }`,
                          },
                        ] as const
                      ).map((opt) => (
                        <button
                          key={opt.id}
                          type="button"
                          disabled={syncingBinancePay || periodClosed}
                          onClick={() => setBinanceSyncScope(opt.id)}
                          title={opt.title}
                          className={`px-2 py-1 sm:py-0.5 rounded text-[11px] font-mono text-center whitespace-nowrap transition-colors cursor-pointer disabled:opacity-50 ${
                            binanceSyncScope === opt.id
                              ? "bg-primary-container text-on-primary font-bold"
                              : "text-slate-400 hover:text-white"
                          }`}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  </div>
                  <button
                    type="button"
                    disabled={syncingBinancePay || periodClosed}
                    onClick={() => handleSyncBinancePay()}
                    className="h-8 px-3 shrink-0 rounded-lg bg-primary-container text-on-primary font-sans text-xs font-bold hover:brightness-110 disabled:opacity-50 transition-[filter] flex items-center justify-center gap-1.5 whitespace-nowrap cursor-pointer"
                    title="Ejecutar sincronización seleccionada desde API oficial Binance"
                  >
                    <span
                      aria-hidden="true"
                      className={`material-symbols-outlined text-[15px] ${
                        syncingBinancePay ? "animate-spin" : ""
                      }`}
                    >
                      {syncingBinancePay ? "sync" : "cloud_sync"}
                    </span>
                    <span>
                      {syncingBinancePay
                        ? "Sincr…"
                        : binanceSyncScope === "month"
                        ? "Sync Pay / Retiros"
                        : "Sincr. Convert"}
                    </span>
                  </button>
                </div>

                <input
                  ref={convertFileInputRef}
                  type="file"
                  accept=".csv,.xlsx,.xls"
                  onChange={handleImportConvertFile}
                  className="hidden"
                />
                <input
                  ref={walletHistoryInputRef}
                  type="file"
                  accept=".csv,.xlsx,.xls"
                  onChange={handleImportWalletHistory}
                  className="hidden"
                />

                <div className="grid grid-cols-2 gap-1.5">
                  <button
                    type="button"
                    disabled={importingConvert}
                    onClick={() => convertFileInputRef.current?.click()}
                    className="h-8 px-2 rounded-lg bg-surface-container-high border border-[#283140] text-slate-200 font-medium hover:border-slate-500 disabled:opacity-50 flex items-center justify-center gap-1 truncate cursor-pointer transition-colors"
                    title="Importar historial Binance Convert (.csv / .xlsx)"
                  >
                    <span>{importingConvert ? "Importando…" : "Convert (.csv)"}</span>
                  </button>
                  <button
                    type="button"
                    disabled={importingWalletHistory}
                    onClick={() => walletHistoryInputRef.current?.click()}
                    className="h-8 px-2 rounded-lg bg-surface-container-high border border-[#283140] text-slate-200 font-medium hover:border-slate-500 disabled:opacity-50 flex items-center justify-center gap-1 truncate cursor-pointer transition-colors"
                    title="Importar Depósitos, Retiros o Transacciones de Binance (.csv / .xlsx)"
                  >
                    <span>{importingWalletHistory ? "Importando…" : "Depósitos/Ret. (.csv)"}</span>
                  </button>
                  <button
                    type="button"
                    disabled={periodClosed}
                    onClick={() => {
                      setWmType("WITHDRAWAL");
                      setShowWalletModal(true);
                    }}
                    className="h-8 px-2 rounded-lg bg-surface-container-high border border-[#283140] hover:border-slate-500 text-slate-200 font-medium flex items-center justify-center gap-1 truncate cursor-pointer disabled:opacity-50 transition-colors"
                    title="Registro manual excepcional de Pay, depósito o salida cripto"
                  >
                    <span aria-hidden="true" className="material-symbols-outlined text-[13px] text-slate-400">
                      add_circle
                    </span>
                    <span>+ Manual Pay</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setShowConvertModal(true)}
                    disabled={periodClosed}
                    title="Registrar permuta interna manual (ej. USDC a USDT) preservando costo PEPS"
                    className="h-8 px-2 rounded-lg bg-surface-container-high border border-[#283140] hover:border-slate-500 disabled:opacity-50 font-medium text-slate-200 flex items-center justify-center gap-1 truncate cursor-pointer transition-colors"
                  >
                    <span aria-hidden="true" className="material-symbols-outlined text-[13px] text-slate-400">swap_horiz</span>
                    <span>Permuta Manual</span>
                  </button>
                </div>
              </div>
            </div>
          </div>

          {/* Card 3: Conciliación */}
          <div className="col-span-2 lg:col-span-12 xl:col-span-4 p-3.5 sm:p-4 rounded-xl bg-surface-container-low border border-[#1e2430] min-w-0 flex flex-col gap-3">
            <div className="flex items-center gap-2">
              <span className="material-symbols-outlined text-[18px] text-slate-400">
                document_scanner
              </span>
              <span className="text-xs font-bold text-white">
                Conciliar pagos
              </span>
            </div>

            <input
              ref={voucherInputRef}
              type="file"
              accept="image/*,.pdf"
              onChange={handleUploadReceipt}
              className="hidden"
            />

            <input
              ref={statementInputRef}
              type="file"
              accept=".pdf,.png,.jpg,.jpeg,.webp,.xlsx,.xls,.csv,.txt"
              onChange={handleUploadStatement}
              className="hidden"
            />

            <div className="grid grid-cols-2 lg:grid-cols-4 xl:grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => statementInputRef.current?.click()}
                disabled={uploadingStatement || periodClosed}
                title="Importar estado de cuenta (.pdf, .xlsx, .csv, .txt)"
                className="px-3 py-2 rounded-lg bg-primary-container text-on-primary text-xs font-bold hover:brightness-110 disabled:opacity-50 flex items-center justify-center gap-1.5 whitespace-nowrap cursor-pointer"
              >
                <span className="material-symbols-outlined text-[16px]">
                  account_balance
                </span>
                <span className="truncate">
                  {uploadingStatement ? statementProgress || "Analizando..." : "Estado bancario"}
                </span>
              </button>

              <button
                type="button"
                onClick={() => voucherInputRef.current?.click()}
                disabled={uploadingOcr || periodClosed}
                title="Subir captura o recibo de pago (.png, .jpg, .pdf)"
                className="px-3 py-2 rounded-lg bg-surface-container border border-[#283140] hover:border-slate-500 text-slate-200 text-xs font-medium disabled:opacity-50 flex items-center justify-center gap-1.5 whitespace-nowrap transition-colors cursor-pointer"
              >
                <span className="material-symbols-outlined text-[16px] text-slate-400">
                  add_photo_alternate
                </span>
                <span>{uploadingOcr ? "Leyendo..." : "Subir recibo"}</span>
              </button>

              <button
                type="button"
                onClick={() => setShowManualModal(true)}
                disabled={periodClosed}
                title="Atajo: Alt+N"
                className="px-3 py-2 rounded-lg bg-surface-container border border-[#283140] hover:border-slate-500 text-xs font-mono text-slate-200 flex items-center justify-center gap-1.5 whitespace-nowrap transition-colors cursor-pointer"
              >
                <span className="material-symbols-outlined text-[16px] text-slate-400">
                  keyboard
                </span>
                <span>Manual</span>
              </button>

              <button
                type="button"
                onClick={handleAutoReconcile}
                disabled={reconciling || periodClosed}
                className="px-3 py-2 rounded-lg bg-surface-container border border-[#283140] hover:border-slate-500 text-xs font-mono text-slate-200 flex items-center justify-center gap-1.5 whitespace-nowrap transition-colors cursor-pointer"
              >
                <span className="material-symbols-outlined text-[16px] text-slate-400">
                  auto_fix_high
                </span>
                <span>{reconciling ? "Cruzando..." : "Auto-conciliar"}</span>
              </button>
            </div>

            <div className="mt-auto pt-2.5 border-t border-[#1e2430] grid grid-cols-2 gap-1.5 text-[10px] font-mono tabular-nums">
              <div className="p-2 rounded-lg bg-surface-container border border-[#1e2430]">
                <div className="text-[9px] text-slate-400 uppercase">Órdenes conciliadas</div>
                <div className="text-white font-semibold mt-0.5">
                  {fiscalSummary?.reconciled_orders_count ?? 0} / {fiscalSummary?.orders_count ?? periodConfig?.orders_count_in_period ?? 0}
                </div>
              </div>
              <div className="p-2 rounded-lg bg-surface-container border border-[#1e2430]">
                <div className="text-[9px] text-slate-400 uppercase">Comisión banco (5.2.01)</div>
                <div className="text-slate-200 font-semibold mt-0.5">
                  Bs. {(fiscalSummary?.bank_fees_ves ?? 0).toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                </div>
              </div>
              <div className="col-span-2 px-2.5 py-1.5 rounded-lg bg-surface-container/60 border border-[#1e2430] flex items-center justify-between gap-2">
                <span className="text-slate-400">Pendientes por clasificar</span>
                <button
                  type="button"
                  onClick={() => setActiveTab("WALLET")}
                  className={`font-semibold cursor-pointer hover:underline ${
                    pendingWalletCount > 0 ? "text-amber-300" : "text-tertiary"
                  }`}
                >
                  {pendingWalletCount > 0 ? `${pendingWalletCount} mov. cripto` : "Al día (0)"}
                </button>
              </div>
            </div>
          </div>
        </section>

        {/* Tarjeta de Vinculación Manual si el último recibo OCR quedó huérfano */}
        {lastVoucher && (
          <section className="p-4 rounded-xl bg-surface-container border border-secondary/40 flex flex-col md:flex-row md:items-center justify-between gap-4">
            <div className="text-xs space-y-1">
              <div className="font-bold text-white flex items-center gap-2">
                <span className="material-symbols-outlined text-[16px] text-secondary">
                  receipt
                </span>
                Recibo OCR Detectado: {lastVoucher.bank_name} • Ref #
                {lastVoucher.reference_number}
              </div>
              <div className="font-mono text-slate-300 tabular-nums">
                Monto: Bs. {lastVoucher.amount_ves.toFixed(2)} | Comisión Bancaria: Bs.{" "}
                {lastVoucher.bank_fee_ves.toFixed(2)} | Estado:{" "}
                <span className="text-primary">
                  {lastVoucher.verification_status === "MATCHED"
                    ? "CONCILIADO"
                    : lastVoucher.verification_status === "UNMATCHED"
                    ? "SIN CONCILIAR"
                    : lastVoucher.verification_status === "VERIFIED"
                    ? "VERIFICADO"
                    : lastVoucher.verification_status}
                </span>
              </div>
            </div>

            <form onSubmit={handleManualMatch} className="flex items-center gap-2">
              <input
                type="text"
                value={manualOrderNumber}
                onChange={(e) => setManualOrderNumber(e.target.value)}
                placeholder="Nº Orden Binance P2P"
                className="px-3 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs font-mono text-white"
              />
              <button
                type="submit"
                className="px-3 py-1.5 rounded-lg bg-secondary text-on-secondary text-xs font-bold whitespace-nowrap"
              >
                Vincular Orden
              </button>
              <button
                type="button"
                onClick={() => setLastVoucher(null)}
                className="text-xs text-slate-400 hover:text-white px-2"
              >
                Cerrar
              </button>
            </form>
          </section>
        )}

        {/* Pestañas Contables: Diario | Mayor | Cuadre | USDT */}
        <section className="rounded-xl bg-surface-container-low border border-[#1e2430] overflow-hidden defer-render">
          <div className="px-3 sm:px-4 py-3 border-b border-[#1e2430] flex items-center justify-between flex-wrap gap-2">
            <div className="w-full sm:w-auto flex flex-wrap items-center justify-between sm:justify-start gap-1 bg-surface-container p-1 rounded-lg border border-[#1e2430] text-[11px] sm:text-xs font-mono">
              <button
                type="button"
                onClick={() => setActiveTab("JOURNAL")}
                className={`px-2 sm:px-3 py-1.5 sm:py-1 rounded-md transition-colors whitespace-nowrap text-center shrink-0 cursor-pointer ${
                  activeTab === "JOURNAL"
                    ? "bg-surface-container-high text-white font-semibold"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                <span className="sm:hidden">Diario ({journalEntries.length})</span>
                <span className="hidden sm:inline">Libro Diario ({journalEntries.length})</span>
              </button>
              <button
                type="button"
                onClick={() => setActiveTab("LEDGER")}
                className={`px-2 sm:px-3 py-1.5 sm:py-1 rounded-md transition-colors whitespace-nowrap text-center shrink-0 cursor-pointer ${
                  activeTab === "LEDGER"
                    ? "bg-surface-container-high text-white font-semibold"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                <span className="sm:hidden">Mayor ({ledgerSummaries.length})</span>
                <span className="hidden sm:inline">Libro Mayor ({ledgerSummaries.length})</span>
              </button>
              <button
                type="button"
                onClick={() => setActiveTab("FISCAL_6")}
                className={`px-2 sm:px-3 py-1.5 sm:py-1 rounded-md transition-colors whitespace-nowrap text-center shrink-0 cursor-pointer ${
                  activeTab === "FISCAL_6"
                    ? "bg-surface-container-high text-white font-semibold"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                <span className="sm:hidden">Cuadre</span>
                <span className="hidden sm:inline">Cuadre mensual</span>
              </button>
              <button
                type="button"
                onClick={() => setActiveTab("WALLET")}
                className={`px-2 sm:px-3 py-1.5 sm:py-1 rounded-md transition-colors whitespace-nowrap text-center shrink-0 cursor-pointer ${
                  activeTab === "WALLET"
                    ? "bg-surface-container-high text-white font-semibold"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                <span className="sm:hidden">
                  USDT ({walletMovements.length})
                  {pendingWalletCount > 0 ? ` · ${pendingWalletCount}!` : ""}
                </span>
                <span className="hidden sm:inline-flex items-center gap-1.5">
                  <span>Movimientos USDT ({walletMovements.length})</span>
                  {pendingWalletCount > 0 && (
                    <span className="px-1.5 py-0.2 rounded bg-amber-500/20 border border-amber-500/40 text-amber-300 text-[10px]">
                      {pendingWalletCount} pend.
                    </span>
                  )}
                </span>
              </button>
            </div>

            {activeTab === "WALLET" && (
              <div className="flex items-center gap-2 text-[11px] font-mono text-slate-400">
                <span>Usa los controles en Saldo USDT para sincronizar o importar CSV.</span>
              </div>
            )}
          </div>

          <div
            role="tabpanel"
            aria-hidden={activeTab !== "JOURNAL"}
            className={`spa-tab-panel ${activeTab === "JOURNAL" ? "" : "inactive"}`}
          >
            {/* Barra de Filtros Operativos, Atajo 2.1.09/1.1.09/5.2.02 y Paginación (SPEC-030) */}
            <div className="p-3.5 border-b border-[#1e2430] bg-surface-container/40 space-y-2.5 text-xs font-mono">
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="search"
                  aria-label="Buscar en Libro Diario por asiento, referencia, concepto o titular"
                  value={journalFilters.query}
                  onChange={(e) => {
                    setJournalFilters((prev) => ({ ...prev, query: e.target.value }));
                    setJournalPage(1);
                  }}
                  placeholder="Buscar #asiento, Ref:, u1:PAY:, concepto o titular..."
                  className="px-2.5 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs text-white flex-1 min-w-[200px]"
                />
                <select
                  aria-label="Filtrar Libro Diario por cuenta contable"
                  value={journalFilters.accountFilter}
                  onChange={(e) => {
                    setJournalFilters((prev) => ({
                      ...prev,
                      accountFilter: e.target.value as JournalAccountFilter,
                    }));
                    setJournalPage(1);
                  }}
                  className="px-2.5 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs text-white"
                >
                  <option value="ALL">Todas las cuentas</option>
                  <option value="1.1.01">1.1.01 Bancos</option>
                  <option value="1.1.05">1.1.05 USDT</option>
                  <option value="4.1.01">4.1.01 Ventas P2P</option>
                  <option value="6.1.01">6.1.01 Costo PEPS</option>
                  <option value="5.1.02">5.1.02 Comisiones Binance</option>
                  <option value="5.2.01">5.2.01 Comisiones Bancarias</option>
                  <option value="CRYPTO_EXPENSES">5.2.03 / 5.2.04 Gastos/Pagos Cripto</option>
                  <option value="EQUITY">3.1.01 / 3.1.02 Patrimonio</option>
                  <option value="UNIDENTIFIED">2.1.09 / 1.1.09 / 5.2.02 Por identificar</option>
                </select>
                <select
                  aria-label="Filtrar Libro Diario por banco"
                  value={journalFilters.bankFilter}
                  onChange={(e) => {
                    setJournalFilters((prev) => ({ ...prev, bankFilter: e.target.value }));
                    setJournalPage(1);
                  }}
                  className="px-2.5 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs text-white"
                >
                  <option value="ALL">Todos los bancos</option>
                  <option value="Banco de Venezuela">Banco de Venezuela</option>
                  <option value="Mercantil">Mercantil</option>
                  <option value="Banesco">Banesco</option>
                </select>
                <div className="flex items-center gap-1.5">
                  <input
                    type="date"
                    aria-label="Libro Diario fecha desde VET"
                    value={journalFilters.dateFrom}
                    onChange={(e) => {
                      setJournalFilters((prev) => ({ ...prev, dateFrom: e.target.value }));
                      setJournalPage(1);
                    }}
                    className="px-2 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-[11px] text-white [color-scheme:dark]"
                  />
                  <span className="text-slate-500">a</span>
                  <input
                    type="date"
                    aria-label="Libro Diario fecha hasta VET"
                    value={journalFilters.dateTo}
                    onChange={(e) => {
                      setJournalFilters((prev) => ({ ...prev, dateTo: e.target.value }));
                      setJournalPage(1);
                    }}
                    className="px-2 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-[11px] text-white [color-scheme:dark]"
                  />
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setJournalFilters((prev) => ({
                      ...prev,
                      accountFilter:
                        prev.accountFilter === "UNIDENTIFIED" ? "ALL" : "UNIDENTIFIED",
                    }));
                    setJournalPage(1);
                  }}
                  className={`px-2.5 py-1.5 rounded-lg border text-[11px] cursor-pointer transition-colors ${
                    journalFilters.accountFilter === "UNIDENTIFIED"
                      ? "bg-amber-500/20 border-amber-400/50 text-amber-200 font-bold"
                      : "bg-surface-container border-[#283140] text-slate-300 hover:text-white"
                  }`}
                >
                  Partidas por identificar (2.1.09 / 1.1.09 / 5.2.02)
                </button>
                {hasJournalFilters && (
                  <button
                    type="button"
                    onClick={() => {
                      setJournalFilters(createDefaultJournalFilters());
                      setJournalPage(1);
                    }}
                    className="px-2.5 py-1.5 rounded-lg bg-surface-container border border-[#2a3140] text-slate-300 hover:text-white text-[11px] cursor-pointer"
                  >
                    Limpiar filtros
                  </button>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400 tabular-nums">
                <div className="flex flex-wrap items-center gap-3">
                  <span>
                    Líneas: <strong className="text-white">{journalFilterSummary.linesCount}</strong>{" "}
                    ({journalFilterSummary.entriesCount} asientos)
                  </span>
                  <span>
                    Debe:{" "}
                    <strong className="text-slate-100">
                      Bs. {journalFilterSummary.totalDebit.toFixed(2)}
                    </strong>
                  </span>
                  <span>
                    Haber:{" "}
                    <strong className="text-slate-200">
                      Bs. {journalFilterSummary.totalCredit.toFixed(2)}
                    </strong>
                  </span>
                </div>
                {paginatedJournal.totalPages > 1 && (
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      disabled={paginatedJournal.page <= 1}
                      onClick={() => setJournalPage((p) => Math.max(1, p - 1))}
                      className="px-2 py-1 rounded bg-surface-container border border-[#1e2430] text-slate-200 disabled:opacity-40 cursor-pointer"
                    >
                      Anterior
                    </button>
                    <span className="text-slate-300">
                      Pág. {paginatedJournal.page} / {paginatedJournal.totalPages}
                    </span>
                    <button
                      type="button"
                      disabled={paginatedJournal.page >= paginatedJournal.totalPages}
                      onClick={() =>
                        setJournalPage((p) => Math.min(paginatedJournal.totalPages, p + 1))
                      }
                      className="px-2 py-1 rounded bg-surface-container border border-[#1e2430] text-slate-200 disabled:opacity-40 cursor-pointer"
                    >
                      Siguiente
                    </button>
                  </div>
                )}
              </div>
            </div>

            {/* Tarjetas compactas móvil (< md) */}
            <div className="md:hidden divide-y divide-[#1e2430]/70 text-xs">
              {loadingEntries ? (
                <div className="py-10 text-center text-slate-400 font-mono">
                  Cargando asientos...
                </div>
              ) : paginatedJournal.items.length === 0 ? (
                <div className="py-10 text-center text-slate-400 font-mono">
                  {hasJournalFilters
                    ? "Ningún asiento coincide con los filtros."
                    : "Sin asientos en este mes."}
                </div>
              ) : (
                paginatedJournal.items.map((entry, idx) => (
                  <div
                    key={`mob-${entry.entry_number}-${entry.account_code}-${idx}`}
                    className="p-3.5 space-y-2"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5 flex-wrap font-mono">
                          <span className="text-white font-semibold">
                            #{entry.entry_number}
                          </span>
                          <span className="text-[10px] text-slate-400">
                            {entry.account_code}
                          </span>
                        </div>
                        <div className="text-white font-medium mt-0.5 truncate">
                          {entry.account_name}
                        </div>
                      </div>
                      <span className="text-[10px] font-mono text-slate-500 shrink-0 tabular-nums">
                        {entry.date_time}
                      </span>
                    </div>
                    <div className="text-slate-300 text-[11px] break-words">
                      {entry.description}
                      {entry.reference && (
                        <span className="block text-[10px] font-mono text-slate-500 mt-0.5">
                          Ref: {entry.reference}
                        </span>
                      )}
                    </div>
                    <div className="grid grid-cols-2 gap-2 pt-1.5 border-t border-[#1e2430]/50 font-mono tabular-nums text-[11px]">
                      <div>
                        <div className="text-[9px] text-slate-500 uppercase">Debe (VES)</div>
                        <div className="text-slate-100 font-semibold">
                          {entry.debit > 0 ? `Bs. ${entry.debit.toFixed(2)}` : "-"}
                        </div>
                      </div>
                      <div className="text-right">
                        <div className="text-[9px] text-slate-500 uppercase">Haber (VES)</div>
                        <div className="text-slate-300 font-semibold">
                          {entry.credit > 0 ? `Bs. ${entry.credit.toFixed(2)}` : "-"}
                        </div>
                      </div>
                    </div>
                  </div>
                ))
              )}
            </div>

            <div className="hidden md:block overflow-x-auto overscroll-x-contain">
              <table className="w-full text-left border-collapse">
                <thead className="sticky top-0 z-10 bg-surface-container">
                  <tr className="border-b border-[#1e2430] bg-surface-container/95 text-[10px] font-mono uppercase tracking-wider text-slate-400">
                    <th scope="col" className="py-3 px-4">Asiento / Fecha</th>
                    <th scope="col" className="py-3 px-4">Cuenta</th>
                    <th scope="col" className="py-3 px-4">Concepto</th>
                    <th scope="col" className="py-3 px-4 text-right">Debe (VES)</th>
                    <th scope="col" className="py-3 px-4 text-right">Haber (VES)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#1e2430]/70 text-xs">
                  {loadingEntries ? (
                    <tr>
                      <td colSpan={5} className="py-10 text-center text-slate-400 font-mono">
                        Cargando asientos...
                      </td>
                    </tr>
                  ) : paginatedJournal.items.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="py-10 text-center text-slate-400 font-mono">
                        {hasJournalFilters
                          ? "Ningún asiento coincide con los filtros."
                          : "Sin asientos en este mes."}
                      </td>
                    </tr>
                  ) : (
                    paginatedJournal.items.map((entry, idx) => (
                      <tr
                        key={`${entry.entry_number}-${entry.account_code}-${idx}`}
                        className="hover:bg-surface-container/70 transition-colors"
                      >
                        <td className="py-3 px-4 font-mono tabular-nums">
                          <div className="text-white font-semibold">
                            #{entry.entry_number}
                          </div>
                          <div className="text-[10px] text-slate-500">
                            {entry.date_time}
                          </div>
                        </td>
                        <td className="py-3 px-4">
                          <span className="font-mono text-slate-400 text-[11px] mr-1.5">
                            {entry.account_code}
                          </span>
                          <span className="text-white font-medium">
                            {entry.account_name}
                          </span>
                        </td>
                        <td className="py-3 px-4 text-slate-300 max-w-xs truncate">
                          <div>{entry.description}</div>
                          <div className="text-[10px] font-mono text-slate-500">
                            Ref: {entry.reference}
                          </div>
                        </td>
                        <td className="py-3 px-4 text-right font-mono tabular-nums text-slate-100 font-semibold">
                          {entry.debit > 0 ? `Bs. ${entry.debit.toFixed(2)}` : "-"}
                        </td>
                        <td className="py-3 px-4 text-right font-mono tabular-nums text-slate-300 font-semibold">
                          {entry.credit > 0 ? `Bs. ${entry.credit.toFixed(2)}` : "-"}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>

          <div
            role="tabpanel"
            aria-hidden={activeTab !== "LEDGER"}
            className={`spa-tab-panel ${activeTab === "LEDGER" ? "" : "inactive"}`}
          >
            {/* Tarjetas compactas móvil (< md) */}
            <div className="md:hidden divide-y divide-[#1e2430]/70 text-xs">
              {ledgerSummaries.length === 0 ? (
                <div className="py-10 px-4 text-center text-slate-400 font-mono">
                  Sin saldos consolidados en el Libro Mayor para este mes.
                </div>
              ) : (
                ledgerSummaries.map((l) => (
                  <div key={`mob-${l.account_code}`} className="p-3.5 space-y-2">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <span className="font-mono text-[10px] text-slate-400 mr-1.5">
                          {l.account_code}
                        </span>
                        <span className="text-white font-medium">{l.account_name}</span>
                      </div>
                      <span className="px-2 py-0.5 rounded bg-surface-container border border-[#1e2430] font-mono text-[10px] text-slate-300 shrink-0 tabular-nums">
                        {l.entries_count} mov.
                      </span>
                    </div>
                    <div className="grid grid-cols-2 gap-2 pt-1.5 border-t border-[#1e2430]/50 font-mono tabular-nums text-[11px]">
                      <div>
                        <div className="text-[9px] text-slate-500 uppercase">Inicial</div>
                        <div className="text-slate-300">Bs. {l.initial_balance.toFixed(2)}</div>
                      </div>
                      <div className="text-right">
                        <div className="text-[9px] text-slate-500 uppercase">Saldo final</div>
                        <div className="text-white font-bold">Bs. {l.final_balance.toFixed(2)}</div>
                      </div>
                      <div>
                        <div className="text-[9px] text-slate-500 uppercase">Total Debe</div>
                        <div className="text-slate-200">Bs. {l.total_debit.toFixed(2)}</div>
                      </div>
                      <div className="text-right">
                        <div className="text-[9px] text-slate-500 uppercase">Total Haber</div>
                        <div className="text-slate-300">Bs. {l.total_credit.toFixed(2)}</div>
                      </div>
                    </div>
                  </div>
                ))
              )}
            </div>

            <div className="hidden md:block overflow-x-auto overscroll-x-contain">
              <table className="w-full text-left border-collapse">
                <thead className="sticky top-0 z-10 bg-surface-container">
                  <tr className="border-b border-[#1e2430] bg-surface-container/95 text-[10px] font-mono uppercase tracking-wider text-slate-400">
                    <th scope="col" className="py-3 px-4">Código</th>
                    <th scope="col" className="py-3 px-4">Cuenta Mayor</th>
                    <th scope="col" className="py-3 px-4 text-right">
                      <div>Saldo Inicial</div>
                      {periodConfig?.source === "carried_over" && periodConfig.carried_from && (
                        <div className="text-[9px] text-secondary normal-case font-normal">
                          Arrastrado de {periodConfig.carried_from}
                        </div>
                      )}
                    </th>
                    <th scope="col" className="py-3 px-4 text-right">Total Debe</th>
                    <th scope="col" className="py-3 px-4 text-right">Total Haber</th>
                    <th scope="col" className="py-3 px-4 text-right">Saldo Final</th>
                    <th scope="col" className="py-3 px-4 text-right">Movimientos</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#1e2430]/70 text-xs">
                  {ledgerSummaries.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="py-10 text-center text-slate-400 font-mono">
                        Sin saldos consolidados en el Libro Mayor para este mes.
                      </td>
                    </tr>
                  ) : (
                    ledgerSummaries.map((l) => (
                      <tr
                        key={l.account_code}
                        className="hover:bg-surface-container/70 transition-colors"
                      >
                        <td className="py-3 px-4 font-mono text-slate-300 font-semibold">
                          {l.account_code}
                        </td>
                        <td className="py-3 px-4 text-white font-medium">
                          {l.account_name}
                        </td>
                        <td className="py-3 px-4 text-right font-mono tabular-nums text-slate-400">
                          Bs. {l.initial_balance.toFixed(2)}
                        </td>
                        <td className="py-3 px-4 text-right font-mono tabular-nums text-slate-200">
                          Bs. {l.total_debit.toFixed(2)}
                        </td>
                        <td className="py-3 px-4 text-right font-mono tabular-nums text-slate-300">
                          Bs. {l.total_credit.toFixed(2)}
                        </td>
                        <td className="py-3 px-4 text-right font-mono tabular-nums text-white font-bold">
                          Bs. {l.final_balance.toFixed(2)}
                        </td>
                        <td className="py-3 px-4 text-right font-mono tabular-nums text-slate-400">
                          {l.entries_count}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>

          <div
            role="tabpanel"
            aria-hidden={activeTab !== "FISCAL_6"}
            className={`spa-tab-panel ${activeTab === "FISCAL_6" ? "" : "inactive"}`}
          >
            <div className="px-4 pt-3.5 flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono">
              <div className="flex items-center gap-1.5">
                <span className="text-slate-400">Método fiscal:</span>
                <div className="inline-flex rounded-lg bg-surface-container border border-[#1e2430] p-0.5">
                  <button
                    type="button"
                    onClick={() => setCostMethod("FIFO")}
                    className={`px-2 py-0.5 rounded cursor-pointer ${
                      costMethod === "FIFO"
                        ? "bg-surface-container-high text-white font-semibold"
                        : "text-slate-400 hover:text-white"
                    }`}
                  >
                    PEPS (FIFO)
                  </button>
                  <button
                    type="button"
                    disabled={hasSealedJournal}
                    title={
                      hasSealedJournal
                        ? "PEPS fijado: el Libro Diario inmutable registra costos bajo PEPS (Art. 177 RLISLR)."
                        : undefined
                    }
                    onClick={() => setCostMethod("AVG")}
                    className={`px-2 py-0.5 rounded transition-colors ${
                      hasSealedJournal
                        ? "opacity-40 cursor-not-allowed text-slate-500"
                        : costMethod === "AVG"
                        ? "bg-surface-container-high text-white font-semibold cursor-pointer"
                        : "text-slate-400 hover:text-white cursor-pointer"
                    }`}
                  >
                    Promedio
                  </button>
                </div>
                {hasSealedJournal && (
                  <span
                    className="px-2 py-0.5 rounded bg-tertiary/10 border border-tertiary/30 text-tertiary text-[10px]"
                    title="Libro Diario inmutable sellado en PEPS (FIFO)."
                  >
                    PEPS fijado (LISLR)
                  </span>
                )}
              </div>
              <span className="text-slate-400">
                Papel de trabajo: <strong className="text-slate-200">{detectedFormCode}</strong> ·
                UT Bs. 43,00
              </span>
            </div>

            <div className="p-3.5 sm:p-5 grid grid-cols-2 lg:grid-cols-3 gap-2.5 sm:gap-3.5">
              {[
                {
                  title: "1. Saldo Inicial Declarado (USDT)",
                  val: fiscalSummary?.initial_balance ?? 0,
                  unit: "USDT",
                  tone: "text-white",
                },
                {
                  title: "2. Entradas (P2P + Pay/Depósitos)",
                  val: fiscalSummary?.total_inflows ?? 0,
                  unit: "USDT",
                  tone: "text-tertiary",
                },
                {
                  title: "3. Salidas (P2P + Pay/Retiros)",
                  val: fiscalSummary?.total_outflows ?? 0,
                  unit: "USDT",
                  tone: "text-amber-300",
                },
                {
                  title: "4. Comisiones Cripto (USDT)",
                  val: fiscalSummary?.total_fees ?? 0,
                  unit: "USDT",
                  tone: "text-slate-300",
                },
                {
                  title: "5. Saldo Final Teórico (USDT)",
                  val: fiscalSummary?.calculated_final_balance ?? 0,
                  unit: "USDT",
                  tone: "text-white",
                },
                {
                  title: `6. Utilidad Neta Real ${costMethod === "AVG" ? "Promedio" : "PEPS"} (VES)`,
                  val: fiscalSummary?.net_profit_ves ?? 0,
                  unit: "VES",
                  tone: (fiscalSummary?.net_profit_ves ?? 0) >= 0 ? "text-tertiary" : "text-error",
                },
              ].map((piece) => (
                <div
                  key={piece.title}
                  className="p-3 sm:p-4 rounded-xl bg-surface-container border border-[#1e2430] min-w-0"
                >
                  <div className="text-[10px] font-mono uppercase text-slate-400 truncate">
                    {piece.title}
                  </div>
                  {piece.title.startsWith("1.") &&
                    periodConfig?.source === "carried_over" &&
                    periodConfig.carried_from && (
                      <div className="text-[9px] font-mono text-secondary mt-0.5">
                        Arrastrado de {periodConfig.carried_from}
                      </div>
                    )}
                  <div
                    className={`mt-1.5 sm:mt-2 text-base sm:text-lg font-mono font-bold tabular-nums truncate ${piece.tone}`}
                  >
                    {piece.unit === "VES"
                      ? `Bs. ${piece.val.toLocaleString("es-VE", {
                          minimumFractionDigits: 2,
                          maximumFractionDigits: 2,
                        })}`
                      : `${piece.val.toLocaleString("es-VE", {
                          minimumFractionDigits: 2,
                          maximumFractionDigits: 4,
                        })} USDT`}
                  </div>
                </div>
              ))}
            </div>

            {fiscalSummary && (
              <div className="mx-3.5 sm:mx-5 mb-4 p-3 rounded-xl bg-surface-container/70 border border-[#1e2430] grid grid-cols-2 sm:grid-cols-5 gap-2.5 text-[11px] font-mono tabular-nums">
                <div>
                  <div className="text-[9px] text-slate-400 uppercase">Ingresos Ventas (711)</div>
                  <div className="text-white font-semibold mt-0.5">
                    Bs. {(fiscalSummary.gross_revenue_ves ?? 0).toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                  </div>
                </div>
                <div>
                  <div className="text-[9px] text-slate-400 uppercase">Costo Ventas (734)</div>
                  <div className="text-slate-200 font-semibold mt-0.5">
                    Bs. {(fiscalSummary.acquisition_cost_ves ?? 0).toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                  </div>
                </div>
                <div>
                  <div className="text-[9px] text-slate-400 uppercase">Gastos Deduc. (743)</div>
                  <div className="text-slate-200 font-semibold mt-0.5">
                    Bs. {((fiscalSummary.exchange_fees_ves ?? 0) + (fiscalSummary.bank_fees_ves ?? 0)).toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                  </div>
                </div>
                <div>
                  <div className="text-[9px] text-slate-400 uppercase">ISLR Est. Ref ({detectedFormCode})</div>
                  <div className="text-primary font-semibold mt-0.5">
                    Bs. {(fiscalSummary.estimated_islr_ves ?? 0).toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                  </div>
                </div>
                <div>
                  <div className="text-[9px] text-slate-400 uppercase">SPE (SNAT/2026/00099)</div>
                  <div className={`font-semibold mt-0.5 ${speInteriorPct >= 100 ? "text-amber-300" : "text-slate-300"}`}>
                    {speInteriorLim > 0 ? `${speInteriorPct.toFixed(1)}% límite mes` : "Ordinario"}
                  </div>
                </div>
                <div className="col-span-2 sm:col-span-5 pt-2 mt-1 border-t border-[#1e2430]/80 flex flex-wrap items-center justify-between gap-2 text-[10px]">
                  <span className="text-slate-400">
                    {detectedFormCode === "DPJ-99026"
                      ? "Anticipo 1% SPE (PJ DPJ-99026 · ventas P2P VET): "
                      : "Referencial 1% SPE (PN DPN-99025 tributa anual): "}
                    <strong className="text-slate-200">
                      Q1 (1-15): Bs. {(fiscalSummary.q1_advance_1pct_ves ?? 0).toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                    </strong>{" "}
                    ·{" "}
                    <strong className="text-slate-200">
                      Q2 (16-fin): Bs. {(fiscalSummary.q2_advance_1pct_ves ?? 0).toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                    </strong>
                    {fiscalSummary.spe_advance_exceeds_margin ? (
                      <span className="ml-1.5 text-amber-300">(Supera margen neto)</span>
                    ) : null}
                  </span>
                  {(() => {
                    const missingRates =
                      (fiscalSummary.igtf_unvalued_count ?? 0) > 0 ||
                      /IGTF 3%:.*carecen de tasa BCV/i.test(fiscalSummary.spe_regime_warning || "");
                    return (
                      <span className="text-amber-300/90">
                        IGTF 3% Terceros:{" "}
                        <strong>
                          {missingRates
                            ? "— (tasa BCV faltante)"
                            : `Bs. ${(fiscalSummary.igtf_3pct_estimated_ves ?? 0).toLocaleString("es-VE", {
                                minimumFractionDigits: 2,
                                maximumFractionDigits: 2,
                              })}`}
                        </strong>{" "}
                        ({(fiscalSummary.igtf_taxable_usdt ?? 0).toFixed(2)} USDT)
                      </span>
                    );
                  })()}
                </div>
                {fiscalSummary.spe_regime_warning ? (
                  <div className="col-span-2 sm:col-span-5 text-[10px] text-amber-300/90 bg-amber-500/10 border border-amber-500/30 rounded-lg px-2.5 py-1.5">
                    {fiscalSummary.spe_regime_warning}
                  </div>
                ) : null}
                {fiscalSummary.ledger_drift_warning ? (
                  <div className="col-span-2 sm:col-span-5 flex flex-wrap items-center justify-between gap-2 text-[10px] text-amber-200 bg-amber-500/10 border border-amber-500/35 rounded-lg px-2.5 py-2">
                    <span className="flex-1 min-w-[200px]">{fiscalSummary.ledger_drift_warning}</span>
                    {!periodClosed && (
                      <button
                        type="button"
                        disabled={adjustingCosts}
                        onClick={handleAdjustRetroactiveCosts}
                        className="px-2.5 py-1 rounded-md bg-amber-500/20 hover:bg-amber-500/30 border border-amber-400/50 text-amber-200 font-semibold cursor-pointer disabled:opacity-50"
                      >
                        {adjustingCosts ? "Ajustando..." : "Ajustar costos retroactivos"}
                      </button>
                    )}
                  </div>
                ) : null}
              </div>
            )}
          </div>

          <div
            role="tabpanel"
            aria-hidden={activeTab !== "WALLET"}
            className={`spa-tab-panel ${activeTab === "WALLET" ? "" : "inactive"}`}
          >
            {(() => {
              const validUsdtMovs = walletMovements.filter(
                (m) =>
                  String(m.asset || "USDT").toUpperCase() === "USDT" &&
                  m.classification_status !== "PENDING" &&
                  (!m.status || ["COMPLETED", "SUCCESS"].includes(String(m.status).toUpperCase()))
              );
              return (
                <>
                  {pendingWalletCount > 0 && (
                    <div
                      role="alert"
                      className="px-4 py-2.5 border-b border-amber-500/35 bg-amber-500/10 flex flex-wrap items-center justify-between gap-2 text-xs font-mono"
                    >
                      <div className="text-amber-200 flex items-center gap-2 min-w-0">
                        <span className="material-symbols-outlined text-[16px] text-amber-400 shrink-0">
                          pending_actions
                        </span>
                        <span>
                          <strong>
                            {pendingWalletCount}{" "}
                            {pendingWalletCount === 1
                              ? "movimiento cripto pendiente por clasificar"
                              : "movimientos cripto pendientes por clasificar"}
                          </strong>{" "}
                          — No afectan el Libro Diario SHA-256 ni el PEPS hasta que los clasifiques.
                        </span>
                      </div>
                      {pendingWalletMovements.length > 0 && !periodClosed && (
                        <div className="flex flex-wrap items-center gap-1.5">
                          {pendingWalletMovements.some((m) => m.movement_type === "WITHDRAWAL") && (
                            <button
                              type="button"
                              disabled={savingBulkClassify}
                              onClick={() => void handleBulkClassifyPending("WITHDRAWAL", "OWNER_DRAW")}
                              className="px-2.5 py-1 rounded-lg bg-surface-container border border-[#324055] hover:border-slate-400 text-slate-200 text-[11px] font-medium cursor-pointer disabled:opacity-50 whitespace-nowrap"
                              title="Descarga todas las salidas Binance Pay pendientes como Retiro personal (3.1.02) sin inventar gastos deducibles"
                            >
                              {savingBulkClassify
                                ? "Clasificando…"
                                : `Salidas pend. → Retiro dueño (${pendingWalletMovements.filter((m) => m.movement_type === "WITHDRAWAL").length})`}
                            </button>
                          )}
                          {pendingWalletMovements.some((m) => m.movement_type === "DEPOSIT") && (
                            <button
                              type="button"
                              disabled={savingBulkClassify}
                              onClick={() => void handleBulkClassifyPending("DEPOSIT", "OWN_TRANSFER")}
                              className="px-2.5 py-1 rounded-lg bg-surface-container border border-[#324055] hover:border-slate-400 text-slate-200 text-[11px] font-medium cursor-pointer disabled:opacity-50 whitespace-nowrap"
                              title="Clasifica todas las entradas Binance Pay pendientes como capital/traspaso propio (3.1.01) a BCV del día"
                            >
                              {`Entradas pend. → Traspaso propio (${pendingWalletMovements.filter((m) => m.movement_type === "DEPOSIT").length})`}
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => openClassifyModal(pendingWalletMovements[0])}
                            className="px-2.5 py-1 rounded-lg bg-amber-500/25 border border-amber-400/50 hover:bg-amber-500/35 text-amber-100 text-[11px] font-bold cursor-pointer transition-colors whitespace-nowrap"
                          >
                            Clasificar uno a uno
                          </button>
                        </div>
                      )}
                    </div>
                  )}
                  {walletMovements.length > 0 && (
                    <div className="px-4 py-2.5 border-b border-[#1e2430] bg-surface-container/50 flex flex-wrap items-center gap-3 text-[11px] font-mono tabular-nums">
                      <span className="text-tertiary">
                        Entradas Pay / Depósitos:{" "}
                        <strong>
                          +
                          {validUsdtMovs
                            .filter((m) => m.movement_type === "DEPOSIT")
                            .reduce((acc, m) => acc + Number(m.amount || 0), 0)
                            .toFixed(2)}{" "}
                          USDT
                        </strong>
                      </span>
                      <span className="text-amber-300">
                        Salidas en Binance:{" "}
                        <strong>
                          -
                          {validUsdtMovs
                            .filter((m) => m.movement_type === "WITHDRAWAL")
                            .reduce((acc, m) => acc + Number(m.amount || 0) + Number(m.fee || 0), 0)
                            .toFixed(2)}{" "}
                          USDT
                        </strong>
                      </span>
                      <span className="text-slate-400">
                        Comisiones red:{" "}
                        {validUsdtMovs
                          .filter((m) => m.movement_type === "WITHDRAWAL")
                          .reduce((acc, m) => acc + Number(m.fee || 0), 0)
                          .toFixed(4)}{" "}
                        USDT
                      </span>
                    </div>
                  )}
                </>
              );
            })()}

            {/* Filtros rápidos de Movimientos USDT (SPEC-030) */}
            <div className="p-3 border-b border-[#1e2430] bg-surface-container/35 flex flex-wrap items-center gap-2 text-xs font-mono">
              <input
                type="search"
                aria-label="Buscar movimientos USDT por contraparte, detalle o txid"
                value={walletFilters.query}
                onChange={(e) =>
                  setWalletFilters((prev) => ({ ...prev, query: e.target.value }))
                }
                placeholder="Buscar contraparte, detalle o txid..."
                className="px-2.5 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs text-white flex-1 min-w-[180px]"
              />
              <select
                aria-label="Filtrar movimientos USDT por estado"
                value={walletFilters.status}
                onChange={(e) =>
                  setWalletFilters((prev) => ({
                    ...prev,
                    status: e.target.value as WalletStatusFilter,
                  }))
                }
                className="px-2.5 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs text-white"
              >
                <option value="ALL">Estado: Todos</option>
                <option value="PENDING">Pendientes por clasificar</option>
                <option value="CLASSIFIED">Clasificados</option>
              </select>
              <select
                aria-label="Filtrar movimientos USDT por sentido"
                value={walletFilters.direction}
                onChange={(e) =>
                  setWalletFilters((prev) => ({
                    ...prev,
                    direction: e.target.value as WalletDirectionFilter,
                  }))
                }
                className="px-2.5 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs text-white"
              >
                <option value="ALL">Sentido: Todos</option>
                <option value="DEPOSIT">Entradas (+)</option>
                <option value="WITHDRAWAL">Salidas (-)</option>
              </select>
              <select
                aria-label="Filtrar movimientos USDT por canal"
                value={walletFilters.channel}
                onChange={(e) =>
                  setWalletFilters((prev) => ({
                    ...prev,
                    channel: e.target.value as WalletChannelFilter,
                  }))
                }
                className="px-2.5 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs text-white"
              >
                <option value="ALL">Canal: Todos</option>
                <option value="BINANCE_PAY">Binance Pay</option>
                <option value="ONCHAIN">On-chain TRC20/BSC</option>
                <option value="MANUAL">Manual</option>
              </select>
              {hasWalletFilters && (
                <button
                  type="button"
                  onClick={() => setWalletFilters(createDefaultWalletFilters())}
                  className="px-2.5 py-1.5 rounded-lg bg-surface-container border border-[#2a3140] text-slate-300 hover:text-white text-[11px] cursor-pointer"
                >
                  Limpiar
                </button>
              )}
            </div>

            {/* Tarjetas compactas móvil (< md) */}
            <div className="md:hidden divide-y divide-[#1e2430]/70 text-xs">
              {filteredWalletMovements.length === 0 ? (
                <div className="py-10 px-4 text-center text-slate-400 font-mono">
                  {hasWalletFilters
                    ? "Ningún movimiento USDT coincide con los filtros."
                    : "Sin transferencias Binance Pay, depósitos ni salidas en Binance en este período."}
                </div>
              ) : (
                filteredWalletMovements.map((wm) => {
                  const isDeposit = wm.movement_type === "DEPOSIT";
                  const channelLabel = WALLET_CHANNEL_LABELS[wm.channel] ?? wm.channel;
                  return (
                    <div key={`mob-${wm.id}`} className="p-3.5 space-y-2">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span
                              className={`px-1.5 py-0.5 rounded text-[10px] font-mono font-semibold border ${
                                isDeposit
                                  ? "bg-tertiary/10 border-tertiary/30 text-tertiary"
                                  : "bg-amber-500/10 border-amber-500/30 text-amber-300"
                              }`}
                            >
                              {isDeposit ? "↓ Entrada" : "↑ Salida"}
                            </span>
                            <span className="px-2 py-0.5 rounded bg-surface-container border border-[#283140] text-[10px] font-mono text-slate-300">
                              {channelLabel}
                            </span>
                            {wm.classification_status === "PENDING" ? (
                              <span className="px-1.5 py-0.5 rounded bg-amber-500/15 border border-amber-500/40 text-[10px] font-mono font-semibold text-amber-300">
                                Pendiente por clasificar
                              </span>
                            ) : (
                              <>
                                {wm.fiscal_category && WALLET_CATEGORY_BADGE[wm.fiscal_category] && (
                                  <span
                                    className={`px-1.5 py-0.5 rounded border text-[10px] font-mono ${WALLET_CATEGORY_BADGE[wm.fiscal_category].cls}`}
                                  >
                                    {WALLET_CATEGORY_BADGE[wm.fiscal_category].label}
                                  </span>
                                )}
                                {Boolean(wm.igtf_applicable) && (
                                  <span className="px-1.5 py-0.5 rounded bg-amber-500/10 border border-amber-500/30 text-[10px] font-mono text-amber-300">
                                    IGTF 3%
                                  </span>
                                )}
                              </>
                            )}
                          </div>
                          <div className="text-[10px] font-mono text-slate-400 mt-1 tabular-nums">
                            {wm.date_vet}
                          </div>
                        </div>
                        <div className="text-right shrink-0 font-mono tabular-nums">
                          <div
                            className={`text-sm font-bold ${
                              isDeposit ? "text-tertiary" : "text-amber-300"
                            }`}
                          >
                            {isDeposit ? "+" : "-"}
                            <span className="inline-flex items-center gap-1.5">{wm.amount.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 4 })} {renderAssetBadge(wm.asset)}</span>
                          </div>
                          {wm.fee > 0 && (
                            <div className="text-[10px] text-slate-400">
                              Com: {wm.fee.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 4 })} {wm.asset}
                            </div>
                          )}
                        </div>
                      </div>
                      <div className="flex items-center justify-between gap-2 pt-1 border-t border-[#1e2430]/50">
                        <div className="min-w-0">
                          <div className="text-white font-medium truncate">
                            {wm.counterparty ||
                              (isDeposit ? "Entrada a billetera Binance" : "Salida desde Binance")}
                          </div>
                          {wm.note && (
                            <div className="text-[10px] text-slate-500 truncate">{wm.note}</div>
                          )}
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          {wm.classification_status === "PENDING" && (
                            <button
                              type="button"
                              disabled={periodClosed}
                              onClick={() => openClassifyModal(wm)}
                              className="px-2 py-0.5 rounded bg-amber-500/20 border border-amber-500/40 text-[11px] font-mono font-bold text-amber-200 hover:bg-amber-500/30 disabled:opacity-40 cursor-pointer"
                            >
                              Clasificar
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={periodClosed}
                            onClick={() => void handleDeleteWalletMovement(wm.id)}
                            className="text-[11px] font-mono text-slate-400 hover:text-error disabled:opacity-40 cursor-pointer"
                          >
                            Eliminar
                          </button>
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
                  <tr className="border-b border-[#1e2430] bg-surface-container/95 text-[10px] font-mono uppercase tracking-wider text-slate-400">
                    <th scope="col" className="py-3 px-4">Fecha (VET)</th>
                    <th scope="col" className="py-3 px-4">Sentido / Canal</th>
                    <th scope="col" className="py-3 px-4">Contraparte / Detalle</th>
                    <th scope="col" className="py-3 px-4 text-right">Monto</th>
                    <th scope="col" className="py-3 px-4 text-right">Comisión Red</th>
                    <th scope="col" className="py-3 px-4 text-right">Acción</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#1e2430]/70 text-xs">
                  {filteredWalletMovements.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="py-10 text-center text-slate-400 font-mono">
                        {hasWalletFilters
                          ? "Ningún movimiento USDT coincide con los filtros."
                          : "Sin transferencias Binance Pay, depósitos ni salidas en Binance en este período."}
                      </td>
                    </tr>
                  ) : (
                    filteredWalletMovements.map((wm) => {
                      const isDeposit = wm.movement_type === "DEPOSIT";
                      const channelLabel = WALLET_CHANNEL_LABELS[wm.channel] ?? wm.channel;
                      return (
                        <tr key={wm.id} className="hover:bg-surface-container/70 transition-colors">
                          <td className="py-3 px-4 font-mono tabular-nums text-slate-300">
                            {wm.date_vet}
                          </td>
                          <td className="py-3 px-4">
                            <div className="flex items-center gap-1.5 flex-wrap">
                              <span
                                className={`px-1.5 py-0.5 rounded text-[10px] font-mono font-semibold border ${
                                  isDeposit
                                    ? "bg-tertiary/10 border-tertiary/30 text-tertiary"
                                    : "bg-amber-500/10 border-amber-500/30 text-amber-300"
                                }`}
                              >
                                {isDeposit ? "↓ Entrada" : "↑ Salida"}
                              </span>
                              <span className="px-2 py-0.5 rounded bg-surface-container border border-[#283140] text-[10px] font-mono text-slate-300">
                                {channelLabel}
                              </span>
                              {wm.classification_status === "PENDING" ? (
                                <span className="px-1.5 py-0.5 rounded bg-amber-500/15 border border-amber-500/40 text-[10px] font-mono font-semibold text-amber-300">
                                  Pendiente por clasificar
                                </span>
                              ) : (
                                <>
                                  {wm.fiscal_category && WALLET_CATEGORY_BADGE[wm.fiscal_category] && (
                                    <span
                                      className={`px-1.5 py-0.5 rounded border text-[10px] font-mono ${WALLET_CATEGORY_BADGE[wm.fiscal_category].cls}`}
                                    >
                                      {WALLET_CATEGORY_BADGE[wm.fiscal_category].label}
                                    </span>
                                  )}
                                  {Boolean(wm.igtf_applicable) && (
                                    <span className="px-1.5 py-0.5 rounded bg-amber-500/10 border border-amber-500/30 text-[10px] font-mono text-amber-300">
                                      IGTF 3%
                                    </span>
                                  )}
                                </>
                              )}
                            </div>
                          </td>
                          <td className="py-3 px-4 text-slate-300 max-w-xs truncate">
                            <div className="text-white font-medium truncate">
                              {wm.counterparty || (isDeposit ? "Entrada a billetera Binance" : "Salida desde Binance")}
                            </div>
                            {wm.note && (
                              <div className="text-[10px] text-slate-500 truncate">{wm.note}</div>
                            )}
                          </td>
                          <td
                            className={`py-3 px-4 text-right font-mono tabular-nums font-semibold ${
                              isDeposit ? "text-tertiary" : "text-amber-300"
                            }`}
                          >
                            {isDeposit ? "+" : "-"}
                            <span className="inline-flex items-center gap-1.5">{wm.amount.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 4 })} {renderAssetBadge(wm.asset)}</span>
                          </td>
                          <td className="py-3 px-4 text-right font-mono tabular-nums text-slate-400">
                            {wm.fee > 0 ? `${wm.fee.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 4 })} ${wm.asset}` : "-"}
                          </td>
                          <td className="py-3 px-4 text-right">
                            <div className="inline-flex items-center justify-end gap-2">
                              {wm.classification_status === "PENDING" && (
                                <button
                                  type="button"
                                  disabled={periodClosed}
                                  onClick={() => openClassifyModal(wm)}
                                  className="px-2 py-0.5 rounded bg-amber-500/20 border border-amber-500/40 text-[11px] font-mono font-bold text-amber-200 hover:bg-amber-500/30 disabled:opacity-40 cursor-pointer"
                                >
                                  Clasificar
                                </button>
                              )}
                              <button
                                type="button"
                                disabled={periodClosed}
                                onClick={() => void handleDeleteWalletMovement(wm.id)}
                                className="text-[11px] font-mono text-slate-400 hover:text-error disabled:opacity-40 cursor-pointer"
                              >
                                Eliminar
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </section>

        {/* Modal de Registro de Movimiento USDT (Binance Pay / Binance ID / Depósito / Retiro) */}
        {showWalletModal && (
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Registrar movimiento USDT"
            className="fixed inset-0 z-50 bg-black/75 backdrop-blur-xs flex items-center justify-center p-4 overscroll-contain"
          >
            <form
              onSubmit={handleCreateWalletMovement}
              className="w-full max-w-md rounded-2xl bg-surface-container-low border border-[#283140] p-6 space-y-4 shadow-2xl max-h-[90vh] overflow-y-auto overscroll-contain animate-panel-enter"
            >
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-bold text-white">
                  Movimiento USDT (Binance Pay / Depósito / Retiro)
                </h3>
                <button
                  type="button"
                  onClick={() => setShowWalletModal(false)}
                  aria-label="Cerrar modal"
                  className="text-slate-400 hover:text-white text-xs cursor-pointer"
                >
                  ✕
                </button>
              </div>
              <p className="text-xs text-slate-400 leading-relaxed">
                Registra entradas por Binance Pay / Depósitos o salidas en Binance (Pay enviado, retiro TRC20/BSC). Ajusta el Kardex sin alterar la ganancia P2P gravable.
              </p>

              <div className="space-y-3">
                <div>
                  <span className="block text-[10px] font-mono uppercase text-slate-400 mb-1.5">
                    Tipo de movimiento *
                  </span>
                  <div className="grid grid-cols-2 gap-2">
                    <button
                      type="button"
                      onClick={() => {
                        setWmType("DEPOSIT");
                        setWmFiscalCategory("OWN_TRANSFER");
                        setWmTransferScope("SELF_TRANSFER");
                        setWmIgtfApplicable(false);
                      }}
                      className={`px-3 py-2 rounded-xl border text-xs font-mono font-semibold flex items-center justify-center gap-1.5 cursor-pointer transition-colors ${
                        wmType === "DEPOSIT"
                          ? "bg-tertiary/15 border-tertiary/50 text-tertiary"
                          : "bg-surface-container border-[#1e2430] text-slate-400 hover:text-white"
                      }`}
                    >
                      <span className="material-symbols-outlined text-[15px]">south_west</span>
                      <span>Entrada (+ USDT)</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setWmType("WITHDRAWAL");
                        setWmFiscalCategory("OWN_TRANSFER");
                        setWmTransferScope("SELF_TRANSFER");
                        setWmIgtfApplicable(false);
                      }}
                      className={`px-3 py-2 rounded-xl border text-xs font-mono font-semibold flex items-center justify-center gap-1.5 cursor-pointer transition-colors ${
                        wmType === "WITHDRAWAL"
                          ? "bg-amber-500/15 border-amber-500/50 text-amber-300"
                          : "bg-surface-container border-[#1e2430] text-slate-400 hover:text-white"
                      }`}
                    >
                      <span className="material-symbols-outlined text-[15px]">north_east</span>
                      <span>Salida Binance (- USDT)</span>
                    </button>
                  </div>
                </div>

                <div>
                  <span className="block text-[10px] font-mono uppercase text-slate-400 mb-1.5">
                    Canal *
                  </span>
                  <div className="grid grid-cols-3 gap-1.5 text-[10px] font-mono">
                    {(
                      [
                        { id: "BINANCE_PAY", label: "Binance Pay" },
                        { id: "BINANCE_ID", label: "Binance ID" },
                        { id: "TRC20", label: "Red TRC20" },
                        { id: "BSC", label: "Red BSC" },
                        { id: "INTERNAL", label: "Interno" },
                        { id: "MANUAL", label: "Ajuste manual" },
                      ] as const
                    ).map((ch) => (
                      <button
                        key={ch.id}
                        type="button"
                        onClick={() => setWmChannel(ch.id)}
                        className={`px-2 py-1.5 rounded-lg border text-center cursor-pointer transition-colors ${
                          wmChannel === ch.id
                            ? "bg-surface-container-high border-primary-container/60 text-white font-semibold"
                            : "bg-surface-container border-[#1e2430] text-slate-400 hover:text-white"
                        }`}
                      >
                        {ch.label}
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label htmlFor="wm-amount" className="block text-[10px] font-mono uppercase text-slate-400 mb-1">
                    Monto (USDT) *
                  </label>
                  <BankAmountInput
                    id="wm-amount"
                    required
                    value={wmAmount}
                    onChange={setWmAmount}
                    ariaLabel="Monto en USDT"
                    className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-slate-500 focus:outline-hidden text-xs font-mono text-white font-bold text-right tabular-nums"
                  />
                </div>
                <div>
                  <label htmlFor="wm-date" className="block text-[10px] font-mono uppercase text-slate-400 mb-1">
                    Fecha (VET)
                  </label>
                  <input
                    id="wm-date"
                    type="date"
                    min={minCutoffDate}
                    max={maxCutoffDate}
                    value={wmDateVet}
                    onChange={(e) => setWmDateVet(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs font-mono text-white"
                  />
                </div>
              </div>

              {wmType === "WITHDRAWAL" && (
                <div className="space-y-1.5">
                  <label htmlFor="wm-fee" className="block text-[10px] font-mono uppercase text-slate-400">
                    Comisión de red (USDT)
                  </label>
                  <BankAmountInput
                    id="wm-fee"
                    value={wmFee}
                    onChange={setWmFee}
                    ariaLabel="Comisión de red en USDT"
                    className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs font-mono text-white text-right tabular-nums"
                  />
                  {wmAmount > 0 && (
                    <div className="text-[10px] font-mono text-amber-300/90 text-right tabular-nums">
                      Total descontado de billetera Binance: -{(wmAmount + wmFee).toFixed(4)} USDT
                    </div>
                  )}
                </div>
              )}

              <div className="space-y-2">
                <span id="wm-scope-label" className="block text-[10px] font-mono uppercase text-slate-400">
                  Naturaleza fiscal ({wmType === "DEPOSIT" ? "Entrada" : "Salida"})
                </span>
                <div role="group" aria-labelledby="wm-scope-label" className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  {(wmType === "DEPOSIT" ? WALLET_DEPOSIT_OPTIONS : WALLET_WITHDRAWAL_OPTIONS).map((opt) => {
                    const selected = wmFiscalCategory === opt.value;
                    const allowsIgtf =
                      opt.value === "BUSINESS_EXPENSE" ||
                      opt.value === "THIRD_PARTY_PAYMENT" ||
                      opt.value === "NON_DEDUCTIBLE_PENALTY";
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        aria-pressed={selected}
                        onClick={() => {
                          setWmFiscalCategory(opt.value);
                          setWmTransferScope(
                            allowsIgtf ? "THIRD_PARTY_PAYMENT" : "SELF_TRANSFER"
                          );
                          if (!isUserSpe || !allowsIgtf) {
                            setWmIgtfApplicable(false);
                          }
                        }}
                        className={`p-2 rounded-lg border text-left cursor-pointer transition-colors ${
                          selected
                            ? "bg-primary-container/15 border-primary-container/60 text-white"
                            : "bg-surface-container border-[#1e2430] text-slate-300 hover:border-slate-500"
                        }`}
                      >
                        <div className="text-[11px] font-mono font-bold">{opt.label}</div>
                        <div className="text-[10px] text-slate-400 leading-snug mt-0.5">
                          {opt.accountHint}
                        </div>
                      </button>
                    );
                  })}
                </div>

                {!isUserSpe ? (
                  <div className="px-3 py-2 rounded-lg bg-surface-container border border-[#1e2430] text-[11px] font-mono text-slate-300">
                    Contribuyente Ordinario · IGTF 0% (Decreto 4.972 3% solo aplica a SPE).
                  </div>
                ) : wmFiscalCategory === "BUSINESS_EXPENSE" ||
                  wmFiscalCategory === "THIRD_PARTY_PAYMENT" ||
                  wmFiscalCategory === "NON_DEDUCTIBLE_PENALTY" ? (
                  <div role="group" aria-label="Alícuota IGTF SPE" className="grid grid-cols-2 gap-2 pt-1">
                    <button
                      type="button"
                      aria-pressed={!wmIgtfApplicable}
                      onClick={() => setWmIgtfApplicable(false)}
                      className={`px-2.5 py-1.5 rounded-lg border text-[11px] font-mono text-center cursor-pointer transition-colors ${
                        !wmIgtfApplicable
                          ? "bg-tertiary/15 border-tertiary/50 text-tertiary font-semibold"
                          : "bg-surface-container border-[#1e2430] text-slate-400 hover:text-white"
                      }`}
                    >
                      Exento / 0% IGTF
                    </button>
                    <button
                      type="button"
                      aria-pressed={wmIgtfApplicable}
                      onClick={() => setWmIgtfApplicable(true)}
                      className={`px-2.5 py-1.5 rounded-lg border text-[11px] font-mono text-center cursor-pointer transition-colors ${
                        wmIgtfApplicable
                          ? "bg-amber-500/15 border-amber-500/50 text-amber-300 font-semibold"
                          : "bg-surface-container border-[#1e2430] text-slate-400 hover:text-white"
                      }`}
                    >
                      Aplica 3% IGTF (SPE)
                    </button>
                  </div>
                ) : (
                  <div className="px-3 py-1.5 rounded-lg bg-surface-container border border-[#1e2430] text-[10px] font-mono text-slate-400">
                    0% IGTF · Movimiento propio o no gravado por Decreto 4.972.
                  </div>
                )}
              </div>

              {wmType === "DEPOSIT" && (
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <label htmlFor="wm-unit-cost" className="block text-[10px] font-mono uppercase text-slate-400">
                      Costo unitario real (Bs./USDT, opcional — vacío = BCV)
                    </label>
                    {suggestedBcvRate > 0 && (
                      <button
                        type="button"
                        onClick={() => setWmUnitCostVes(Number(suggestedBcvRate.toFixed(4)))}
                        className="text-[10px] font-mono text-primary hover:underline cursor-pointer"
                      >
                        Usar BCV ({suggestedBcvRate.toFixed(2)})
                      </button>
                    )}
                  </div>
                  <BankAmountInput
                    id="wm-unit-cost"
                    value={wmUnitCostVes}
                    onChange={setWmUnitCostVes}
                    maxDecimals={8}
                    ariaLabel="Costo unitario real en Bs. por USDT"
                    className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs font-mono text-white text-right tabular-nums"
                  />
                  {wmAmount > 0 && wmUnitCostVes > 0 && (
                    <div className="text-[10px] font-mono text-tertiary/90 text-right tabular-nums">
                      Lote FIFO ingresado a costo arrastrado: Bs. {(wmAmount * wmUnitCostVes).toFixed(2)}
                    </div>
                  )}
                </div>
              )}

              <div>
                <label htmlFor="wm-party" className="block text-[10px] font-mono uppercase text-slate-400 mb-1">
                  Binance ID, correo o dirección (opcional)
                </label>
                <input
                  id="wm-party"
                  type="text"
                  autoComplete="off"
                  value={wmCounterparty}
                  onChange={(e) => setWmCounterparty(e.target.value)}
                  placeholder="Ej. ID 23456789 o correo@ejemplo.com"
                  className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs font-mono text-white"
                />
              </div>

              <div>
                <label htmlFor="wm-note" className="block text-[10px] font-mono uppercase text-slate-400 mb-1">
                  Concepto / Nota (opcional)
                </label>
                <input
                  id="wm-note"
                  type="text"
                  autoComplete="off"
                  value={wmNote}
                  onChange={(e) => setWmNote(e.target.value)}
                  placeholder="Ej. Capital transferido por Binance ID"
                  className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs text-white"
                />
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setShowWalletModal(false)}
                  className="px-3.5 py-2 rounded-lg bg-surface-container border border-[#283140] text-xs text-slate-300 hover:text-white cursor-pointer"
                >
                  Cancelar
                </button>
                <button
                  type="submit"
                  disabled={savingWallet}
                  className="px-4 py-2 rounded-lg bg-primary-container text-on-primary text-xs font-bold hover:brightness-110 disabled:opacity-50 cursor-pointer"
                >
                  {savingWallet ? "Guardando..." : "Guardar movimiento"}
                </button>
              </div>
            </form>
          </div>
        )}

        {/* Modal de Conciliación Manual Ultrarrápida (<5s sin mouse • Atajo Alt+N) */}
        {showManualModal && (
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Asiento Manual Ultrarrápido"
            className="fixed inset-0 z-50 bg-black/75 backdrop-blur-xs flex items-center justify-center p-4 overscroll-contain"
          >
            <form
              onSubmit={handleCreateManualVoucher}
              className="w-full max-w-md rounded-2xl bg-surface-container-low border border-primary-container/40 p-6 space-y-4 shadow-2xl max-h-[90vh] overflow-y-auto overscroll-contain animate-panel-enter"
            >
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-primary font-bold text-base">
                  <span className="material-symbols-outlined">bolt</span>
                  <span>Asiento Manual Ultrarrápido (Respaldo sin OCR)</span>
                </div>
                <span className="px-2 py-0.5 rounded bg-surface-container-high text-[10px] font-mono text-slate-300">
                  Alt+N • Intro
                </span>
              </div>
              <p className="text-xs text-slate-300">
                Registra un pago o cobro bancario en menos de 5 segundos usando solo el teclado (<kbd className="text-primary font-mono">Tab</kbd> para navegar, <kbd className="text-primary font-mono">Intro</kbd> para guardar y conciliar).
              </p>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label
                    htmlFor="manual-ref"
                    className="block text-[10px] font-mono uppercase text-slate-300 mb-1"
                  >
                    Referencia Bancaria *
                  </label>
                  <input
                    id="manual-ref"
                    type="text"
                    autoFocus
                    required
                    autoComplete="off"
                    enterKeyHint="next"
                    value={manualRef}
                    onChange={(e) => setManualRef(e.target.value)}
                    placeholder="Ej. 00998877"
                    className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-xs font-mono text-white"
                  />
                </div>
                <div>
                  <label
                    htmlFor="manual-amount-ves"
                    className="block text-[10px] font-mono uppercase text-slate-300 mb-1"
                  >
                    Monto (VES) *
                  </label>
                  <BankAmountInput
                    id="manual-amount-ves"
                    required
                    value={manualAmountVes}
                    onChange={setManualAmountVes}
                    ariaLabel="Monto en Bolívares (VES)"
                    className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-xs font-mono text-primary font-bold text-right tabular-nums"
                  />
                </div>
              </div>

              <div className="grid grid-cols-3 gap-2.5">
                <div>
                  <label
                    htmlFor="manual-bank"
                    className="block text-[10px] font-mono uppercase text-slate-300 mb-1"
                  >
                    Banco
                  </label>
                  <select
                    id="manual-bank"
                    value={manualBank}
                    onChange={(e) => setManualBank(e.target.value)}
                    className="w-full px-2.5 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs text-white"
                  >
                    <optgroup label="★ Mis bancos">
                      {userBanks.map((b) => (
                        <option key={`my-${b}`} value={b}>
                          {b}
                        </option>
                      ))}
                    </optgroup>
                    <optgroup label="Otros bancos">
                      {VENEZUELAN_BANK_CATALOG.filter((b) => !userBanks.includes(b)).map(
                        (b) => (
                          <option key={`other-${b}`} value={b}>
                            {b}
                          </option>
                        )
                      )}
                    </optgroup>
                  </select>
                </div>
                <div>
                  <label
                    htmlFor="manual-op"
                    className="block text-[10px] font-mono uppercase text-slate-300 mb-1"
                  >
                    Operación
                  </label>
                  <select
                    id="manual-op"
                    value={manualMovementType}
                    onChange={(e) =>
                      setManualMovementType(e.target.value as "DEBIT" | "CREDIT")
                    }
                    className="w-full px-2.5 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs font-mono text-white"
                  >
                    <option value="DEBIT">Egreso (Compra)</option>
                    <option value="CREDIT">Ingreso (Venta)</option>
                  </select>
                </div>
                <div>
                  <label
                    htmlFor="manual-channel"
                    className="block text-[10px] font-mono uppercase text-slate-300 mb-1"
                  >
                    Canal
                  </label>
                  <select
                    id="manual-channel"
                    value={manualPaymentMethod}
                    onChange={(e) =>
                      setManualPaymentMethod(
                        e.target.value as "PAGO_MOVIL" | "TRANSFER" | "INTERBANK"
                      )
                    }
                    className="w-full px-2.5 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs font-mono text-white"
                  >
                    <option value="PAGO_MOVIL">Pago Móvil (0.3%)</option>
                    <option value="TRANSFER">Mismo Banco (0%)</option>
                    <option value="INTERBANK">Interbancario</option>
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <label
                    htmlFor="manual-date-vet"
                    className="block text-[10px] font-mono uppercase text-slate-300 mb-1"
                  >
                    Fecha (VET) *
                  </label>
                  <input
                    id="manual-date-vet"
                    type="date"
                    required
                    value={manualDateVet}
                    onChange={(e) => setManualDateVet(e.target.value)}
                    className="w-full px-2.5 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs font-mono text-white"
                  />
                </div>
                <div>
                  <label
                    htmlFor="manual-action"
                    className="block text-[10px] font-mono uppercase text-slate-300 mb-1"
                  >
                    Naturaleza contable
                  </label>
                  <select
                    id="manual-action"
                    value={manualAction}
                    onChange={(e) =>
                      setManualAction(
                        e.target.value as "P2P" | "BANK_FEE" | "INTERNAL_TRANSFER" | "TAX_PENALTY"
                      )
                    }
                    className="w-full px-2.5 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs font-mono text-white"
                  >
                    <option value="P2P">Pago / Cobro P2P</option>
                    <option value="BANK_FEE">Comisión Bancaria (5.2.01)</option>
                    <option value="INTERNAL_TRANSFER">Traspaso Propio / Capital</option>
                    <option value="TAX_PENALTY">Multa / Sanción No Deducible (5.2.05)</option>
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <label
                    htmlFor="manual-fee-ves"
                    className="block text-[10px] font-mono uppercase text-slate-300 mb-1"
                  >
                    Comisión (Bs.) — vacío = auto
                  </label>
                  <input
                    id="manual-fee-ves"
                    type="text"
                    inputMode="decimal"
                    autoComplete="off"
                    value={manualFeeVes}
                    onChange={(e) => setManualFeeVes(e.target.value)}
                    placeholder="Auto (0.3% PM/Interb.)"
                    className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-xs font-mono text-white"
                  />
                </div>
                <div>
                  <label
                    htmlFor="manual-order-link"
                    className="block text-[10px] font-mono uppercase text-slate-300 mb-1"
                  >
                    Nº Orden Binance (Opcional)
                  </label>
                  <input
                    id="manual-order-link"
                    type="text"
                    autoComplete="off"
                    enterKeyHint="done"
                    disabled={manualAction !== "P2P"}
                    value={manualOrderLink}
                    onChange={(e) => setManualOrderLink(e.target.value)}
                    placeholder="Ej. 20261114000123"
                    className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-xs font-mono text-white disabled:opacity-45"
                  />
                </div>
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setShowManualModal(false)}
                  className="px-3.5 py-2 rounded-lg bg-surface-container text-xs text-slate-300 hover:text-white"
                >
                  Cancelar (Esc)
                </button>
                <button
                  type="submit"
                  disabled={savingManual}
                  className="px-4 py-2 rounded-lg bg-primary-container text-on-primary text-xs font-bold hover:brightness-110 disabled:opacity-50 cursor-pointer"
                >
                  {savingManual ? "Asentando..." : "Asentar y Conciliar (Intro)"}
                </button>
              </div>
            </form>
          </div>
        )}

        {/* Modal de Arqueo Final Real y Cierre Mensual */}
        {showCloseModal && (() => {
          const theoUsdt = Number(
            (fiscalSummary?.calculated_final_balance ?? displayedTheoreticalUsdt).toFixed(4)
          );
          const diffUsdt = Number((closeActualUsdt - theoUsdt).toFixed(4));
          const theoTotalVes = Number(displayedTheoreticalVes.toFixed(2));
          const actualTotalVes = Number(
            Object.values(closeActualBanks)
              .reduce((acc, v) => acc + (Number(v) || 0), 0)
              .toFixed(2)
          );
          const diffVes = Number((actualTotalVes - theoTotalVes).toFixed(2));
          const isUsdtOk = Math.abs(diffUsdt) <= 0.05;
          const isVesOk = Math.abs(diffVes) <= 1.0;

          return (
            <div
              role="dialog"
              aria-modal="true"
              aria-label="Arqueo Final y Cierre Contable"
              className="fixed inset-0 z-50 bg-black/75 backdrop-blur-xs flex items-center justify-center p-4 overscroll-contain"
            >
              <div className="w-full max-w-lg rounded-2xl bg-surface-container-low border border-primary-container/40 p-5 sm:p-6 space-y-4 shadow-2xl max-h-[90vh] overflow-y-auto overscroll-contain animate-panel-enter">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-primary font-bold text-base">
                    <span className="material-symbols-outlined">fact_check</span>
                    <span>
                      Arqueo y Cierre · {MONTHS.find((m) => m.value === month)?.label} {year}
                    </span>
                  </div>
                </div>

                <p className="text-xs text-slate-300 leading-relaxed">
                  Ingresa tu <strong className="text-white">saldo real de cierre</strong> en Binance y bancos para comparar contra el cálculo teórico. Ese saldo real pasará automáticamente como apertura del mes siguiente.
                </p>

                {/* Arqueo USDT */}
                <div className="p-3 rounded-xl bg-surface-container border border-[#1e2430] space-y-2">
                  <div className="flex items-center justify-between text-[11px] font-mono">
                    <span className="text-slate-300 font-semibold">Binance USDT (Real vs Teórico)</span>
                    <span className={isUsdtOk ? "text-tertiary font-bold" : "text-amber-400 font-bold"}>
                      {isUsdtOk ? "✓ Cuadrado" : `Dif: ${diffUsdt >= 0 ? "+" : ""}${diffUsdt.toFixed(2)} USDT`}
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <span className="text-[11px] font-mono text-slate-400">
                      Teórico: {theoUsdt.toFixed(2)} USDT
                    </span>
                    <BankAmountInput
                      value={closeActualUsdt}
                      onChange={setCloseActualUsdt}
                      ariaLabel="Saldo final real en Binance USDT"
                      className="w-36 px-2.5 py-1.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-right text-xs font-mono text-tertiary font-bold tabular-nums"
                    />
                  </div>
                  {!isUsdtOk && (
                    <div className="text-[10px] font-mono text-amber-300/85">
                      Sugerencia: verifica si falta registrar una salida Binance Pay o retiro en «+ Pay / Salida».
                    </div>
                  )}
                </div>

                {/* Arqueo Bancos VES */}
                <div className="p-3 rounded-xl bg-surface-container border border-[#1e2430] space-y-2">
                  <div className="flex items-center justify-between text-[11px] font-mono">
                    <span className="text-slate-300 font-semibold">Bancos VES (Real vs Teórico)</span>
                    <span className={isVesOk ? "text-tertiary font-bold" : "text-amber-400 font-bold"}>
                      {isVesOk ? "✓ Cuadrado" : `Dif: ${diffVes >= 0 ? "+" : ""}Bs. ${diffVes.toFixed(2)}`}
                    </span>
                  </div>
                  <div className="space-y-1.5">
                    {bankBoxes.map((b) => (
                      <div key={b.bank_name} className="flex items-center justify-between gap-2 text-xs font-mono">
                        <div className="min-w-0">
                          <div className="text-white truncate">{b.bank_name}</div>
                          <div className="text-[10px] text-slate-400">
                            Teórico: Bs. {b.theoretical_ves.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                          </div>
                        </div>
                        <BankAmountInput
                          value={closeActualBanks[b.bank_name] ?? 0}
                          onChange={(val) =>
                            setCloseActualBanks((prev) => ({ ...prev, [b.bank_name]: val }))
                          }
                          ariaLabel={`Saldo final real en ${b.bank_name}`}
                          className="w-36 px-2.5 py-1 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-right text-xs font-mono text-primary font-bold tabular-nums"
                        />
                      </div>
                    ))}
                  </div>
                </div>

                <div>
                  <label className="block text-[11px] text-slate-300 mb-1.5">
                    Escribe <code className="text-primary font-mono font-bold">CERRAR-MES</code> para sellar el período:
                  </label>
                  <input
                    type="text"
                    autoComplete="off"
                    aria-label="Confirmación textual CERRAR-MES"
                    enterKeyHint="done"
                    value={closeConfirmText}
                    onChange={(e) => setCloseConfirmText(e.target.value)}
                    placeholder="Escribe CERRAR-MES"
                    className="w-full px-3.5 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-sm font-mono text-white"
                  />
                </div>

                {pendingWalletCount > 0 && (
                  <div
                    role="alert"
                    className="p-3 rounded-xl bg-amber-500/15 border border-amber-500/40 text-xs font-mono text-amber-200 space-y-2"
                  >
                    <div>
                      Cierre bloqueado: tienes{" "}
                      <strong>
                        {pendingWalletCount}{" "}
                        {pendingWalletCount === 1
                          ? "movimiento cripto pendiente por clasificar"
                          : "movimientos cripto pendientes por clasificar"}
                      </strong>{" "}
                      en el período. Clasifica cada movimiento para sellar el Libro Diario.
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        setShowCloseModal(false);
                        setActiveTab("WALLET");
                      }}
                      className="px-2.5 py-1 rounded-lg bg-amber-500/25 border border-amber-400/50 text-amber-100 text-[11px] font-bold hover:bg-amber-500/35 cursor-pointer"
                    >
                      Ir a clasificar en Movimientos USDT
                    </button>
                  </div>
                )}

                <div className="flex justify-end gap-2 pt-1">
                  <button
                    type="button"
                    onClick={() => {
                      setCloseConfirmText("");
                      setShowCloseModal(false);
                    }}
                    className="px-3.5 py-2 rounded-lg bg-surface-container text-xs text-slate-300 cursor-pointer"
                  >
                    Cancelar
                  </button>
                  <button
                    type="button"
                    disabled={closeConfirmText !== "CERRAR-MES" || pendingWalletCount > 0}
                    onClick={async () => {
                      try {
                        const periodStr = `${year}-${String(month).padStart(2, "0")}`;
                        const savedCfg = await saveAccountingPeriodConfig({
                          year,
                          month,
                          cutoff_start_date: cutoffStartDate || null,
                          initial_usdt: initialUsdt,
                          initial_usdt_cost_ves: initialUsdtCostVes,
                          initial_banks: bankInitialMap,
                          actual_final_usdt: closeActualUsdt,
                          actual_final_banks: closeActualBanks,
                          mark_closed: true,
                        });
                        setPeriodConfig(savedCfg);
                        const closedRes = await closeFiscalPeriod({
                          period: periodStr,
                          initial_balance: initialUsdt,
                          actual_final_balance: closeActualUsdt,
                          cost_method: costMethod,
                        });
                        setFiscalSummary(closedRes);
                        setPeriodClosed(true);
                        setCloseConfirmText("");
                        setShowCloseModal(false);
                        setFeedback({
                          type: "success",
                          text: `Período ${periodStr} sellado (${closedRes.status}). Arqueo real guardado para el Excel/PDF y arrastrado al mes siguiente.`,
                        });
                      } catch (err: any) {
                        setFeedback({
                          type: "error",
                          text: err.message || "Error al persistir el cierre mensual en base de datos.",
                        });
                      }
                    }}
                    className="px-4 py-2 rounded-lg bg-primary-container text-on-primary text-xs font-bold disabled:opacity-40 cursor-pointer"
                  >
                    Confirmar Sello Contable
                  </button>
                </div>
              </div>
            </div>
          );
        })()}

        {/* SPEC-029: Modal de Clasificación Fiscal para movimientos USDT sincronizados */}
        {classifyTarget && (() => {
          const isDeposit = classifyTarget.movement_type === "DEPOSIT";
          const options = isDeposit ? WALLET_DEPOSIT_OPTIONS : WALLET_WITHDRAWAL_OPTIONS;
          const allowsIgtf =
            classifyCategory === "BUSINESS_EXPENSE" ||
            classifyCategory === "THIRD_PARTY_PAYMENT" ||
            classifyCategory === "NON_DEDUCTIBLE_PENALTY";
          const parsedUnitCost = Number(classifyUnitCostVes.replace(",", "."));
          const previewVes =
            isDeposit &&
            classifyUnitCostVes.trim() !== "" &&
            !Number.isNaN(parsedUnitCost) &&
            parsedUnitCost > 0
              ? Number(classifyTarget.amount || 0) * parsedUnitCost
              : null;

          return (
            <div
              role="dialog"
              aria-modal="true"
              aria-labelledby="classify-modal-title"
              className="fixed inset-0 z-50 bg-black/75 backdrop-blur-xs flex items-center justify-center p-4 overscroll-contain"
            >
              <form
                onSubmit={handleSubmitClassify}
                className="w-full max-w-lg rounded-2xl bg-surface-container-low border border-amber-500/40 p-5 sm:p-6 space-y-4 shadow-2xl max-h-[90vh] overflow-y-auto overscroll-contain animate-panel-enter"
              >
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <h2
                      id="classify-modal-title"
                      className="text-base font-bold text-white flex items-center gap-2"
                    >
                      <span className="material-symbols-outlined text-[18px] text-amber-400">
                        fact_check
                      </span>
                      <span>Clasificar movimiento USDT</span>
                    </h2>
                    <p className="text-[11px] font-mono text-slate-400 mt-0.5 tabular-nums">
                      {isDeposit ? "↓ Entrada" : "↑ Salida"} ·{" "}
                      <strong className="text-white">
                        {Number(classifyTarget.amount || 0).toFixed(4)} {classifyTarget.asset}
                      </strong>
                      {classifyTarget.fee > 0
                        ? ` (+ ${Number(classifyTarget.fee).toFixed(4)} fee red)`
                        : ""}{" "}
                      · {classifyTarget.date_vet}
                    </p>
                  </div>
                  <button
                    type="button"
                    disabled={savingClassify}
                    onClick={() => setClassifyTarget(null)}
                    className="text-xs font-mono text-slate-400 hover:text-white cursor-pointer"
                  >
                    Cerrar
                  </button>
                </div>

                {classifyTarget.counterparty && (
                  <div className="px-3 py-2 rounded-lg bg-surface-container border border-[#1e2430] text-[11px] font-mono text-slate-300 truncate">
                    Contraparte / Referencia: {classifyTarget.counterparty}
                  </div>
                )}

                <div className="space-y-2">
                  <span
                    id="classify-cat-label"
                    className="block text-[10px] font-mono uppercase text-slate-400"
                  >
                    Categoría contable y fiscal ({isDeposit ? "Entrada" : "Salida"})
                  </span>
                  <div
                    role="radiogroup"
                    aria-labelledby="classify-cat-label"
                    className="grid grid-cols-1 gap-2"
                  >
                    {options.map((opt) => {
                      const active = classifyCategory === opt.value;
                      const catIgtfAllowed =
                        opt.value === "BUSINESS_EXPENSE" ||
                        opt.value === "THIRD_PARTY_PAYMENT" ||
                        opt.value === "NON_DEDUCTIBLE_PENALTY";
                      return (
                        <button
                          key={opt.value}
                          type="button"
                          role="radio"
                          aria-checked={active}
                          onClick={() => {
                            setClassifyCategory(opt.value);
                            if (!isUserSpe || !catIgtfAllowed) {
                              setClassifyIgtf(false);
                            }
                          }}
                          className={`p-2.5 rounded-xl border text-left cursor-pointer transition-colors ${
                            active
                              ? "bg-primary-container/15 border-primary-container/60 text-white"
                              : "bg-surface-container border-[#1e2430] text-slate-300 hover:border-slate-500"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-xs font-mono font-bold">{opt.label}</span>
                            <span className="text-[10px] font-mono text-slate-400">
                              {opt.accountHint}
                            </span>
                          </div>
                          <div className="text-[11px] text-slate-400 mt-0.5">{opt.desc}</div>
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* Regla visual IGTF: Ordinario 0% oculta selector 3%; SPE muestra 0% vs 3% cuando aplica */}
                {!isUserSpe ? (
                  <div className="px-3 py-2 rounded-lg bg-surface-container border border-[#1e2430] text-[11px] font-mono text-slate-300">
                    Contribuyente Ordinario · IGTF 0% (exento de retención Decreto 4.972).
                  </div>
                ) : allowsIgtf ? (
                  <div className="space-y-1.5">
                    <span className="block text-[10px] font-mono uppercase text-slate-400">
                      IGTF Decreto 4.972 (Sujeto Pasivo Especial)
                    </span>
                    <div role="group" aria-label="Selector IGTF SPE" className="grid grid-cols-2 gap-2">
                      <button
                        type="button"
                        aria-pressed={!classifyIgtf}
                        onClick={() => setClassifyIgtf(false)}
                        className={`px-2.5 py-2 rounded-lg border text-xs font-mono cursor-pointer transition-colors ${
                          !classifyIgtf
                            ? "bg-tertiary/15 border-tertiary/50 text-tertiary font-semibold"
                            : "bg-surface-container border-[#1e2430] text-slate-400 hover:text-white"
                        }`}
                      >
                        Exento · 0% IGTF
                      </button>
                      <button
                        type="button"
                        aria-pressed={classifyIgtf}
                        onClick={() => setClassifyIgtf(true)}
                        className={`px-2.5 py-2 rounded-lg border text-xs font-mono cursor-pointer transition-colors ${
                          classifyIgtf
                            ? "bg-amber-500/15 border-amber-500/50 text-amber-300 font-semibold"
                            : "bg-surface-container border-[#1e2430] text-slate-400 hover:text-white"
                        }`}
                      >
                        Aplica 3% IGTF (SPE)
                      </button>
                    </div>
                  </div>
                ) : (
                  <div className="px-3 py-2 rounded-lg bg-surface-container border border-[#1e2430] text-[11px] font-mono text-slate-400">
                    0% IGTF · Categoría no gravada con IGTF.
                  </div>
                )}

                {isDeposit && (
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <label
                        htmlFor="classify-unit-cost"
                        className="block text-[10px] font-mono uppercase text-slate-400"
                      >
                        Costo unitario real (Bs./USDT, opcional)
                      </label>
                      {suggestedBcvRate > 0 && (
                        <button
                          type="button"
                          onClick={() => setClassifyUnitCostVes(suggestedBcvRate.toFixed(4))}
                          className="text-[10px] font-mono text-primary hover:underline cursor-pointer"
                        >
                          Usar tasa BCV ({suggestedBcvRate.toFixed(2)})
                        </button>
                      )}
                    </div>
                    <input
                      id="classify-unit-cost"
                      type="text"
                      inputMode="decimal"
                      autoComplete="off"
                      value={classifyUnitCostVes}
                      onChange={(e) => setClassifyUnitCostVes(e.target.value)}
                      placeholder={
                        suggestedBcvRate > 0
                          ? `Vacío = BCV oficial (~Bs. ${suggestedBcvRate.toFixed(2)})`
                          : "Vacío = Tasa BCV oficial del día"
                      }
                      className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs font-mono text-white text-right tabular-nums"
                    />
                    {previewVes !== null && (
                      <div className="text-[10px] font-mono text-tertiary text-right tabular-nums">
                        Lote FIFO valorado en Bs.{" "}
                        {previewVes.toLocaleString("es-VE", {
                          minimumFractionDigits: 2,
                          maximumFractionDigits: 2,
                        })}
                      </div>
                    )}
                  </div>
                )}

                <div>
                  <label
                    htmlFor="classify-note"
                    className="block text-[10px] font-mono uppercase text-slate-400 mb-1"
                  >
                    Concepto / respaldo contable (opcional)
                  </label>
                  <input
                    id="classify-note"
                    type="text"
                    autoComplete="off"
                    value={classifyNote}
                    onChange={(e) => setClassifyNote(e.target.value)}
                    placeholder="Ej. Pago servidor VPS, Traspaso Binance Pay propio, Retiro mensual"
                    className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs text-white"
                  />
                </div>

                <div className="flex justify-end gap-2 pt-1">
                  <button
                    type="button"
                    disabled={savingClassify}
                    onClick={() => setClassifyTarget(null)}
                    className="px-3.5 py-2 rounded-lg bg-surface-container text-xs text-slate-300 cursor-pointer"
                  >
                    Cancelar
                  </button>
                  <button
                    type="submit"
                    disabled={savingClassify}
                    className="px-4 py-2 rounded-lg bg-primary-container text-on-primary text-xs font-bold hover:brightness-110 disabled:opacity-50 cursor-pointer"
                  >
                    {savingClassify ? "Asentando..." : "Confirmar y Asentar (SHA-256)"}
                  </button>
                </div>
              </form>
            </div>
          );
        })()}

        <StatementImportModal
        configuredUserBanks={userBanks}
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
            const firstPeriod = res.periods_affected?.[res.periods_affected.length - 1] || res.periods_affected?.[0];
            const periodMatch = firstPeriod?.match(/^(\d{4})-(\d{2})$/);
            const targetYear = periodMatch ? Number(periodMatch[1]) : year;
            const targetMonth = periodMatch ? Number(periodMatch[2]) : month;
            const switchedPeriod = targetYear !== year || targetMonth !== month;
            const targetMonthName = MONTHS[targetMonth - 1]?.label || String(targetMonth);
            const baseMsg = `Estado de cuenta (${res.bank_name}) importado: ${res.created_vouchers} comprobante(s), ${res.matched_orders} conciliado(s) con Binance, ${res.bank_fees_recorded} comisión(es) y ${res.journal_entries_created} asiento(s) en Libro Diario.`;

            if (switchedPeriod) {
              setYear(targetYear);
              setMonth(targetMonth);
              setFeedback({
                type: "success",
                text: `${baseMsg} Vista cambiada automáticamente a ${targetMonthName} ${targetYear} para mostrar tus asientos importados.`,
              });
              return;
            }

            setFeedback({
              type: "success",
              text: baseMsg,
            });
            await loadAccountingData();
          }}
          onError={(msg: string) =>
            setFeedback({
              type: "error",
              text: msg,
            })
          }
        />
      </div>

      {/* Modal Conversión Interna Cripto (Permuta USDC/BTC -> USDT con arrastre de costo PEPS) */}
      {showConvertModal && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="w-full max-w-md rounded-2xl bg-surface-container-low border border-[#283140] p-5 space-y-4 shadow-2xl">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <span className="material-symbols-outlined text-secondary text-[20px]">swap_horiz</span>
                <h3 className="text-sm font-bold text-white">Conversión Interna Cripto (Permuta PEPS)</h3>
              </div>
              <button
                type="button"
                onClick={() => setShowConvertModal(false)}
                className="text-slate-400 hover:text-white cursor-pointer"
              >
                <span className="material-symbols-outlined text-[18px]">close</span>
              </button>
            </div>
            <p className="text-[11px] text-slate-400 leading-relaxed">
              Transfiere el costo histórico real en Bolívares desde <strong className="text-slate-200">{convFromAsset}</strong> hacia{" "}
              <strong className="text-slate-200">{convToAsset}</strong> (0% IGTF, Bs. 0,00 de ganancia ficticia).
            </p>
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                const fAmt = parseFloat(convFromAmount);
                const tAmt = parseFloat(convToAmount);
                if (!fAmt || fAmt <= 0 || !tAmt || tAmt <= 0) return;
                setSavingConvert(true);
                try {
                  const res = await convertCryptoMovement({
                    from_asset: convFromAsset,
                    to_asset: convToAsset,
                    from_amount: fAmt,
                    to_amount: tAmt,
                    timestamp_vet: convTimestampVet || undefined,
                    note: convNote || undefined,
                  });
                  setShowConvertModal(false);
                  setConvFromAmount("");
                  setConvToAmount("");
                  setConvNote("");
                  setFeedback({
                    type: "success",
                    text: `Conversión ${fAmt} ${convFromAsset} → ${tAmt} ${convToAsset} asentada (Costo PEPS arrastrado: Bs. ${res.historical_cost_ves.toLocaleString("es-VE", { minimumFractionDigits: 2 })}).`,
                  });
                  await loadAccountingData();
                } catch (err: any) {
                  setFeedback({
                    type: "error",
                    text: err?.message || "No se pudo registrar la conversión cripto.",
                  });
                } finally {
                  setSavingConvert(false);
                }
              }}
              className="space-y-3"
            >
              <div className="grid grid-cols-2 gap-2.5">
                <label className="flex flex-col gap-1 text-[11px] font-mono text-slate-300">
                  <span>Activo origen (sale)</span>
                  <select
                    value={convFromAsset}
                    onChange={(e) => setConvFromAsset(e.target.value)}
                    className="px-2.5 py-2 rounded-lg bg-surface-container border border-[#283140] text-xs text-white"
                  >
                    <option value="USDC">USDC</option>
                    <option value="FDUSD">FDUSD</option>
                    <option value="BTC">BTC</option>
                    <option value="ETH">ETH</option>
                    <option value="BNB">BNB</option>
                    <option value="USDT">USDT</option>
                  </select>
                </label>
                <label className="flex flex-col gap-1 text-[11px] font-mono text-slate-300">
                  <span>Activo destino (entra)</span>
                  <select
                    value={convToAsset}
                    onChange={(e) => setConvToAsset(e.target.value)}
                    className="px-2.5 py-2 rounded-lg bg-surface-container border border-[#283140] text-xs text-white"
                  >
                    <option value="USDT">USDT</option>
                    <option value="USDC">USDC</option>
                    <option value="FDUSD">FDUSD</option>
                    <option value="BTC">BTC</option>
                    <option value="ETH">ETH</option>
                    <option value="BNB">BNB</option>
                  </select>
                </label>
              </div>
              <div className="grid grid-cols-2 gap-2.5">
                <label className="flex flex-col gap-1 text-[11px] font-mono text-slate-300">
                  <span>Cantidad que sale ({convFromAsset})</span>
                  <input
                    type="number"
                    step="any"
                    required
                    value={convFromAmount}
                    onChange={(e) => setConvFromAmount(e.target.value)}
                    placeholder="Ej: 50.00"
                    className="px-2.5 py-2 rounded-lg bg-surface-container border border-[#283140] text-xs text-white font-mono"
                  />
                </label>
                <label className="flex flex-col gap-1 text-[11px] font-mono text-slate-300">
                  <span>Cantidad recibida ({convToAsset})</span>
                  <input
                    type="number"
                    step="any"
                    required
                    value={convToAmount}
                    onChange={(e) => setConvToAmount(e.target.value)}
                    placeholder="Ej: 49.98"
                    className="px-2.5 py-2 rounded-lg bg-surface-container border border-[#283140] text-xs text-white font-mono"
                  />
                </label>
              </div>
              <label className="flex flex-col gap-1 text-[11px] font-mono text-slate-300">
                <span>Fecha y hora VET (opcional)</span>
                <input
                  type="datetime-local"
                  value={convTimestampVet}
                  onChange={(e) => setConvTimestampVet(e.target.value)}
                  className="px-2.5 py-2 rounded-lg bg-surface-container border border-[#283140] text-xs text-white font-mono"
                />
              </label>
              <label className="flex flex-col gap-1 text-[11px] font-mono text-slate-300">
                <span>Nota / Referencia Convert (opcional)</span>
                <input
                  type="text"
                  value={convNote}
                  onChange={(e) => setConvNote(e.target.value)}
                  placeholder="Ej: Binance Convert USDC -> USDT"
                  className="px-2.5 py-2 rounded-lg bg-surface-container border border-[#283140] text-xs text-white"
                />
              </label>
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setShowConvertModal(false)}
                  className="px-3 py-1.5 rounded-lg bg-surface-container border border-[#283140] text-xs text-slate-300 cursor-pointer"
                >
                  Cancelar
                </button>
                <button
                  type="submit"
                  disabled={savingConvert}
                  className="px-4 py-1.5 rounded-lg bg-secondary text-on-secondary text-xs font-bold hover:brightness-110 disabled:opacity-50 cursor-pointer"
                >
                  {savingConvert ? "Asentando..." : "Asentar Conversión"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {showConvertAuditModal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Auditoría cronológica Binance Convert vs FIFO USDT"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-1.5 sm:p-3"
        >
          <div className="w-[97vw] max-w-[1640px] max-h-[94vh] flex flex-col rounded-2xl bg-[#10141d] border border-[#2a3345] shadow-2xl overflow-hidden">
            <div className="px-6 py-4 border-b border-[#1e2430] flex flex-wrap items-start justify-between gap-3">
              <div>
                <h3 className="text-lg sm:text-xl font-bold text-white tracking-tight">
                  Auditoría Cronológica Convert ↔ FIFO USDT (Soporte Contador)
                </h3>
                <p className="text-xs sm:text-sm text-slate-300 mt-1 max-w-5xl leading-relaxed">
                  Valida por fecha/hora VET el lote de origen, la tasa BCV oficial del día, el saldo FIFO USDT previo y las ventas posteriores. Por defecto toda conversión es operativa de trabajo (1.1.05).
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={recomputingConvert || loadingConvertAudit}
                  onClick={() => void handleRecomputeConvertCosts()}
                  title="Recalcula cronológicamente los costos Convert antiguos con el historial oficial BCV y FIFO disponible"
                  className="px-3 py-1.5 rounded-lg bg-amber-500/15 border border-amber-500/35 text-xs font-mono font-semibold text-amber-200 hover:bg-amber-500/25 disabled:opacity-40 cursor-pointer"
                >
                  {recomputingConvert ? "Recalculando..." : "Recalcular BCV / FIFO"}
                </button>
                <button
                  type="button"
                  onClick={() => void loadConvertAuditModal(!convertAuditAllTime)}
                  className="px-3 py-1.5 rounded-lg bg-surface-container border border-[#2a3345] text-xs font-mono text-slate-200 hover:text-white hover:border-slate-500 cursor-pointer"
                >
                  {convertAuditAllTime ? "Ver solo mes seleccionado" : "Ver histórico completo"}
                </button>
                <button
                  type="button"
                  disabled={!convertAuditData || filteredConvertItems.length === 0}
                  onClick={handleExportConvertAuditCsv}
                  className="px-3 py-1.5 rounded-lg bg-surface-container-high border border-[#324055] text-xs font-mono text-slate-100 hover:border-slate-400 disabled:opacity-40 cursor-pointer"
                >
                  {hasConvertFilters
                    ? `CSV Filtrado (${filteredConvertItems.length})`
                    : "CSV Contador"}
                </button>
                <button
                  type="button"
                  onClick={() => setShowConvertAuditModal(false)}
                  aria-label="Cerrar auditoría Convert"
                  className="text-slate-400 hover:text-white text-base px-2.5 py-1 rounded-lg hover:bg-surface-container cursor-pointer"
                >
                  ✕
                </button>
              </div>
            </div>

            {convertAuditData && (
              <div className="px-5 py-3 bg-surface-container/60 border-b border-[#1e2430] flex flex-wrap items-center gap-x-5 gap-y-2 text-xs font-mono tabular-nums">
                <span className="text-slate-300">
                  Período: <strong className="text-white">{convertAuditData.period_scope}</strong>
                </span>
                <span className="text-slate-300">
                  Mostrando:{" "}
                  <strong className="text-white">
                    {filteredConvertSummary.count}
                    {hasConvertFilters ? ` / ${convertAuditData.total_converts}` : ""}
                  </strong>{" "}
                  ({filteredConvertSummary.workP2pCount} trabajo / {filteredConvertSummary.nonP2pCount} fuera P2P)
                </span>
                <span className="text-tertiary">
                  Cuadradas: <strong>{filteredConvertSummary.squaredCount}</strong>
                </span>
                {filteredConvertSummary.bcvFallbackCount > 0 && (
                  <span className="text-amber-300">
                    BCV est. origen: <strong>{filteredConvertSummary.bcvFallbackCount}</strong>
                  </span>
                )}
                {filteredConvertSummary.postDeficitCount > 0 && (
                  <span className="text-error">
                    Con déficit post-convert: <strong>{filteredConvertSummary.postDeficitCount}</strong>
                  </span>
                )}
                <span className="text-slate-300">
                  Vol. destino:{" "}
                  <strong className="text-white">
                    {filteredConvertSummary.totalToAmount.toLocaleString("es-VE", {
                      minimumFractionDigits: 2,
                      maximumFractionDigits: 2,
                    })}
                  </strong>
                </span>
                <span className="text-slate-300">
                  Costo acum.:{" "}
                  <strong className="text-white">
                    Bs.{" "}
                    {filteredConvertSummary.totalCostVes.toLocaleString("es-VE", {
                      minimumFractionDigits: 2,
                      maximumFractionDigits: 2,
                    })}
                  </strong>
                </span>
              </div>
            )}

            {/* Filtros de auditoría Convert */}
            {convertAuditData && convertAuditData.items.length > 0 && (
              <div className="px-5 py-3 bg-[#0d1119] border-b border-[#1e2430] flex flex-wrap items-center gap-2.5 text-xs font-mono">
                <input
                  type="text"
                  value={convertFilters.query}
                  onChange={(e) =>
                    setConvertFilters((prev) => ({ ...prev, query: e.target.value }))
                  }
                  placeholder="Buscar fecha, activo (USDC/USDT), txid o monto…"
                  aria-label="Buscar en auditoría Convert"
                  className="w-full sm:w-64 px-3 py-1.5 rounded-lg bg-surface-container-lowest border border-[#2a3345] text-xs text-white placeholder:text-slate-500"
                />
                <select
                  aria-label="Filtrar Convert por estado"
                  value={convertFilters.status}
                  onChange={(e) =>
                    setConvertFilters((prev) => ({
                      ...prev,
                      status: e.target.value as ConvertAuditStatusFilter,
                    }))
                  }
                  className="px-2.5 py-1.5 rounded-lg bg-surface-container-lowest border border-[#2a3345] text-xs text-slate-100"
                >
                  <option value="ALL">Estado: Todos</option>
                  <option value="CUADRADO">Cuadrado</option>
                  <option value="SIN_ORIGEN_SRC_BCV">BCV est. origen</option>
                  <option value="DEFICIT_POST_CONVERT">Déficit ventas</option>
                  <option value="NON_P2P_EXCLUDED">Fuera P2P</option>
                </select>
                <select
                  aria-label="Filtrar Convert por propósito"
                  value={convertFilters.purpose}
                  onChange={(e) =>
                    setConvertFilters((prev) => ({
                      ...prev,
                      purpose: e.target.value as ConvertAuditPurposeFilter,
                    }))
                  }
                  className="px-2.5 py-1.5 rounded-lg bg-surface-container-lowest border border-[#2a3345] text-xs text-slate-100"
                >
                  <option value="ALL">Propósito: Todos</option>
                  <option value="WORK_P2P">Trabajo P2P (1.1.05)</option>
                  <option value="NON_P2P_OWNER_DRAW">Ahorro / Retiro dueño (3.1.02)</option>
                  <option value="NON_P2P_EXPENSE">Gasto negocio (5.2.03)</option>
                </select>
                <select
                  aria-label="Filtrar Convert por activo de origen"
                  value={convertFilters.fromAsset}
                  onChange={(e) =>
                    setConvertFilters((prev) => ({ ...prev, fromAsset: e.target.value }))
                  }
                  className="px-2.5 py-1.5 rounded-lg bg-surface-container-lowest border border-[#2a3345] text-xs text-slate-100"
                >
                  <option value="ALL">Origen: Todos</option>
                  {convertOriginAssets.map((a) => (
                    <option key={a} value={a}>
                      {a}
                    </option>
                  ))}
                </select>
                <div className="flex items-center gap-1.5">
                  <span className="text-[11px] text-slate-400">Desde</span>
                  <input
                    type="date"
                    aria-label="Fecha Convert desde"
                    value={convertFilters.dateFrom}
                    onChange={(e) =>
                      setConvertFilters((prev) => ({ ...prev, dateFrom: e.target.value }))
                    }
                    className="px-2 py-1 rounded-lg bg-surface-container-lowest border border-[#2a3345] text-xs text-slate-100"
                  />
                  <span className="text-[11px] text-slate-400">Hasta</span>
                  <input
                    type="date"
                    aria-label="Fecha Convert hasta"
                    value={convertFilters.dateTo}
                    onChange={(e) =>
                      setConvertFilters((prev) => ({ ...prev, dateTo: e.target.value }))
                    }
                    className="px-2 py-1 rounded-lg bg-surface-container-lowest border border-[#2a3345] text-xs text-slate-100"
                  />
                </div>
                <label className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-surface-container border border-[#2a3345] text-xs text-slate-200 cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={convertFilters.onlyWithPostSales}
                    onChange={(e) =>
                      setConvertFilters((prev) => ({
                        ...prev,
                        onlyWithPostSales: e.target.checked,
                      }))
                    }
                    className="accent-primary"
                  />
                  <span>Con ventas post.</span>
                </label>
                {hasConvertFilters && (
                  <button
                    type="button"
                    onClick={() => setConvertFilters(createDefaultConvertAuditFilters())}
                    className="px-2.5 py-1.5 rounded-lg bg-surface-container border border-[#324055] text-xs text-slate-200 hover:text-white cursor-pointer"
                  >
                    Limpiar filtros
                  </button>
                )}
              </div>
            )}

            <div className="flex-1 overflow-auto p-4 sm:p-5">
              {loadingConvertAudit ? (
                <div className="py-16 text-center text-sm font-mono text-slate-300">
                  Calculando trazabilidad FIFO cronológica por fecha VET…
                </div>
              ) : !convertAuditData || convertAuditData.items.length === 0 ? (
                <div className="py-16 text-center text-sm font-mono text-slate-400">
                  No hay conversiones Binance Convert registradas en este alcance.
                </div>
              ) : filteredConvertItems.length === 0 ? (
                <div className="py-16 text-center text-sm font-mono text-slate-400">
                  Ninguna conversión coincide con los filtros aplicados.
                </div>
              ) : (
                <table className="w-full min-w-[1100px] text-left border-collapse text-xs font-mono tabular-nums">
                  <thead className="sticky top-0 z-10 bg-[#10141d]">
                    <tr className="border-b border-[#243044] text-[11px] uppercase tracking-wider text-slate-300">
                      <th className="py-3 pr-4">Fecha VET / BCV</th>
                      <th className="py-3 pr-4">Conversión y Costo</th>
                      <th className="py-3 pr-4 text-right">FIFO USDT previo</th>
                      <th className="py-3 pr-4 text-right">Respaldo origen</th>
                      <th className="py-3 pr-4 text-right">Ventas post. / Saldo</th>
                      <th className="py-3 pr-4">Estado</th>
                      <th className="py-3 text-right">Propósito</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#1e2430]/80">
                    {filteredConvertItems.map((it) => (
                      <tr key={it.movement_in_id} className="hover:bg-surface-container/60 transition-colors">
                        <td className="py-3.5 pr-4 whitespace-nowrap align-top">
                          <div className="text-sm font-semibold text-white">{it.timestamp_vet}</div>
                          <div className="text-xs text-slate-300 mt-0.5">
                            BCV día: Bs. {it.bcv_rate_day.toFixed(4)}
                          </div>
                        </td>
                        <td className="py-3.5 pr-4 align-top">
                          <div className="text-sm text-slate-100 whitespace-nowrap">
                            {it.from_amount.toLocaleString("es-VE", { maximumFractionDigits: 4 })} {it.from_asset} →{" "}
                            <strong className="text-tertiary">
                              {it.to_amount.toLocaleString("es-VE", { maximumFractionDigits: 4 })} {it.to_asset}
                            </strong>
                          </div>
                          <div className="text-xs text-slate-300 mt-0.5 whitespace-nowrap">
                            Costo: Bs.{" "}
                            {it.convert_total_cost_ves.toLocaleString("es-VE", {
                              minimumFractionDigits: 2,
                              maximumFractionDigits: 2,
                            })}{" "}
                            <span className="text-slate-400">
                              (@ Bs. {it.convert_unit_cost_ves.toFixed(2)})
                            </span>
                          </div>
                        </td>
                        <td className="py-3.5 pr-4 text-right whitespace-nowrap align-top">
                          <div className="text-sm font-semibold text-white">
                            {it.usdt_fifo_before.toLocaleString("es-VE", {
                              minimumFractionDigits: 2,
                              maximumFractionDigits: 2,
                            })}{" "}
                            USDT
                          </div>
                          <div className="text-xs text-slate-300 mt-0.5">
                            Bs.{" "}
                            {it.usdt_fifo_before_cost_ves.toLocaleString("es-VE", {
                              minimumFractionDigits: 2,
                              maximumFractionDigits: 2,
                            })}
                          </div>
                        </td>
                        <td className="py-3.5 pr-4 text-right whitespace-nowrap align-top">
                          <div className="text-sm text-slate-100">
                            FIFO:{" "}
                            {it.src_fifo_covered.toLocaleString("es-VE", {
                              minimumFractionDigits: 2,
                              maximumFractionDigits: 2,
                            })}{" "}
                            {it.from_asset}
                          </div>
                          {it.src_shortfall_bcv > 1e-6 && (
                            <div className="text-xs text-amber-300 mt-0.5">
                              BCV est.:{" "}
                              {it.src_shortfall_bcv.toLocaleString("es-VE", {
                                minimumFractionDigits: 2,
                                maximumFractionDigits: 2,
                              })}{" "}
                              {it.from_asset}
                            </div>
                          )}
                        </td>
                        <td className="py-3.5 pr-4 text-right whitespace-nowrap align-top">
                          <div className="text-sm text-slate-100">
                            Vtas: -
                            {it.usdt_sold_after.toLocaleString("es-VE", {
                              minimumFractionDigits: 2,
                              maximumFractionDigits: 2,
                            })}
                          </div>
                          <div className="text-xs text-slate-300 mt-0.5">
                            Final FIFO:{" "}
                            {it.usdt_fifo_after.toLocaleString("es-VE", {
                              minimumFractionDigits: 2,
                              maximumFractionDigits: 2,
                            })}
                            {it.post_convert_deficit > 1e-6 ? (
                              <span className="text-red-300 font-semibold">
                                {" "}
                                (Faltan {it.post_convert_deficit.toFixed(2)})
                              </span>
                            ) : null}
                          </div>
                        </td>
                        <td className="py-3.5 pr-4 whitespace-nowrap align-top">
                          <span
                            className={`inline-block px-2.5 py-1 rounded-md border text-xs font-semibold ${
                              it.audit_status === "CUADRADO"
                                ? "bg-tertiary/15 border-tertiary/35 text-tertiary"
                                : it.audit_status === "SIN_ORIGEN_SRC_BCV"
                                ? "bg-amber-500/15 border-amber-500/35 text-amber-300"
                                : it.audit_status === "DEFICIT_POST_CONVERT"
                                ? "bg-error/15 border-error/35 text-red-300"
                                : "bg-slate-700/40 border-slate-600 text-slate-200"
                            }`}
                          >
                            {it.audit_status === "CUADRADO"
                              ? "Cuadrado"
                              : it.audit_status === "SIN_ORIGEN_SRC_BCV"
                              ? "BCV est. origen"
                              : it.audit_status === "DEFICIT_POST_CONVERT"
                              ? "Déficit ventas"
                              : "Fuera P2P"}
                          </span>
                        </td>
                        <td className="py-3.5 text-right whitespace-nowrap align-top">
                          <select
                            aria-label={`Propósito de conversión ${it.movement_in_id}`}
                            disabled={periodClosed || updatingConvertId === it.movement_in_id}
                            value={it.purpose}
                            onChange={(e) =>
                              void handleUpdateConvertPurpose(
                                it.movement_in_id,
                                e.target.value as ConvertPurposeType
                              )
                            }
                            className="px-2.5 py-1.5 rounded-lg bg-surface-container-lowest border border-[#2a3345] text-xs text-slate-100"
                          >
                            <option value="WORK_P2P">Trabajo P2P (1.1.05)</option>
                            <option value="NON_P2P_OWNER_DRAW">Ahorro / Retiro dueño (3.1.02)</option>
                            <option value="NON_P2P_EXPENSE">Gasto negocio (5.2.03)</option>
                          </select>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        </div>
      )}

      {showIntegrityAuditModal && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-1.5 sm:p-3">
          <div className="w-[97vw] max-w-[1640px] max-h-[94vh] bg-[#141920] border border-[#242c3a] rounded-2xl shadow-2xl flex flex-col overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-3 px-6 py-4 border-b border-[#1e2430]">
              <div>
                <h3 className="text-lg sm:text-xl font-bold text-white flex items-center gap-2 tracking-tight">
                  <span className="material-symbols-outlined text-cyan-400 text-[22px]">fact_check</span>
                  <span>Auditor Contable Integral Multi-Hilo</span>
                </h3>
                <p className="text-xs sm:text-sm text-slate-300 font-mono mt-1">
                  Revisión en segundo plano (4 hilos) de tasas BCV, Diario SHA-256, activos/Convert y continuidad mes a mes.
                </p>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={loadingIntegrityAudit}
                  onClick={() => void handleOpenIntegrityAuditModal(true)}
                  className="px-3 py-1.5 rounded-lg bg-[#19202b] border border-cyan-500/40 hover:border-cyan-400 text-xs font-mono text-cyan-200 cursor-pointer disabled:opacity-45"
                >
                  {loadingIntegrityAudit ? "Auditando..." : "Re-auditar ahora"}
                </button>
                <button
                  type="button"
                  disabled={!integrityAuditData}
                  onClick={() =>
                    void downloadIntegrityAuditCsv(costMethod).catch((err: any) =>
                      setFeedback({ type: "error", text: err.message || "Error exportando auditoría integral." })
                    )
                  }
                  className="px-3 py-1.5 rounded-lg bg-[#19202b] border border-[#2a3345] hover:border-slate-400 text-xs font-mono text-slate-100 cursor-pointer disabled:opacity-45"
                >
                  Exportar CSV
                </button>
                <button
                  type="button"
                  onClick={() => setShowIntegrityAuditModal(false)}
                  className="px-2.5 py-1.5 rounded-lg border border-[#283140] text-xs font-mono text-slate-300 hover:text-white cursor-pointer"
                >
                  Cerrar
                </button>
              </div>
            </div>

            {loadingIntegrityAudit && (
              <div className="px-6 py-4 bg-[#10151c] border-b border-[#1e2430]">
                <div className="flex items-center justify-between text-xs font-mono text-slate-300 mb-1.5">
                  <span>{integrityAuditProgress.stage}</span>
                  <span>{integrityAuditProgress.pct}%</span>
                </div>
                <div className="w-full h-1.5 bg-[#1e2633] rounded-full overflow-hidden">
                  <div
                    className="h-full bg-cyan-400 transition-all duration-300"
                    style={{ width: `${Math.min(100, Math.max(5, integrityAuditProgress.pct))}%` }}
                  />
                </div>
              </div>
            )}

            <div className="flex-1 overflow-y-auto p-6 space-y-6">
              {integrityAuditData && (
                <>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                    {[
                      {
                        label: "Tasas BCV & Bancos",
                        status: integrityAuditData.scorecards.rates_status,
                        line: `Sin BCV: ${integrityAuditData.rates_summary.orders_zero_bcv} · Desfase: ${integrityAuditData.rates_summary.orders_bcv_drift}`,
                        sub: `Sin banco: ${integrityAuditData.rates_summary.orders_missing_payment_method} órd.`,
                      },
                      {
                        label: "Libro Diario & SHA-256",
                        status: integrityAuditData.scorecards.journal_status,
                        line: `Descuadrados: ${integrityAuditData.journal_summary.unbalanced_entries} · Saltos hash: ${integrityAuditData.journal_summary.hash_breaks_count}`,
                        sub: `Órd. sin asiento: ${integrityAuditData.journal_summary.missing_order_journal_count} · 3.1.01 Conv: ${integrityAuditData.journal_summary.convert_3101_residual_count}`,
                      },
                      {
                        label: "Activos, PENDING & Convert",
                        status: integrityAuditData.scorecards.assets_status,
                        line: `PENDING: ${integrityAuditData.assets_summary.pending_count} · Sin costo: ${integrityAuditData.assets_summary.classified_deposits_zero_cost}`,
                        sub: `Convert IN/OUT: ${integrityAuditData.assets_summary.convert_in_count}/${integrityAuditData.assets_summary.convert_out_count} (huérf: ${integrityAuditData.assets_summary.convert_orphan_count})`,
                      },
                      {
                        label: "Continuidad & Paridad PEPS",
                        status: integrityAuditData.scorecards.continuity_status,
                        line: `Diff /orders vs Auditor: Bs. ${integrityAuditData.fiscal_parity.peps_audit_diff_ves.toLocaleString("es-VE", { minimumFractionDigits: 2 })}`,
                        sub: `${integrityAuditData.monthly_continuity.length} mes(es) auditados · ${integrityAuditData.generated_at_vet}`,
                      },
                    ].map((card) => (
                      <div key={card.label} className="p-3.5 rounded-lg bg-[#10151c] border border-[#1e2633]">
                        <div className="flex items-center justify-between gap-2 mb-1.5">
                          <span className="text-xs font-semibold text-slate-200">{card.label}</span>
                          <span
                            className={`px-2 py-0.5 rounded text-[10px] font-mono font-bold ${
                              card.status === "OK"
                                ? "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30"
                                : card.status === "WARN"
                                ? "bg-amber-500/15 text-amber-300 border border-amber-500/30"
                                : "bg-red-500/15 text-red-300 border border-red-500/30"
                            }`}
                          >
                            {card.status}
                          </span>
                        </div>
                        <div className="text-xs font-mono text-white">{card.line}</div>
                        <div className="text-[11px] font-mono text-slate-400 mt-0.5">{card.sub}</div>
                      </div>
                    ))}
                  </div>

                  <div className="p-3.5 rounded-lg bg-[#0f141b] border border-cyan-500/25 text-xs font-mono text-slate-200">
                    <span className="text-cyan-300 font-bold">Conclusión: </span>
                    {integrityAuditData.conclusion_summary}
                  </div>

                  <div>
                    <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
                      <h4 className="text-sm font-bold text-white">
                        Mini-Reporte de Hallazgos ({integrityAuditData.findings.length})
                      </h4>
                      <select
                        aria-label="Filtrar hallazgos por severidad"
                        value={integritySeverityFilter}
                        onChange={(e) => setIntegritySeverityFilter(e.target.value)}
                        className="px-2.5 py-1 rounded-lg bg-[#10151c] border border-[#283140] text-xs font-mono text-slate-200"
                      >
                        <option value="ALL">Todas las severidades</option>
                        <option value="CRITICO">CRÍTICO</option>
                        <option value="ALTO">ALTO</option>
                        <option value="MEDIO">MEDIO</option>
                        <option value="INFO">INFO</option>
                      </select>
                    </div>

                    <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
                      {integrityAuditData.findings
                        .filter((f) => integritySeverityFilter === "ALL" || f.severity === integritySeverityFilter)
                        .map((f, idx) => (
                          <div
                            key={`${f.area}-${f.period}-${idx}`}
                            className="p-3.5 rounded-lg bg-[#10151c] border border-[#1e2633] text-xs space-y-1.5"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex flex-wrap items-center gap-2">
                                <span
                                  className={`px-2 py-0.5 rounded font-mono text-[11px] font-bold ${
                                    f.severity === "CRITICO"
                                      ? "bg-red-600 text-white"
                                      : f.severity === "ALTO"
                                      ? "bg-amber-500 text-black"
                                      : f.severity === "MEDIO"
                                      ? "bg-cyan-500 text-black"
                                      : "bg-slate-600 text-white"
                                  }`}
                                >
                                  {f.severity}
                                </span>
                                <span className="text-sm font-bold text-white">{f.title}</span>
                                <span className="font-mono text-xs text-slate-400">
                                  ({f.area} · {f.period})
                                </span>
                              </div>
                            </div>
                            <div className="text-slate-100 font-mono text-xs leading-relaxed">Qué falló: {f.what_failed}</div>
                            <div className="text-slate-300 font-mono text-xs leading-relaxed">Causa: {f.why_it_happened}</div>
                            <div className="text-cyan-300 font-mono text-xs font-semibold leading-relaxed">Acción: {f.recommended_action}</div>
                          </div>
                        ))}
                    </div>
                  </div>

                  <div>
                    <h4 className="text-sm font-bold text-white mb-2">Continuidad Mensual de Saldos y Cruce Fiscal</h4>
                    <div className="overflow-x-auto border border-[#1e2430] rounded-lg">
                      <table className="w-full text-left border-collapse text-xs font-mono">
                        <thead className="bg-[#10151c] text-slate-400 border-b border-[#1e2430]">
                          <tr>
                            <th className="py-2.5 px-3">Período</th>
                            <th className="py-2.5 px-3">Origen</th>
                            <th className="py-2.5 px-3 text-right">Inicial USDT</th>
                            <th className="py-2.5 px-3 text-right">Cierre USDT</th>
                            <th className="py-2.5 px-3 text-right">PEPS (Bs.)</th>
                            <th className="py-2.5 px-3 text-right">Drift Diario</th>
                            <th className="py-2.5 px-3 text-right">Pend.</th>
                            <th className="py-2.5 px-3">Estado</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[#1a202c] text-slate-200">
                          {integrityAuditData.monthly_continuity.map((m) => (
                            <tr key={m.period} className="hover:bg-[#19202b]">
                              <td className="py-2 px-3 font-bold text-white">{m.period}</td>
                              <td className="py-2 px-3 text-slate-300">{m.source}</td>
                              <td className="py-2 px-3 text-right">
                                {m.initial_usdt.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                              </td>
                              <td
                                className={`py-2 px-3 text-right font-semibold ${
                                  m.closing_usdt < -0.01 ? "text-red-300" : "text-emerald-300"
                                }`}
                              >
                                {m.closing_usdt.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                              </td>
                              <td className="py-2 px-3 text-right">
                                {m.peps_profit_ves.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                              </td>
                              <td className="py-2 px-3 text-right">
                                {m.ledger_drift_ves.toLocaleString("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                              </td>
                              <td className="py-2 px-3 text-right">{m.pending_count}</td>
                              <td className="py-2 px-3">{m.status_flags.join(" · ")}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      )}

    </AppShell>
  );
}

export const VENEZUELAN_BANK_CATALOG = [
  "Banco de Venezuela",
  "Mercantil",
  "Banesco",
  "Pago Móvil",
  "BBVA Provincial",
  "BNC",
  "Bancamiga",
  "Bancaribe",
  "Banplus",
  "Banco del Tesoro",
] as const;

export function canonicalBankName(rawName: string): string {
  const cleaned = (rawName || "").trim();
  if (!cleaned) return "";
  const low = cleaned.toLowerCase();
  if (
    low === "venezuela" ||
    low === "bdv" ||
    low === "bancodevenezuela" ||
    low === "bandodevenezuela" ||
    low.includes("banco de venezuela") ||
    low === "specificbank"
  ) {
    return "Banco de Venezuela";
  }
  if (low.includes("banesco")) return "Banesco";
  if (low.includes("mercantil")) return "Mercantil";
  if (low.includes("pago móvil") || low.includes("pago movil") || low === "pagomovil") {
    return "Pago Móvil";
  }
  if (low.includes("provincial") || low.includes("bbva")) return "BBVA Provincial";
  if (low === "bnc" || low.includes("banco nacional de crédito") || low.includes("bnc ")) {
    return "BNC";
  }
  if (low.includes("bancamiga")) return "Bancamiga";
  if (low.includes("bancaribe")) return "Bancaribe";
  if (low.includes("banplus")) return "Banplus";
  if (low.includes("tesoro")) return "Banco del Tesoro";
  if (low.includes("fondo común") || low.includes("fondo comun") || low === "bfc") return "BFC";
  return cleaned;
}

export function bankMatchesProfile(candidateBank: string, userBanks: string[]): boolean {
  if (!candidateBank || !userBanks || userBanks.length === 0) return false;
  const candCanon = canonicalBankName(candidateBank).toLowerCase();
  for (const ub of userBanks) {
    const userCanon = canonicalBankName(ub).toLowerCase();
    if (!userCanon) continue;
    if (candCanon === userCanon || candCanon.includes(userCanon) || userCanon.includes(candCanon)) {
      return true;
    }
  }
  return false;
}

export function resolveUserBankBalance(
  candidateBank: string,
  balances?: Record<string, number> | null
): number {
  if (!candidateBank || !balances) return 0;
  const candCanon = canonicalBankName(candidateBank);
  if (typeof balances[candCanon] === "number") {
    return balances[candCanon];
  }
  for (const [k, val] of Object.entries(balances)) {
    if (bankMatchesProfile(candidateBank, [k])) {
      return Number(val) || 0;
    }
  }
  return 0;
}

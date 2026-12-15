"""Módulo de normalización, sanitización y resiliencia de datos bancarios y contables.
Estandariza bancos venezolanos, cédulas, teléfonos, referencias y montos con tolerancia a comas y puntos.
"""

import re
from typing import Any


def normalize_text(text: str | None) -> str:
    """Elimina espacios redundantes, tildes y convierte a mayúsculas para evitar descalces en comparaciones."""
    if not text:
        return ""
    s = str(text).strip().upper()
    replacements = (
        ("Á", "A"),
        ("É", "E"),
        ("Í", "I"),
        ("Ó", "O"),
        ("Ú", "U"),
        ("Ü", "U"),
        ("Ñ", "N"),
    )
    for orig, rep in replacements:
        s = s.replace(orig, rep)
    # Colapsar múltiples espacios contiguos en uno solo
    return re.sub(r"\s+", " ", s).strip()


_BANK_PATTERNS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("BANESCO", "0134"), "BANESCO"),
    (("BANCO DE VENEZUELA", "VENEZUELA", "BDV", "0102"), "BANCO DE VENEZUELA"),
    (("MERCANTIL", "0105"), "MERCANTIL"),
    (("PROVINCIAL", "BBVA", "0108"), "PROVINCIAL"),
    (("BANCAMIGA", "0172"), "BANCAMIGA"),
    (("BNC", "NACIONAL DE CREDITO", "0191"), "BNC"),
    (("BANCARIBE", "0114"), "BANCARIBE"),
    (("BANCO EXTERIOR", "EXTERIOR", "0115"), "BANCO EXTERIOR"),
    (("CARONI", "0128"), "BANCO CARONI"),
    (("SOFITASA", "0137"), "SOFITASA"),
    (("BANCO PLAZA", "PLAZA", "0138"), "BANCO PLAZA"),
    (("BFC", "FONDO COMUN", "0151"), "BFC BANCO FONDO COMUN"),
    (("100% BANCO", "CIEN POR CIENTO", "100%BANCO", "0156"), "100% BANCO"),
    (("DELSUR", "DEL SUR", "0157"), "DELSUR"),
    (("TESORO", "0163"), "BANCO DEL TESORO"),
    (("AGRICOLA", "0166"), "BANCO AGRICOLA DE VENEZUELA"),
    (("BANCRECER", "0168"), "BANCRECER"),
    (("MIBANCO", "MI BANCO", "0169"), "MIBANCO"),
    (("BANCO ACTIVO", "0171"), "BANCO ACTIVO"),
    (("BANPLUS", "0174"), "BANPLUS"),
    (("BICENTENARIO", "TRABAJADORES", "0175"), "BANCO DIGITAL DE LOS TRABAJADORES"),
    (("BANFANB", "0177"), "BANFANB"),
    (("VENEZOLANO DE CREDITO", "BVC", "0104"), "VENEZOLANO DE CREDITO"),
)


def normalize_bank_name(raw_name: str | None) -> str:
    """Estandariza nombres de entidades bancarias venezolanas (y códigos SUDEBAN) a su forma oficial."""
    t = normalize_text(raw_name)
    if not t:
        return "BANCO DESCONOCIDO"

    for tokens, official_name in _BANK_PATTERNS:
        for tok in tokens:
            if tok.isdigit():
                if re.search(rf"(?<!\d){tok}(?!\d)", t):
                    return official_name
            elif tok in t:
                return official_name

    return t


def detect_bank_from_text(raw_text: str | None) -> str | None:
    """Detecta la entidad bancaria emisora priorizando la primera coincidencia nominal o de código en cabecera."""
    t = normalize_text(raw_text)
    if not t:
        return None

    best_pos: int | None = None
    best_bank: str | None = None
    # Fase 1: priorizar nombres completos de bancos (evita falsos positivos con códigos 0134/0102 en referencias)
    for tokens, official_name in _BANK_PATTERNS:
        for tok in tokens:
            if tok.isdigit():
                continue
            m = re.search(rf"(?<![A-Z0-9]){re.escape(tok)}(?![A-Z0-9])", t)
            if m and (best_pos is None or m.start() < best_pos):
                best_pos = m.start()
                best_bank = official_name

    if best_bank is not None:
        return best_bank

    # Fase 1b: tolerancia OCR cuando los espacios entre palabras desaparecen ("BANESCOESTADODECUENTA", "MERCANTILENLINEA")
    t_compact = re.sub(r"\s+", "", t)
    for tokens, official_name in _BANK_PATTERNS:
        for tok in tokens:
            if tok.isdigit():
                continue
            tok_compact = tok.replace(" ", "")
            if len(tok_compact) < 7:
                continue
            idx = t_compact.find(tok_compact)
            if idx != -1 and (best_pos is None or idx < best_pos):
                best_pos = idx
                best_bank = official_name

    if best_bank is not None:
        return best_bank

    # Fase 2: código SUDEBAN de 4 dígitos (cuentas con guion/espacio, enmascaradas 0102**** o CCC de 20 dígitos 0134...)
    for tokens, official_name in _BANK_PATTERNS:
        for tok in tokens:
            if not tok.isdigit():
                continue
            m = re.search(rf"(?<!\d){tok}(?:[-\s*X]|\d{{16}}(?!\d)|$)", t)
            if m and (best_pos is None or m.start() < best_pos):
                best_pos = m.start()
                best_bank = official_name

    return best_bank


def normalize_cedula(raw_cedula: str | None) -> str:
    """Estandariza cédulas y RIFs venezolanos al formato oficial 'LETRA-DIGITOS' (ej. V-19456789)."""
    if not raw_cedula:
        return "S/C"

    s = str(raw_cedula).strip().upper()
    prefix = "V"
    if s.startswith(("J", "E", "G", "P")):
        prefix = s[0]

    digits = re.sub(r"\D", "", s)
    if not digits:
        return "S/C"

    return f"{prefix}-{digits}"


def normalize_phone(raw_phone: str | None) -> str:
    """Estandariza números telefónicos venezolanos al formato '04XX-XXXXXXX'."""
    if not raw_phone:
        return "N/A"

    digits = re.sub(r"\D", "", str(raw_phone))
    if digits.startswith("58") and len(digits) >= 12:
        digits = "0" + digits[2:]
    elif not digits.startswith("0") and len(digits) == 10:
        digits = "0" + digits

    if len(digits) == 11 and digits.startswith("04"):
        return f"{digits[:4]}-{digits[4:]}"

    return digits if len(digits) >= 7 else "N/A"


def normalize_reference(raw_ref: str | None) -> str:
    """Extrae la secuencia numérica representativa de una referencia bancaria eliminando etiquetas textuales."""
    if not raw_ref:
        return "S/R"

    s = str(raw_ref).strip()
    digits = re.sub(r"\D", "", s)
    return digits if digits else s


def parse_monetary_amount(raw_val: Any) -> float:
    """Parsea montos monetarios con soporte robusto para formatos venezolanos (1.500,50) e internacionales (1,500.50)."""
    if raw_val is None:
        return 0.0

    if isinstance(raw_val, (int, float)):
        return round(float(raw_val), 2)

    s = str(raw_val).strip().upper()
    # Conservar únicamente dígitos, comas y puntos
    s = re.sub(r"[^0-9,\.]", "", s)
    if not s:
        return 0.0

    # Caso 1: Contiene tanto coma como punto (ej. 1.500,50 vs 1,500.50)
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            # Coma es el separador decimal (ej. 1.500,50 o 1.500.000,00)
            s = s.replace(".", "").replace(",", ".")
        else:
            # Punto es el separador decimal (ej. 1,500.50 o 1,500,000.00)
            s = s.replace(",", "")
    elif "," in s:
        # Solo comas: si hay una sola coma con 1 o 2 decimales, es decimal
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) <= 2:
            s = s.replace(",", ".")
        else:
            # Separador de miles
            s = s.replace(",", "")
    elif "." in s:
        # Solo puntos: si hay un solo punto con 1 o 2 decimales, es decimal
        parts = s.split(".")
        if len(parts) == 2 and len(parts[1]) <= 2:
            pass  # Ya es decimal estándar
        else:
            # Separador de miles
            s = s.replace(".", "")

    try:
        return round(float(s), 2)
    except ValueError:
        return 0.0


PAGO_MOVIL_KEYWORDS: tuple[str, ...] = (
    "PAGO MOVIL",
    "PAGOMOVIL",
    "T-PAGO",
    "TPAGO",
    "CREDITO INMEDIATO",
    "PAPM",
    "P.NAT",
    "P.JUR",
    "C2P",
    "P2C",
    "P2P MOVIL",
    "DINERO RAPIDO",
    "PAGOMOVILBDV",
    "BANCAMIGA MOVIL",
)

_TRANSFERENCIA_KEYWORDS: tuple[str, ...] = (
    "TRANSFERENCIA",
    "TRANSF.",
    "TRANSF ",
    "TRASPASO",
    "ABONO A CUENTA",
    "A LA CUENTA",
    "DESDE LA CUENTA",
    "CUENTA DESTINO",
    "CUENTA CORRIENTE",
    "CUENTA DE AHORRO",
    "CTA CORRIENTE",
    "CTA AHORRO",
    "CARGO CTA",
    "A TERCEROS",
    "MISMO BANCO",
    "OTROS BANCOS",
)

_BANK_ACCOUNT_20_RE = re.compile(r"(?<!\d)01\d{2}[-\s]?\d{4}[-\s]?\d{2}[-\s]?\d{10}(?!\d)")
_MASKED_ACCOUNT_RE = re.compile(r"(?:\*{2,4}|X{2,4})\d{4}(?!\d)", re.IGNORECASE)
_VE_MOBILE_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?58[-\s]?)?0?4(?:1[246]|2[246])[-\s*]?(?:\d{3,4}[-\s*]?\d{3,4}|\*{2,5}[-\s*]?\d{2,4}|\d{7})(?!\d)"
)


def classify_venezuelan_payment_method(
    *,
    raw_method: str | None = None,
    concept: str | None = None,
    sender_phone: str | None = None,
    destination_account: str | None = None,
    counterparty_name: str | None = None,
) -> str:
    """Clasifica PAGO_MOVIL vs TRANSFERENCIA combinando método reportado y firma de datos extraídos."""
    raw_norm = normalize_text(raw_method)
    concept_norm = normalize_text(concept)

    acct_clean = re.sub(r"[\s\-]", "", str(destination_account or ""))
    has_explicit_account = bool(acct_clean and (len(acct_clean) >= 10 or "*" in acct_clean or "X" in acct_clean.upper()))
    has_account_in_concept = bool(
        _BANK_ACCOUNT_20_RE.search(concept_norm)
        or _MASKED_ACCOUNT_RE.search(concept_norm)
        or any(
            k in concept_norm
            for k in (
                "A LA CUENTA DE",
                "DESDE LA CUENTA",
                "CUENTA DESTINO",
                "CUENTA CORRIENTE",
                "CUENTA DE AHORRO",
                "CARGO CTA",
                "ABONO A CUENTA",
            )
        )
    )
    has_bank_account = has_explicit_account or has_account_in_concept

    concept_without_ccc = _BANK_ACCOUNT_20_RE.sub(" ", concept_norm)
    phone_norm = normalize_phone(sender_phone)
    has_explicit_phone = bool(
        (phone_norm != "N/A" and phone_norm.startswith("04"))
        or (sender_phone and _VE_MOBILE_PHONE_RE.search(str(sender_phone)))
    )
    has_phone_in_concept = bool(_VE_MOBILE_PHONE_RE.search(concept_without_ccc))
    has_mobile_phone = has_explicit_phone or has_phone_in_concept

    has_pm_kw = any(k in concept_norm for k in PAGO_MOVIL_KEYWORDS) or bool(re.search(r"\bP/M\b", concept_norm))
    has_trf_kw = any(k in concept_norm for k in _TRANSFERENCIA_KEYWORDS)

    if has_pm_kw and not (has_bank_account and has_trf_kw and not has_mobile_phone):
        return "PAGO_MOVIL"
    if has_mobile_phone and not has_bank_account:
        return "PAGO_MOVIL"
    if (has_bank_account or has_trf_kw) and not has_mobile_phone and not has_pm_kw:
        return "TRANSFERENCIA"

    if any(tok in raw_norm for tok in ("TRANSF", "TRASPASO", "CUENTA")):
        return "TRANSFERENCIA"
    if any(tok in raw_norm for tok in ("PAGO_MOVIL", "PAGO MOVIL", "PAGOMOVIL", "MOVIL", "TPAGO", "T-PAGO", "C2P", "P2C")):
        return "PAGO_MOVIL"

    if has_mobile_phone:
        return "PAGO_MOVIL"
    if has_bank_account or counterparty_name:
        return "TRANSFERENCIA"
    return "TRANSFERENCIA"


def infer_venezuelan_bank_fee(
    *,
    amount_ves: float,
    explicit_fee_ves: float | None,
    payment_method: str,
    movement_type: str,
    bank_name: str | None = None,
    destination_bank: str | None = None,
) -> float:
    """Evalúa comisión bancaria si no viene explícita: Pago Móvil siempre 0.30%; Transferencia 0.30% interbancaria / 0% mismo banco."""
    if explicit_fee_ves is not None and float(explicit_fee_ves) > 0.0:
        return round(float(explicit_fee_ves), 2)
    if normalize_text(movement_type) != "DEBIT" or float(amount_ves or 0.0) <= 0.0:
        return 0.0

    raw_pm = normalize_text(payment_method)
    if raw_pm == "INTERBANK":
        return round(float(amount_ves) * 0.003, 2)

    norm_method = classify_venezuelan_payment_method(raw_method=payment_method)
    if norm_method == "PAGO_MOVIL":
        return round(float(amount_ves) * 0.003, 2)

    src_bank = normalize_bank_name(bank_name)
    dst_bank = normalize_bank_name(destination_bank)
    if (
        destination_bank
        and src_bank != "BANCO DESCONOCIDO"
        and dst_bank != "BANCO DESCONOCIDO"
        and dst_bank != src_bank
    ):
        return round(float(amount_ves) * 0.003, 2)
    return 0.0

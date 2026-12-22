"""Servicio de OCR inteligente para comprobantes bancarios venezolanos (Pago Móvil y Transferencias).
Utiliza Google Gemini Vision multimodal aprovechando el pool de claves API con round-robin.
Extrae referencia, banco, monto en bolívares, cédula del titular y auto-concilia con órdenes P2P.
"""

import base64
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, ClassVar, cast

import httpx
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from src.data.models import BankVoucher, Order
from src.data.repositories import BankVoucherRepository, OrderRepository
from src.integrations.ai_assistant import AIKeyPool
from src.reporting.normalizers import (
    classify_venezuelan_payment_method,
    infer_venezuelan_bank_fee,
)

logger = logging.getLogger("bank_receipt_ocr")

OCR_SYSTEM_PROMPT = """Eres un asistente contable especializado en procesar comprobantes bancarios en Venezuela (Pago Móvil y Transferencias de Banco de Venezuela, Banesco, Mercantil, Provincial, Bancamiga, BNC, etc.).
Analiza la imagen adjunta y extrae la información en un formato JSON estricto con las siguientes claves:
{
  "bank_name": "Nombre oficial del banco emisor u origen (ej. Banco de Venezuela, Banesco, Mercantil)",
  "destination_bank": "Nombre oficial del banco destino si aparece (ej. Banesco, Banco de Venezuela)",
  "destination_account": "Número de cuenta bancaria destino (20 dígitos o enmascarada ****1234) si es Transferencia; null si es Pago Móvil",
  "reference_number": "Número de referencia bancaria o número de confirmación",
  "amount_ves": 0.0,
  "bank_fee_ves": 0.0,
  "sender_cedula": "Cédula o RIF del emisor si aparece (ej. V-12345678 o V12345678)",
  "sender_name": "Nombre del emisor o titular si aparece",
  "sender_phone": "Teléfono móvil del emisor o receptor si aparece (ej. 0414-1234567); null si es Transferencia sin teléfono",
  "concept": "Concepto, motivo o descripción de la transferencia o pago móvil",
  "date_time": "Fecha y hora del pago (ej. YYYY-MM-DD HH:MM:SS)",
  "payment_method": "PAGO_MOVIL (si muestra teléfono 04xx, código banco/C2P o Pago Móvil sin cuenta de 20 dígitos) o TRANSFERENCIA (si muestra número de cuenta origen/destino, titular de cuenta o Transferencia)",
  "movement_type": "DEBIT (si es envío/débito) o CREDIT (si es recepción/crédito)"
}
Si algún dato no aparece claramente en el comprobante, déjalo como null o cadena vacía. Solo responde con el bloque JSON."""


@dataclass
class ReceiptExtractionResult:
    bank_name: str
    reference_number: str
    amount_ves: float
    sender_cedula: str | None = None
    sender_name: str | None = None
    date_time: str | None = None
    payment_method: str = "PAGO_MOVIL"
    destination_bank: str | None = None
    sender_phone: str | None = None
    concept: str | None = None
    bank_fee_ves: float = 0.0
    movement_type: str = "DEBIT"
    raw_text: str | None = None
    is_valid: bool = False
    error_message: str | None = None
    destination_account: str | None = None


class BankReceiptOCR:
    """Extractor multimodal con Gemini Vision y conciliador bancario automático."""

    GEMINI_MODELS: ClassVar[tuple[str, ...]] = (
        "gemini-2.0-flash",
        "gemini-flash-lite-latest",
    )

    def __init__(
        self,
        key_pool: AIKeyPool | None = None,
        http_client: httpx.Client | None = None,
    ):
        if key_pool is None:
            raw_keys = os.getenv("AI_API_KEYS") or os.getenv("AI_API_KEY") or ""
            keys = [k.strip() for k in re.split(r"[,;]", raw_keys) if k.strip()]
            self.key_pool = AIKeyPool(keys or ["dummy_key"])
        else:
            self.key_pool = key_pool

        self._client = http_client or httpx.Client(timeout=15.0)

    def extract_from_image(
        self,
        image_bytes: bytes,
        mime_type: str = "image/jpeg",
    ) -> ReceiptExtractionResult:
        """Envía la imagen a Gemini Vision multimodal y procesa la respuesta estructurada."""
        if not image_bytes:
            return ReceiptExtractionResult(
                bank_name="",
                reference_number="",
                amount_ves=0.0,
                is_valid=False,
                error_message="Búfer de imagen vacío.",
            )

        encoded_image = base64.b64encode(image_bytes).decode("utf-8")
        total_keys = len(self.key_pool.keys)

        for _ in range(max(1, total_keys)):
            active_key = self.key_pool.get_active_key()
            if not active_key or active_key == "dummy_key":
                break

            for model in self.GEMINI_MODELS:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={active_key}"
                payload: dict[str, Any] = {
                    "contents": [
                        {
                            "parts": [
                                {"text": OCR_SYSTEM_PROMPT},
                                {
                                    "inline_data": {
                                        "mime_type": mime_type,
                                        "data": encoded_image,
                                    }
                                },
                            ]
                        }
                    ],
                    "generationConfig": {
                        "temperature": 0.1,
                        "response_mime_type": "application/json",
                    },
                }

                try:
                    resp = self._client.post(url, json=payload)
                    if resp.status_code == 200:
                        self.key_pool.record_success(active_key)
                        data = resp.json()
                        candidates = data.get("candidates", [])
                        if candidates:
                            raw_text = candidates[0].get("content", {}).get("parts", [{}])[0].get("text", "")
                            # Limpiar bloques markdown si existen
                            clean_json_str = re.sub(r"^```(?:json)?|```$", "", raw_text.strip(), flags=re.MULTILINE).strip()
                            parsed = json.loads(clean_json_str)

                            amount_raw = parsed.get("amount_ves")
                            amount_ves = float(amount_raw) if amount_raw is not None else 0.0
                            ref_num = str(parsed.get("reference_number") or "").strip()
                            bank_name = str(parsed.get("bank_name") or "Banco Desconocido").strip()
                            dest_bank_raw = parsed.get("destination_bank")
                            destination_bank = str(dest_bank_raw).strip() if dest_bank_raw else None
                            dest_acct_raw = parsed.get("destination_account") or parsed.get("account_number")
                            destination_account = str(dest_acct_raw).strip() if dest_acct_raw else None
                            concept = str(parsed.get("concept") or "").strip() or None
                            phone_raw = parsed.get("sender_phone") or parsed.get("phone_number")
                            sender_phone = str(phone_raw).strip() if phone_raw else None
                            movement_type = str(parsed.get("movement_type") or "DEBIT").upper()
                            payment_method = classify_venezuelan_payment_method(
                                raw_method=parsed.get("payment_method"),
                                concept=concept,
                                sender_phone=sender_phone,
                                destination_account=destination_account,
                                counterparty_name=parsed.get("sender_name"),
                            )

                            fee_raw = parsed.get("bank_fee_ves")
                            explicit_fee = float(fee_raw) if fee_raw is not None else 0.0
                            bank_fee = infer_venezuelan_bank_fee(
                                amount_ves=amount_ves,
                                explicit_fee_ves=explicit_fee,
                                payment_method=payment_method,
                                movement_type=movement_type,
                                bank_name=bank_name,
                                destination_bank=destination_bank,
                            )

                            return ReceiptExtractionResult(
                                bank_name=bank_name,
                                reference_number=ref_num,
                                amount_ves=amount_ves,
                                sender_cedula=parsed.get("sender_cedula"),
                                sender_name=parsed.get("sender_name"),
                                date_time=parsed.get("date_time"),
                                payment_method=payment_method,
                                destination_bank=destination_bank,
                                sender_phone=sender_phone,
                                concept=concept,
                                bank_fee_ves=bank_fee,
                                movement_type=movement_type,
                                raw_text=raw_text,
                                is_valid=bool(ref_num and amount_ves > 0),
                                destination_account=destination_account,
                            )

                    elif resp.status_code in (429, 403, 503):
                        logger.warning(f"Error {resp.status_code} en Gemini Vision con clave actual. Rotando.")
                        self.key_pool.mark_rate_limited(active_key, cooldown_seconds=60.0)
                        break
                except (httpx.RequestError, json.JSONDecodeError, ValueError) as e:
                    logger.warning(f"Excepción procesando OCR con modelo {model}: {e}")
                    continue

        return ReceiptExtractionResult(
            bank_name="",
            reference_number="",
            amount_ves=0.0,
            is_valid=False,
            error_message="No se pudo procesar el comprobante con la API de Vision.",
        )

    def match_receipt_with_orders(
        self,
        receipt: ReceiptExtractionResult,
        orders: list[Order],
        tolerance_ves: float = 0.05,
    ) -> Order | None:
        """Busca una orden P2P que coincida en monto en bolívares y contraparte."""
        if not receipt.is_valid or receipt.amount_ves <= 0:
            return None

        candidates: list[Order] = []
        for ord_item in orders:
            diff = abs(float(ord_item.fiat_amount) - receipt.amount_ves)
            if diff <= tolerance_ves:
                candidates.append(ord_item)

        if not candidates:
            return None

        # Si hay más de un candidato por monto, desempatar por nombre de contraparte o cédula
        if len(candidates) > 1:
            if receipt.sender_name:
                sender_words = [w.lower() for w in re.split(r"\s+", receipt.sender_name) if len(w) > 2]
                for cand in candidates:
                    if cand.counterparty_name:
                        cand_lower = cand.counterparty_name.lower()
                        if any(w in cand_lower for w in sender_words):
                            return cand

            if receipt.sender_cedula:
                clean_cedula = re.sub(r"\D", "", receipt.sender_cedula)
                for cand in candidates:
                    if clean_cedula in str(cand.order_number) or (cand.counterparty_name and clean_cedula in cand.counterparty_name):
                        return cand

        # Retornar el primer candidato compatible
        return candidates[0]


    def process_and_save_voucher(
        self,
        image_bytes: bytes,
        db: Session,
        mime_type: str = "image/jpeg",
        user_id: int | None = None,
    ) -> tuple[BankVoucher, Order | None]:
        """Extrae los datos por OCR, persiste el comprobante y auto-concilia con órdenes P2P."""
        extracted = self.extract_from_image(image_bytes, mime_type=mime_type)
        if not extracted.is_valid or float(extracted.amount_ves or 0.0) <= 0.0:
            raise ValueError(
                extracted.error_message
                or "No se pudo extraer un comprobante bancario válido con monto mayor a cero (Fail-closed)."
            )

        voucher_repo = BankVoucherRepository(db, user_id=user_id)
        order_repo = OrderRepository(db, user_id=user_id)

        # Excluir órdenes ya conciliadas con otro comprobante sin truncar por límite de 500
        already_matched = voucher_repo.list_associated_order_numbers(user_id=user_id)
        orders = [o for o in order_repo.list_completed(user_id=user_id) if str(o.order_number) not in already_matched]
        matched_order = self.match_receipt_with_orders(extracted, orders)

        voucher_date = None
        if extracted.date_time:
            vet_tz = timezone(timedelta(hours=-4))
            try:
                voucher_date = (
                    datetime.strptime(extracted.date_time[:19], "%Y-%m-%d %H:%M:%S")
                    .replace(tzinfo=vet_tz)
                    .astimezone(UTC)
                )
            except ValueError:
                voucher_date = datetime.now(UTC)

        total_debited = (
            round(extracted.amount_ves + extracted.bank_fee_ves, 2)
            if extracted.movement_type == "DEBIT"
            else extracted.amount_ves
        )

        voucher = BankVoucher(
            user_id=user_id,
            bank_name=(extracted.bank_name or "Banco Desconocido")[:100],
            destination_bank=extracted.destination_bank[:100] if extracted.destination_bank else None,
            reference_number=(extracted.reference_number or f"REF-{int(datetime.now(UTC).timestamp())}")[:50],
            amount_ves=extracted.amount_ves,
            bank_fee_ves=extracted.bank_fee_ves,
            total_debited_ves=total_debited,
            sender_id=extracted.sender_cedula[:20] if extracted.sender_cedula else None,
            sender_name=extracted.sender_name[:255] if extracted.sender_name else None,
            sender_phone=extracted.sender_phone[:30] if extracted.sender_phone else None,
            concept=extracted.concept[:255] if extracted.concept else None,
            payment_method=(extracted.payment_method or "PAGO_MOVIL")[:30],
            movement_type=(extracted.movement_type or "DEBIT")[:20],
            associated_order_number=matched_order.order_number if matched_order else None,
            verification_status="MATCHED" if matched_order else "UNMATCHED",
            voucher_date=voucher_date or datetime.now(UTC),
        )

        saved_voucher = voucher_repo.create(voucher)

        # Auto-alimentar la base de datos de identidades con el titular verificado por el banco
        if extracted.sender_cedula and extracted.sender_name:
            try:
                from src.security.identity_service import IdentityService

                id_service = IdentityService(db=db)
                clean_cedula = re.sub(r"\D", "", extracted.sender_cedula)
                nat = "E" if extracted.sender_cedula.strip().upper().startswith("E") else "V"
                if clean_cedula and len(clean_cedula) >= 5:
                    id_service.save_to_cache(
                        nationality=nat,
                        cedula=clean_cedula,
                        full_name=extracted.sender_name,
                        source="BANK_RECEIPT_OCR",
                    )
            except (SQLAlchemyError, ValueError, KeyError) as e:
                logger.warning(f"No se pudo persistir identidad desde comprobante OCR: {e}")


        return saved_voucher, matched_order

    def reconcile_orphan_vouchers(
        self,
        db: Session,
        tolerance_hours: int = 48,
        user_id: int | None = None,
    ) -> int:
        """Busca comprobantes UNMATCHED y los empareja con órdenes existentes dentro de una ventana temporal."""
        voucher_repo = BankVoucherRepository(db, user_id=user_id)
        order_repo = OrderRepository(db, user_id=user_id)

        unmatched_vouchers = [
            v for v in voucher_repo.list_unmatched(user_id=user_id)
            if v.associated_order_number is None
        ]

        if not unmatched_vouchers:
            return 0

        # Obtener todas las órdenes completadas aún no vinculadas sin truncar por limit=500
        already_matched = voucher_repo.list_associated_order_numbers(user_id=user_id)
        completed_orders = [o for o in order_repo.list_completed(user_id=user_id) if str(o.order_number) not in already_matched]
        reconciled_count = 0

        from src.integrations.statement_importer import (
            VET_TZ,
            is_controlled_rounding_match,
            is_weekend_holiday_settlement_days,
        )
        from src.reporting.accounting_engine import AccountingEngine
        from src.reporting.normalizers import normalize_bank_name

        acct_engine = AccountingEngine(db=db, user_id=user_id)

        def _to_naive_utc(dt_val: datetime) -> datetime:
            return dt_val.astimezone(UTC).replace(tzinfo=None) if dt_val.tzinfo is not None else dt_val

        def _to_vet_date(dt_val: datetime) -> Any:
            aware = dt_val.replace(tzinfo=UTC) if dt_val.tzinfo is None else dt_val
            return aware.astimezone(VET_TZ).date()

        for v in unmatched_vouchers:
            v_raw_dt = cast(datetime | None, v.voucher_date)
            v_date = _to_naive_utc(v_raw_dt or datetime.now(UTC))
            v_vet_day = _to_vet_date(v_raw_dt or datetime.now(UTC))
            v_mov = str(getattr(v, "movement_type", "") or "").upper()
            v_bank = normalize_bank_name(cast(str | None, v.bank_name))

            best_order: Order | None = None
            best_rank: tuple[int, int, int, float] | None = None
            for o in completed_orders:
                if str(o.order_number) in already_matched:
                    continue
                # Respetar dirección de flujo: DEBIT -> BUY, CREDIT -> SELL
                o_type = str(getattr(o, "trade_type", "") or "").upper()
                if v_mov == "DEBIT" and o_type != "BUY":
                    continue
                if v_mov == "CREDIT" and o_type != "SELL":
                    continue
                # Comprobar monto exacto (<=0.05 Bs) o por redondeo bancario controlado (<1 Bs)
                amt_ok, _, is_rounding_match = is_controlled_rounding_match(
                    float(o.fiat_amount or 0.0),
                    float(v.amount_ves or 0.0),
                )
                if not amt_ok:
                    continue
                # Comprobar ventana de tiempo (incluyendo puentes +3d/+4d cuando tolerance_hours >= 48)
                diff = 0.0
                day_diff = 0
                o_raw_dt = cast(datetime | None, o.created_at)
                if o_raw_dt is not None:
                    o_date = _to_naive_utc(o_raw_dt)
                    diff = abs((v_date - o_date).total_seconds())
                    o_vet_day = _to_vet_date(o_raw_dt)
                    signed_days = (v_vet_day - o_vet_day).days
                    if signed_days < 0 and not (signed_days == -1 and diff <= 1800.0):
                        continue
                    day_diff = abs(signed_days)
                    in_hour_window = diff <= (tolerance_hours * 3600)
                    in_bridge_window = (
                        tolerance_hours >= 48
                        and signed_days >= 0
                        and (
                            day_diff <= 2
                            or is_weekend_holiday_settlement_days(signed_days, o_vet_day, v_vet_day)
                        )
                    )
                    if not (in_hour_window or in_bridge_window):
                        continue

                o_bank = normalize_bank_name(cast(str | None, o.payment_method)) if o.payment_method else ""
                if o_bank and o_bank != "BANCO DESCONOCIDO" and v_bank != "BANCO DESCONOCIDO":
                    if v_bank == o_bank or v_bank in o_bank or o_bank in v_bank:
                        bank_rank = 0
                    else:
                        # Otro banco explícitamente distinto -> rechazar
                        continue
                else:
                    bank_rank = 1

                rank = (bank_rank, 1 if is_rounding_match else 0, day_diff, diff)
                if best_rank is None or rank < best_rank:
                    best_rank = rank
                    best_order = o

            if best_order is not None:
                v.associated_order_number = best_order.order_number  # type: ignore[assignment]
                v.verification_status = "MATCHED"  # type: ignore[assignment]
                voucher_repo.update(v)
                already_matched.add(str(best_order.order_number))

                # Registrar en el Libro Diario formal
                try:
                    acct_engine.record_p2p_trade(order=best_order, voucher=v)
                except (SQLAlchemyError, ValueError, TypeError, KeyError) as e:
                    logger.warning(f"Error generando asiento contable al auto-conciliar huérfano: {e}")

                reconciled_count += 1

        return reconciled_count




def process_and_save_voucher(
    image_bytes: bytes,
    db: Session,
    ocr_service: BankReceiptOCR | None = None,
    mime_type: str = "image/jpeg",
    user_id: int | None = None,
) -> tuple[BankVoucher, Order | None]:
    """Función helper para procesar un comprobante y guardarlo directamente en base de datos."""
    service = ocr_service or BankReceiptOCR()
    return service.process_and_save_voucher(image_bytes, db, mime_type=mime_type, user_id=user_id)


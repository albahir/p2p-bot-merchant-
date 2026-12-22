"""Sincronizador automático de historial de órdenes Binance P2P vía API oficial.

Permite consultar el endpoint GET /sapi/v1/c2c/orderMatch/listUserOrderHistory,
mapear las órdenes al modelo relacional Order, insertarlas de forma estrictamente
idempotente en la base de datos y generar reportes exportables en CSV.
"""

import calendar
import json
import logging
import math
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, cast

import httpx
import pandas as pd
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from src.core.binance_client import (
    BinanceAuthError,
    BinanceP2PClient,
    BinanceWeightExceededError,
)
from src.core.binance_schemas import BinanceOrderMatchItem
from src.data.models import FiscalPeriodSnapshot, Order, SystemState
from src.security.file_guards import (
    MAX_ORDERS_UPLOAD_BYTES,
    assert_not_executable_payload,
    parse_html_table_rows,
    validate_xls_safety,
    validate_xlsx_zip_safety,
)

logger = logging.getLogger("binance_history_syncer")


@dataclass
class SyncHistoryResult:
    """Resultado estructurado de la sincronización de órdenes."""

    total_fetched: int = 0
    orders_inserted: int = 0
    orders_existing: int = 0
    orders_updated: int = 0
    cancelled_skipped: int = 0
    reconciled_vouchers: int = 0
    buy_orders: int = 0
    sell_orders: int = 0
    total_volume_usdt: float = 0.0
    total_volume_fiat: float = 0.0
    effective_days: int = 0
    days_clamped: bool = False
    warnings: list[str] = field(default_factory=list)
    orders: list[Order] = field(default_factory=list)
    csv_bytes: bytes | None = None
    csv_comma_bytes: bytes | None = None
    excel_bytes: bytes | None = None
    error_message: str | None = None
    success: bool = True


class BinanceHistorySyncer:
    """Servicio de extracción y persistencia de órdenes P2P desde Binance API."""

    MAX_API_HISTORY_DAYS: int = 180
    MAX_WINDOW_DAYS: int = 30
    DEFAULT_PAGE_SIZE: int = 100

    @staticmethod
    def _normalize_order_status(raw_status: Any) -> str:
        """Normaliza estados de órdenes Binance en inglés o español a códigos canónicos."""
        if raw_status is None or (isinstance(raw_status, float) and pd.isna(raw_status)):
            return "COMPLETED"
        val = raw_status.value if hasattr(raw_status, "value") else raw_status
        txt = str(val).strip().upper()
        if not txt or txt == "NAN":
            return "COMPLETED"
        if "COMPLET" in txt or "SUCCESS" in txt or "FINISH" in txt:
            return "COMPLETED"
        if "CANCELLED_BY_SYSTEM" in txt or ("CANCEL" in txt and "SISTEM" in txt) or ("CANCEL" in txt and "SYSTEM" in txt):
            return "CANCELLED_BY_SYSTEM"
        if "CANCEL" in txt or "EXPIR" in txt or "FAIL" in txt or "RECHAZ" in txt or "ANULAD" in txt:
            return "CANCELLED"
        if "UNPAID" in txt or "SIN PAGAR" in txt or "NO PAGAD" in txt or "IMPAG" in txt:
            return "UNPAID"
        if txt in ("PENDING", "TRADING", "BUYER_PAYED", "DISTRIBUTING", "IN_APPEAL"):
            return txt
        if "PEND" in txt or "CURSO" in txt or "APEL" in txt or "PAGAD" in txt:
            return "PENDING"
        return txt[:30]

    @staticmethod
    def _is_cancelled_status(status_str: str) -> bool:
        up = (status_str or "").upper()
        return "CANCEL" in up or "EXPIR" in up or up == "UNPAID"

    @staticmethod
    def _parse_optional_numeric_cell(val: Any) -> float | None:
        """Parsea una celda numérica opcional; devuelve None si está vacía y lanza ValueError si es inválida."""
        if val is None or (isinstance(val, float) and pd.isna(val)):
            return None
        if isinstance(val, (int, float)):
            num = float(val)
            if not math.isfinite(num):
                raise ValueError(f"Valor numérico no finito: {val!r}")
            return num
        txt = (
            str(val)
            .strip()
            .replace("Bs.", "")
            .replace("Bs", "")
            .replace("VES", "")
            .replace("USDT", "")
            .replace("$", "")
            .strip()
        )
        if not txt or txt.lower() == "nan":
            return None
        if "," in txt and "." in txt:
            if txt.rfind(",") > txt.rfind("."):
                txt = txt.replace(".", "").replace(",", ".")
            else:
                txt = txt.replace(",", "")
        elif "," in txt:
            txt = txt.replace(",", ".")
        num = float(txt)
        if not math.isfinite(num):
            raise ValueError(f"Valor numérico no finito: {val!r}")
        return num

    @classmethod
    def _parse_numeric_cell(cls, val: Any, default: float = 0.0) -> float:
        """Convierte celdas numéricas de CSV/Excel tolerando comas decimales, separadores de miles y símbolos."""
        try:
            parsed = cls._parse_optional_numeric_cell(val)
            return default if parsed is None else parsed
        except ValueError:
            return default

    @staticmethod
    def _resolve_bcv_rate(db: Session | None = None) -> float:
        """Obtiene la tasa oficial BCV vigente con fallback al último histórico en BD."""
        try:
            from src.reporting.bcv_service import BCVService

            rate = float(BCVService().fetch_current_rate() or 0.0)
            if rate > 0.0:
                return rate
        except (RuntimeError, ValueError, OSError, KeyError, TypeError):
            pass

        if db is not None:
            try:
                from src.data.models import BCVRateHistory

                latest = db.query(BCVRateHistory).order_by(BCVRateHistory.fecha_valor.desc()).first()
                if latest and float(latest.usd_rate or 0.0) > 0.0:
                    return float(latest.usd_rate)
            except SQLAlchemyError:
                pass
        return 0.0

    @staticmethod
    def _map_item_to_order(item: BinanceOrderMatchItem, bcv_rate: float = 0.0) -> Order:
        """Convierte un BinanceOrderMatchItem de la API en la entidad SQLAlchemy Order."""
        created_dt = datetime.fromtimestamp(item.createTime / 1000.0, tz=UTC)
        unit_price = float(item.unitPrice)
        crypto_amount = float(item.amount)
        fiat_amount = float(item.totalPrice)
        fee_crypto = float(item.fee_decimal)
        fee_fiat = round(fee_crypto * unit_price, 2)
        raw_pm = getattr(item, "payMethodName", None)
        payment_method = str(raw_pm).strip()[:50] if raw_pm and str(raw_pm).strip() else None
        norm_status = BinanceHistorySyncer._normalize_order_status(item.orderStatus)

        return Order(
            order_number=str(item.orderNumber),
            trade_type=str(item.tradeType.value),
            asset=str(item.asset),
            fiat=str(item.fiat),
            fiat_amount=fiat_amount,
            crypto_amount=crypto_amount,
            unit_price=unit_price,
            fee_fiat=fee_fiat,
            fee_crypto=fee_crypto,
            bcv_rate=bcv_rate,
            order_status=norm_status,
            counterparty_name=str(item.counterPartNickName or "")[:100],
            payment_method=payment_method,
            created_at=created_dt,
        )

    @staticmethod
    def _to_vet_str(dt: datetime | None) -> str:
        """Convierte un datetime UTC/naive a Hora Legal de Venezuela (VET, UTC-4)."""
        if not dt:
            return ""
        vet_tz = timezone(timedelta(hours=-4))
        aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt
        return aware.astimezone(vet_tz).strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def _safe_spreadsheet_text(raw: Any, max_len: int = 200) -> str:
        """Neutraliza caracteres de control e inyección de fórmulas (=, +, -, @) al exportar CSV/Excel."""
        if raw is None:
            return ""
        text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(raw)).strip()
        if len(text) > 1 and text.startswith(("=", "+", "-", "@")) and not re.match(r"^[-+]\d", text):
            text = "'" + text
        return text[:max_len]

    @staticmethod
    def generate_orders_df(orders: list[Order]) -> pd.DataFrame:
        """Construye un DataFrame normalizado en hora VET (UTC-4) y referencia oficial BCV."""
        rows = []
        for o in orders:
            bcv = float(getattr(o, "bcv_rate", 0.0) or 0.0)
            fiat_amt = float(getattr(o, "fiat_amount", 0.0) or 0.0)
            norm_fiat = str(getattr(o, "fiat", "VES") or "VES").strip().upper() or "VES"
            if norm_fiat == "VES":
                usd_bcv = round(fiat_amt / bcv, 2) if bcv > 0 else 0.0
            elif norm_fiat == "USD":
                usd_bcv = round(fiat_amt, 2)
            else:
                usd_bcv = 0.0
            rows.append(
                {
                    "Número de Orden": BinanceHistorySyncer._safe_spreadsheet_text(o.order_number, max_len=64),
                    "Tipo": o.trade_type,
                    "Estado": o.order_status,
                    "Criptoactivo": o.asset,
                    "Cantidad Cripto": round(float(o.crypto_amount or 0.0), 8),
                    "Moneda Fiat": norm_fiat,
                    "Monto Fiat": round(fiat_amt, 2),
                    "Precio Unitario": round(float(o.unit_price or 0.0), 4),
                    "Comisión Cripto": round(float(o.fee_crypto or 0.0), 8),
                    "Comisión Fiat": round(float(o.fee_fiat or 0.0), 2),
                    "Tasa BCV (VES/USD)": round(bcv, 4) if bcv > 0 else 0.0,
                    "Equivalente USD (BCV)": usd_bcv,
                    "Banco / Método de Pago": BinanceHistorySyncer._safe_spreadsheet_text(
                        getattr(o, "payment_method", None) or "-"
                    ),
                    "Contraparte": BinanceHistorySyncer._safe_spreadsheet_text(o.counterparty_name),
                    "Fecha y Hora (VET)": BinanceHistorySyncer._to_vet_str(cast(datetime | None, o.created_at)),
                    "Fecha y Hora (UTC)": o.created_at.strftime("%Y-%m-%d %H:%M:%S") if o.created_at else "",
                }
            )
        return pd.DataFrame(rows)

    @classmethod
    def generate_orders_csv(cls, orders: list[Order], sep: str = ";") -> bytes:
        """Genera un archivo CSV codificado en UTF-8 con BOM.
        Cuando `sep=';'` (Microsoft Excel es-VE/Latam), utiliza coma decimal (',') para evitar que
        valores con >=3 decimales (ej. Tasa BCV 940.7704) sean interpretados como miles por Excel.
        """
        df = cls.generate_orders_df(orders)
        decimal_sep = "," if sep == ";" else "."
        csv_str = df.to_csv(index=False, sep=sep, decimal=decimal_sep)
        return csv_str.encode("utf-8-sig")

    @classmethod
    def generate_orders_excel(cls, orders: list[Order]) -> bytes:
        """Genera un archivo nativo de Microsoft Excel (.xlsx) con columnas separadas, formatos numéricos y autoajuste."""
        import io

        df = cls.generate_orders_df(orders)
        col_formats = {
            "Número de Orden": "@",
            "Cantidad Cripto": "#,##0.00######",
            "Monto Fiat": "#,##0.00",
            "Precio Unitario": "#,##0.0000",
            "Comisión Cripto": "#,##0.00######",
            "Comisión Fiat": "#,##0.00",
            "Tasa BCV (VES/USD)": "#,##0.0000",
            "Equivalente USD (BCV)": "#,##0.00",
        }
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine="openpyxl") as writer:
            df.to_excel(writer, sheet_name="Órdenes P2P", index=False)
            worksheet = writer.sheets["Órdenes P2P"]
            for col in worksheet.columns:
                header_val = str(col[0].value or "")
                max_len = max(len(str(cell.value or "")) for cell in col)
                col_letter = col[0].column_letter
                worksheet.column_dimensions[col_letter].width = max(max_len + 4, 14)
                fmt = col_formats.get(header_val)
                if fmt:
                    for cell in col[1:]:
                        cell.number_format = fmt

        return output.getvalue()

    @staticmethod
    def _load_existing_orders_map(
        db: Session,
        order_numbers: list[str],
        user_id: int | None,
    ) -> dict[str, Order]:
        """Carga en lote las órdenes ya registradas del operador para evitar consultas N+1."""
        if not order_numbers:
            return {}
        existing_map: dict[str, Order] = {}
        chunk_size = 500
        for idx in range(0, len(order_numbers), chunk_size):
            chunk = order_numbers[idx : idx + chunk_size]
            q = db.query(Order).filter(Order.order_number.in_(chunk))
            if user_id is not None:
                q = q.filter(Order.user_id == user_id)
            for row in q.all():
                existing_map[str(row.order_number)] = row
        return existing_map

    def sync_orders(
        self,
        client: Any,
        db: Session,
        days: int = 30,
        trade_type: str = "ALL",
        page_size: int = 100,
        user_id: int | None = None,
        year: int | None = None,
        month: int | None = None,
        start_date: date | None = None,
        only_completed: bool = False,
        include_exports: bool = True,
        auto_reconcile: bool = True,
    ) -> SyncHistoryResult:
        """Extrae el historial de órdenes desde Binance API en ventanas <= 30 días (más reciente → más antigua),
        respetando el límite real de 6 meses (180 días) de Binance C2C y guardando en lote por ventana.
        """
        now_dt = datetime.now(UTC)
        vet_tz = timezone(timedelta(hours=-4))
        warnings: list[str] = []
        days_clamped = False
        effective_days = max(1, int(days))

        if year is not None and month is not None:
            last_day = calendar.monthrange(year, month)[1]
            start_day = (
                start_date.day
                if (start_date is not None and start_date.year == year and start_date.month == month)
                else 1
            )
            start_vet = datetime(year, month, start_day, 0, 0, 0, tzinfo=vet_tz).astimezone(UTC)
            end_vet = min(
                datetime(year, month, last_day, 23, 59, 59, 999000, tzinfo=vet_tz).astimezone(UTC),
                now_dt,
            )
            total_start_ms = int(start_vet.timestamp() * 1000)
            total_end_ms = max(total_start_ms + 1000, int(end_vet.timestamp() * 1000))
            effective_days = max(1, int((total_end_ms - total_start_ms) // (24 * 60 * 60 * 1000)) + 1)
        else:
            if days > self.MAX_API_HISTORY_DAYS:
                days_clamped = True
                effective_days = self.MAX_API_HISTORY_DAYS
                warnings.append(
                    "La API oficial de Binance P2P solo entrega historial de los últimos 6 meses (180 días). "
                    "Se sincronizaron los últimos 180 días; para historial anterior (hasta 365+ días), "
                    "descárgalo en Binance Web y súbelo con 'Importar (.csv / .xlsx)'."
                )
            else:
                effective_days = max(1, min(int(days), self.MAX_API_HISTORY_DAYS))
            total_end_ms = int(now_dt.timestamp() * 1000)
            total_start_ms = total_end_ms - (effective_days * 24 * 60 * 60 * 1000)

        # Sincronizar deriva de reloj con Binance antes de iniciar ventanas largas
        sync_time_fn = getattr(client, "sync_time", None)
        if callable(sync_time_fn):
            try:
                sync_time_fn()
            except (httpx.HTTPError, RuntimeError, ValueError, OSError):
                pass

        # Generar ventanas consecutivas de máximo 30 días y recorrer de MÁS RECIENTE a MÁS ANTIGUA
        # Así las órdenes recientes se aseguran primero y no se pierden si una ventana vieja excede el límite de Binance.
        window_size_ms = self.MAX_WINDOW_DAYS * 24 * 60 * 60 * 1000
        windows: list[tuple[int, int]] = []
        curr_start = total_start_ms
        while curr_start < total_end_ms:
            curr_end = min(curr_start + window_size_ms, total_end_ms)
            windows.append((curr_start, curr_end))
            curr_start = curr_end
        windows.reverse()

        safe_page_size = max(1, min(int(page_size), 100))
        types_to_fetch = ["BUY", "SELL"] if trade_type.upper() == "ALL" else [trade_type.upper()]

        from src.reporting.bcv_history_service import BCVHistoryService

        bcv_hist = BCVHistoryService(db)
        bcv_hist.seed_historical_rates_if_missing()
        fallback_bcv_rate: float | None = None
        rate_cache: dict[str, float] = {}

        def _rate_for_dt(dt_obj: datetime) -> float:
            nonlocal fallback_bcv_rate
            vet_d = bcv_hist.to_venezuela_time(dt_obj).date()
            k = vet_d.isoformat()
            if k not in rate_cache:
                resolved = bcv_hist.get_rate_for_date(vet_d)
                if resolved > 0:
                    rate_cache[k] = resolved
                else:
                    if fallback_bcv_rate is None:
                        fallback_bcv_rate = self._resolve_bcv_rate(db)
                    rate_cache[k] = fallback_bcv_rate
            return rate_cache[k]

        orders: list[Order] = []
        seen_order_numbers: set[str] = set()
        total_fetched = 0
        inserted_count = 0
        existing_count = 0
        updated_count = 0
        cancelled_skipped = 0
        buy_count = 0
        sell_count = 0
        vol_usdt = 0.0
        vol_fiat = 0.0
        succeeded_windows = 0

        snap_q: Any = db.query(FiscalPeriodSnapshot.period)
        if user_id is not None:
            snap_q = snap_q.filter(FiscalPeriodSnapshot.user_id == user_id)
        sealed_periods: set[str] = {str(r[0]) for r in snap_q.all() if r and r[0]}
        sealed_skipped_periods: set[str] = set()
        pending_key = f"pending_retro_adj:{user_id if user_id is not None else 0}"

        min_split_span_ms = 24 * 60 * 60 * 1000
        pending_windows: list[tuple[int, int]] = list(windows)

        while pending_windows:
            w_start, w_end = pending_windows.pop(0)
            window_items: list[BinanceOrderMatchItem] = []
            try:
                for t_type in types_to_fetch:
                    page = 1
                    while True:
                        resp = client.get_order_history(
                            trade_type=t_type,
                            start_timestamp=w_start,
                            end_timestamp=w_end,
                            page=page,
                            rows=safe_page_size,
                        )
                        items = getattr(resp, "data", []) or []
                        if not items:
                            break

                        for itm in items:
                            o_num = str(
                                getattr(itm, "order_number", None) or getattr(itm, "orderNumber", "") or ""
                            ).strip()
                            if o_num and o_num not in seen_order_numbers:
                                seen_order_numbers.add(o_num)
                                window_items.append(itm)

                        if len(items) < safe_page_size:
                            break
                        page += 1

                succeeded_windows += 1
            except (BinanceAuthError, BinanceWeightExceededError) as e:
                logger.error(f"Error crítico consultando historial de órdenes en Binance: {e}")
                return SyncHistoryResult(
                    success=False,
                    error_message=f"Error consultando Binance API: {e}",
                )
            except (httpx.HTTPError, RuntimeError, ValueError, KeyError, OSError) as e:
                err_low = str(e).lower()
                is_history_limit = any(
                    tok in err_low for tok in ("083009", "6 month", "6 meses", "query time exceeds")
                )
                if is_history_limit:
                    if succeeded_windows == 0:
                        logger.error(f"Error consultando historial de órdenes en Binance: {e}")
                        return SyncHistoryResult(
                            success=False,
                            error_message=f"Error consultando Binance API: {e}",
                        )
                    logger.warning(
                        "Ventana histórica antigua rechazada o interrumpida tras %d ventana(s) exitosa(s): %s",
                        succeeded_windows,
                        e,
                    )
                    warnings.append(
                        "Binance rechazó o interrumpió una ventana histórica antigua; "
                        "se conservaron todas las órdenes más recientes ya descargadas."
                    )
                    break

                if (w_end - w_start) > min_split_span_ms:
                    mid_ms = w_start + (w_end - w_start) // 2
                    if w_start < mid_ms < w_end:
                        logger.info(
                            "Subdividiendo ventana de órdenes tras fallo (%s): [%d..%d] -> 2 mitades",
                            e,
                            w_start,
                            w_end,
                        )
                        pending_windows.insert(0, (w_start, mid_ms))
                        pending_windows.insert(0, (mid_ms, w_end))
                        if not window_items:
                            continue
                else:
                    if succeeded_windows == 0 and not pending_windows and not window_items:
                        logger.error(f"Error consultando historial de órdenes en Binance: {e}")
                        return SyncHistoryResult(
                            success=False,
                            error_message=f"Error consultando Binance API: {e}",
                        )
                    d_from = datetime.fromtimestamp(w_start / 1000.0, tz=UTC).astimezone(vet_tz).date().isoformat()
                    d_to = datetime.fromtimestamp(w_end / 1000.0, tz=UTC).astimezone(vet_tz).date().isoformat()
                    logger.warning("Sub-ventana %s..%s omitida tras error en Binance API: %s", d_from, d_to, e)
                    warnings.append(
                        f"No se pudo completar la sub-ventana API {d_from} → {d_to} ({e}); "
                        "puedes completarla con 'Importar (.csv / .xlsx)'."
                    )
                    if not window_items:
                        continue

            if not window_items:
                continue

            total_fetched += len(window_items)
            window_nums = [
                str(getattr(itm, "order_number", None) or getattr(itm, "orderNumber", "")).strip()
                for itm in window_items
            ]

            try:
                window_changed_periods: set[str] = set()
                existing_map = self._load_existing_orders_map(db, window_nums, user_id)
                for item in window_items:
                    raw_ts = getattr(item, "createTime", None) or getattr(item, "create_time", 0)
                    item_dt = (
                        datetime.fromtimestamp(float(raw_ts) / 1000.0, tz=UTC)
                        if raw_ts
                        else datetime.now(UTC)
                    )
                    ord_vet_dt = bcv_hist.to_venezuela_time(item_dt)
                    ord_period = f"{ord_vet_dt.year:04d}-{ord_vet_dt.month:02d}"
                    order_entity = self._map_item_to_order(item, bcv_rate=_rate_for_dt(item_dt))
                    if user_id is not None:
                        order_entity.user_id = user_id  # type: ignore[assignment]

                    o_num = str(order_entity.order_number)
                    status_str = str(order_entity.order_status).upper()
                    is_completed = status_str == "COMPLETED"
                    existing = existing_map.get(o_num)

                    if ord_period in sealed_periods:
                        sealed_skipped_periods.add(ord_period)
                        continue

                    # Si se pidieron solo completadas, omitir nuevas canceladas/pendientes
                    # pero sí actualizar si una orden previamente PENDING cambió de estado.
                    if only_completed and not is_completed:
                        if self._is_cancelled_status(status_str):
                            cancelled_skipped += 1
                        if existing is not None and str(existing.order_status).upper() != status_str:
                            existing.order_status = status_str  # type: ignore[assignment]
                            updated_count += 1
                            window_changed_periods.add(ord_period)
                        continue

                    orders.append(order_entity)

                    # Solo órdenes COMPLETADAS se computan en conteos y volúmenes reales
                    if is_completed:
                        if order_entity.trade_type == "BUY":
                            buy_count += 1
                        elif order_entity.trade_type == "SELL":
                            sell_count += 1
                        if order_entity.asset.upper() == "USDT":
                            vol_usdt += float(order_entity.crypto_amount)
                        vol_fiat += float(order_entity.fiat_amount)

                    if existing is not None:
                        changed = False
                        if str(existing.order_status).upper() != status_str:
                            existing.order_status = status_str  # type: ignore[assignment]
                            changed = True
                        if not existing.payment_method and order_entity.payment_method:
                            existing.payment_method = order_entity.payment_method  # type: ignore[assignment]
                            changed = True
                        if float(existing.bcv_rate or 0.0) <= 0.0 and float(order_entity.bcv_rate or 0.0) > 0.0:
                            existing.bcv_rate = order_entity.bcv_rate  # type: ignore[assignment]
                            changed = True

                        fields_set = getattr(item, "model_fields_set", None)
                        raw_role_v = str(
                            getattr(getattr(item, "advertisementRole", None), "value", getattr(item, "advertisementRole", None)) or ""
                        ).strip().upper()
                        if fields_set is None:
                            api_fee_present = True
                        elif raw_role_v == "MAKER":
                            api_fee_present = "commission" in fields_set
                        elif raw_role_v == "TAKER":
                            api_fee_present = "takerCommission" in fields_set
                        else:
                            api_fee_present = ("commission" in fields_set) or ("takerCommission" in fields_set)

                        if api_fee_present and (
                            abs(float(existing.fee_crypto or 0.0) - float(order_entity.fee_crypto or 0.0)) > 1e-8
                            or abs(float(existing.fee_fiat or 0.0) - float(order_entity.fee_fiat or 0.0)) > 0.01
                        ):
                            existing.fee_crypto = order_entity.fee_crypto  # type: ignore[assignment]
                            existing.fee_fiat = order_entity.fee_fiat  # type: ignore[assignment]
                            changed = True
                        if changed:
                            updated_count += 1
                            window_changed_periods.add(ord_period)
                        else:
                            existing_count += 1
                    else:
                        db.add(order_entity)
                        existing_map[o_num] = order_entity
                        inserted_count += 1
                        window_changed_periods.add(ord_period)

                if window_changed_periods:
                    p_row = db.query(SystemState).filter(SystemState.key == pending_key).first()
                    existing_p: set[str] = set()
                    if p_row and p_row.value:
                        try:
                            existing_p = {str(x) for x in json.loads(str(p_row.value)) if isinstance(x, str)}
                        except (ValueError, TypeError):
                            existing_p = set()
                    merged_p = sorted(existing_p | window_changed_periods)
                    if p_row is None:
                        db.add(SystemState(key=pending_key, value=json.dumps(merged_p)))
                    else:
                        p_row.value = json.dumps(merged_p)  # type: ignore[assignment]

                db.commit()
            except SQLAlchemyError as e:
                db.rollback()
                logger.error(f"Error persistiendo órdenes de Binance en BD: {e}")
                return SyncHistoryResult(
                    success=False,
                    error_message=f"Error en base de datos: {e}",
                )

        if sealed_skipped_periods:
            warnings.append(
                "Se omitieron órdenes pertenecientes a período(s) contable(s) ya cerrado(s) y sellado(s): "
                + ", ".join(sorted(sealed_skipped_periods))
            )

        # Auto-conciliar comprobantes bancarios huérfanos con las órdenes completadas nuevas/actualizadas
        reconciled_vouchers = 0
        if auto_reconcile and (inserted_count > 0 or updated_count > 0):
            try:
                from src.integrations.receipt_ocr import BankReceiptOCR

                reconciled_vouchers = int(
                    BankReceiptOCR().reconcile_orphan_vouchers(
                        db=db,
                        tolerance_hours=48,
                        user_id=user_id,
                    )
                    or 0
                )
            except (SQLAlchemyError, ValueError, TypeError, KeyError, OSError) as e:
                logger.warning(f"Error al auto-conciliar huérfanos tras sincronizar Binance API: {e}")

        csv_bytes: bytes | None = None
        csv_comma_bytes: bytes | None = None
        excel_bytes: bytes | None = None
        if include_exports:
            csv_bytes = self.generate_orders_csv(orders, sep=";")
            csv_comma_bytes = self.generate_orders_csv(orders, sep=",")
            excel_bytes = self.generate_orders_excel(orders)

        return SyncHistoryResult(
            total_fetched=total_fetched,
            orders_inserted=inserted_count,
            orders_existing=existing_count,
            orders_updated=updated_count,
            cancelled_skipped=cancelled_skipped,
            reconciled_vouchers=reconciled_vouchers,
            buy_orders=buy_count,
            sell_orders=sell_count,
            total_volume_usdt=round(vol_usdt, 2),
            total_volume_fiat=round(vol_fiat, 2),
            effective_days=effective_days,
            days_clamped=days_clamped,
            warnings=warnings,
            orders=orders,
            csv_bytes=csv_bytes,
            csv_comma_bytes=csv_comma_bytes,
            excel_bytes=excel_bytes,
            success=True,
        )

    def import_orders_file(
        self,
        file_bytes: bytes,
        filename: str,
        db: Session,
        user_id: int | None = None,
        only_completed: bool = False,
        max_rows: int | None = None,
    ) -> SyncHistoryResult:
        """Parsea e importa órdenes de Binance P2P desde archivos Excel (.xlsx) o CSV descargados por el usuario.
        Respeta la columna real de estado (jamás marca canceladas como COMPLETED), extrae método de pago y comisiones.
        """
        import io

        orders: list[Order] = []
        inserted_count = 0
        existing_count = 0
        updated_count = 0
        cancelled_skipped = 0
        buy_count = 0
        sell_count = 0
        vol_usdt = 0.0
        vol_fiat = 0.0
        eff_max_rows = max(1, int(max_rows)) if max_rows is not None else None
        warnings: list[str] = []

        try:
            if len(file_bytes) > MAX_ORDERS_UPLOAD_BYTES:
                max_mb = MAX_ORDERS_UPLOAD_BYTES // (1024 * 1024)
                raise ValueError(f"El archivo supera el límite máximo permitido de {max_mb} MB.")

            lower_name = filename.lower()
            if lower_name.endswith(".xlsx"):
                validate_xlsx_zip_safety(file_bytes)
                df = pd.read_excel(
                    io.BytesIO(file_bytes),
                    nrows=eff_max_rows,
                    engine="openpyxl",
                    engine_kwargs={"read_only": True, "data_only": True},
                )
            elif lower_name.endswith(".xls"):
                xls_kind = validate_xls_safety(file_bytes)
                if xls_kind == "XLSX":
                    df = pd.read_excel(
                        io.BytesIO(file_bytes),
                        nrows=eff_max_rows,
                        engine="openpyxl",
                        engine_kwargs={"read_only": True, "data_only": True},
                    )
                elif xls_kind == "HTML":
                    html_rows = parse_html_table_rows(file_bytes, max_rows=eff_max_rows)
                    df = (
                        pd.DataFrame(html_rows[1:], columns=html_rows[0])
                        if len(html_rows) >= 2
                        else pd.DataFrame()
                    )
                else:
                    df = pd.read_excel(io.BytesIO(file_bytes), nrows=eff_max_rows)
            else:
                assert_not_executable_payload(file_bytes)
                try:
                    df = pd.read_csv(io.BytesIO(file_bytes), sep=",", nrows=eff_max_rows)
                    if len(df.columns) <= 1:
                        df = pd.read_csv(io.BytesIO(file_bytes), sep=";", nrows=eff_max_rows)
                except (ValueError, UnicodeDecodeError, OSError):
                    df = pd.read_csv(io.BytesIO(file_bytes), sep=";", nrows=eff_max_rows)

            col_map = {str(c).strip().lower().replace("_", " "): i for i, c in enumerate(df.columns)}
            if eff_max_rows is not None and len(df) >= eff_max_rows:
                warnings.append(
                    f"El archivo alcanzó el límite de {eff_max_rows} filas por carga; "
                    "si contiene más registros, divídelo por trimestre o semestre."
                )

            def _resolve_col_idx(
                *keys: str,
                exclude_tokens: tuple[str, ...] = (),
            ) -> int | None:
                for k in keys:
                    if k in col_map:
                        return col_map[k]
                for k in keys:
                    for c_clean, c_idx in col_map.items():
                        if exclude_tokens and any(tok in c_clean for tok in exclude_tokens):
                            continue
                        if k in c_clean:
                            return c_idx
                return None

            idx_order_num = _resolve_col_idx(
                "order number",
                "order no",
                "número de pedido",
                "numero de pedido",
                "número de orden",
                "numero de orden",
                "nº de orden",
                "orden",
            )
            idx_status = _resolve_col_idx("order status", "status", "estado")
            idx_trade_type = _resolve_col_idx("order type", "trade type", "tipo de orden", "type", "tipo")
            idx_asset = _resolve_col_idx("asset", "crypto", "cripto", "criptomoneda", "activo")
            idx_fiat = _resolve_col_idx("fiat", "moneda fiat", "fiat currency", "tipo de fiat")
            idx_fiat_amt = _resolve_col_idx("total price", "total fiat", "monto fiat", "monto total", "precio total", "total")
            idx_crypto_amt = _resolve_col_idx("quantity", "amount", "cantidad cripto", "cantidad")
            idx_unit_price = _resolve_col_idx("unit price", "precio unitario", "price", "precio")
            idx_maker_fee = _resolve_col_idx("maker fee", "tarifa de creador", "comisión maker", "comision maker")
            idx_taker_fee = _resolve_col_idx("taker fee", "comisión de tomador", "comision de tomador", "comisión taker")
            idx_generic_fee = _resolve_col_idx(
                "comisión cripto",
                "comision cripto",
                "commission",
                "fee",
                exclude_tokens=("maker", "taker", "creador", "tomador", "fiat"),
            )
            idx_role = _resolve_col_idx("advertisementrole", "rol", "role", "tu rol", "your role")
            idx_cp = _resolve_col_idx("counterparty", "contraparte", "counterpart", "usuario")
            idx_pm = _resolve_col_idx("payment method", "método de pago", "metodo de pago", "pay method")
            idx_time = _resolve_col_idx("created time", "create time", "hora de creación", "hora de creacion", "fecha", "fecha/hora", "date")

            def _cell(row_tup: tuple[Any, ...], idx: int | None) -> Any:
                return row_tup[idx] if idx is not None else None

            from src.reporting.bcv_history_service import BCVHistoryService

            bcv_hist = BCVHistoryService(db)
            bcv_hist.seed_historical_rates_if_missing()
            current_bcv_rate = self._resolve_bcv_rate(db)
            rate_cache: dict[str, float] = {}

            snap_q: Any = db.query(FiscalPeriodSnapshot.period)
            if user_id is not None:
                snap_q = snap_q.filter(FiscalPeriodSnapshot.user_id == user_id)
            sealed_periods: set[str] = {str(r[0]) for r in snap_q.all() if r and r[0]}
            sealed_skipped_periods: set[str] = set()

            def _parse_fee_cell(raw_val: Any, col_label: str, ord_lbl: str) -> tuple[bool, bool, float]:
                try:
                    parsed = self._parse_optional_numeric_cell(raw_val)
                except ValueError:
                    warnings.append(
                        f"Fila CSV/Excel orden '{ord_lbl}': comisión {col_label} inválida "
                        f"({raw_val!r}); se conserva comisión previa."
                    )
                    return False, False, 0.0
                if parsed is None:
                    return False, True, 0.0
                if parsed < 0.0:
                    warnings.append(
                        f"Fila CSV/Excel orden '{ord_lbl}': comisión {col_label} negativa "
                        f"({raw_val!r}); se conserva comisión previa."
                    )
                    return False, False, 0.0
                return True, True, parsed

            parsed_items: list[tuple[Order, bool, str]] = []
            parsed_nums: list[str] = []

            for row_idx, row in enumerate(df.itertuples(index=False, name=None)):
                if row_idx > 0 and (row_idx % 2000) == 0:
                    time.sleep(0)
                order_num = _cell(row, idx_order_num)
                if not order_num or pd.isna(order_num):
                    continue

                order_num = str(order_num).strip()
                if not order_num or "no hay datos" in order_num.lower():
                    continue

                raw_status = _cell(row, idx_status)
                norm_status = self._normalize_order_status(raw_status)

                if only_completed and norm_status != "COMPLETED":
                    if self._is_cancelled_status(norm_status):
                        cancelled_skipped += 1
                    continue

                t_type_raw = str(_cell(row, idx_trade_type) or "BUY").upper()
                trade_type = "SELL" if "SELL" in t_type_raw or "VENTA" in t_type_raw else "BUY"

                asset = str(_cell(row, idx_asset) or "USDT").strip().upper()
                fiat = str(_cell(row, idx_fiat) or "VES").strip().upper()

                fiat_amt = self._parse_numeric_cell(_cell(row, idx_fiat_amt), 0.0)
                crypto_amt = self._parse_numeric_cell(_cell(row, idx_crypto_amt), 0.0)
                unit_price = self._parse_numeric_cell(_cell(row, idx_unit_price), 0.0)
                if unit_price <= 0.0 and crypto_amt > 0.0:
                    unit_price = fiat_amt / crypto_amt
                if crypto_amt <= 0.0 and unit_price > 0.0:
                    crypto_amt = fiat_amt / unit_price

                raw_maker_fee = _cell(row, idx_maker_fee)
                raw_taker_fee = _cell(row, idx_taker_fee)
                raw_generic_fee = _cell(row, idx_generic_fee)

                has_maker, valid_maker, maker_fee = _parse_fee_cell(raw_maker_fee, "maker", order_num)
                has_taker, valid_taker, taker_fee = _parse_fee_cell(raw_taker_fee, "taker", order_num)
                has_generic, valid_generic, generic_fee = _parse_fee_cell(raw_generic_fee, "genérica", order_num)

                raw_role = _cell(row, idx_role)
                role_str = "" if (raw_role is None or pd.isna(raw_role)) else str(raw_role).strip().upper()
                if "MAKER" in role_str or "CREADOR" in role_str:
                    fee_ok = valid_maker and (has_maker or valid_generic)
                    has_fee_data = fee_ok and (has_maker or has_generic)
                    selected_fee = (
                        maker_fee
                        if (has_maker and (maker_fee > 0.0 or not has_generic))
                        else generic_fee
                    )
                elif "TAKER" in role_str or "TOMADOR" in role_str:
                    fee_ok = valid_taker and (has_taker or valid_generic)
                    has_fee_data = fee_ok and (has_taker or has_generic)
                    selected_fee = taker_fee if has_taker else generic_fee
                else:
                    fee_ok = valid_maker and valid_taker and valid_generic
                    has_fee_data = fee_ok and (has_maker or has_taker or has_generic)
                    selected_fee = (maker_fee + taker_fee) if (has_maker or has_taker) else generic_fee

                fee_crypto = (
                    float(Decimal(str(selected_fee)).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_EVEN))
                    if has_fee_data and selected_fee > 0.0
                    else 0.0
                )
                fee_fiat = (
                    float(
                        (Decimal(str(fee_crypto)) * Decimal(str(unit_price))).quantize(
                            Decimal("0.01"),
                            rounding=ROUND_HALF_EVEN,
                        )
                    )
                    if fee_crypto > 0.0 and unit_price > 0.0
                    else 0.0
                )

                raw_cp = _cell(row, idx_cp)
                counterparty = "" if (raw_cp is None or pd.isna(raw_cp)) else str(raw_cp).strip()[:100]

                raw_pm = _cell(row, idx_pm)
                payment_method = (
                    None
                    if (raw_pm is None or pd.isna(raw_pm) or not str(raw_pm).strip())
                    else str(raw_pm).strip()[:50]
                )

                time_val = _cell(row, idx_time)
                try:
                    if isinstance(time_val, datetime):
                        created_dt = time_val
                    else:
                        t_str = str(time_val).strip()
                        try:
                            created_dt = datetime.fromisoformat(t_str)
                        except ValueError:
                            created_dt = pd.to_datetime(t_str).to_pydatetime()
                    if created_dt.tzinfo is None:
                        created_dt = created_dt.replace(tzinfo=UTC)
                except (ValueError, TypeError, OverflowError):
                    created_dt = datetime.now(UTC)

                vet_day = bcv_hist.to_venezuela_time(created_dt).date()
                ord_period = f"{vet_day.year:04d}-{vet_day.month:02d}"
                day_key = vet_day.isoformat()
                if day_key not in rate_cache:
                    resolved_r = bcv_hist.get_rate_for_date(vet_day)
                    rate_cache[day_key] = resolved_r if resolved_r > 0 else current_bcv_rate

                order_entity = Order(
                    user_id=user_id,
                    order_number=order_num,
                    trade_type=trade_type,
                    asset=asset,
                    fiat=fiat,
                    fiat_amount=fiat_amt,
                    crypto_amount=crypto_amt,
                    unit_price=unit_price,
                    fee_fiat=fee_fiat,
                    fee_crypto=fee_crypto,
                    bcv_rate=rate_cache[day_key],
                    order_status=norm_status,
                    counterparty_name=counterparty,
                    payment_method=payment_method,
                    created_at=created_dt,
                )
                parsed_items.append((order_entity, has_fee_data, ord_period))
                parsed_nums.append(order_num)

            existing_map = self._load_existing_orders_map(db, parsed_nums, user_id)
            for order_entity, has_fee_data, ord_period in parsed_items:
                if ord_period in sealed_periods:
                    sealed_skipped_periods.add(ord_period)
                    continue

                o_num = str(order_entity.order_number)
                status_str = str(order_entity.order_status).upper()
                orders.append(order_entity)

                if status_str == "COMPLETED":
                    if order_entity.trade_type == "BUY":
                        buy_count += 1
                    else:
                        sell_count += 1
                    if order_entity.asset == "USDT":
                        vol_usdt += float(order_entity.crypto_amount)
                    vol_fiat += float(order_entity.fiat_amount)

                existing = existing_map.get(o_num)
                if existing is not None:
                    changed = False
                    if str(existing.order_status).upper() != status_str:
                        existing.order_status = status_str  # type: ignore[assignment]
                        changed = True
                    if not existing.payment_method and order_entity.payment_method:
                        existing.payment_method = order_entity.payment_method  # type: ignore[assignment]
                        changed = True
                    if float(existing.bcv_rate or 0.0) <= 0.0 and float(order_entity.bcv_rate or 0.0) > 0.0:
                        existing.bcv_rate = order_entity.bcv_rate  # type: ignore[assignment]
                        changed = True
                    if has_fee_data and (
                        abs(float(existing.fee_crypto or 0.0) - float(order_entity.fee_crypto or 0.0)) > 1e-8
                        or abs(float(existing.fee_fiat or 0.0) - float(order_entity.fee_fiat or 0.0)) > 0.01
                    ):
                        existing.fee_crypto = order_entity.fee_crypto  # type: ignore[assignment]
                        existing.fee_fiat = order_entity.fee_fiat  # type: ignore[assignment]
                        changed = True
                    if changed:
                        updated_count += 1
                    else:
                        existing_count += 1
                else:
                    db.add(order_entity)
                    existing_map[o_num] = order_entity
                    inserted_count += 1
                    if (inserted_count % 2000) == 0:
                        db.flush()
                        time.sleep(0)

            db.commit()

            if sealed_skipped_periods:
                warnings.append(
                    "Se omitieron órdenes pertenecientes a período(s) contable(s) ya cerrado(s) y sellado(s): "
                    + ", ".join(sorted(sealed_skipped_periods))
                )

            # Auto-conciliar huérfanos con estas nuevas órdenes
            reconciled_vouchers = 0
            try:
                from src.integrations.receipt_ocr import BankReceiptOCR

                reconciled_vouchers = int(
                    BankReceiptOCR().reconcile_orphan_vouchers(
                        db=db,
                        tolerance_hours=48,
                        user_id=user_id,
                    )
                    or 0
                )
            except (SQLAlchemyError, ValueError, TypeError, KeyError, OSError) as e:
                logger.warning(f"Error al auto-conciliar huérfanos tras importar archivo: {e}")

            return SyncHistoryResult(
                total_fetched=len(orders) + cancelled_skipped,
                orders_inserted=inserted_count,
                orders_existing=existing_count,
                orders_updated=updated_count,
                cancelled_skipped=cancelled_skipped,
                reconciled_vouchers=reconciled_vouchers,
                buy_orders=buy_count,
                sell_orders=sell_count,
                total_volume_usdt=round(vol_usdt, 2),
                total_volume_fiat=round(vol_fiat, 2),
                warnings=warnings,
                orders=orders,
                success=True,
            )

        except (SQLAlchemyError, ValueError, TypeError, KeyError, OSError, UnicodeDecodeError) as err:
            db.rollback()
            logger.error(f"Error importando archivo de órdenes de Binance: {err}")
            return SyncHistoryResult(
                success=False,
                error_message=f"No se pudo procesar el archivo: {err}",
            )


def enrich_orders_payment_methods_on_demand(
    db: Session,
    user_id: int | None,
    order_numbers: list[str],
    *,
    client: BinanceP2PClient | None = None,
    max_lookups: int = 25,
) -> int:
    """Recupera el método de pago/banco vía getUserOrderDetail solo para órdenes ambiguas sin banco (acotado por weight)."""
    clean_nums = list(dict.fromkeys(str(n).strip() for n in order_numbers if str(n or "").strip()))
    if not clean_nums or max_lookups <= 0:
        return 0

    q = db.query(Order).filter(
        Order.order_number.in_(clean_nums),
        Order.order_status == "COMPLETED",
    )
    if user_id is not None:
        q = q.filter(Order.user_id == user_id)
    target_orders = [
        o for o in q.all() if not str(getattr(o, "payment_method", "") or "").strip()
    ][:max_lookups]
    if not target_orders:
        return 0

    owned_client = False
    eff_client = client
    if eff_client is None:
        try:
            from config.settings import Settings
            from src.security.api_key_manager import ApiKeyManager

            settings = Settings()
            if not settings.MASTER_ENCRYPTION_KEY:
                return 0
            bind = db.get_bind()
            secret_sf = (
                sessionmaker(bind=bind, autocommit=False, autoflush=False)
                if bind is not None
                else (lambda: db)
            )
            km = ApiKeyManager(master_key=settings.MASTER_ENCRYPTION_KEY, db_session_factory=secret_sf)
            key_name = f"user_{user_id}:binance_api_key" if user_id is not None else "binance_api_key"
            priv_name = f"user_{user_id}:binance_private_key" if user_id is not None else "binance_private_key"
            api_key = km.get_secret(key_name) or ""
            priv_pem = km.get_secret(priv_name) or ""
            if not api_key or not priv_pem:
                return 0
            eff_client = BinanceP2PClient(api_key=api_key, private_key_pem=priv_pem)
            eff_client.sync_time()
            owned_client = True
        except Exception as exc:  # noqa: BLE001
            logger.debug("Enriquecimiento payment_method omitido (sin credenciales o init): %s", exc)
            return 0

    updated = 0
    try:
        for ord_item in target_orders:
            try:
                if int(getattr(eff_client, "last_used_weight", 0) or 0) >= 4800:
                    break
                detail = eff_client.get_user_order_detail(str(ord_item.order_number))
                pm = BinanceP2PClient.extract_payment_method_from_order_detail(detail)
                if pm:
                    cast(Any, ord_item).payment_method = pm[:50]
                    updated += 1
            except Exception as exc:  # noqa: BLE001
                logger.debug("getUserOrderDetail omitido para %s: %s", ord_item.order_number, exc)
                continue
        if updated > 0:
            db.commit()
    finally:
        if owned_client and eff_client is not None:
            eff_client.close()
    return updated



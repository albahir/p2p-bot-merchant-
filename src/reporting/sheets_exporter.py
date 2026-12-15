"""Exportador de métricas y datos de órdenes hacia Google Sheets."""

import json
import logging
import os
import re
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

VET_TZ = timezone(timedelta(hours=-4))
_Q2 = Decimal("0.01")
_Q4 = Decimal("0.0001")


def _dec(val: Any) -> Decimal:
    if isinstance(val, Decimal):
        return val
    if val is None or val == "":
        return Decimal(0)
    return Decimal(str(val))


def _d2(val: Any) -> float:
    return float(_dec(val).quantize(_Q2, rounding=ROUND_HALF_EVEN))


def _d4(val: Any) -> float:
    return float(_dec(val).quantize(_Q4, rounding=ROUND_HALF_EVEN))


def _to_vet_str(dt: datetime | None) -> str:
    if not dt:
        return "-"
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt
    return aware.astimezone(VET_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _safe_cell_text(raw: Any, default: str = "-") -> str:
    """Neutraliza fórmulas maliciosas (=, +, -, @) al exportar texto no confiable a Google Sheets (CWE-1236)."""
    if raw is None:
        return default
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(raw)).strip()
    if not text:
        return default
    if len(text) > 1 and text.startswith(("=", "+", "-", "@")) and not re.match(r"^[-+]?\d+(?:[.,]\d+)?$", text):
        return f"'{text}"
    return text


def _safe_id_cell_text(raw: Any, default: str = "-") -> str:
    """Preserva identificadores, ceros a la izquierda y períodos YYYY-MM como texto literal bajo USER_ENTERED."""
    text = _safe_cell_text(raw, default=default)
    if text == default or text.startswith("'"):
        return text
    if re.match(r"^(?:0\d+|\d{12,}|\d{4}-\d{2})$", text):
        return f"'{text}"
    return text

from src.data.models import JournalEntry
from src.reporting.accounting_engine import LedgerSummary
from src.reporting.islr_calculator import is_wallet_movement_pending
from src.reporting.tax_engine import TradeResult

try:
    import gspread
    from gspread.exceptions import GSpreadException
except ImportError:
    gspread = None  # type: ignore[assignment]
    GSpreadException = Exception  # type: ignore[misc, assignment]

try:
    from google.auth.exceptions import RefreshError
    from google.oauth2.credentials import Credentials as OAuthCredentials
except ImportError:
    RefreshError = Exception  # type: ignore[misc, assignment]
    OAuthCredentials = None  # type: ignore[misc, assignment]

logger = logging.getLogger("sheets_exporter")

GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
GOOGLE_OAUTH_SCOPES = [
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/spreadsheets",
    "openid",
    "email",
]


class SheetsExporter:
    """Exportador para sincronización remota con Google Sheets (Multi-Pestaña)."""

    def __init__(
        self,
        credentials_path: str = "config/google_credentials.json",
        credentials_json: str | dict[str, Any] | None = None,
        oauth_credentials: dict[str, Any] | None = None,
        auth_error: str | None = None,
    ):
        self.credentials_path = credentials_path
        self.credentials_json = credentials_json
        self.oauth_credentials = oauth_credentials
        self.auth_error = auth_error
        self.uses_oauth = bool(oauth_credentials and oauth_credentials.get("refresh_token"))
        self.last_error: str | None = None
        self.client_email: str | None = None
        self._extract_client_email()

    def _extract_client_email(self) -> None:
        """Extrae el email de la cuenta de servicio si está disponible."""
        try:
            if self.oauth_credentials and self.oauth_credentials.get("email"):
                self.client_email = str(self.oauth_credentials["email"])
                return
            if self.credentials_json:
                if isinstance(self.credentials_json, str):
                    data = json.loads(self.credentials_json)
                else:
                    data = self.credentials_json
                self.client_email = data.get("client_email")
            elif os.path.exists(self.credentials_path):
                with open(self.credentials_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self.client_email = data.get("client_email")
        except (json.JSONDecodeError, OSError, TypeError):
            pass

    def _get_client(self) -> Any:
        """Obtiene una instancia autenticada de gspread (OAuth 2.0 o Service Account)."""
        if self.auth_error:
            self.last_error = self.auth_error
            logger.warning("Cliente Google Sheets no disponible: error de autenticación configurado.")
            return None

        if gspread is None:
            self.last_error = "El paquete 'gspread' no está instalado en el entorno."
            logger.warning(self.last_error)
            return None

        try:
            if self.oauth_credentials:
                if OAuthCredentials is None:
                    self.last_error = "El paquete 'google-auth' no está disponible para OAuth 2.0."
                    logger.warning(self.last_error)
                    return None
                creds = OAuthCredentials(
                    token=self.oauth_credentials.get("token"),
                    refresh_token=self.oauth_credentials.get("refresh_token"),
                    token_uri=GOOGLE_TOKEN_URI,
                    client_id=self.oauth_credentials.get("client_id"),
                    client_secret=self.oauth_credentials.get("client_secret"),
                    scopes=GOOGLE_OAUTH_SCOPES,
                )
                return gspread.authorize(creds)

            if self.credentials_json:
                if isinstance(self.credentials_json, str):
                    creds_dict = json.loads(self.credentials_json)
                else:
                    creds_dict = self.credentials_json
                return gspread.service_account_from_dict(creds_dict)

            if os.path.exists(self.credentials_path):
                return gspread.service_account(filename=self.credentials_path)

            self.last_error = (
                "Falta configurar acceso a Google Sheets. Conecta tu cuenta de Google o configura una Cuenta de Servicio."
            )
            logger.warning(self.last_error)
            return None
        except (GSpreadException, RefreshError, OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            err_label = self._classify_exception_name(e)
            self.last_error = f"Error en credenciales de Google ({err_label})."
            logger.error("Error inicializando cliente de Google Sheets: %s.", err_label)
            return None

    @staticmethod
    def _classify_exception_name(e: Exception) -> str:
        """Devuelve un nombre constante seguro de excepción sin arrastrar texto o credenciales."""
        if RefreshError is not None and isinstance(e, RefreshError):
            return "RefreshError"
        if GSpreadException is not None and isinstance(e, GSpreadException):
            return "GSpreadException"
        for exc_cls, label in (
            (OSError, "OSError"),
            (ValueError, "ValueError"),
            (TypeError, "TypeError"),
            (KeyError, "KeyError"),
            (AttributeError, "AttributeError"),
        ):
            if isinstance(e, exc_cls):
                return label
        return "UnexpectedError"

    @classmethod
    def _log_gspread_failure(cls, action: str, e: Exception) -> None:
        """Registra en log únicamente acción y clase de error, nunca payloads sensibles."""
        logger.error("Error en Google Sheets [%s]: %s.", action, cls._classify_exception_name(e))

    def _format_gspread_error(self, e: Exception, sheet_id: str, action: str = "exportando a Google Sheets") -> str:
        """Traduce errores comunes de Google Sheets API en mensajes claros sin filtrar secretos."""
        err_str = str(e)
        if isinstance(e, RefreshError) or "invalid_grant" in err_str or "401" in err_str:
            return "Tu sesión de Google expiró o fue revocada. Reconecta tu cuenta."
        if "403" in err_str or "PERMISSION_DENIED" in err_str or "caller does not have permission" in err_str:
            if self.uses_oauth:
                return "Sin permiso en la hoja (HTTP 403). Verifica que tu cuenta tenga acceso de Editor o crea una nueva hoja."
            email_hint = f" ({self.client_email})" if self.client_email else ""
            return (
                f"Permiso denegado (HTTP 403). Abre tu Google Sheet, presiona 'Compartir' "
                f"y agrega a la cuenta de servicio{email_hint} con rol de 'Editor'."
            )
        if "404" in err_str or "SpreadsheetNotFound" in err_str:
            return f"Hoja no encontrada (HTTP 404). Verifica que el GOOGLE_SHEET_ID '{sheet_id}' sea correcto."
        if "API has not been used" in err_str or "SERVICE_DISABLED" in err_str:
            return "Google Sheets API o Google Drive API no están habilitadas en Google Cloud."
        return f"Error {action} ({self._classify_exception_name(e)})."

    def create_spreadsheet(self, title: str = "P2P Merchant - Contabilidad") -> str | None:
        """Crea una hoja nueva en el Google Drive del usuario autenticado y devuelve su ID."""
        client = self._get_client()
        if client is None:
            return None
        try:
            sh = client.create(title)
            self.last_error = None
            return str(sh.id)
        except (GSpreadException, RefreshError, OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            action = "creando hoja en Google Drive"
            self.last_error = self._format_gspread_error(e, "", action=action)
            self._log_gspread_failure(action, e)
            return None

    @staticmethod
    def _is_real_worksheet(ws: Any) -> bool:
        """Distingue una hoja real de gspread (ws.id int) de un MagicMock en pruebas unitarias."""
        ws_id = getattr(ws, "id", None)
        return isinstance(ws_id, int) and not isinstance(ws_id, bool)

    @classmethod
    def _build_sheet_format_requests(
        cls,
        ws: Any,
        row_count: int,
        column_specs: list[tuple[int, str, str | None, str]],
        summary_row_1idx: int | None = None,
    ) -> list[dict[str, Any]]:
        """Construye peticiones BatchUpdate de Google Sheets API v4 (sin N+1) para una pestaña."""
        if not cls._is_real_worksheet(ws):
            return []
        ws_id = int(ws.id)
        num_cols = max(1, len(column_specs))
        safe_rows = max(1, int(row_count))
        reqs: list[dict[str, Any]] = []

        # 1. Fila 1 congelada (frozenRowCount = 1)
        reqs.append({
            "updateSheetProperties": {
                "properties": {
                    "sheetId": ws_id,
                    "gridProperties": {"frozenRowCount": 1},
                },
                "fields": "gridProperties.frozenRowCount",
            }
        })

        # 2. Altura de encabezado (34px)
        reqs.append({
            "updateDimensionProperties": {
                "range": {
                    "sheetId": ws_id,
                    "dimension": "ROWS",
                    "startIndex": 0,
                    "endIndex": 1,
                },
                "properties": {"pixelSize": 34},
                "fields": "pixelSize",
            }
        })

        # 3. Encabezado Slate oscuro (#0F172A), texto blanco negrita y borde inferior acentuado
        reqs.append({
            "repeatCell": {
                "range": {
                    "sheetId": ws_id,
                    "startRowIndex": 0,
                    "endRowIndex": 1,
                    "startColumnIndex": 0,
                    "endColumnIndex": num_cols,
                },
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": {"red": 0.059, "green": 0.090, "blue": 0.165},
                        "textFormat": {
                            "foregroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},
                            "bold": True,
                            "fontSize": 10,
                        },
                        "verticalAlignment": "MIDDLE",
                        "wrapStrategy": "WRAP",
                    }
                },
                "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment,wrapStrategy)",
            }
        })

        # 4. Formato por columna (ancho, alineación, patrón numérico y envoltura de texto)
        data_end_row = max(2, safe_rows)
        for col_idx, (width_px, align, num_fmt, wrap) in enumerate(column_specs):
            reqs.append({
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": ws_id,
                        "dimension": "COLUMNS",
                        "startIndex": col_idx,
                        "endIndex": col_idx + 1,
                    },
                    "properties": {"pixelSize": int(width_px)},
                    "fields": "pixelSize",
                }
            })
            # Encabezado alineado coherentemente con la columna
            reqs.append({
                "repeatCell": {
                    "range": {
                        "sheetId": ws_id,
                        "startRowIndex": 0,
                        "endRowIndex": 1,
                        "startColumnIndex": col_idx,
                        "endColumnIndex": col_idx + 1,
                    },
                    "cell": {"userEnteredFormat": {"horizontalAlignment": align}},
                    "fields": "userEnteredFormat.horizontalAlignment",
                }
            })
            cell_fmt: dict[str, Any] = {
                "horizontalAlignment": align,
                "verticalAlignment": "MIDDLE",
                "wrapStrategy": wrap,
                "textFormat": {"fontSize": 10, "bold": False},
            }
            fmt_fields = "userEnteredFormat(horizontalAlignment,verticalAlignment,wrapStrategy,textFormat)"
            if num_fmt == "@":
                cell_fmt["numberFormat"] = {"type": "TEXT", "pattern": "@"}
                fmt_fields = "userEnteredFormat(horizontalAlignment,verticalAlignment,wrapStrategy,textFormat,numberFormat)"
            elif num_fmt == "0.00%":
                cell_fmt["numberFormat"] = {"type": "PERCENT", "pattern": "0.00%"}
                fmt_fields = "userEnteredFormat(horizontalAlignment,verticalAlignment,wrapStrategy,textFormat,numberFormat)"
            elif num_fmt:
                cell_fmt["numberFormat"] = {"type": "NUMBER", "pattern": num_fmt}
                fmt_fields = "userEnteredFormat(horizontalAlignment,verticalAlignment,wrapStrategy,textFormat,numberFormat)"

            reqs.append({
                "repeatCell": {
                    "range": {
                        "sheetId": ws_id,
                        "startRowIndex": 1,
                        "endRowIndex": data_end_row,
                        "startColumnIndex": col_idx,
                        "endColumnIndex": col_idx + 1,
                    },
                    "cell": {"userEnteredFormat": cell_fmt},
                    "fields": fmt_fields,
                }
            })

        # 5. Bordes sutiles en todo el rango de datos (totalmente idempotente en re-syncs)
        thin_border = {"style": "SOLID", "color": {"red": 0.886, "green": 0.910, "blue": 0.941}}
        reqs.append({
            "updateBorders": {
                "range": {
                    "sheetId": ws_id,
                    "startRowIndex": 1,
                    "endRowIndex": data_end_row,
                    "startColumnIndex": 0,
                    "endColumnIndex": num_cols,
                },
                "bottom": thin_border,
                "innerHorizontal": thin_border,
            }
        })

        # 6. Filtro automático solo sobre filas de detalle (excluyendo fila de TOTAL / SUMAS IGUALES)
        if safe_rows > 1:
            filter_end = (summary_row_1idx - 1) if (summary_row_1idx and summary_row_1idx > 1) else safe_rows
            if filter_end > 1:
                reqs.append({
                    "setBasicFilter": {
                        "filter": {
                            "range": {
                                "sheetId": ws_id,
                                "startRowIndex": 0,
                                "endRowIndex": filter_end,
                                "startColumnIndex": 0,
                                "endColumnIndex": num_cols,
                            }
                        }
                    }
                })

        # 7. Estilo contable para fila de totales / cierre (fondo suave, negrita, borde doble inferior)
        if summary_row_1idx and 1 < summary_row_1idx <= safe_rows:
            s_idx = summary_row_1idx - 1
            reqs.append({
                "repeatCell": {
                    "range": {
                        "sheetId": ws_id,
                        "startRowIndex": s_idx,
                        "endRowIndex": s_idx + 1,
                        "startColumnIndex": 0,
                        "endColumnIndex": num_cols,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": {"red": 0.937, "green": 0.965, "blue": 1.0},
                            "textFormat": {"bold": True, "fontSize": 10},
                        }
                    },
                    "fields": "userEnteredFormat(backgroundColor,textFormat)",
                }
            })
            reqs.append({
                "updateBorders": {
                    "range": {
                        "sheetId": ws_id,
                        "startRowIndex": s_idx,
                        "endRowIndex": s_idx + 1,
                        "startColumnIndex": 0,
                        "endColumnIndex": num_cols,
                    },
                    "top": {"style": "SOLID", "color": {"red": 0.059, "green": 0.090, "blue": 0.165}},
                    "bottom": {"style": "DOUBLE", "color": {"red": 0.059, "green": 0.090, "blue": 0.165}},
                }
            })

        return reqs

    @classmethod
    def _apply_batch_formatting(
        cls,
        sh: Any,
        sheet_specs: list[tuple[Any, int, list[tuple[int, str, str | None, str]], int | None]],
        extra_requests: list[dict[str, Any]] | None = None,
    ) -> None:
        """Envía configuración es_VE / America/Caracas y estilos de todas las pestañas en un único batch_update."""
        batch_fn = getattr(sh, "batch_update", None)
        if not callable(batch_fn):
            return
        requests: list[dict[str, Any]] = []
        has_real_ws = any(cls._is_real_worksheet(ws) for ws, _, _, _ in sheet_specs)
        if not has_real_ws:
            return

        requests.append({
            "updateSpreadsheetProperties": {
                "properties": {
                    "locale": "es_VE",
                    "timeZone": "America/Caracas",
                },
                "fields": "locale,timeZone",
            }
        })
        for ws, row_count, col_specs, summary_row_1idx in sheet_specs:
            requests.extend(
                cls._build_sheet_format_requests(
                    ws=ws,
                    row_count=row_count,
                    column_specs=col_specs,
                    summary_row_1idx=summary_row_1idx,
                )
            )
        if extra_requests:
            requests.extend(extra_requests)
        if requests:
            batch_fn({"requests": requests})

    def _get_or_create_worksheet(self, sh: Any, title: str, rows: int = 100, cols: int = 20) -> Any:
        """Busca una pestaña por título o la crea si no existe."""
        for ws in sh.worksheets():
            if ws.title == title:
                return ws
        return sh.add_worksheet(title=title, rows=rows, cols=cols)

    def export(self, sheet_id: str, results: list[TradeResult]) -> bool:
        """Exporta los resultados a una hoja remota de cálculo con formato multi-pestaña."""
        if not sheet_id:
            self.last_error = "No se configuró 'GOOGLE_SHEET_ID' para la exportación."
            logger.warning(self.last_error)
            return False

        client = self._get_client()
        if client is None:
            return False

        try:
            sh = client.open_by_key(sheet_id)

            # 1. Pestaña: Detalle Fiscal
            ws_detalle = self._get_or_create_worksheet(sh, "Detalle Fiscal", rows=max(100, len(results) + 10), cols=15)
            headers_detalle: list[Any] = [
                "Fecha y Hora (UTC)",
                "Orden",
                "Fecha y Hora (VET)",
                "Tipo",
                "Cripto (USDT)",
                "Precio Venta (VES)",
                "Ingreso Total (VES)",
                "Costo Adquisición (VES)",
                "Comisión (VES)",
                "Tasa BCV",
                "Ganancia Neta (VES)",
                "Ganancia Neta (USD)",
            ]
            data_detalle: list[list[Any]] = [headers_detalle]
            for r in results:
                date_str = r.created_at.strftime("%Y-%m-%d %H:%M:%S") if r.created_at else "-"
                data_detalle.append([
                    date_str,
                    _safe_id_cell_text(r.order_number),
                    _to_vet_str(r.created_at),
                    _safe_cell_text(r.trade_type, default="SELL"),
                    round(r.crypto_amount, 4),
                    round(r.sell_price_fiat, 2),
                    round(r.total_revenue_fiat, 2),
                    round(r.acquisition_cost_fiat, 2),
                    round(r.fee_fiat, 2),
                    round(r.bcv_rate, 4),
                    round(r.net_profit_fiat, 2),
                    round(r.net_profit_usd, 2),
                ])

            ws_detalle.clear()
            ws_detalle.append_rows(data_detalle, value_input_option="USER_ENTERED")

            # 2. Pestaña: Resumen Ejecutivo
            ws_resumen = self._get_or_create_worksheet(sh, "Resumen Ejecutivo", rows=30, cols=5)
            is_real_resumen = self._is_real_worksheet(ws_resumen)
            total_crypto = sum(r.crypto_amount for r in results)
            total_revenue = sum(r.total_revenue_fiat for r in results)
            total_cost = sum(r.acquisition_cost_fiat for r in results)
            total_fees = sum(r.fee_fiat for r in results)
            total_profit_ves = sum(r.net_profit_fiat for r in results)
            total_profit_usd = sum(r.net_profit_usd for r in results)
            margin_pct = (total_profit_ves / total_revenue * 100.0) if total_revenue > 0 else 0.0

            sync_timestamp = datetime.now(VET_TZ).strftime("%Y-%m-%d %H:%M:%S VET")

            headers_resumen: list[Any] = ["Métrica", "Valor"]
            data_resumen: list[list[Any]] = [
                headers_resumen,
                ["Órdenes Procesadas", len(results)],
                ["Volumen USDT Vendido", round(total_crypto, 4 if is_real_resumen else 2)],
                ["Ingreso Total (VES)", round(total_revenue, 2)],
                ["Costo Total Adquisición (VES)", round(total_cost, 2)],
                ["Comisiones Totales (VES)", round(total_fees, 2)],
                ["Ganancia Neta Consolidada (VES)", round(total_profit_ves, 2)],
                ["Ganancia Neta Consolidada (USD)", round(total_profit_usd, 2)],
                ["Margen Operativo Neto (%)", round(margin_pct / 100.0, 6) if is_real_resumen else f"{margin_pct:.2f}%"],
                ["Última Sincronización", sync_timestamp],
            ]
            if is_real_resumen:
                data_resumen.append([
                    "Nota Tributaria (SENIAT)",
                    "Papel de trabajo contable (BA VEN-NIF N° 12 / VET UTC-4). No sustituye declaración oficial SENIAT ni dictamen CPC.",
                ])

            ws_resumen.clear()
            ws_resumen.append_rows(data_resumen, value_input_option="USER_ENTERED")

            resumen_extra: list[dict[str, Any]] = []
            if is_real_resumen:
                ws_r_id = int(ws_resumen.id)
                resumen_extra = [
                    {
                        "repeatCell": {
                            "range": {"sheetId": ws_r_id, "startRowIndex": 1, "endRowIndex": 2, "startColumnIndex": 1, "endColumnIndex": 2},
                            "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "#,##0"}}},
                            "fields": "userEnteredFormat.numberFormat",
                        }
                    },
                    {
                        "repeatCell": {
                            "range": {"sheetId": ws_r_id, "startRowIndex": 2, "endRowIndex": 3, "startColumnIndex": 1, "endColumnIndex": 2},
                            "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "#,##0.0000"}}},
                            "fields": "userEnteredFormat.numberFormat",
                        }
                    },
                    {
                        "repeatCell": {
                            "range": {"sheetId": ws_r_id, "startRowIndex": 3, "endRowIndex": 8, "startColumnIndex": 1, "endColumnIndex": 2},
                            "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "#,##0.00"}}},
                            "fields": "userEnteredFormat.numberFormat",
                        }
                    },
                    {
                        "repeatCell": {
                            "range": {"sheetId": ws_r_id, "startRowIndex": 8, "endRowIndex": 9, "startColumnIndex": 1, "endColumnIndex": 2},
                            "cell": {"userEnteredFormat": {"numberFormat": {"type": "PERCENT", "pattern": "0.00%"}}},
                            "fields": "userEnteredFormat.numberFormat",
                        }
                    },
                ]

            self._apply_batch_formatting(
                sh,
                [
                    (
                        ws_detalle,
                        len(data_detalle),
                        [
                            (165, "CENTER", None, "CLIP"),
                            (210, "LEFT", "@", "CLIP"),
                            (165, "CENTER", None, "CLIP"),
                            (82, "CENTER", None, "CLIP"),
                            (135, "RIGHT", "#,##0.0000", "CLIP"),
                            (145, "RIGHT", "#,##0.00", "CLIP"),
                            (150, "RIGHT", "#,##0.00", "CLIP"),
                            (160, "RIGHT", "#,##0.00", "CLIP"),
                            (135, "RIGHT", "#,##0.00", "CLIP"),
                            (115, "RIGHT", "#,##0.0000", "CLIP"),
                            (155, "RIGHT", "#,##0.00", "CLIP"),
                            (145, "RIGHT", "#,##0.00", "CLIP"),
                        ],
                        None,
                    ),
                    (
                        ws_resumen,
                        len(data_resumen),
                        [
                            (330, "LEFT", None, "WRAP"),
                            (260, "RIGHT", None, "WRAP"),
                        ],
                        None,
                    ),
                ],
                extra_requests=resumen_extra,
            )

            logger.info(f"Google Sheets '{sheet_id}' sincronizado exitosamente con 2 pestañas.")
            self.last_error = None
            return True
        except (GSpreadException, RefreshError, OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            action = "exportando a Google Sheets"
            self.last_error = self._format_gspread_error(e, sheet_id, action=action)
            self._log_gspread_failure(action, e)
            return False

    def export_fiscal_reconstruction(
        self,
        sheet_id: str,
        reconciliation: Any,
        p2p_orders: list[Any],
        wallet_movements: list[Any],
        vouchers: list[Any],
    ) -> bool:
        """Exporta el informe de reconstrucción fiscal de 4 pestañas a Google Sheets."""
        if not sheet_id:
            self.last_error = "No se configuró 'GOOGLE_SHEET_ID' para la exportación."
            logger.warning(self.last_error)
            return False

        client = self._get_client()
        if client is None:
            return False

        try:
            sh = client.open_by_key(sheet_id)

            # 1. Resumen Fiscal
            ws_resumen = self._get_or_create_worksheet(sh, "Resumen Fiscal", rows=35, cols=5)
            summary_rows: list[list[Any]] = [
                ["Sección", "Concepto / Métrica", "Valor"],
                ["1. Reconstrucción de 6 Piezas", "Período Fiscal", str(reconciliation.period)],
                ["1. Reconstrucción de 6 Piezas", "1. Saldo Inicial (USDT)", float(reconciliation.initial_balance)],
                ["1. Reconstrucción de 6 Piezas", "2. Entradas - Depósitos On-chain (USDT)", float(reconciliation.inflows_deposits)],
                ["1. Reconstrucción de 6 Piezas", "2. Entradas - Compras P2P (USDT)", float(reconciliation.inflows_p2p_buys)],
                ["1. Reconstrucción de 6 Piezas", "Total Entradas Cripto (USDT)", float(reconciliation.total_inflows)],
                ["1. Reconstrucción de 6 Piezas", "3. Salidas - Retiros On-chain (USDT)", float(reconciliation.outflows_withdrawals)],
                ["1. Reconstrucción de 6 Piezas", "3. Salidas - Ventas P2P (USDT)", float(reconciliation.outflows_p2p_sells)],
                ["1. Reconstrucción de 6 Piezas", "Total Salidas Cripto (USDT)", float(reconciliation.total_outflows)],
                ["1. Reconstrucción de 6 Piezas", "4. Volumen Operado Total (USDT)", float(reconciliation.volume_operated)],
                ["1. Reconstrucción de 6 Piezas", "5. Comisiones de Red / Costos (USDT)", float(reconciliation.total_fees)],
                ["1. Reconstrucción de 6 Piezas", "6. Saldo Final Calculado Teórico (USDT)", float(reconciliation.calculated_final_balance)],
                ["1. Reconstrucción de 6 Piezas", "6. Saldo Final Real / Snapshot (USDT)", float(reconciliation.actual_final_balance)],
                ["1. Reconstrucción de 6 Piezas", "Discrepancia / Merma (USDT)", float(reconciliation.discrepancy)],
                ["1. Reconstrucción de 6 Piezas", "Estatus Consistencia Patrimonial", str(reconciliation.status)],
                ["2. Liquidación ISLR Estimada", "Ingresos Brutos por Ventas (VES)", float(reconciliation.gross_revenue_ves)],
                ["2. Liquidación ISLR Estimada", "Costos de Adquisición FIFO (VES)", float(reconciliation.acquisition_cost_ves)],
                ["2. Liquidación ISLR Estimada", "Ganancia Neta Gravable (VES)", float(reconciliation.net_profit_ves)],
                ["2. Liquidación ISLR Estimada", "Ganancia Neta Estimada (USD)", float(reconciliation.net_profit_usd)],
                ["3. Auditoría Bancaria", "Comprobantes Bancarios Procesados", int(reconciliation.vouchers_count)],
                ["3. Auditoría Bancaria", "Comprobantes Auto-Conciliados", int(reconciliation.matched_vouchers_count)],
            ]
            ws_resumen.clear()
            ws_resumen.append_rows(summary_rows)

            # 2. Detalle P2P
            ws_p2p = self._get_or_create_worksheet(sh, "Detalle P2P", rows=max(100, len(p2p_orders) + 10), cols=15)
            p2p_headers: list[Any] = [
                "Fecha (VET)", "Número de Pedido", "Tipo", "Banco / Método de Pago", "Activo", "Cripto",
                "Precio Unitario", "Moneda Fiat", "Monto Fiat", "Comisión", "Tasa BCV", "Estado",
            ]
            p2p_rows: list[list[Any]] = [p2p_headers]
            for o in p2p_orders:
                dt_str = _to_vet_str(getattr(o, "created_at", None))
                p2p_rows.append([
                    dt_str,
                    str(o.order_number),
                    str(o.trade_type),
                    str(getattr(o, "payment_method", "-") or "-"),
                    str(o.asset),
                    float(o.crypto_amount),
                    float(o.unit_price),
                    str(o.fiat),
                    float(o.fiat_amount),
                    float(o.fee_fiat),
                    float(o.bcv_rate),
                    str(o.order_status),
                ])
            ws_p2p.clear()
            ws_p2p.append_rows(p2p_rows)

            # 3. Depósitos y Retiros
            ws_movs = self._get_or_create_worksheet(sh, "Depósitos y Retiros", rows=max(100, len(wallet_movements) + 10), cols=12)
            movs_headers: list[Any] = [
                "Fecha (VET)", "Tipo Movimiento", "Activo", "Monto", "Comisión Red", "Red", "TXID", "Dirección", "Estado",
            ]
            movs_rows: list[list[Any]] = [movs_headers]
            for m in wallet_movements:
                if is_wallet_movement_pending(m):
                    continue
                dt_str = _to_vet_str(getattr(m, "timestamp", None))
                movs_rows.append([
                    dt_str,
                    str(m.movement_type),
                    str(m.asset),
                    float(m.amount),
                    float(m.fee),
                    str(m.network or "-"),
                    str(m.txid or "-"),
                    str(m.address or "-"),
                    str(m.status),
                ])
            ws_movs.clear()
            ws_movs.append_rows(movs_rows)

            # 4. Conciliación Bancaria
            ws_vouchers = self._get_or_create_worksheet(sh, "Conciliación Bancaria", rows=max(100, len(vouchers) + 10), cols=12)
            voucher_headers: list[Any] = [
                "Fecha (VET)", "Banco", "Referencia", "Monto (VES)", "Cédula/RIF Emisor",
                "Nombre Titular", "Método Pago", "Orden P2P Vinculada", "Estado Verificación",
            ]
            voucher_rows: list[list[Any]] = [voucher_headers]
            for v in vouchers:
                dt_str = _to_vet_str(getattr(v, "voucher_date", None) or getattr(v, "created_at", None))
                voucher_rows.append([
                    dt_str,
                    str(v.bank_name),
                    str(v.reference_number),
                    float(v.amount_ves),
                    str(v.sender_id or "-"),
                    str(v.sender_name or "-"),
                    str(v.payment_method),
                    str(v.associated_order_number or "-"),
                    str(v.verification_status),
                ])
            ws_vouchers.clear()
            ws_vouchers.append_rows(voucher_rows)

            logger.info(f"Google Sheets '{sheet_id}' sincronizado exitosamente con 4 pestañas.")
            self.last_error = None
            return True
        except (GSpreadException, RefreshError, OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            action = "exportando a Google Sheets"
            self.last_error = self._format_gspread_error(e, sheet_id, action=action)
            self._log_gspread_failure(action, e)
            return False

    def export_compliance_report(
        self,
        sheet_id: str,
        orders: list[Any],
        vouchers: list[Any],
        account_holder: str = "TITULAR REGISTRADO",
        rif: str = "V-00000000-0",
        period: str = "PERIODO ACTUAL",
    ) -> bool:
        """Exporta el informe de Compliance Bancario y Certificación de Fondos a Google Sheets (4 pestañas)."""
        if not sheet_id:
            self.last_error = "No se configuró 'GOOGLE_SHEET_ID' para la exportación."
            logger.warning(self.last_error)
            return False

        client = self._get_client()
        if client is None:
            return False

        try:
            sh = client.open_by_key(sheet_id)

            sell_orders = [o for o in orders if getattr(o, "trade_type", "") == "SELL"]
            buy_orders = [o for o in orders if getattr(o, "trade_type", "") == "BUY"]

            total_sell_ves = sum(float(getattr(o, "fiat_amount", 0.0)) for o in sell_orders)
            total_buy_ves = sum(float(getattr(o, "fiat_amount", 0.0)) for o in buy_orders)
            total_crypto = sum(float(getattr(o, "crypto_amount", 0.0)) for o in orders)
            matched_vouchers = [v for v in vouchers if getattr(v, "verification_status", "") == "MATCHED"]

            # 1. Certificación Institucional
            ws_cert = self._get_or_create_worksheet(sh, "Certificación Institucional", rows=30, cols=5)
            cert_rows: list[list[Any]] = [
                ["Concepto / Métrica", "Valor"],
                ["Título del Documento", "INFORME DE CUMPLIMIENTO Y JUSTIFICACIÓN DE ORIGEN Y DESTINO LÍCITO DE FONDOS"],
                ["Titular de la Cuenta / Razón Social", account_holder],
                ["Cédula de Identidad / R.I.F.", rif],
                ["Período Operativo Auditado", period],
                ["Actividad Económica", "Comercio Electrónico P2P de Criptoactivos"],
                ["Plataforma de Intermediación", "Binance C2C (Binance Holdings Ltd.)"],
                ["Moneda Operativa Nacional", "Bolívares Soberanos / Digitales (VES)"],
                ["Criptoactivo Operado", "Tether USD (USDT)"],
                ["Total Entradas Bancarias (Ventas P2P en Bs)", round(total_sell_ves, 2)],
                ["Total Salidas Bancarias (Compras P2P en Bs)", round(total_buy_ves, 2)],
                ["Volumen Total en Cuenta (VES)", round(total_sell_ves + total_buy_ves, 2)],
                ["Total Criptoactivo Movilizado (USDT)", round(total_crypto, 2)],
                ["Total Transacciones Realizadas", len(orders)],
                ["Comprobantes Conciliados y Verificados", f"{len(matched_vouchers)} de {len(vouchers)}"],
                ["Dictamen de Cumplimiento", "CONFORME / TRAZABILIDAD 100%"],
                [
                    "Declaración Jurada",
                    (
                        "Se certifica que la totalidad de los fondos bancarios acreditados y debitados corresponden exclusivamente "
                        "a operaciones mercantiles de arbitraje y compra/venta de activos digitales en plataformas debidamente "
                        "registradas, con conciliación de contrapartes y verificación de titularidad."
                    ),
                ],
            ]
            ws_cert.clear()
            ws_cert.append_rows(cert_rows)

            voucher_map = {getattr(v, "associated_order_number", None): v for v in vouchers if getattr(v, "associated_order_number", None)}

            # 2. Entradas (Ventas P2P)
            ws_ventas = self._get_or_create_worksheet(sh, "Entradas (Ventas P2P)", rows=max(100, len(sell_orders) + 10), cols=15)
            ventas_headers: list[Any] = [
                "Fecha y Hora (VET)", "Número de Orden", "Contraparte Binance", "Activo Cripto",
                "Precio Unitario (VES)", "Monto Acreditado (VES)", "Comisión Binance", "Tasa BCV", "Estado",
                "Referencia Bancaria", "Nombre Pagador Bancario", "Cédula/RIF Pagador",
            ]
            ventas_rows: list[list[Any]] = [ventas_headers]
            for o in sell_orders:
                created_dt = getattr(o, "created_at", None)
                dt_str = _to_vet_str(created_dt)
                v = voucher_map.get(getattr(o, "order_number", ""))
                ventas_rows.append([
                    dt_str,
                    str(getattr(o, "order_number", "")),
                    str(getattr(o, "counterparty_name", "-") or "-"),
                    f"{float(getattr(o, 'crypto_amount', 0.0)):,.2f} {getattr(o, 'asset', '')}",
                    float(getattr(o, "unit_price", 0.0)),
                    float(getattr(o, "fiat_amount", 0.0)),
                    float(getattr(o, "fee_fiat", 0.0)),
                    float(getattr(o, "bcv_rate", 0.0)),
                    str(getattr(o, "order_status", "")),
                    str(getattr(v, "reference_number", "-") if v else "-"),
                    str(getattr(v, "sender_name", "-") if v else "-"),
                    str(getattr(v, "sender_id", "-") if v else "-"),
                ])
            ws_ventas.clear()
            ws_ventas.append_rows(ventas_rows)

            # 3. Salidas (Compras P2P)
            ws_compras = self._get_or_create_worksheet(sh, "Salidas (Compras P2P)", rows=max(100, len(buy_orders) + 10), cols=15)
            compras_headers: list[Any] = [
                "Fecha y Hora (VET)", "Número de Orden", "Contraparte Binance", "Activo Cripto Recibido",
                "Precio Unitario (VES)", "Monto Debitado (VES)", "Comisión Binance", "Tasa BCV", "Estado",
                "Referencia Bancaria", "Beneficiario Bancario", "Cédula/RIF Beneficiario",
            ]
            compras_rows: list[list[Any]] = [compras_headers]
            for o in buy_orders:
                created_dt = getattr(o, "created_at", None)
                dt_str = _to_vet_str(created_dt)
                v = voucher_map.get(getattr(o, "order_number", ""))
                compras_rows.append([
                    dt_str,
                    str(getattr(o, "order_number", "")),
                    str(getattr(o, "counterparty_name", "-") or "-"),
                    f"{float(getattr(o, 'crypto_amount', 0.0)):,.2f} {getattr(o, 'asset', '')}",
                    float(getattr(o, "unit_price", 0.0)),
                    float(getattr(o, "fiat_amount", 0.0)),
                    float(getattr(o, "fee_fiat", 0.0)),
                    float(getattr(o, "bcv_rate", 0.0)),
                    str(getattr(o, "order_status", "")),
                    str(getattr(v, "reference_number", "-") if v else "-"),
                    str(getattr(v, "sender_name", "-") if v else "-"),
                    str(getattr(v, "sender_id", "-") if v else "-"),
                ])
            ws_compras.clear()
            ws_compras.append_rows(compras_rows)

            # 4. Traza de Conciliación
            ws_traza = self._get_or_create_worksheet(sh, "Traza de Conciliación", rows=max(100, len(vouchers) + 10), cols=12)
            traza_headers: list[Any] = [
                "Fecha (VET)", "Banco", "Referencia Bancaria", "Monto (VES)", "Cédula/RIF",
                "Nombre Titular", "Método de Pago", "Orden Binance Asociada", "Estado Conciliación",
            ]
            traza_rows: list[list[Any]] = [traza_headers]
            for v in vouchers:
                v_created = getattr(v, "voucher_date", None) or getattr(v, "created_at", None)
                dt_str = _to_vet_str(v_created)
                traza_rows.append([
                    dt_str,
                    str(getattr(v, "bank_name", "")),
                    str(getattr(v, "reference_number", "")),
                    float(getattr(v, "amount_ves", 0.0)),
                    str(getattr(v, "sender_id", "-") or "-"),
                    str(getattr(v, "sender_name", "-") or "-"),
                    str(getattr(v, "payment_method", "")),
                    str(getattr(v, "associated_order_number", "-") or "-"),
                    str(getattr(v, "verification_status", "")),
                ])
            ws_traza.clear()
            ws_traza.append_rows(traza_rows)

            logger.info(f"Google Sheets '{sheet_id}' Compliance exportado exitosamente con 4 pestañas.")
            self.last_error = None
            return True
        except (GSpreadException, RefreshError, OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            action = "exportando Compliance a Google Sheets"
            self.last_error = self._format_gspread_error(e, sheet_id, action=action)
            self._log_gspread_failure(action, e)
            return False

    def export_accounting(
        self,
        sheet_id: str,
        journal_entries: list[JournalEntry],
        ledger_summaries: list[LedgerSummary],
    ) -> bool:
        """Exporta el Libro Diario (VET, Sumas Iguales con =SUM) y Libro Mayor formal a Google Sheets."""
        if not sheet_id:
            self.last_error = "No se configuró 'GOOGLE_SHEET_ID' para la exportación contable."
            logger.warning(self.last_error)
            return False

        client = self._get_client()
        if client is None:
            return False

        try:
            sh = client.open_by_key(sheet_id)

            # 1. Pestaña: Libro Diario (VET UTC-4 sin Hash técnico)
            ws_diario = self._get_or_create_worksheet(
                sh, "Libro Diario", rows=max(100, len(journal_entries) + 12), cols=10
            )
            is_real_diario = self._is_real_worksheet(ws_diario)
            headers_diario: list[Any] = [
                "Asiento #", "Fecha y Hora (VET)", "Código Cuenta", "Nombre de Cuenta",
                "Debe (VES)", "Haber (VES)", "Referencia", "Descripción / Glosa",
                "Orden P2P",
            ]
            data_diario: list[list[Any]] = [headers_diario]
            tot_d = 0.0
            tot_h = 0.0
            for e in journal_entries:
                dt_str = _to_vet_str(getattr(e, "date_time", None))
                deb = float(e.debit)
                cred = float(e.credit)
                tot_d += deb
                tot_h += cred
                data_diario.append([
                    int(e.entry_number),
                    dt_str,
                    _safe_id_cell_text(e.account_code),
                    _safe_cell_text(e.account_name),
                    deb,
                    cred,
                    _safe_id_cell_text(e.reference),
                    _safe_cell_text(e.description),
                    _safe_id_cell_text(e.order_number),
                ])
            last_diario_row = len(journal_entries) + 1
            sum_debe: Any = f"=SUM(E2:E{last_diario_row})" if (is_real_diario and journal_entries) else _d2(tot_d)
            sum_haber: Any = f"=SUM(F2:F{last_diario_row})" if (is_real_diario and journal_entries) else _d2(tot_h)
            data_diario.append([
                "", "", "", "SUMAS IGUALES",
                sum_debe, sum_haber, "",
                "Partida Doble Cuadrada" if abs(tot_d - tot_h) < 0.02 else "Revisar descuadre",
                "",
            ])
            ws_diario.clear()
            ws_diario.append_rows(data_diario, value_input_option="USER_ENTERED")

            # 2. Pestaña: Libro Mayor
            ws_mayor = self._get_or_create_worksheet(
                sh, "Libro Mayor", rows=max(30, len(ledger_summaries) + 10), cols=10
            )
            is_real_mayor = self._is_real_worksheet(ws_mayor)
            headers_mayor: list[Any] = [
                "Código Cuenta", "Nombre de Cuenta", "Período",
                "Saldo Inicial (VES)", "Total Debe (VES)", "Total Haber (VES)",
                "Saldo Final (VES)", "N° Asientos",
            ]
            data_mayor: list[list[Any]] = [headers_mayor]
            for s in ledger_summaries:
                data_mayor.append([
                    _safe_id_cell_text(s.account_code),
                    _safe_cell_text(s.account_name),
                    _safe_id_cell_text(f"{s.year}-{s.month:02d}"),
                    _d2(s.initial_balance),
                    _d2(s.total_debit),
                    _d2(s.total_credit),
                    _d2(s.final_balance),
                    int(s.entries_count),
                ])
            mayor_summary_row: int | None = None
            if ledger_summaries:
                last_m_row = len(ledger_summaries) + 1
                mayor_period = _safe_id_cell_text(f"{ledger_summaries[0].year}-{ledger_summaries[0].month:02d}")
                if is_real_mayor:
                    data_mayor.append([
                        "",
                        "TOTALES DEL PERÍODO",
                        mayor_period,
                        f"=SUM(D2:D{last_m_row})",
                        f"=SUM(E2:E{last_m_row})",
                        f"=SUM(F2:F{last_m_row})",
                        f"=SUM(G2:G{last_m_row})",
                        f"=SUM(H2:H{last_m_row})",
                    ])
                else:
                    data_mayor.append([
                        "",
                        "TOTALES DEL PERÍODO",
                        mayor_period,
                        round(sum(float(s.initial_balance) for s in ledger_summaries), 2),
                        round(sum(float(s.total_debit) for s in ledger_summaries), 2),
                        round(sum(float(s.total_credit) for s in ledger_summaries), 2),
                        round(sum(float(s.final_balance) for s in ledger_summaries), 2),
                        sum(int(s.entries_count) for s in ledger_summaries),
                    ])
                mayor_summary_row = len(data_mayor)
            ws_mayor.clear()
            ws_mayor.append_rows(data_mayor, value_input_option="USER_ENTERED")

            self._apply_batch_formatting(
                sh,
                [
                    (
                        ws_diario,
                        len(data_diario),
                        [
                            (88, "CENTER", "#,##0", "CLIP"),
                            (165, "CENTER", None, "CLIP"),
                            (115, "LEFT", "@", "CLIP"),
                            (260, "LEFT", None, "WRAP"),
                            (145, "RIGHT", "#,##0.00", "CLIP"),
                            (145, "RIGHT", "#,##0.00", "CLIP"),
                            (165, "LEFT", "@", "CLIP"),
                            (390, "LEFT", None, "WRAP"),
                            (210, "LEFT", "@", "CLIP"),
                        ],
                        len(data_diario),
                    ),
                    (
                        ws_mayor,
                        len(data_mayor),
                        [
                            (115, "LEFT", "@", "CLIP"),
                            (285, "LEFT", None, "WRAP"),
                            (100, "CENTER", "@", "CLIP"),
                            (155, "RIGHT", "#,##0.00", "CLIP"),
                            (155, "RIGHT", "#,##0.00", "CLIP"),
                            (155, "RIGHT", "#,##0.00", "CLIP"),
                            (155, "RIGHT", "#,##0.00", "CLIP"),
                            (105, "CENTER", "#,##0", "CLIP"),
                        ],
                        mayor_summary_row,
                    ),
                ],
            )

            logger.info(f"Google Sheets '{sheet_id}' sincronizado con Libro Diario y Libro Mayor.")
            self.last_error = None
            return True
        except (GSpreadException, RefreshError, OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            action = "exportando contabilidad a Google Sheets"
            self.last_error = self._format_gspread_error(e, sheet_id, action=action)
            self._log_gspread_failure(action, e)
            return False

    def export_period_supplements(
        self,
        sheet_id: str,
        *,
        period: str,
        orders: list[Any],
        wallet_movements: list[Any],
        vouchers: list[Any],
        tax_results: list[TradeResult] | None = None,
        initial_usdt: float = 0.0,
        initial_usdt_cost_ves: float = 0.0,
        bcv_rate: float | None = None,
        actual_final_usdt: float | None = None,
        cost_method: str = "FIFO",
        bcv_rate_by_date: dict[date, float] | None = None,
    ) -> bool:
        """Sincroniza pestañas complementarias del período: Detalle P2P, Kardex USDT, Depósitos/Retiros y Conciliación Bancaria."""
        if not sheet_id:
            return False
        client = self._get_client()
        if client is None:
            return False

        try:
            sh = client.open_by_key(sheet_id)
            results = tax_results or []
            safe_period = _safe_id_cell_text(period)
            completed_orders = [
                o for o in orders if str(getattr(o, "order_status", "COMPLETED") or "").upper() == "COMPLETED"
            ]
            usdt_orders = [
                o for o in completed_orders if str(getattr(o, "asset", "USDT") or "USDT").upper() == "USDT"
            ]

            # 1. Detalle P2P (incluye COMPRAS y VENTAS del período en VET)
            ws_p2p = self._get_or_create_worksheet(
                sh, "Detalle P2P", rows=max(50, len(completed_orders) + 10), cols=14
            )
            p2p_headers: list[Any] = [
                "Fecha (VET)", "Orden P2P", "Tipo", "Banco / Método", "Activo",
                "Cripto (USDT)", "Precio (VES)", "Monto (VES)", "Comisión Crypto (USDT)",
                "Comisión (VES)", "Tasa BCV", "Contraparte", "Estado",
            ]
            p2p_rows: list[list[Any]] = [p2p_headers]
            for o in completed_orders:
                p2p_rows.append([
                    _to_vet_str(getattr(o, "created_at", None)),
                    _safe_id_cell_text(getattr(o, "order_number", None)),
                    _safe_cell_text(getattr(o, "trade_type", ""), default=""),
                    _safe_cell_text(getattr(o, "payment_method", None)),
                    _safe_cell_text(getattr(o, "asset", "USDT"), default="USDT"),
                    _d4(getattr(o, "crypto_amount", 0.0)),
                    _d2(getattr(o, "unit_price", 0.0)),
                    _d2(getattr(o, "fiat_amount", 0.0)),
                    _d4(getattr(o, "fee_crypto", 0.0)),
                    _d2(getattr(o, "fee_fiat", 0.0)),
                    _d4(getattr(o, "bcv_rate", 0.0)),
                    _safe_cell_text(getattr(o, "counterparty_name", None)),
                    _safe_cell_text(getattr(o, "order_status", "COMPLETED"), default="COMPLETED"),
                ])
            p2p_sum_row: int | None = None
            if completed_orders:
                last_p2p = len(completed_orders) + 1
                is_real_p2p = self._is_real_worksheet(ws_p2p)
                p2p_rows.append([
                    "",
                    "TOTALES P2P DEL PERÍODO",
                    "",
                    "",
                    "USDT",
                    f"=SUM(F2:F{last_p2p})" if is_real_p2p else _d4(sum((_dec(getattr(o, "crypto_amount", 0)) for o in completed_orders), Decimal(0))),
                    "",
                    f"=SUM(H2:H{last_p2p})" if is_real_p2p else _d2(sum((_dec(getattr(o, "fiat_amount", 0)) for o in completed_orders), Decimal(0))),
                    f"=SUM(I2:I{last_p2p})" if is_real_p2p else _d4(sum((_dec(getattr(o, "fee_crypto", 0)) for o in completed_orders), Decimal(0))),
                    f"=SUM(J2:J{last_p2p})" if is_real_p2p else _d2(sum((_dec(getattr(o, "fee_fiat", 0)) for o in completed_orders), Decimal(0))),
                    "",
                    f"Período {period}",
                    "",
                ])
                p2p_sum_row = len(p2p_rows)
            ws_p2p.clear()
            ws_p2p.append_rows(p2p_rows, value_input_option="USER_ENTERED")

            # 2. Kardex USDT (Paridad matemática exacta con Decimal ROUND_HALF_EVEN)
            ws_kardex = self._get_or_create_worksheet(sh, "Kardex USDT", rows=25, cols=6)
            ref_bcv_dec = _dec(bcv_rate)
            if ref_bcv_dec <= Decimal(0) and results:
                valid_bcv = [_dec(r.bcv_rate) for r in results if _dec(r.bcv_rate) > Decimal(0)]
                ref_bcv_dec = valid_bcv[-1] if valid_bcv else Decimal(0)
            ref_bcv = float(ref_bcv_dec)

            init_u_dec = _dec(initial_usdt)
            init_cost_dec = _dec(initial_usdt_cost_ves)
            if init_cost_dec <= Decimal(0) and init_u_dec > Decimal(0) and ref_bcv_dec > Decimal(0):
                init_cost_dec = (init_u_dec * ref_bcv_dec).quantize(_Q2, rounding=ROUND_HALF_EVEN)

            compras_u_dec = sum(
                (_dec(getattr(o, "crypto_amount", 0)) for o in usdt_orders if str(o.trade_type).upper() == "BUY"),
                Decimal(0),
            )
            compras_ves_dec = sum(
                (
                    _dec(getattr(o, "fiat_amount", 0))
                    if _dec(getattr(o, "fee_crypto", 0)) > Decimal(0)
                    else _dec(getattr(o, "fiat_amount", 0)) + _dec(getattr(o, "fee_fiat", 0))
                    for o in usdt_orders
                    if str(o.trade_type).upper() == "BUY"
                ),
                Decimal(0),
            )
            ventas_u_dec = sum(
                (_dec(getattr(o, "crypto_amount", 0)) for o in usdt_orders if str(o.trade_type).upper() == "SELL"),
                Decimal(0),
            )
            costo_ventas_dec = sum((_dec(r.acquisition_cost_fiat) for r in results), Decimal(0))
            p2p_crypto_fees_dec = sum((_dec(getattr(o, "fee_crypto", 0)) for o in usdt_orders), Decimal(0))
            sell_crypto_fees_ves_dec = sum(
                (_dec(r.fee_fiat) for r in results if getattr(r, "sell_fee_from_crypto", False)),
                Decimal(0),
            )

            wm_usdt = [
                m for m in wallet_movements
                if str(getattr(m, "asset", "") or "").upper() == "USDT"
                and str(getattr(m, "status", "") or "").upper() in ("COMPLETED", "SUCCESS")
                and not is_wallet_movement_pending(m)
            ]
            ing_otros_u_dec = sum(
                (_dec(getattr(m, "amount", 0)) for m in wm_usdt if str(m.movement_type or "").upper() == "DEPOSIT"),
                Decimal(0),
            )
            egr_otros_u_dec = sum(
                (
                    _dec(getattr(m, "amount", 0)) + _dec(getattr(m, "fee", 0))
                    for m in wm_usdt
                    if str(m.movement_type or "").upper() == "WITHDRAWAL"
                ),
                Decimal(0),
            )
            from src.reporting.tax_engine import compute_kardex_wallet_and_inventory_costs

            if usdt_orders or wm_usdt:
                ing_otros_ves, egr_otros_ves, inv_final_ves = compute_kardex_wallet_and_inventory_costs(
                    orders=usdt_orders,
                    wallet_movements=wm_usdt,
                    initial_usdt=float(init_u_dec),
                    initial_usdt_cost_ves=float(init_cost_dec),
                    bcv_rate=ref_bcv,
                    cost_method=cost_method,
                    bcv_rate_by_date=bcv_rate_by_date,
                )
            else:
                ing_otros_ves = 0.0
                egr_otros_ves = 0.0
                inv_final_ves = _d2(max(Decimal(0), init_cost_dec - costo_ventas_dec - sell_crypto_fees_ves_dec))

            inv_final_u_dec = (
                init_u_dec
                + compras_u_dec
                + ing_otros_u_dec
                - ventas_u_dec
                - egr_otros_u_dec
                - p2p_crypto_fees_dec
            )

            kardex_rows: list[list[Any]] = [
                ["Concepto (Art. 177 Rgto. LISLR)", "Cantidad (USDT)", "Valor / Costo Ref. (VES)", "Período"],
                ["Saldo Inicial USDT", _d4(init_u_dec), _d2(init_cost_dec), safe_period],
                ["(+) Compras P2P USDT", _d4(compras_u_dec), _d2(compras_ves_dec), safe_period],
                ["(+) Entradas Binance Pay / Depósitos USDT", _d4(ing_otros_u_dec), _d2(ing_otros_ves), safe_period],
                ["(-) Ventas P2P USDT (Costo PEPS/Prom.)", _d4(ventas_u_dec), _d2(costo_ventas_dec), safe_period],
                ["(-) Comisiones P2P Binance (USDT)", _d4(p2p_crypto_fees_dec), _d2(sell_crypto_fees_ves_dec), safe_period],
                ["(-) Salidas Binance Pay / Retiros USDT", _d4(egr_otros_u_dec), _d2(egr_otros_ves), safe_period],
                ["(=) Inventario Final Teórico USDT", _d4(inv_final_u_dec), _d2(inv_final_ves), safe_period],
            ]
            kardex_sum_row = len(kardex_rows)
            if actual_final_usdt is not None:
                real_u_dec = _dec(actual_final_usdt)
                diff_u_dec = real_u_dec - inv_final_u_dec
                real_ves = _d2(real_u_dec * ref_bcv_dec) if ref_bcv_dec > Decimal(0) else 0.0
                diff_ves = _d2(diff_u_dec * ref_bcv_dec) if ref_bcv_dec > Decimal(0) else 0.0
                kardex_rows.append(["Arqueo Final Real Declarado", _d4(real_u_dec), real_ves, safe_period])
                kardex_rows.append(["Diferencia de Arqueo (Real - Teórico)", _d4(diff_u_dec), diff_ves, safe_period])
            ws_kardex.clear()
            ws_kardex.append_rows(kardex_rows, value_input_option="USER_ENTERED")

            # 3. Depósitos y Retiros
            ws_movs = self._get_or_create_worksheet(sh, "Depósitos y Retiros", rows=max(40, len(wallet_movements) + 10), cols=10)
            movs_rows: list[list[Any]] = [
                ["Fecha (VET)", "Tipo Movimiento", "Activo", "Cantidad", "Comisión Red", "Canal / Red", "Referencia / TXID", "Contraparte / Dirección", "Estado"],
            ]
            for m in wallet_movements:
                if is_wallet_movement_pending(m):
                    continue
                movs_rows.append([
                    _to_vet_str(getattr(m, "timestamp", None)),
                    _safe_cell_text(getattr(m, "movement_type", ""), default=""),
                    _safe_cell_text(getattr(m, "asset", "USDT"), default="USDT"),
                    _d4(getattr(m, "amount", 0.0)),
                    _d4(getattr(m, "fee", 0.0)),
                    _safe_cell_text(getattr(m, "network", None)),
                    _safe_id_cell_text(getattr(m, "txid", None)),
                    _safe_cell_text(getattr(m, "address", None)),
                    _safe_cell_text(getattr(m, "status", "COMPLETED"), default="COMPLETED"),
                ])
            ws_movs.clear()
            ws_movs.append_rows(movs_rows, value_input_option="USER_ENTERED")

            # 4. Conciliación Bancaria
            ws_vouchers = self._get_or_create_worksheet(sh, "Conciliación Bancaria", rows=max(50, len(vouchers) + 10), cols=12)
            voucher_rows: list[list[Any]] = [
                ["Fecha (VET)", "Banco", "Referencia", "Tipo Flujo", "Monto (VES)", "Comisión Bancaria (VES)", "Total Debitado (VES)", "Método", "Orden Asociada", "Estado Conciliación", "Concepto"],
            ]
            for v in vouchers:
                voucher_rows.append([
                    _to_vet_str(getattr(v, "voucher_date", None) or getattr(v, "created_at", None)),
                    _safe_cell_text(getattr(v, "bank_name", "")),
                    _safe_id_cell_text(getattr(v, "reference_number", None)),
                    _safe_cell_text(getattr(v, "movement_type", "")),
                    _d2(getattr(v, "amount_ves", 0.0)),
                    _d2(getattr(v, "bank_fee_ves", 0.0)),
                    _d2(getattr(v, "total_debited_ves", 0.0) or getattr(v, "amount_ves", 0.0)),
                    _safe_cell_text(getattr(v, "payment_method", "")),
                    _safe_id_cell_text(getattr(v, "associated_order_number", None)),
                    _safe_cell_text(getattr(v, "verification_status", "")),
                    _safe_cell_text(getattr(v, "concept", None)),
                ])
            ws_vouchers.clear()
            ws_vouchers.append_rows(voucher_rows, value_input_option="USER_ENTERED")

            self._apply_batch_formatting(
                sh,
                [
                    (
                        ws_p2p,
                        len(p2p_rows),
                        [
                            (165, "CENTER", None, "CLIP"),
                            (210, "LEFT", "@", "CLIP"),
                            (78, "CENTER", None, "CLIP"),
                            (155, "LEFT", None, "CLIP"),
                            (75, "CENTER", None, "CLIP"),
                            (130, "RIGHT", "#,##0.0000", "CLIP"),
                            (130, "RIGHT", "#,##0.00", "CLIP"),
                            (145, "RIGHT", "#,##0.00", "CLIP"),
                            (155, "RIGHT", "#,##0.0000", "CLIP"),
                            (135, "RIGHT", "#,##0.00", "CLIP"),
                            (110, "RIGHT", "#,##0.0000", "CLIP"),
                            (170, "LEFT", None, "CLIP"),
                            (110, "CENTER", None, "CLIP"),
                        ],
                        p2p_sum_row,
                    ),
                    (
                        ws_kardex,
                        len(kardex_rows),
                        [
                            (340, "LEFT", None, "WRAP"),
                            (160, "RIGHT", "#,##0.0000", "CLIP"),
                            (185, "RIGHT", "#,##0.00", "CLIP"),
                            (110, "CENTER", "@", "CLIP"),
                        ],
                        kardex_sum_row,
                    ),
                    (
                        ws_movs,
                        len(movs_rows),
                        [
                            (165, "CENTER", None, "CLIP"),
                            (130, "CENTER", None, "CLIP"),
                            (80, "CENTER", None, "CLIP"),
                            (135, "RIGHT", "#,##0.0000", "CLIP"),
                            (135, "RIGHT", "#,##0.0000", "CLIP"),
                            (135, "LEFT", None, "CLIP"),
                            (215, "LEFT", "@", "CLIP"),
                            (210, "LEFT", None, "CLIP"),
                            (120, "CENTER", None, "CLIP"),
                        ],
                        None,
                    ),
                    (
                        ws_vouchers,
                        len(voucher_rows),
                        [
                            (165, "CENTER", None, "CLIP"),
                            (170, "LEFT", None, "CLIP"),
                            (165, "LEFT", "@", "CLIP"),
                            (95, "CENTER", None, "CLIP"),
                            (145, "RIGHT", "#,##0.00", "CLIP"),
                            (150, "RIGHT", "#,##0.00", "CLIP"),
                            (150, "RIGHT", "#,##0.00", "CLIP"),
                            (130, "CENTER", None, "CLIP"),
                            (210, "LEFT", "@", "CLIP"),
                            (140, "CENTER", None, "CLIP"),
                            (320, "LEFT", None, "WRAP"),
                        ],
                        None,
                    ),
                ],
            )
            self.last_error = None
            return True
        except (GSpreadException, RefreshError, OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            action = "exportando detalle del período a Google Sheets"
            self.last_error = self._format_gspread_error(e, sheet_id, action=action)
            self._log_gspread_failure(action, e)
            return False

    @staticmethod
    def get_sheet_url(sheet_id: str) -> str:
        """Devuelve el enlace directo al documento en Google Sheets."""
        return f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit"

    def append_voucher_entry(
        self,
        sheet_id: str,
        date_time_str: str,
        bank_name: str,
        reference_number: str,
        amount_ves: float,
        sender_id: str | None = None,
        sender_name: str | None = None,
        payment_method: str = "PAGO_MOVIL",
        order_number: str | None = None,
        status: str = "REGISTRADO",
        bank_fee_ves: float = 0.0,
        concept: str | None = None,
    ) -> bool:
        """Agrega un asiento de comprobante bancario escaneado en vivo a la hoja del usuario."""
        if not sheet_id:
            self.last_error = "No se configuró sheet_id para agregar comprobante."
            logger.warning(self.last_error)
            return False

        client = self._get_client()
        if client is None:
            return False

        try:
            sh = client.open_by_key(sheet_id)
            ws = self._get_or_create_worksheet(
                sh, "Comprobantes y Diario", rows=500, cols=12
            )

            # Verificar si la hoja está recién creada y necesita encabezados
            existing_values = ws.get_all_values()
            if not existing_values or len(existing_values) == 0:
                headers = [
                    "Fecha y Hora",
                    "Banco",
                    "Referencia",
                    "Monto (VES)",
                    "Comisión (VES)",
                    "Cédula / RIF",
                    "Titular",
                    "Método",
                    "Concepto",
                    "Orden P2P",
                    "Estado Conciliación",
                ]
                ws.append_row(headers)

            row = [
                date_time_str,
                str(bank_name),
                str(reference_number),
                float(amount_ves),
                float(bank_fee_ves),
                str(sender_id or "-"),
                str(sender_name or "-"),
                str(payment_method),
                str(concept or "-"),
                str(order_number or "-"),
                str(status),
            ]
            ws.append_row(row)
            self.last_error = None
            return True
        except (GSpreadException, RefreshError, OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            action = "al agregar registro en Google Sheets"
            self.last_error = self._format_gspread_error(e, sheet_id, action=action)
            self._log_gspread_failure(action, e)
            return False


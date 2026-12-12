"""Servicio de alertas, cola asíncrona y comandos vía Telegram Bot.
Garantiza el principio constitucional de "Cero Secretos":
- Sanitiza el texto de cualquier mensaje saliente.
- Permite control fail-closed validando remitentes autorizados.
- Implementa comandos /status, /pause, /resume, /report y /ayuda.
- Resiliencia ante fallos: fallback automático a texto plano ante HTTP 400 y reintentos ante 429.
- Soporte para proxy HTTP/SOCKS5 y URL base personalizada para eludir bloqueos de ISP.
- Cola de despacho en segundo plano para envíos no bloqueantes.
- Poller de comandos en tiempo real con getUpdates.
"""

import logging
import os
import queue
import re
import secrets
import tempfile
import threading
import time
from datetime import UTC, datetime
from typing import Any, cast

import httpx
from sqlalchemy.exc import SQLAlchemyError

logger = logging.getLogger("telegram_notifier")

SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"(?i)(api[_-]?key|secret|token|password|bearer)\s*[:=]\s*['\"]?([a-zA-Z0-9_\-\.]{8,})['\"]?"),
        r"\1: [REDACTED]",
    ),
    (
        re.compile(r"(postgres(?:ql)?(?:\+psycopg2?)?://[^:\s]+:)([^@\s]+)(@)"),
        r"\1[REDACTED]\3",
    ),
    (
        re.compile(r"\b(\d{8,12}:[a-zA-Z0-9_-]{25,})\b"),
        "[REDACTED]",
    ),
    (
        re.compile(r"([a-fA-F0-9]{64})"),
        "[REDACTED]",
    ),
]


def sanitize_message(text: str) -> str:
    """Enmascara cualquier secreto inadvertido en el mensaje."""
    sanitized = text
    for pattern, replacement in SECRET_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    return sanitized


class TelegramNotifier:
    """Notificador de Telegram con envío seguro, sanitización previa y fallback resiliente."""

    def __init__(
        self,
        bot_token: str = "",
        default_chat_id: str = "",
        allowed_user_ids: list[int] | None = None,
        trader_user_ids: list[int] | None = None,
        proxy_url: str | None = None,
        api_base_url: str = "",
        use_sandbox: bool = True,
        session_factory: Any = None,
    ):
        if not bot_token or not default_chat_id or trader_user_ids is None or not api_base_url:
            try:
                from config.settings import Settings
                settings = Settings()
                bot_token = bot_token or settings.TELEGRAM_BOT_TOKEN
                default_chat_id = default_chat_id or settings.TELEGRAM_ALERT_CHAT_ID
                if allowed_user_ids is None:
                    allowed_user_ids = settings.telegram_allowed_users
                if trader_user_ids is None:
                    trader_user_ids = settings.telegram_trader_users
                proxy_url = proxy_url or settings.TELEGRAM_PROXY_URL
                api_base_url = api_base_url or settings.TELEGRAM_API_BASE_URL
            except (ValueError, KeyError, OSError, RuntimeError, TypeError) as e:
                logger.debug(f"Ajuste automático de configuración Telegram omitido: {e}")

        api_base_url = (api_base_url or "https://api.telegram.org").strip()
        self.bot_token = bot_token
        self.default_chat_id = default_chat_id
        self.allowed_user_ids = allowed_user_ids or []
        self.trader_user_ids = trader_user_ids or []
        self.proxy_url = proxy_url
        self.api_base_url = api_base_url.rstrip("/")
        self.base_url = f"{self.api_base_url}/bot{bot_token}"
        self.is_paused = False
        self.use_sandbox = use_sandbox
        self.session_factory = session_factory
        self.last_error: str | None = None

        # Configuración del cliente HTTP persistente con soporte para proxy y Cloudflare Worker (TELEGRAM_API_BASE_URL)
        client_kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(12.0, connect=6.0),
            "limits": httpx.Limits(max_keepalive_connections=5, keepalive_expiry=30.0),
        }
        if self.proxy_url:
            client_kwargs["proxy"] = self.proxy_url

        self._client = httpx.Client(**client_kwargs)

    def get_user_role(self, user_id: int | str | None) -> str:
        """Determina el rol de un usuario en el sistema: ADMIN, TRADER, INVITADO o NONE."""
        if user_id is None:
            return "NONE"

        user_str = str(user_id).strip()

        # Prioridad 0: Si está configurado estáticamente como ADMIN
        if self.default_chat_id and user_str == self.default_chat_id.strip():
            return "ADMIN"
        for allowed in self.allowed_user_ids:
            if str(allowed).strip() == user_str:
                return "ADMIN"

        # Prioridad 1: Si está configurado estáticamente como TRADER en .env
        is_static_trader = any(str(trader).strip() == user_str for trader in getattr(self, "trader_user_ids", []))

        # 2. Consultar en la base de datos de usuarios
        sf = self.session_factory
        if sf is None:
            try:
                from src.data.database import SessionLocal
                sf = SessionLocal
            except (ImportError, SQLAlchemyError, RuntimeError, OSError):
                sf = None

        if sf is not None:
            try:
                db = sf()
                try:
                    from src.data.repositories import UserRepository
                    repo = UserRepository(db)
                    user = repo.get_by_telegram_id(user_str)
                    if user and user.is_active:
                        db_role = str(user.role).upper()
                        # Si está en la lista fija de traders y en DB tenía INVITADO, proteger su rol de TRADER
                        if is_static_trader and db_role not in ("ADMIN", "TRADER"):
                            try:
                                repo.update_role(int(user.id), "TRADER")
                            except (SQLAlchemyError, RuntimeError, OSError):
                                pass
                            return "TRADER"
                        return db_role
                finally:
                    db.close()
            except (SQLAlchemyError, RuntimeError, OSError) as e:
                logger.debug(f"Error consultando rol de usuario en DB: {e}")

        # 3. Fallback estático para TRADER si no existía en DB
        if is_static_trader:
            return "TRADER"

        return "NONE"

    def get_quick_actions_markup(self, role: str = "ADMIN") -> dict[str, Any]:
        """Genera un teclado inline interactivo adaptado al rol del usuario."""
        if role.upper() == "INVITADO":
            return {
                "inline_keyboard": [
                    [
                        {"text": "📈 Spreads P2P", "callback_data": "/spread"},
                        {"text": "🏛️ Tasa BCV", "callback_data": "/bcv"},
                    ]
                ]
            }

        rows: list[list[dict[str, str]]] = [
            [
                {"text": "📈 Spreads P2P", "callback_data": "/spread"},
                {"text": "🏛️ Tasa BCV", "callback_data": "/bcv"},
            ],
            [
                {"text": "📊 Estado Bot", "callback_data": "/status"},
                {"text": "📑 Cierre Fiscal", "callback_data": "/cierre"},
            ],
            [
                {"text": "⚖️ Conciliación", "callback_data": "/conciliacion"},
                {"text": "🔄 Sincronizar Sheets", "callback_data": "/sheets"},
            ],
        ]
        if role.upper() == "ADMIN":
            rows.append(
                [
                    {"text": "⏸️ Pausar", "callback_data": "/pause"},
                    {"text": "▶️ Reanudar", "callback_data": "/resume"},
                ]
            )
        return {"inline_keyboard": rows}

    def get_persistent_menu_markup(self, role: str = "ADMIN") -> dict[str, Any]:
        """Genera un teclado persistente en la app móvil adaptado al rol."""
        if role.upper() == "INVITADO":
            return {
                "keyboard": [
                    [{"text": "📈 Spreads P2P"}, {"text": "🏛️ Tasa BCV"}],
                    [{"text": "❓ Ayuda"}],
                ],
                "resize_keyboard": True,
                "one_time_keyboard": False,
            }

        return {
            "keyboard": [
                [{"text": "📈 Spreads P2P"}, {"text": "🏛️ Tasa BCV"}],
                [{"text": "📊 Estado"}, {"text": "📑 Cierre Mes"}],
                [{"text": "⚖️ Conciliación"}, {"text": "🔄 Sheets"}],
            ],
            "resize_keyboard": True,
            "one_time_keyboard": False,
        }

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> bool:
        """Confirma la pulsación de un botón interactivo (InlineKeyboardButton)."""
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text
        try:
            res = self._client.post(f"{self.base_url}/answerCallbackQuery", json=payload)
            return res.status_code == 200
        except (httpx.RequestError, OSError):
            return False

    def set_bot_commands(self) -> bool:
        """Registra la lista oficial de comandos en Telegram para el menú nativo."""
        commands = [
            {"command": "id", "description": "🪪 Ver tu ID de Telegram para registro web"},
            {"command": "otp", "description": "🔐 Código OTP para recuperar contraseña"},
            {"command": "spread", "description": "📈 Spreads por banco y arbitraje cruzado"},
            {"command": "bcv", "description": "🏛️ Tasa oficial BCV y brecha cambiaria"},
            {"command": "status", "description": "📊 Estado del bot y modo operativo"},
            {"command": "cierre", "description": "📑 Cierre fiscal mensual en Excel"},
            {"command": "conciliacion", "description": "⚖️ Reconstrucción 6 piezas y balance"},
            {"command": "sheets", "description": "🔄 Sincronizar con Google Sheets"},
            {"command": "cedula", "description": "👤 Consultar titularidad por cédula"},
            {"command": "pause", "description": "⏸️ Pausar operaciones"},
            {"command": "resume", "description": "▶️ Reanudar operaciones"},
            {"command": "ayuda", "description": "❓ Menú de comandos y botones"},
        ]
        try:
            res = self._client.post(f"{self.base_url}/setMyCommands", json={"commands": commands})
            return res.status_code == 200
        except (httpx.RequestError, OSError):
            return False

    def sync_bot_profile_to_db(self, db: Any = None) -> dict[str, str] | None:
        """Consulta getMe y persiste el username público del bot en SystemState (sin secretos)."""
        import json

        if not self.bot_token:
            return None
        try:
            res = self._client.get(f"{self.base_url}/getMe", timeout=httpx.Timeout(4.0, connect=2.5))
            if res.status_code != 200:
                return None
            data = res.json()
            result = data.get("result") or {}
            username = str(result.get("username") or "").strip().lstrip("@")
            first_name = str(result.get("first_name") or "P2P Merchant Bot").strip()
            if not username:
                return None

            profile = {"username": username, "first_name": first_name}
            from src.data.models import SystemState

            own_session = False
            session = db
            if session is None:
                sf = self.session_factory
                if sf is None:
                    try:
                        from src.data.database import SessionLocal

                        sf = SessionLocal
                    except (ImportError, SQLAlchemyError, RuntimeError, OSError):
                        sf = None
                if sf is not None:
                    session = sf()
                    own_session = True

            if session is not None:
                try:
                    row = (
                        session.query(SystemState)
                        .filter(SystemState.key == "telegram_bot_profile")
                        .first()
                    )
                    serialized = json.dumps(profile, ensure_ascii=False)
                    if row is not None:
                        row.value = serialized  # type: ignore[assignment]
                    else:
                        session.add(SystemState(key="telegram_bot_profile", value=serialized))
                    session.commit()
                except SQLAlchemyError:
                    session.rollback()
                finally:
                    if own_session:
                        session.close()
            return profile
        except (httpx.RequestError, ValueError, TypeError, OSError):
            return None

    def send_alert(
        self,
        text: str,
        chat_id: str | None = None,
        parse_mode: str | None = "Markdown",
        reply_markup: dict[str, Any] | None = None,
        max_retries: int = 3,
        timeout_override: float | None = None,
    ) -> bool:
        """Envía una alerta con formato seguro, fallback a texto plano ante error 400 y reintentos ante 429."""
        if not self.bot_token:
            logger.warning("TELEGRAM: Bot token no configurado. Mensaje omitido.")
            return False

        target_chat = chat_id or self.default_chat_id
        if not target_chat:
            logger.warning("TELEGRAM: Chat ID no configurado.")
            return False

        clean_text = sanitize_message(text)

        payload: dict[str, Any] = {
            "chat_id": target_chat,
            "text": clean_text
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup:
            payload["reply_markup"] = reply_markup

        total_attempts = max(1, int(max_retries))
        req_kwargs: dict[str, Any] = {"json": payload}
        if timeout_override is not None and timeout_override > 0:
            req_kwargs["timeout"] = httpx.Timeout(timeout_override, connect=min(3.5, timeout_override))

        # Intentar hasta total_attempts veces con intervalos breves si hay problemas en la red
        for attempt in range(total_attempts):
            try:
                res = self._client.post(f"{self.base_url}/sendMessage", **req_kwargs)
                if res.status_code == 200:
                    logger.info("TELEGRAM: Notificación enviada con éxito.")
                    self.last_error = None
                    return True

                # Caso 1: Error 400 (Bad Request - comúnmente fallo de parseo Markdown por caracteres especiales)
                if res.status_code == 400 and payload.get("parse_mode"):
                    logger.warning("TELEGRAM: Error 400 en parseo de entidades. Reintentando como texto plano...")
                    payload.pop("parse_mode", None)
                    res_fallback = self._client.post(f"{self.base_url}/sendMessage", **req_kwargs)
                    if res_fallback.status_code == 200:
                        logger.info("TELEGRAM: Notificación entregada con éxito tras fallback a texto plano.")
                        self.last_error = None
                        return True
                    else:
                        err_msg = f"HTTP {res_fallback.status_code}: {res_fallback.text}"
                        logger.error(f"TELEGRAM: Fallback también falló: {err_msg}")
                        self.last_error = err_msg
                        return False

                # Caso 2: Error 429 (Flood control / Rate limit)
                if res.status_code == 429:
                    try:
                        data = res.json()
                        retry_after = int(data.get("parameters", {}).get("retry_after", 1))
                    except (ValueError, TypeError, KeyError):
                        retry_after = 1
                    logger.warning(f"TELEGRAM: Rate limit 429 alcanzado. Esperando {retry_after}s...")
                    time.sleep(retry_after)
                    continue

                # Otros errores HTTP (401, 403, 500, etc.)
                err_msg = f"HTTP {res.status_code}: {res.text}"
                logger.error(f"TELEGRAM: {err_msg}")
                self.last_error = err_msg
                return False

            except (httpx.TimeoutException, httpx.NetworkError) as e:
                logger.warning(
                    f"TELEGRAM: Fallo de red temporal (intento {attempt + 1}/{total_attempts}): {e}"
                )
                # Si se configuró un proxy/Worker externo que no responde, intentar fallback directo a api.telegram.org
                if self.api_base_url != "https://api.telegram.org":
                    try:
                        direct_url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
                        res_direct = self._client.post(direct_url, **req_kwargs)
                        if res_direct.status_code == 200:
                            logger.info("TELEGRAM: Notificación entregada vía fallback directo api.telegram.org.")
                            self.last_error = None
                            return True
                    except (httpx.RequestError, OSError):
                        pass
                if attempt < total_attempts - 1:
                    time.sleep(0.8)
                    continue
                err_msg = f"Error de conectividad con Telegram tras {total_attempts} intento(s) ({e})"
                logger.error(f"TELEGRAM: {err_msg}")
                self.last_error = err_msg
                return False
            except (httpx.RequestError, ValueError, TypeError) as e:
                err_msg = str(e)
                logger.error(f"TELEGRAM: Excepción inesperada: {err_msg}")
                self.last_error = err_msg
        return False

    def flush_db_outbox(self, db: Any = None) -> int:
        """Despacha mensajes OTP pendientes encolados en SystemState (puente Web Local -> Bot en Render)."""
        import json

        from src.data.models import SystemState

        own_session = False
        session = db
        if session is None:
            sf = self.session_factory
            if sf is None:
                try:
                    from src.data.database import SessionLocal

                    sf = SessionLocal
                except (ImportError, SQLAlchemyError, RuntimeError, OSError):
                    return 0
            try:
                session = sf()
                own_session = True
            except (SQLAlchemyError, RuntimeError, OSError):
                return 0

        dispatched = 0
        try:
            rows = (
                session.query(SystemState)
                .filter(SystemState.key.like("tg_outbox:%"))
                .all()
            )
            now_ts = time.time()
            for row in rows:
                try:
                    payload = json.loads(str(row.value or "{}"))
                    chat_id = str(payload.get("c", "")).strip()
                    uname = str(payload.get("u", "")).strip()
                    otp = str(payload.get("o", "")).strip()
                    exp = float(payload.get("e", 0))
                    if not chat_id or not otp or (exp > 0 and now_ts > exp):
                        session.delete(row)
                        session.commit()
                        continue

                    sent = self.send_alert(
                        "🔐 *Recuperación de Contraseña*\n\n"
                        f"Hola `{uname}`, tu código de seguridad es:\n"
                        f"👉 `{otp}`\n\n"
                        "Válido por 15 minutos. Si no solicitaste este código, ignora este mensaje.",
                        chat_id=chat_id,
                        max_retries=2,
                        timeout_override=6.0,
                    )
                    if sent:
                        session.delete(row)
                        session.commit()
                        dispatched += 1
                except (ValueError, TypeError, KeyError, SQLAlchemyError):
                    session.rollback()
        except SQLAlchemyError:
            session.rollback()
        finally:
            if own_session and session is not None:
                session.close()
        return dispatched

    def _handle_generate_recovery_otp(self, user_id: int | str | None) -> str:
        """Genera un código OTP de 6 dígitos desde el Bot en Render y lo guarda en la BD compartida."""
        if not user_id:
            return "⚠️ No se pudo identificar tu ID de Telegram."

        from src.api.routes.auth import save_shared_recovery_otp
        from src.data.database import SessionLocal
        from src.data.repositories import UserRepository

        sf = self.session_factory or SessionLocal
        db = sf()
        try:
            repo = UserRepository(db)
            user = repo.get_by_telegram_id(str(user_id).strip())
            if not user or not user.is_active:
                return (
                    "⚠️ Tu ID de Telegram no está vinculado a ninguna cuenta web activa.\n"
                    f"Tu ID es: `{user_id}`."
                )

            otp = "".join([str(secrets.randbelow(10)) for _ in range(6)])
            expires_at = time.time() + 900
            save_shared_recovery_otp(
                db=db,
                username=str(user.username),
                user_id=int(user.id) if user.id is not None else 0,
                otp=otp,
                expires_at=expires_at,
            )
            return (
                "🔐 *Código OTP de Recuperación Web*\n\n"
                f"• Operador: `{user.username}`\n"
                f"• Código OTP (6 dígitos): 👉 `{otp}`\n\n"
                "Ingresa este código en la pestaña *OTP Telegram* de la pantalla de recuperación web (válido por 15 minutos)."
            )
        except (SQLAlchemyError, RuntimeError, ValueError, OSError) as err:
            return f"❌ Error al generar código OTP: {err}"
        finally:
            db.close()

    def send_message(
        self,
        text: str,
        chat_id: str | None = None,
        parse_mode: str | None = "Markdown",
        reply_markup: dict[str, Any] | None = None,
    ) -> bool:
        """Alias para send_alert."""
        return self.send_alert(text=text, chat_id=chat_id, parse_mode=parse_mode, reply_markup=reply_markup)

    def send_alert_async(
        self,
        text: str,
        chat_id: str | None = None,
        parse_mode: str | None = "Markdown",
        reply_markup: dict[str, Any] | None = None,
    ) -> bool:
        """Despacha send_alert en un hilo daemon en segundo plano para no bloquear peticiones HTTP."""
        t = threading.Thread(
            target=self.send_alert,
            kwargs={
                "text": text,
                "chat_id": chat_id,
                "parse_mode": parse_mode,
                "reply_markup": reply_markup,
            },
            daemon=True,
        )
        t.start()
        return True

    def notify_p2p_order_settled(
        self,
        order_number: str,
        trade_type: str,
        crypto_amount: float,
        fiat_amount: float,
        price: float,
        chat_id: str | None = None,
        bcv_rate: float | None = None,
    ) -> bool:
        """Notifica una orden completada con telemetría dual: USD Real y Base Fiscal SENIAT (VES BCV)."""
        tipo_str = "🟢 VENTA P2P" if trade_type.upper() == "SELL" else "🔴 COMPRA P2P"
        rate_info = ""
        if bcv_rate and bcv_rate > 0:
            fiat_bcv_equivalent = crypto_amount * bcv_rate
            diff_fiat = fiat_amount - fiat_bcv_equivalent
            rate_info = (
                f"\n🏛️ *Base Fiscal SENIAT*:\n"
                f"• Tasa Oficial BCV: `{bcv_rate:,.2f} VES/USD`\n"
                f"• Equivalente Legal: `{fiat_bcv_equivalent:,.2f} VES`\n"
                f"• Brecha / Spread Comercial: `{diff_fiat:+,.2f} VES`"
            )

        msg = (
            f"⚡ *{tipo_str} Completada en Binance*\n\n"
            f"• Orden: `{order_number}`\n"
            f"• Volumen: `{crypto_amount:,.2f} USDT`\n"
            f"• Monto Efectivo: `{fiat_amount:,.2f} VES`\n"
            f"• Precio Unitario: `{price:,.2f} VES/USDT`"
            f"{rate_info}"
        )
        return self.send_alert(msg, chat_id=chat_id)

    def send_document(
        self,
        file_path: str,
        caption: str | None = None,
        chat_id: str | None = None,
        parse_mode: str | None = "Markdown",
    ) -> bool:

        """Envía un archivo binario (ej. .xlsx) al chat de Telegram con sanitización de caption."""
        if self.is_paused:
            logger.info("TELEGRAM: Notificador pausado, omitiendo envío de documento.")
            return False

        if not os.path.exists(file_path):
            self.last_error = f"Archivo no encontrado: {file_path}"
            logger.error(f"TELEGRAM: {self.last_error}")
            return False

        target_chat = chat_id or self.default_chat_id
        if not target_chat:
            self.last_error = "No hay un chat_id configurado para enviar el documento."
            logger.warning(f"TELEGRAM: {self.last_error}")
            return False

        sanitized_caption = sanitize_message(caption) if caption else ""
        data: dict[str, Any] = {"chat_id": target_chat}
        if sanitized_caption:
            data["caption"] = sanitized_caption
        if parse_mode:
            data["parse_mode"] = parse_mode

        filename = os.path.basename(file_path)

        for attempt in range(3):
            try:
                with open(file_path, "rb") as f:
                    file_bytes = f.read()
                files = {"document": (filename, file_bytes, "application/octet-stream")}
                res = self._client.post(f"{self.base_url}/sendDocument", data=data, files=files)
                if res.status_code == 200:
                    logger.info(f"TELEGRAM: Documento '{filename}' enviado con éxito.")
                    self.last_error = None
                    return True

                if res.status_code == 400 and data.get("parse_mode"):
                    logger.warning("TELEGRAM: Error 400 en parseo de entidades de caption. Reintentando sin parse_mode...")
                    data.pop("parse_mode", None)
                    res_fallback = self._client.post(f"{self.base_url}/sendDocument", data=data, files=files)
                    if res_fallback.status_code == 200:
                        logger.info(f"TELEGRAM: Documento '{filename}' entregado con éxito tras fallback.")
                        self.last_error = None
                        return True
                    else:
                        err_msg = f"HTTP {res_fallback.status_code}: {res_fallback.text}"
                        self.last_error = err_msg
                        return False

                if res.status_code == 429:
                    try:
                        resp_data = res.json()
                        retry_after = int(resp_data.get("parameters", {}).get("retry_after", 1))
                    except (ValueError, TypeError, KeyError):
                        retry_after = 1
                    time.sleep(retry_after)
                    continue

                err_msg = f"HTTP {res.status_code}: {res.text}"
                logger.error(f"TELEGRAM: Error enviando documento: {err_msg}")
                self.last_error = err_msg
                return False

            except (httpx.TimeoutException, httpx.NetworkError) as e:
                logger.warning(f"TELEGRAM: Fallo de red temporal al enviar documento (intento {attempt + 1}/3): {e}")
                if attempt < 2:
                    time.sleep(1.0)
                    continue
                err_msg = f"Error de conectividad al enviar documento tras 3 intentos ({e})"
                logger.error(f"TELEGRAM: {err_msg}")
                self.last_error = err_msg
                return False
            except (OSError, httpx.RequestError, ValueError, TypeError) as e:
                err_msg = str(e)
                logger.error(f"TELEGRAM: Excepción inesperada enviando documento: {err_msg}")
                self.last_error = err_msg
                return False
        return False

    def is_user_authorized(self, user_id: int | str | None) -> bool:
        """Verifica si un remitente de comando está registrado y activo en el sistema."""
        if user_id is None:
            return False
        return self.get_user_role(user_id) != "NONE"

    def handle_command(self, user_id: int | str | None, command: str) -> str:
        """Procesa comandos respetando permisos RBAC (ADMIN, TRADER, INVITADO)."""
        role = self.get_user_role(user_id)
        if role == "NONE":
            logger.warning(f"Intento de comando no autorizado por user_id={user_id}")
            return (
                f"⛔ *Acceso denegado*. Usuario no autorizado.\n"
                f"Tu ID de Telegram es: `{user_id}`.\n"
                f"Añádelo a `TELEGRAM_ALLOWED_USER_IDS` o solicita autorización al Administrador."
            )

        # Mapeo de botones de texto (Persistent Reply Keyboard)
        text_menu_map = {
            "📈 spreads p2p": "/spread",
            "📈 spreads & arbitraje": "/spread",
            "📊 matriz spreads": "/matriz",
            "📊 matriz arbitraje": "/matriz",
            "📊 matriz": "/matriz",
            "📈 matriz de spreads": "/matriz",
            "🏛️ tasa bcv": "/bcv",
            "📊 estado": "/status",
            "📊 estado bot": "/status",
            "📊 estado del sistema": "/status",
            "📑 cierre mes": "/cierre",
            "📑 cierre fiscal": "/cierre",
            "⚖️ conciliación": "/conciliacion",
            "🔄 sheets": "/sheets",
            "🔄 sync sheets": "/sheets",
            "🔄 sincronizar sheets": "/sheets",
            "❓ ayuda": "/ayuda",
        }
        clean_text_lower = command.strip().lower()
        if clean_text_lower in text_menu_map:
            clean_cmd_str = text_menu_map[clean_text_lower]
        else:
            clean_cmd_str = command.strip()

        cmd = clean_cmd_str.split()[0].lower() if clean_cmd_str else ""

        if cmd in ("/id", "/mi_id", "/myid") or clean_cmd_str.lower().startswith("/start id"):
            uid_text = str(user_id).strip() if user_id is not None else "-"
            return (
                "🪪 *Tu ID de Telegram para Registro Web*\n\n"
                f"• Tu ID numérico es:\n👉 `{uid_text}`\n\n"
                "Toca el número de arriba para copiarlo y pégalo en el campo *ID de Telegram* del registro."
            )

        if cmd in ("/otp", "/codigo", "/recuperar", "/clave"):
            return self._handle_generate_recovery_otp(user_id=user_id)

        # --- Aislamiento estricto para INVITADO ---
        if role == "INVITADO":
            if cmd in ("/spread", "/arbitraje", "/margen", "/matriz", "/matriz_spreads"):
                return self._handle_spread_monitor(clean_cmd_str)
            elif cmd in ("/bcv", "/tasa", "/dolar_bcv"):
                return self._handle_bcv_query()
            elif cmd in ("/status", "/estado"):
                return (
                    "🤖 *Estado del Bot*: 🟢 EN LÍNEA\n"
                    "• Modo: 👁️ Invitado (Acceso de Solo Lectura a Spreads y Tasa BCV)\n"
                    "• Servicios: Operativos"
                )
            elif cmd in ("/help", "/ayuda", "/start", "/menu"):
                return (
                    "🤖 *P2P Merchant Bot — Modo Invitado*:\n\n"
                    "• `/spread`: Monitor de spreads por banco y arbitraje cruzado\n"
                    "• `/bcv`: Consultar cotización oficial BCV y brecha cambiaria\n"
                    "• `/status`: Ver estado de disponibilidad del bot\n"
                    "• `/ayuda`: Mostrar este menú de ayuda\n\n"
                    "💡 *Tip*: Usa los botones táctiles en la parte inferior."
                )
            else:
                return "⛔ *Acceso Restringido*: Esta opción está reservada para Traders y Administradores."

        # --- Restricciones para TRADER ---
        if role == "TRADER" and cmd in (
            "/pause", "/resume", "/usuarios", "/users", "/autorizar", "/aprobar",
            "/promover", "/promote", "/rol", "/role", "/revocar", "/bloquear"
        ):
            return "⛔ *Acceso Restringido*: Esta opción está reservada únicamente para el Administrador del sistema."

        # --- Comandos Administrativos (ADMIN únicamente) ---
        if cmd in ("/usuarios", "/users"):
            if role != "ADMIN":
                return "⛔ *Acceso Restringido*: Esta opción está reservada únicamente para el Administrador del sistema."
            return self._handle_admin_list_users()
        elif cmd in ("/autorizar", "/aprobar", "/promover", "/promote", "/rol", "/role"):
            if role != "ADMIN":
                return "⛔ *Acceso Restringido*: Esta opción está reservada únicamente para el Administrador del sistema."
            return self._handle_admin_authorize_user(clean_cmd_str)
        elif cmd in ("/revocar", "/bloquear"):
            if role != "ADMIN":
                return "⛔ *Acceso Restringido*: Esta opción está reservada únicamente para el Administrador del sistema."
            return self._handle_admin_revoke_user(clean_cmd_str)

        # --- Comandos Generales (ADMIN y TRADER) ---
        if cmd in ("/status", "/estado"):
            paused_now = self.is_paused
            if self.session_factory is not None:
                db_st = self.session_factory()
                try:
                    from src.data.database import get_bot_paused_state

                    paused_now = paused_now or get_bot_paused_state(db_st)
                finally:
                    db_st.close()
            state = "⏸️ PAUSADO" if paused_now else "🟢 ACTIVO"
            mode = "🧪 SANDBOX (Simulación Activa)" if self.use_sandbox else "🔴 PRODUCCIÓN (Binance Real)"
            return f"🤖 *Estado del Bot*: {state}\nModo: {mode}\nRol Operativo: `{role}`\nServicios: OK"
        elif cmd == "/pause":
            self.is_paused = True
            self._sync_pause_state_to_db(True)
            logger.warning("Bot pausado mediante comando de Telegram.")
            return "⏸️ Operaciones del bot pausadas exitosamente."
        elif cmd == "/resume":
            self.is_paused = False
            self._sync_pause_state_to_db(False)
            logger.info("Bot reanudado mediante comando de Telegram.")
            return "▶️ Operaciones del bot reanudadas."
        elif cmd == "/report":
            return "📊 Para generar el reporte detallado, ingrese al Dashboard Streamlit o ejecute el exportador fiscal."
        elif cmd in ("/keys", "/claves", "/ai_status"):
            return "🔑 Usa `/keys` o pregúntale al bot '¿cuál es el estado de las claves?' para ver la telemetría en vivo."
        elif cmd in ("/bcv", "/tasa", "/dolar_bcv"):
            return self._handle_bcv_query()
        elif cmd in ("/sheets", "/sync_sheets", "/hojas"):
            return self._handle_sheets_sync(user_id=user_id)
        elif cmd in ("/sheets_id", "/link_sheet", "/vincular_sheet"):
            return self._handle_sheets_link(user_id=user_id, command=clean_cmd_str)
        elif cmd.startswith("/vtype:"):
            return self._handle_voucher_type_action(user_id=user_id, command=clean_cmd_str)
        elif cmd in ("/sheets_compliance", "/compliance_sheets"):


            return self._handle_compliance_sheets_sync()
        elif cmd in ("/cierre", "/cierre_mensual"):
            return self._handle_monthly_close(clean_cmd_str, user_id=user_id)
        elif cmd in ("/cedula", "/identidad", "/consultar_cedula"):
            return self._handle_cedula_lookup(clean_cmd_str)
        elif cmd in ("/cedulas", "/directorio_cedulas", "/historial_cedulas"):
            return self._handle_list_cedulas()
        elif cmd in ("/guardar_cedula", "/registrar_cedula", "/agregar_cedula"):
            return self._handle_save_cedula(clean_cmd_str)
        elif cmd in ("/conciliacion", "/reconciliacion", "/reconstruccion"):
            return self._handle_fiscal_reconciliation(clean_cmd_str, user_id=user_id)
        elif cmd in ("/spread", "/arbitraje", "/margen", "/matriz", "/matriz_spreads"):
            return self._handle_spread_monitor(clean_cmd_str)
        elif cmd in ("/help", "/ayuda", "/start", "/menu"):
            if role == "ADMIN":
                return (
                    "🤖 *P2P Merchant Bot — Menú de Administrador*:\n\n"
                    "• `/spread`: Monitor de spreads por banco y arbitraje cruzado\n"
                    "• `/bcv`: Consultar cotización oficial BCV y brecha cambiaria\n"
                    "• `/status`: Ver estado y modo operativo del bot\n"
                    "• `/cierre`: Generar y enviar cierre fiscal mensual en Excel\n"
                    "• `/conciliacion`: Resumen de 6 piezas fiscales y balance\n"
                    "• `/sheets`: Sincronizar y obtener enlace de Google Sheets\n"
                    "• `/sheets_compliance`: Expediente de Compliance en Google Sheets\n"
                    "• `/cedula V12345678`: Consultar titular por cédula (MetaP2P/SENIAT)\n"
                    "• `/cedulas`: Ver directorio de cédulas guardadas en base de datos\n"
                    "• `/guardar_cedula V12345678 NOMBRE`: Registrar identidad local\n"
                    "• `/usuarios`: Listar usuarios y roles en el sistema\n"
                    "• `/autorizar ID ROL`: Conceder rol (`ADMIN`, `TRADER`, `INVITADO`)\n"
                    "• `/revocar ID`: Revocar acceso a un usuario\n"
                    "• `/pause` / `/resume`: Control de actividad del bot\n\n"
                    "💡 *Tip*: Puedes tocar directamente los botones interactivos abajo para ejecutar acciones sin escribir."
                )
            else:
                return (
                    "🤖 *P2P Merchant Bot — Menú de Operaciones (Trader)*:\n\n"
                    "• `/spread`: Monitor de spreads por banco y arbitraje cruzado\n"
                    "• `/bcv`: Consultar cotización oficial BCV y brecha cambiaria\n"
                    "• `/status`: Ver estado y modo operativo del bot\n"
                    "• `/cierre`: Generar y enviar cierre fiscal mensual en Excel\n"
                    "• `/conciliacion`: Resumen de 6 piezas fiscales y balance\n"
                    "• `/sheets`: Sincronizar y obtener enlace de Google Sheets\n"
                    "• `/sheets_compliance`: Expediente de Compliance en Google Sheets\n"
                    "• `/cedula V12345678`: Consultar titular por cédula (MetaP2P/SENIAT)\n"
                    "• `/cedulas`: Ver directorio de cédulas guardadas en base de datos\n"
                    "• `/guardar_cedula V12345678 NOMBRE`: Registrar identidad local\n"
                    "• `/keys`: Ver estado y cuota del pool de claves de IA\n\n"
                    "💡 *Tip*: Puedes tocar directamente los botones interactivos abajo para ejecutar acciones sin escribir."
                )
        else:
            return f"❓ Comando no reconocido: {command}. Usa /ayuda para ver los disponibles."

    def _handle_admin_list_users(self) -> str:
        """Lista todos los usuarios activos combinando variables de entorno (.env / Render) y Base de Datos."""
        sf = self.session_factory
        if sf is None:
            try:
                from src.data.database import SessionLocal
                sf = SessionLocal
            except (ImportError, SQLAlchemyError, RuntimeError, OSError):
                sf = None

        static_admins: set[str] = {str(uid).strip() for uid in self.allowed_user_ids if str(uid).strip()}
        if self.default_chat_id and self.default_chat_id.strip():
            static_admins.add(self.default_chat_id.strip())
        static_traders: set[str] = {
            str(uid).strip()
            for uid in getattr(self, "trader_user_ids", [])
            if str(uid).strip() and str(uid).strip() not in static_admins
        }

        if sf is None:
            if not static_admins and not static_traders:
                return "⚠️ Base de datos no disponible y sin usuarios en variables de entorno."
            lines = ["👥 *Operadores Activos (Entorno .env)*:\n"]
            for admin_id in sorted(static_admins):
                lines.append(f"• *admin_{admin_id}* (ID: `{admin_id}`) | Rol: `ADMIN` | 🟢 Activo | 🛡️ Blindado (.env)")
            for trader_id in sorted(static_traders):
                lines.append(f"• *tg_{trader_id}* (ID: `{trader_id}`) | Rol: `TRADER` | 🟢 Activo | 🛡️ Blindado (.env)")
            return "\n".join(lines)

        db = sf()
        try:
            from src.data.repositories import UserRepository
            from src.security.auth_service import AuthService

            repo = UserRepository(db)

            # Sincronizar automáticamente en BD los IDs blindados en .env tras reinicios de contenedor
            for admin_id in sorted(static_admins):
                if not repo.get_by_telegram_id(admin_id):
                    uname = "admin" if not repo.get_by_username("admin") else f"admin_{admin_id}"
                    repo.create_user(
                        username=uname,
                        password_hash=AuthService.hash_password(secrets.token_urlsafe(32)),
                        role="ADMIN",
                        telegram_id=admin_id,
                        is_active=True,
                    )

            for trader_id in sorted(static_traders):
                existing = repo.get_by_telegram_id(trader_id)
                if not existing:
                    uname = f"tg_{trader_id}"
                    if repo.get_by_username(uname):
                        uname = f"trader_{trader_id}"
                    repo.create_user(
                        username=uname,
                        password_hash=AuthService.hash_password(secrets.token_urlsafe(32)),
                        role="TRADER",
                        telegram_id=trader_id,
                        is_active=True,
                    )
                elif str(existing.role).upper() not in ("ADMIN", "TRADER"):
                    repo.update_role(cast(int, existing.id), "TRADER")

            users = repo.list_all()
            if not users:
                return "👥 No hay usuarios registrados en la base de datos ni en variables de entorno."

            from src.data.repositories import SecurityRepository

            sec_repo = SecurityRepository(db)
            lines = ["👥 *Usuarios Registrados en el Sistema (Estatus Operativo)*:\n"]
            for u in users:
                status = "🟢 Activo" if u.is_active else "🔴 Inactivo"
                tg_raw = str(u.telegram_id).strip() if u.telegram_id else ""
                tg = f"`{tg_raw}`" if tg_raw else "Sin Telegram"
                origin = (
                    "🛡️ Blindado (.env)"
                    if tg_raw and (tg_raw in static_admins or tg_raw in static_traders)
                    else "💾 Solo BD"
                )
                effective_role = (
                    "ADMIN"
                    if tg_raw in static_admins
                    else ("TRADER" if tg_raw in static_traders and str(u.role) == "INVITADO" else str(u.role))
                )
                has_api = sec_repo.get_secret(f"user_{u.id}:binance_api_key") is not None
                has_sheet = bool(u.google_sheet_id and str(u.google_sheet_id).strip())
                api_badge = "🟢 API Conectada" if has_api else "⚪ Sin API"
                sheet_badge = "🟢 Sheets OK" if has_sheet else "⚪ Sin Sheets"
                lines.append(
                    f"• *{u.username}* (ID: {tg}) | Rol: `{effective_role}` | {status} | {api_badge} | {sheet_badge} | {origin}"
                )
            lines.append("\n🔒 _Los saldos y órdenes de cada operador son confidenciales y están aislados._")
            return "\n".join(lines)
        except (SQLAlchemyError, RuntimeError, OSError, KeyError, ValueError) as e:
            logger.error(f"Error listando usuarios: {e}")
            return f"⚠️ Error consultando lista de usuarios: {e}"
        finally:
            db.close()

    def _handle_admin_authorize_user(self, cmd_str: str) -> str:
        """Autoriza o cambia el rol de un usuario existente o crea uno nuevo."""
        parts = cmd_str.split()
        if len(parts) < 3:
            return (
                "ℹ️ *Uso incorrecto*:\n"
                "Formato: `/autorizar <telegram_id_o_username> <ADMIN|TRADER|INVITADO>`\n"
                "Ejemplo: `/autorizar 8888 TRADER`"
            )
        target_id = parts[1].strip()
        target_role = parts[2].strip().upper()
        if target_role not in ("ADMIN", "TRADER", "INVITADO"):
            return f"⚠️ Rol inválido: `{target_role}`. Roles permitidos: `ADMIN`, `TRADER`, `INVITADO`."

        sf = self.session_factory
        if sf is None:
            try:
                from src.data.database import SessionLocal
                sf = SessionLocal
            except (ImportError, SQLAlchemyError, RuntimeError, OSError):
                return "⚠️ Base de datos no disponible."

        db = sf()
        try:
            from src.data.repositories import UserRepository
            from src.security.auth_service import AuthService
            repo = UserRepository(db)
            user = repo.get_by_telegram_id(target_id)
            if not user:
                user = repo.get_by_username(target_id)

            if user:
                repo.update_role(cast(int, user.id), target_role)
                repo.set_active_status(cast(int, user.id), True)
                db.commit()

                # Notificar directamente al usuario sobre la asignación/promoción de su nuevo rol
                target_tg = user.telegram_id or (target_id if target_id.isdigit() else None)
                if target_tg:
                    try:
                        self.send_alert(
                            f"🎉 *¡Tu rol en P2P Merchant Bot ha sido actualizado!*\n\n"
                            f"Un Administrador ha asignado tu cuenta al rol: `{target_role}`.\n"
                            f"Estado: 🟢 Activo.\n\n"
                            f"Envía `/ayuda` para conocer tus comandos disponibles o utiliza los botones interactivos.",
                            chat_id=str(target_tg),
                            reply_markup=self.get_persistent_menu_markup(role=target_role),
                        )
                    except (httpx.RequestError, OSError, ValueError, RuntimeError, KeyError) as ex_notify:
                        logger.warning(f"No se pudo enviar notificación de promoción a {target_tg}: {ex_notify}")

                return f"✅ Usuario `{user.username}` (`{target_id}`) actualizado exitosamente al rol `{target_role}`."
            else:
                username = f"tg_{target_id}"
                temp_hash = AuthService.hash_password(secrets.token_urlsafe(32))
                new_user = repo.create_user(
                    username=username,
                    password_hash=temp_hash,
                    role=target_role,
                    telegram_id=target_id,
                    is_active=True
                )
                db.commit()

                # Notificar directamente al usuario recién creado y autorizado
                target_tg = target_id if target_id.isdigit() else None
                if target_tg:
                    try:
                        self.send_alert(
                            f"🎉 *¡Acceso Aprobado en P2P Merchant Bot!*\n\n"
                            f"Tu solicitud de acceso ha sido aceptada por un Administrador con el rol: `{target_role}`.\n"
                            f"Estado: 🟢 Activo.\n\n"
                            f"Envía `/ayuda` o pulsa uno de los botones abajo para comenzar a operar.",
                            chat_id=str(target_tg),
                            reply_markup=self.get_persistent_menu_markup(role=target_role),
                        )
                    except (httpx.RequestError, OSError, ValueError, RuntimeError, KeyError) as ex_notify:
                        logger.warning(f"No se pudo enviar notificación de bienvenida a {target_tg}: {ex_notify}")

                return f"✅ Usuario `{new_user.username}` (`{target_id}`) autorizado exitosamente con rol `{target_role}`."
        except (SQLAlchemyError, RuntimeError, OSError, KeyError, ValueError) as e:
            db.rollback()
            logger.error(f"Error autorizando usuario: {e}")
            return f"⚠️ Error al autorizar usuario: {e}"
        finally:
            db.close()

    def _handle_admin_revoke_user(self, cmd_str: str) -> str:
        """Revoca el acceso desactivando a un usuario."""
        parts = cmd_str.split()
        if len(parts) < 2:
            return (
                "ℹ️ *Uso incorrecto*:\n"
                "Formato: `/revocar <telegram_id_o_username>`\n"
                "Ejemplo: `/revocar 8888`"
            )
        target_id = parts[1].strip()

        sf = self.session_factory
        if sf is None:
            try:
                from src.data.database import SessionLocal
                sf = SessionLocal
            except (ImportError, SQLAlchemyError, RuntimeError, OSError):
                return "⚠️ Base de datos no disponible."

        db = sf()
        try:
            from src.data.repositories import UserRepository
            repo = UserRepository(db)
            user = repo.get_by_telegram_id(target_id)
            if not user:
                user = repo.get_by_username(target_id)

            if not user:
                if target_id.isdigit():
                    from src.security.auth_service import AuthService

                    user = repo.create_user(
                        username=f"tg_{target_id}",
                        password_hash=AuthService.hash_password(secrets.token_urlsafe(32)),
                        role="INVITADO",
                        telegram_id=target_id,
                        is_active=False,
                    )
                else:
                    return f"⚠️ No se encontró al usuario `{target_id}` en la base de datos."
            else:
                repo.set_active_status(cast(int, user.id), False)
            db.commit()

            # Notificar al usuario sobre la revocación de su acceso
            target_tg = user.telegram_id or (target_id if target_id.isdigit() else None)
            if target_tg:
                try:
                    self.send_alert(
                        "🛑 *Notificación de Seguridad*: Tu acceso al P2P Merchant Bot ha sido suspendido o revocado por un Administrador.",
                        chat_id=str(target_tg),
                    )
                except (httpx.RequestError, OSError, ValueError, RuntimeError, KeyError) as ex_notify:
                    logger.warning(f"No se pudo enviar notificación de revocación a {target_tg}: {ex_notify}")

            return f"🛑 Acceso del usuario `{user.username}` (`{target_id}`) revocado exitosamente (desactivado)."
        except (SQLAlchemyError, RuntimeError, OSError, KeyError, ValueError) as e:
            db.rollback()
            logger.error(f"Error revocando usuario: {e}")
            return f"⚠️ Error al revocar usuario: {e}"
        finally:
            db.close()

    def _handle_voucher_type_action(self, user_id: int | str | None, command: str) -> str:
        """Maneja el clic de botón interactivo para asignar movimiento: /vtype:<voucher_id>:<DEBIT|CREDIT>."""
        from src.data.database import SessionLocal
        from src.data.repositories import BankVoucherRepository, UserRepository

        try:
            _, vid_str, action = command.strip().split(":")
            voucher_id = int(vid_str)
            action = action.upper()
        except (ValueError, IndexError):
            return "⚠️ Formato de acción de comprobante inválido."

        sf = self.session_factory or SessionLocal
        db = sf()
        try:
            repo = BankVoucherRepository(db)
            voucher = repo.get_by_id(voucher_id)
            if not voucher:
                return f"⚠️ Comprobante #{voucher_id} no encontrado en el sistema."

            voucher.movement_type = action  # type: ignore[assignment]
            if action == "CREDIT":
                voucher.bank_fee_ves = 0.0  # type: ignore[assignment]
                voucher.total_debited_ves = float(cast(float, voucher.amount_ves) or 0.0)  # type: ignore[assignment]
            repo.update(voucher)

            label = "🟢 Venta P2P (Abono recibido en tu cuenta)" if action == "CREDIT" else "🔴 Compra P2P (Pago enviado desde tu cuenta)"

            # Si el usuario tiene Google Sheet, sincronizar la actualización
            sheet_notice = ""
            if user_id:
                u_repo = UserRepository(db)
                u = u_repo.get_by_telegram_id(str(user_id))
                if u and u.google_sheet_id:
                    try:
                        from config.settings import Settings
                        from src.reporting.sheets_exporter import SheetsExporter

                        app_settings = Settings()
                        exporter = SheetsExporter(
                            credentials_path=app_settings.GOOGLE_CREDENTIALS_FILE,
                            credentials_json=app_settings.GOOGLE_SERVICE_ACCOUNT_JSON,
                        )
                        dt_str = voucher.voucher_date.strftime("%Y-%m-%d %H:%M:%S") if voucher.voucher_date else ""
                        exporter.append_voucher_entry(
                            sheet_id=str(u.google_sheet_id),
                            date_time_str=dt_str,
                            bank_name=str(voucher.bank_name),
                            reference_number=str(voucher.reference_number),
                            amount_ves=float(cast(float, voucher.amount_ves) or 0.0),
                            sender_id=str(voucher.sender_id) if voucher.sender_id else None,
                            sender_name=str(voucher.sender_name) if voucher.sender_name else None,
                            payment_method=str(voucher.payment_method),
                            order_number=str(voucher.associated_order_number) if voucher.associated_order_number else None,
                            status=f"{voucher.verification_status} ({action})",
                            bank_fee_ves=float(cast(float, voucher.bank_fee_ves) or 0.0),
                            concept=str(voucher.concept) if voucher.concept else None,
                        )
                        sheet_notice = "\n• Google Sheet: 🟢 Fila sincronizada exitosamente."
                    except (OSError, ValueError, TypeError, KeyError) as e:
                        logger.warning(f"Error sincronizando callback a Google Sheet: {e}")

            return (
                f"✅ *Comprobante #{voucher.id} clasificado*\n\n"
                f"• Banco: *{voucher.bank_name}*\n"
                f"• Referencia: `{voucher.reference_number}`\n"
                f"• Monto: `{voucher.amount_ves:,.2f} VES`\n"
                f"• Operación: {label}"
                f"{sheet_notice}"
            )
        except (SQLAlchemyError, OSError, ValueError, KeyError) as e:
            logger.error(f"Error actualizando tipo de comprobante: {e}")
            return f"❌ Error guardando el tipo de operación: {e}"
        finally:
            db.close()

    def _handle_sheets_link(self, user_id: int | str | None, command: str) -> str:
        """Permite al trader vincular su Google Sheet personal con /sheets_id <enlace_o_id>."""
        import os
        import re

        from config.settings import Settings
        from src.data.database import SessionLocal
        from src.data.repositories import UserRepository
        from src.reporting.sheets_exporter import SheetsExporter

        creds_json: str | None = None
        creds_file: str = "config/google_credentials.json"
        try:
            settings = Settings()
            creds_json = settings.GOOGLE_SERVICE_ACCOUNT_JSON
            creds_file = settings.GOOGLE_CREDENTIALS_FILE
        except (ValueError, KeyError, OSError, RuntimeError):
            creds_json = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")
            creds_file = os.getenv("GOOGLE_CREDENTIALS_FILE", "config/google_credentials.json")

        exporter = SheetsExporter(credentials_path=creds_file, credentials_json=creds_json)
        system_email = exporter.client_email or "bot-p2p@iam.gserviceaccount.com"

        parts = command.strip().split(maxsplit=1)
        if len(parts) < 2:
            return (
                "📊 *Vincular mi Google Sheet Personal*\n\n"
                "Sigue estos 3 pasos rápidos:\n"
                "1️⃣ Crea una hoja en blanco en [sheets.new](https://sheets.new).\n"
                "2️⃣ Pulsa el botón **Compartir** y añade este correo como **Editor** (tócalo para copiar):\n"
                f"`{system_email}`\n"
                "3️⃣ Envía el comando con el enlace de tu hoja:\n"
                "`/sheets_id https://docs.google.com/spreadsheets/d/...`\n\n"
                "💡 *¿Prefieres 1 Clic?* También puedes vincularte con tu cuenta de Google Drive desde tu panel en la Web."
            )


        raw_input = parts[1].strip()
        match = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", raw_input)
        sheet_id = match.group(1) if match else raw_input

        db = SessionLocal()
        try:
            repo = UserRepository(db)
            user = repo.get_by_telegram_id(str(user_id)) if user_id else None
            if not user:
                return (
                    f"⛔ Tu Telegram ID (`{user_id}`) no está vinculado a una cuenta de Trader.\n\n"
                    "👉 Inicia sesión en la plataforma Web y coloca tu Telegram ID en tu Perfil."
                )

            user.google_sheet_id = sheet_id  # type: ignore[assignment]
            user.google_auth_type = "SERVICE_ACCOUNT"  # type: ignore[assignment]
            db.commit()

            sheet_url = SheetsExporter.get_sheet_url(sheet_id)
            return (
                f"✅ *Google Sheet Vinculado Exitosamente*\n\n"
                f"• Trader: *{user.username}*\n"
                f"• Sheet ID: `{sheet_id}`\n\n"
                f"Cada comprobante que envíes por foto se registrará automáticamente en tu Libro Diario.\n\n"
                f"🔗 [Abrir mi Google Sheet]({sheet_url})"
            )

        except (SQLAlchemyError, OSError, ValueError, TypeError, KeyError) as e:
            logger.error(f"Error vinculando Google Sheet por Telegram: {e}")
            return f"❌ Error guardando el ID del documento: {e}"
        finally:
            db.close()


    def _handle_sheets_sync(self, user_id: int | str | None = None) -> str:
        """Sincroniza el histórico fiscal con Google Sheets y retorna el estado con enlace directo."""
        import os

        from sqlalchemy.exc import SQLAlchemyError

        from config.settings import Settings
        from src.data.database import SessionLocal
        from src.data.repositories import OrderRepository, UserRepository
        from src.reporting.sheets_exporter import SheetsExporter
        from src.reporting.tax_engine import FIFOCostMethod

        sheet_id: str | None = None
        creds_json: str | None = None
        creds_file: str = "config/google_credentials.json"

        try:
            settings = Settings()
            sheet_id = settings.GOOGLE_SHEET_ID
            creds_json = settings.GOOGLE_SERVICE_ACCOUNT_JSON
            creds_file = settings.GOOGLE_CREDENTIALS_FILE
        except (ValueError, KeyError, OSError, RuntimeError):
            sheet_id = os.getenv("GOOGLE_SHEET_ID")
            creds_json = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")
            creds_file = os.getenv("GOOGLE_CREDENTIALS_FILE", "config/google_credentials.json")

        sf = self.session_factory or SessionLocal
        db = sf()
        try:
            db_user_id: int | None = None
            u = None
            # Si el usuario tiene una hoja personal configurada en su perfil, priorizarla
            if user_id:
                try:
                    u_repo = UserRepository(db)
                    u = u_repo.get_by_telegram_id(str(user_id))
                    if u:
                        db_user_id = int(cast(int, u.id))
                        if u.google_sheet_id:
                            sheet_id = str(u.google_sheet_id)
                except (SQLAlchemyError, RuntimeError, OSError):
                    pass

            if not sheet_id:
                exporter = SheetsExporter(credentials_path=creds_file, credentials_json=creds_json)
                system_email = exporter.client_email or "bot-p2p@iam.gserviceaccount.com"
                return (
                    "⚠️ *Aún no has vinculado tu Google Sheet personal*\n\n"
                    "Para vincularlo en 1 minuto:\n"
                    "1️⃣ Abre [sheets.new](https://sheets.new) y pulsa **Compartir** con:\n"
                    f"`{system_email}`\n"
                    "2️⃣ Envía el comando con el enlace:\n"
                    "`/sheets_id https://docs.google.com/spreadsheets/d/...`"
                )

            repo = OrderRepository(db)
            completed_orders = repo.list_completed(user_id=db_user_id)
            if not completed_orders:
                return "ℹ️ No hay órdenes completadas para sincronizar en Google Sheets."

            fifo = FIFOCostMethod()
            results = fifo.process_orders(completed_orders)

            if u is not None and str(getattr(u, "google_auth_type", "") or "") == "OAUTH2":
                from src.api.routes.settings import build_user_sheets_exporter
                exporter = build_user_sheets_exporter(u, settings, db)
            else:
                exporter = SheetsExporter(
                    credentials_path=creds_file,
                    credentials_json=creds_json,
                )
            success = exporter.export(sheet_id, results)
            sheet_url = SheetsExporter.get_sheet_url(sheet_id)

            if success:
                total_profit_ves = sum(r.net_profit_fiat for r in results)
                total_profit_usd = sum(r.net_profit_usd for r in results)
                return (
                    f"📊 *Google Sheets Sincronizado Exitosamente*\n\n"
                    f"• Órdenes sincronizadas: `{len(results)}`\n"
                    f"• Ganancia Consolidada: `{total_profit_ves:,.2f} VES` (`${total_profit_usd:,.2f} USD`)\n\n"
                    f"🔗 [Abrir en Google Sheets]({sheet_url})"
                )
            else:
                error_detail = exporter.last_error or "Verifica que la cuenta de servicio tenga permisos de Editor sobre el documento."
                return (
                    f"❌ *Error al sincronizar con Google Sheets*:\n\n"
                    f"⚠️ {error_detail}\n\n"
                    f"🔗 [Ver Hoja]({sheet_url})"
                )
        except (SQLAlchemyError, OSError, ValueError, KeyError, RuntimeError) as e:
            logger.error(f"Error ejecutando /sheets: {e}")
            return f"❌ Error interno sincronizando Google Sheets: {e}"
        finally:
            db.close()

    def _sync_pause_state_to_db(self, paused: bool) -> None:
        """Sincroniza el estado de pausa en base de datos para coherencia con la API Web y el Engine."""
        from src.data.database import SessionLocal, set_bot_paused_state

        sf = self.session_factory
        if sf is None:
            set_bot_paused_state(paused, None)
            try:
                sf = SessionLocal
            except (ImportError, SQLAlchemyError, RuntimeError, OSError):
                return

        db = sf()
        try:
            set_bot_paused_state(paused, db)
        except (SQLAlchemyError, RuntimeError, OSError):
            pass
        finally:
            db.close()

    def _handle_monthly_close(self, command: str, user_id: int | str | None = None) -> str:
        """Procesa el comando /cierre [YYYY-MM] y despacha el archivo Excel a Telegram."""
        from src.data.database import SessionLocal
        from src.reporting.monthly_closer import MonthlyFiscalCloser

        parts = command.strip().split()
        now = datetime.now(UTC)
        year = now.year
        month = now.month

        # Por defecto el cierre es del mes anterior, o del mes especificado en el comando
        if len(parts) > 1:
            arg = parts[1]
            try:
                if "-" in arg:
                    y_str, m_str = arg.split("-")
                    year = int(y_str)
                    month = int(m_str)
                else:
                    month = int(arg)
            except (ValueError, TypeError):
                return "⚠️ Formato inválido. Usa `/cierre` (mes anterior) o `/cierre YYYY-MM` (ej. `/cierre 2026-09`)."
        else:
            # Mes anterior por defecto
            if month == 1:
                year -= 1
                month = 12
            else:
                month -= 1

        sf = self.session_factory or SessionLocal
        closer = MonthlyFiscalCloser(
            session_factory=sf,
            notifier=self,
            output_dir=tempfile.gettempdir(),
        )
        target_chat = str(user_id) if user_id is not None else None
        file_path, metrics = closer.execute_close(
            year=year,
            month=month,
            send_telegram=True,
            chat_id=target_chat,
        )

        if not file_path:
            msg = metrics.get("message") or metrics.get("error") or "No hay datos para el período."
            return f"ℹ️ {msg}"

        return f"✅ Cierre fiscal de `{year}-{month:02d}` generado y enviado como documento adjunto."

    def _handle_cedula_lookup(self, command: str) -> str:
        """Procesa /cedula [V-12345678] consultando vía IdentityService (Caché -> SENIAT -> CNE)."""
        from src.data.database import SessionLocal
        from src.security.identity_service import (
            IdentityService,
            extract_cedula_from_payment_details,
        )

        parts = command.strip().split(maxsplit=1)
        if len(parts) < 2:
            return "ℹ️ Uso: `/cedula V-12345678` o `/cedula 12345678`"

        extracted = extract_cedula_from_payment_details(parts[1])
        if not extracted:
            return f"⚠️ No se pudo reconocer una cédula válida en '{parts[1]}'."

        nat, num = extracted
        sf = self.session_factory or SessionLocal
        db = sf()
        try:
            service = IdentityService(db=db)
            info = service.lookup(nationality=nat, cedula=num)
            if info.is_valid:
                return (
                    f"👤 *Identidad Verificada*:\n\n"
                    f"• Cédula: `{info.nationality}-{info.cedula}`\n"
                    f"• Titular: *{info.full_name}*"
                )
            else:

                return f"❌ No se encontró registro para `{nat}-{num}`: {info.error_message}"
        finally:
            db.close()

    def _handle_list_cedulas(self) -> str:
        """Lista las identidades consultadas y almacenadas permanentemente en la base de datos."""
        from src.data.database import SessionLocal
        from src.data.repositories import IdentityRepository

        db = SessionLocal()
        try:
            repo = IdentityRepository(db)
            records = repo.list_all(limit=25)
            if not records:
                return "ℹ️ Aún no hay cédulas consultadas o guardadas en la base de datos."

            lines = [f"📋 *Directorio de Cédulas Guardadas* ({len(records)}):\n"]
            for r in records:
                date_str = r.created_at.strftime("%Y-%m-%d") if r.created_at else "-"
                lines.append(f"• `{r.nationality}-{r.cedula}`: *{r.full_name}* ({date_str})")

            lines.append("\n💡 Consulta una nueva cédula con `/cedula V12345678`.")
            return "\n".join(lines)
        except (SQLAlchemyError, RuntimeError, OSError) as e:
            logger.error(f"Error consultando directorio de cédulas: {e}")
            return f"❌ Error interno consultando cédulas: {e}"
        finally:
            db.close()

    def _handle_save_cedula(self, command: str) -> str:
        """Procesa /guardar_cedula V12345678 NOMBRE COMPLETO y lo guarda en la base de datos local."""
        from src.data.database import SessionLocal
        from src.security.identity_service import (
            IdentityService,
            extract_cedula_from_payment_details,
        )

        parts = command.strip().split(maxsplit=2)
        if len(parts) < 3:
            return "ℹ️ Uso: `/guardar_cedula V-18234567 NOMBRE COMPLETO`"

        extracted = extract_cedula_from_payment_details(parts[1])
        if not extracted:
            return f"⚠️ Cédula inválida: '{parts[1]}'."

        nat, num = extracted
        nombre = parts[2].strip().upper()

        sf = self.session_factory or SessionLocal
        db = sf()
        try:
            service = IdentityService(db=db)
            service.save_to_cache(nationality=nat, cedula=num, full_name=nombre, source="MANUAL")
            return f"✅ Identidad registrada con éxito:\n\n• Cédula: `{nat}-{num}`\n• Titular: *{nombre}*"
        finally:
            db.close()

    @classmethod
    def format_arbitrage_matrix_report(
        cls,
        quotes: list[Any],
        bcv_rate: float,
        bcv_gap: float,
    ) -> str:
        """Formatea un reporte enriquecido de la Matriz de Spreads y Arbitraje para Telegram."""
        from src.core.spread_monitor import SpreadMonitor

        monitor = SpreadMonitor()
        lines = [
            "📈 *Monitor de Spreads P2P & Matriz de Arbitraje (Binance VES / USDT)*\n",
            f"🏛️ *BCV Oficial*: `{bcv_rate:,.2f} Bs` (Brecha: `{bcv_gap:+.2f}%`)",
            "━━━━━━━━━━━━━━━━━━━━",
            "*Cotizaciones y Rentabilidad Bancaria (100 USDT):*",
        ]

        # Bancos evaluados
        # Deduplicar bancos por nombre para evitar entradas repetidas
        seen_banks: dict[str, Any] = {}
        for q in quotes:
            key = q.bank_name.strip().lower()
            if key not in seen_banks or getattr(q, "total_ads", 0) > getattr(seen_banks[key], "total_ads", 0):
                seen_banks[key] = q
        unique_quotes = list(seen_banks.values())

        for q in unique_quotes[:10]:
            calc = monitor.calculate_cycle_net_profit(crypto_amount=100.0, buy_price=q.buy_rate, sell_price=q.sell_rate)
            icon = "🟢" if calc.warning_level == "OK" else ("🟡" if calc.warning_level == "CRITICAL_MARGIN" else "🔴")
            lines.append(
                f"{icon} *{q.bank_name}*:\n"
                f"   Compra: `{q.buy_rate:,.2f}` | Venta: `{q.sell_rate:,.2f}`\n"
                f"   Spread: `{q.spread_pct:+.2f}%` (`{q.spread_ves:+.2f} Bs`) | Retorno: `{calc.net_profit_ves:+,.2f} Bs`"
            )

        cross = monitor.find_best_cross_arbitrage(unique_quotes)
        if cross:
            lines.append("━━━━━━━━━━━━━━━━━━━━")
            lines.append(
                f"⚡ *Mejor Arbitraje Cruzado Interbancario*:\n"
                f"• Comprar en *{cross['buy_bank']}* (`{cross['buy_rate']:,.2f}`)\n"
                f"• Vender en *{cross['sell_bank']}* (`{cross['sell_rate']:,.2f}`)\n"
                f"• Spread Cruzado: `{cross['spread_pct']:+.2f}%` (`{cross['spread_ves']:+.2f} Bs`)\n"
                f"• Retorno Neto Proyectado: `{cross['net_profit_ves_100u']:+,.2f} Bs` / 100 USDT"
            )

        lines.append("\n💡 *Regla de Oro*: En VES se requiere un spread ≥ *0.80%* para amortizar comisiones de Binance (0.25% base Maker, 0% Taker) y bancarias (0.30% Pago Móvil).")
        return "\n".join(lines)

    def _handle_spread_monitor(self, command: str) -> str:
        """Procesa /spread y /matriz reportando cotizaciones bancarias en vivo, arbitraje y brecha BCV."""
        from src.core.spread_monitor import SpreadMonitor
        from src.data.database import SessionLocal
        from src.data.models import Order

        monitor = SpreadMonitor()
        try:
            quotes = monitor.fetch_live_quotes(use_public_bapi=True)
        except (SQLAlchemyError, httpx.HTTPError, OSError, RuntimeError, ValueError, KeyError, TypeError) as e:
            logger.debug(f"Error consultando cotizaciones en vivo: {e}")
            quotes = monitor.get_market_quotes(use_sandbox=True) if self.use_sandbox else []

        if not quotes and self.use_sandbox:
            quotes = monitor.get_market_quotes(use_sandbox=True)

        if not quotes:
            return "ℹ️ No hay cotizaciones reales disponibles en Binance P2P en este momento."

        bcv_rate = 0.0
        sf = self.session_factory or SessionLocal
        db = sf()
        try:
            latest = db.query(Order).filter(cast(Any, Order.bcv_rate > 0)).order_by(Order.id.desc()).first()
            if latest and latest.bcv_rate:
                bcv_rate = float(cast(Any, latest.bcv_rate))
            else:
                from src.reporting.bcv_service import BCVService
                bcv_rate = BCVService().fetch_current_rate()
        except (SQLAlchemyError, ValueError, TypeError, OSError, RuntimeError, httpx.HTTPError) as e:
            logger.warning(f"Error consultando última tasa BCV: {e}")
        finally:
            db.close()

        ref_price = quotes[0].buy_rate if quotes else 0.0
        bcv_gap = monitor.calculate_bcv_gap(p2p_price=ref_price, bcv_rate=bcv_rate)
        return self.format_arbitrage_matrix_report(quotes=quotes, bcv_rate=bcv_rate, bcv_gap=bcv_gap)

    def _handle_bcv_query(self) -> str:
        """Procesa /bcv consultando tasa vigente HOY (BD histórica), próxima Fecha Valor (mañana) y P2P en vivo."""
        from datetime import datetime, timedelta

        from src.core.rate_alert_service import parse_fecha_valor
        from src.core.spread_monitor import SpreadMonitor
        from src.data.database import SessionLocal
        from src.data.models import BCVRateHistory
        from src.data.repositories import BCVHistoryRepository
        from src.reporting.bcv_history_service import VET_TIMEZONE, BCVHistoryService
        from src.reporting.bcv_service import BCVService

        bcv = BCVService()
        rates = bcv.fetch_full_rates()
        portal_usd = float(rates.get("usd", 0.0) or 0.0)
        portal_eur = float(rates.get("eur", 0.0) or 0.0)
        portal_fecha = str(rates.get("fecha_valor") or "").strip()
        parsed_portal_date = parse_fecha_valor(portal_fecha)

        today_ve_raw = datetime.now(VET_TIMEZONE).date()
        effective_today = BCVHistoryService.effective_business_date(today_ve_raw)

        today_usd = 0.0
        today_eur = 0.0
        today_fecha_label = effective_today.strftime("%d/%m/%Y")
        tomorrow_usd = 0.0
        tomorrow_eur = 0.0
        tomorrow_fecha_label = ""

        sf = self.session_factory or SessionLocal
        db = sf()
        try:
            repo = BCVHistoryRepository(db)
            if portal_usd > 0 and parsed_portal_date:
                repo.upsert_rate(
                    BCVRateHistory(
                        fecha_valor=parsed_portal_date,
                        usd_rate=portal_usd,
                        eur_rate=portal_eur if portal_eur > 0 else None,
                        source="bcv_official",
                    )
                )

            today_rec = repo.get_rate_by_date(effective_today)
            if not today_rec:
                recent = repo.list_rates(
                    start_date=effective_today - timedelta(days=7),
                    end_date=effective_today,
                )
                if recent:
                    today_rec = recent[-1]

            if today_rec and float(today_rec.usd_rate) > 0:
                today_usd = float(today_rec.usd_rate)
                today_eur = float(today_rec.eur_rate) if today_rec.eur_rate else 0.0
                today_fecha_label = today_rec.fecha_valor.strftime("%d/%m/%Y")

            future = repo.list_rates(
                start_date=effective_today + timedelta(days=1),
                end_date=effective_today + timedelta(days=7),
            )
            if future:
                nxt = future[-1]
                tomorrow_usd = float(nxt.usd_rate)
                tomorrow_eur = float(nxt.eur_rate) if nxt.eur_rate else 0.0
                tomorrow_fecha_label = portal_fecha if (parsed_portal_date == nxt.fecha_valor and portal_fecha) else nxt.fecha_valor.strftime("%d/%m/%Y")
        except (SQLAlchemyError, ValueError, TypeError, OSError, RuntimeError) as e:
            logger.debug(f"No se pudo consultar bcv_rate_history en /bcv: {e}")
        finally:
            db.close()

        # Si el portal ya publicó mañana pero la BD no tenía tasa de hoy (ej. primer día), usar la del portal
        if today_usd <= 0 and portal_usd > 0:
            if parsed_portal_date and parsed_portal_date > effective_today:
                tomorrow_usd = portal_usd
                tomorrow_eur = portal_eur
                tomorrow_fecha_label = portal_fecha or parsed_portal_date.strftime("%d/%m/%Y")
            else:
                today_usd = portal_usd
                today_eur = portal_eur
                today_fecha_label = portal_fecha or today_fecha_label

        active_usd = today_usd if today_usd > 0 else tomorrow_usd

        # Precio P2P USDT real en vivo (sin datos estáticos de sandbox)
        monitor = SpreadMonitor()
        live_quotes = []
        try:
            live_quotes = monitor.fetch_live_quotes(use_public_bapi=True)
        except (SQLAlchemyError, httpx.HTTPError, OSError, RuntimeError, ValueError, KeyError, TypeError):
            live_quotes = []

        ref_p2p = 0.0
        if live_quotes:
            mid_rates = [
                (q.buy_rate + q.sell_rate) / 2.0
                for q in live_quotes
                if q.buy_rate > 0 and q.sell_rate > 0
            ]
            if mid_rates:
                ref_p2p = round(sum(mid_rates) / len(mid_rates), 2)
            else:
                single_rates = [q.buy_rate or q.sell_rate for q in live_quotes if (q.buy_rate or q.sell_rate) > 0]
                if single_rates:
                    ref_p2p = round(sum(single_rates) / len(single_rates), 2)

        lines = ["🏛️ *Cotización Oficial Banco Central de Venezuela (BCV)*\n"]

        if today_usd > 0:
            lines.append(f"📅 *Vigente Hoy ({today_fecha_label}):*")
            lines.append(f"• *USD Oficial*: `{today_usd:,.2f} VES/USD`")
            if today_eur > 0:
                lines.append(f"• *EUR Oficial*: `{today_eur:,.2f} VES/EUR`")

        if tomorrow_usd > 0:
            diff_str = ""
            if today_usd > 0:
                diff_bs = tomorrow_usd - today_usd
                diff_pct = (diff_bs / today_usd) * 100.0
                arrow = "🔺" if diff_bs > 0 else ("🔻" if diff_bs < 0 else "➖")
                diff_str = f" ({arrow} `{diff_bs:+.2f} Bs` / `{diff_pct:+.2f}%`)"
            lines.append(f"\n🔜 *Próxima Fecha Valor — Mañana ({tomorrow_fecha_label}):*")
            lines.append(f"• *USD Mañana*: `{tomorrow_usd:,.2f} VES/USD`{diff_str}")
            if tomorrow_eur > 0:
                lines.append(f"• *EUR Mañana*: `{tomorrow_eur:,.2f} VES/EUR`")
        elif today_usd > 0:
            lines.append("\n🔜 *Mañana*: _Pendiente de publicación oficial del BCV._")
        elif tomorrow_usd <= 0:
            lines.append("• *USD Oficial*: _No disponible temporalmente_")

        lines.append("")
        if ref_p2p > 0:
            gap = monitor.calculate_bcv_gap(p2p_price=ref_p2p, bcv_rate=active_usd) if active_usd > 0 else 0.0
            lines.append(f"• *P2P USDT Referencial (En Vivo)*: `{ref_p2p:,.2f} VES`")
            lines.append(f"• *Brecha Cambiaria vs Hoy*: `{gap:+.2f}%`")
        else:
            lines.append("• *P2P USDT Referencial*: _No disponible temporalmente_")

        return "\n".join(lines)

    def _handle_compliance_sheets_sync(self) -> str:
        """Sincroniza el expediente de Compliance Bancario (4 pestañas) con Google Sheets."""
        import os
        from datetime import UTC, datetime

        from config.settings import Settings
        from src.data.database import SessionLocal
        from src.data.models import BankVoucher, Order
        from src.reporting.sheets_exporter import SheetsExporter

        sheet_id = os.getenv("GOOGLE_SHEET_ID")
        try:
            settings = Settings()
            sheet_id = settings.GOOGLE_SHEET_ID or sheet_id
        except (ValueError, KeyError, OSError, RuntimeError):
            pass

        if not sheet_id:
            return "⚠️ *Google Sheets no está configurado*. Define `GOOGLE_SHEET_ID` en `config/.env`."

        db = SessionLocal()
        try:
            orders = db.query(Order).order_by(Order.id.desc()).all()
            vouchers = db.query(BankVoucher).all()
            if not orders:
                return "ℹ️ No hay órdenes registradas para generar el expediente de Compliance."

            exporter = SheetsExporter(credentials_json=os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON"))
            now_str = datetime.now(UTC).strftime("%B %Y")
            success = exporter.export_compliance_report(
                sheet_id=sheet_id,
                orders=orders,
                vouchers=vouchers,
                account_holder="COMERCIANTE P2P REGISTRADO",
                rif="V-00000000-0",
                period=now_str,
            )
            sheet_url = SheetsExporter.get_sheet_url(sheet_id)
            if success:
                return (
                    f"🏛️ *Expediente de Compliance Bancario Sincronizado en Google Sheets*\n\n"
                    f"• Órdenes auditadas: `{len(orders)}`\n"
                    f"• Comprobantes vinculados: `{len(vouchers)}`\n"
                    f"• Pestañas: Certificación, Entradas (Ventas), Salidas (Compras), Traza 1:1.\n\n"
                    f"🔗 [Abrir en Google Sheets]({sheet_url})"
                )
            else:
                return f"❌ Error exportando Compliance a Google Sheets: {exporter.last_error}"
        finally:
            db.close()

    def get_file_bytes(self, file_id: str) -> bytes | None:
        """Descarga en memoria volátil los bytes de un archivo o foto de Telegram."""
        try:
            res = self._client.get(f"{self.base_url}/getFile", params={"file_id": file_id})
            if res.status_code == 200:
                data = res.json()
                if data.get("ok"):
                    file_path = data.get("result", {}).get("file_path")
                    if file_path:
                        download_url = f"{self.api_base_url}/file/bot{self.bot_token}/{file_path}"
                        img_res = self._client.get(download_url)
                        if img_res.status_code == 200:
                            return img_res.content
        except (httpx.RequestError, ValueError, KeyError, OSError) as e:
            logger.warning(f"Error descargando archivo {file_id} de Telegram: {e}")
        return None

    def process_receipt_photo(
        self,
        image_bytes: bytes,
        user_id: int | str | None = None,
    ) -> tuple[str, int | None]:
        """Procesa una foto de comprobante bancario con Gemini OCR y la concilia en la base de datos."""
        from src.data.database import SessionLocal
        from src.data.repositories import UserRepository
        from src.integrations.receipt_ocr import BankReceiptOCR, process_and_save_voucher

        sf = self.session_factory or SessionLocal
        db = sf()
        try:
            db_user_id: int | None = None
            u = None
            if user_id:
                u_repo = UserRepository(db)
                u = u_repo.get_by_telegram_id(str(user_id))
                if u and u.id is not None:
                    db_user_id = int(cast(int, u.id))

            ocr = BankReceiptOCR()
            try:
                voucher, matched_order = process_and_save_voucher(
                    image_bytes,
                    db,
                    ocr_service=ocr,
                    user_id=db_user_id,
                )
            except ValueError as val_err:
                return f"⚠️ *No se pudo procesar el comprobante*: {val_err}", None

            if voucher:
                if matched_order and voucher.verification_status == "MATCHED":
                    try:
                        from src.reporting.accounting_engine import AccountingEngine

                        AccountingEngine(db=db, user_id=db_user_id).record_p2p_trade(
                            order=matched_order,
                            voucher=voucher,
                            user_id=db_user_id,
                        )
                    except (SQLAlchemyError, ValueError, TypeError, KeyError) as acct_err:
                        logger.warning(f"Error asentando partida doble desde Telegram OCR: {acct_err}")

                # Si el usuario tiene una hoja vinculada, asentar el comprobante en vivo
                sheet_notice = ""
                if u and u.google_sheet_id:
                        try:
                            from config.settings import Settings
                            from src.api.routes.settings import build_user_sheets_exporter

                            app_settings = Settings()
                            exporter = build_user_sheets_exporter(u, app_settings, db)
                            dt_str = voucher.voucher_date.strftime("%Y-%m-%d %H:%M:%S") if voucher.voucher_date else ""
                            appended = exporter.append_voucher_entry(
                                sheet_id=str(u.google_sheet_id),
                                date_time_str=dt_str,
                                bank_name=str(voucher.bank_name),
                                reference_number=str(voucher.reference_number),
                                amount_ves=float(cast(float, voucher.amount_ves) or 0.0),
                                sender_id=str(voucher.sender_id) if voucher.sender_id else None,
                                sender_name=str(voucher.sender_name) if voucher.sender_name else None,
                                payment_method=str(voucher.payment_method),
                                order_number=str(matched_order.order_number) if matched_order and matched_order.order_number else None,
                                status=str(voucher.verification_status),
                                bank_fee_ves=float(cast(float, voucher.bank_fee_ves) or 0.0),
                                concept=str(voucher.concept) if voucher.concept else None,
                            )
                            if appended:
                                sheet_notice = "\n• Google Sheet: 🟢 Asiento agregado a tu libro diario"
                        except (OSError, ValueError, TypeError, KeyError) as e:
                            logger.warning(f"Error sincronizando comprobante de Telegram a Google Sheet: {e}")

                status_emoji = "🟢 VINCULADO" if voucher.verification_status == "MATCHED" else "🟡 REGISTRADO (Sin orden coincidente)"
                order_info = f"\n• Orden P2P: `{voucher.associated_order_number}`" if voucher.associated_order_number else ""
                sender_info = f"\n• Titular: {voucher.sender_name or '-'} ({voucher.sender_id or '-'})"
                text_msg = (
                    f"🧾 *Comprobante Bancario Procesado (OCR)*\n\n"
                    f"• Banco: *{voucher.bank_name}*\n"
                    f"• Referencia: `{voucher.reference_number}`\n"
                    f"• Monto: `{voucher.amount_ves:,.2f} VES`"
                    f"{sender_info}"
                    f"{order_info}\n"
                    f"• Estado: {status_emoji}"
                    f"{sheet_notice}"
                )
                voucher_id_int = int(cast(int, voucher.id)) if voucher.id is not None else None
                return text_msg, voucher_id_int
            else:
                return "⚠️ *No se pudo procesar el comprobante*: No se pudo extraer información clara del comprobante.", None
        except (ValueError, KeyError, RuntimeError, OSError) as e:
            logger.error(f"Error procesando foto de comprobante en Telegram: {e}")
            return f"❌ Error interno procesando el comprobante: {e}", None
        finally:
            db.close()



    def _handle_fiscal_reconciliation(self, command: str, user_id: int | str | None = None) -> str:
        """Procesa /conciliacion [YYYY-MM] y devuelve las 6 piezas contables."""
        from src.data.database import SessionLocal
        from src.data.repositories import UserRepository
        from src.reporting.fiscal_reconciler import FiscalReconciler

        parts = command.strip().split()
        now = datetime.now(UTC)
        period = f"{now.year:04d}-{now.month:02d}"
        if len(parts) > 1:
            arg = parts[1].strip()
            if len(arg) == 7 and "-" in arg:
                period = arg

        sf = self.session_factory or SessionLocal
        db = sf()
        try:
            db_user_id: int | None = None
            if user_id:
                u = UserRepository(db).get_by_telegram_id(str(user_id))
                if u and u.id is not None:
                    db_user_id = int(cast(int, u.id))
            reconciler = FiscalReconciler(db_session=db, user_id=db_user_id)
            res = reconciler.reconcile_period(period=period)

            status_icon = "🟢" if res.status == "BALANCED" else "🔴"
            return (
                f"📑 *Reconstrucción Fiscal P2P — Período `{res.period}`*\n\n"
                f"1️⃣ *Saldo Inicial*: `{res.initial_balance:,.2f} USDT`\n"
                f"2️⃣ *Entradas Cripto*: `{res.total_inflows:,.2f} USDT`\n"
                f"   • Depósitos: `{res.inflows_deposits:,.2f}` | Compras P2P: `{res.inflows_p2p_buys:,.2f}`\n"
                f"3️⃣ *Salidas Cripto*: `{res.total_outflows:,.2f} USDT`\n"
                f"   • Retiros: `{res.outflows_withdrawals:,.2f}` | Ventas P2P: `{res.outflows_p2p_sells:,.2f}`\n"
                f"4️⃣ *Volumen Operado*: `{res.volume_operated:,.2f} USDT`\n"
                f"5️⃣ *Comisiones*: `{res.total_fees:,.4f} USDT`\n"
                f"6️⃣ *Saldo Final*: Teórico `{res.calculated_final_balance:,.2f}` | Real `{res.actual_final_balance:,.2f}`\n"
                f"   • Discrepancia: `{res.discrepancy:,.4f} USDT` ({status_icon} *{res.status}*)\n\n"
                f"💰 *Liquidación ISLR (FIFO)*:\n"
                f"• Ingresos Brutos: `{res.gross_revenue_ves:,.2f} VES`\n"
                f"• Costo Adquisición: `{res.acquisition_cost_ves:,.2f} VES`\n"
                f"• Ganancia Neta Fiscal: `{res.net_profit_ves:,.2f} VES` (`${res.net_profit_usd:,.2f} USD`)\n\n"
                f"🏦 *Conciliación Bancaria*: `{res.matched_vouchers_count}/{res.vouchers_count}` comprobantes vinculados."
            )
        except (ValueError, KeyError, RuntimeError, OSError) as e:
            logger.error(f"Error ejecutando /conciliacion: {e}")
            return f"❌ Error ejecutando la reconciliación contable: {e}"
        finally:
            db.close()



class TelegramQueueDispatcher:
    """Cola asíncrona en segundo plano para envío de alertas sin bloquear la interfaz ni el motor."""

    def __init__(self, notifier: TelegramNotifier, rate_limit_delay: float = 0.5):
        self.notifier = notifier
        self.rate_limit_delay = rate_limit_delay
        self._queue: queue.Queue[tuple[str, str | None, dict[str, Any] | None]] = queue.Queue(maxsize=1000)
        self._is_running = False
        self._worker_thread: threading.Thread | None = None

    def start(self) -> None:
        if self._is_running:
            return
        self._is_running = True
        self._worker_thread = threading.Thread(
            target=self._process_queue,
            daemon=True,
            name="TelegramQueueWorker"
        )
        self._worker_thread.start()
        logger.info("TelegramQueueDispatcher iniciado en segundo plano.")

    def stop(self) -> None:
        self._is_running = False
        if self._worker_thread and self._worker_thread.is_alive():
            try:
                self._queue.put_nowait(("", "__STOP__", None))
            except queue.Full:
                pass
            self._worker_thread.join(timeout=2.0)
        logger.info("TelegramQueueDispatcher detenido.")

    def queue_alert(
        self,
        text: str,
        chat_id: str | None = None,
        reply_markup: dict[str, Any] | None = None,
    ) -> bool:
        """Encola un mensaje para ser enviado en segundo plano de forma no bloqueante."""
        try:
            self._queue.put_nowait((text, chat_id, reply_markup))
            return True
        except queue.Full:
            logger.error("TELEGRAM: Cola de mensajes llena (1000 mensajes). Descartando alerta.")
            return False

    def wait_until_empty(self, timeout: float = 5.0) -> bool:
        """Espera a que todos los mensajes en la cola sean procesados."""
        deadline = time.time() + timeout
        while not self._queue.empty() and time.time() < deadline:
            time.sleep(0.05)
        return self._queue.empty()

    def _process_queue(self) -> None:
        while self._is_running:
            try:
                item = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue

            text, chat_id, reply_markup = item
            if chat_id == "__STOP__":
                self._queue.task_done()
                break

            try:
                self.notifier.send_alert(text, chat_id=chat_id, reply_markup=reply_markup)
            except (httpx.RequestError, ValueError, TypeError, OSError) as e:
                logger.error(f"Error procesando mensaje en cola de Telegram: {e}")
            finally:
                self._queue.task_done()

            if self.rate_limit_delay > 0:
                time.sleep(self.rate_limit_delay)


class TelegramCommandPoller:
    """Escucha activa de comandos y consultas en lenguaje natural vía long-polling (getUpdates)."""

    def __init__(
        self,
        notifier: TelegramNotifier,
        ai_agent: Any = None,
        poll_interval: float = 2.0
    ):
        self.notifier = notifier
        self.ai_agent = ai_agent
        self.poll_interval = poll_interval
        self._last_offset = 0
        self._is_running = False
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._is_running:
            return
        self._is_running = True
        self._thread = threading.Thread(
            target=self._run_loop,
            daemon=True,
            name="TelegramCommandPoller"
        )
        self._thread.start()
        logger.info("TelegramCommandPoller iniciado en segundo plano.")

    def stop(self) -> None:
        self._is_running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        logger.info("TelegramCommandPoller detenido.")

    def _notify_unauthorized_user(self, user_id: int | str | None, from_user: dict[str, Any], chat_id: str) -> None:
        """Notifica al usuario no registrado y envía alerta con botones de aprobación al Administrador."""
        logger.warning(f"Intento de acceso no autorizado por user_id={user_id}")
        self.notifier.send_alert(
            f"👋 *Bienvenido al Bot P2P Merchant*\n\n"
            f"Tu ID de Telegram es: `{user_id}`.\n"
            f"Tu cuenta está actualmente *pendiente de aprobación* por el Administrador.\n"
            f"Se ha notificado al Administrador para autorizar tu acceso.",
            chat_id=chat_id,
        )

        admin_chat = self.notifier.default_chat_id
        if admin_chat and str(user_id) != admin_chat:
            uname = from_user.get("username")
            username_str = f"@{uname}" if uname else "N/A"
            first = from_user.get("first_name", "")
            last = from_user.get("last_name", "")
            full_name = f"{first} {last}".strip() or "Usuario Telegram"

            admin_markup = {
                "inline_keyboard": [
                    [
                        {"text": "👁️ Aprobar Invitado", "callback_data": f"/autorizar {user_id} INVITADO"},
                        {"text": "💼 Aprobar Trader", "callback_data": f"/autorizar {user_id} TRADER"},
                    ],
                    [
                        {"text": "⛔ Bloquear", "callback_data": f"/revocar {user_id}"}
                    ]
                ]
            }
            self.notifier.send_alert(
                f"👤 *Nueva Solicitud de Acceso al Bot*\n\n"
                f"• *ID*: `{user_id}`\n"
                f"• *Usuario*: {username_str}\n"
                f"• *Nombre*: {full_name}\n\n"
                f"Seleccione el nivel de autorización:",
                chat_id=admin_chat,
                reply_markup=admin_markup,
            )

    def poll_once(self) -> int:
        """Consulta actualizaciones pendientes y ejecuta comandos o consultas con IA si son de usuarios autorizados."""
        try:
            self.notifier.flush_db_outbox()
        except (RuntimeError, ValueError, OSError):
            pass

        url = f"{self.notifier.base_url}/getUpdates"
        params: dict[str, str | int] = {
            "offset": self._last_offset + 1,
            "timeout": 5
        }
        try:
            res = self.notifier._client.get(url, params=params)
            if res.status_code != 200:
                return 0
            data = res.json()
            if not data.get("ok"):
                return 0
            updates = data.get("result", [])
            processed = 0
            for update in updates:
                update_id = int(update.get("update_id", 0))
                self._last_offset = max(self._last_offset, update_id)

                # 1. Manejo de Callback Queries (Botones Inline Interactivos)
                cb = update.get("callback_query")
                if cb:
                    cb_id = str(cb.get("id", ""))
                    from_user = cb.get("from", {})
                    user_id = from_user.get("id")
                    chat_id = str(cb.get("message", {}).get("chat", {}).get("id"))
                    cb_data = str(cb.get("data", "")).strip()

                    self.notifier.answer_callback_query(cb_id)
                    role = self.notifier.get_user_role(user_id)

                    if role == "NONE":
                        self._notify_unauthorized_user(user_id, from_user, chat_id)
                    else:
                        response = self.notifier.handle_command(user_id=user_id, command=cb_data)
                        self.notifier.send_alert(
                            response,
                            chat_id=chat_id,
                            reply_markup=self.notifier.get_quick_actions_markup(role=role),
                        )
                    processed += 1
                    continue

                msg = update.get("message") or update.get("channel_post")
                if not msg:
                    continue

                from_user = msg.get("from", {})
                user_id = from_user.get("id")
                chat_id = str(msg.get("chat", {}).get("id"))
                photos = msg.get("photo")
                if photos and isinstance(photos, list) and len(photos) > 0:
                    role = self.notifier.get_user_role(user_id)
                    if role == "NONE":
                        self._notify_unauthorized_user(user_id, from_user, chat_id)
                    elif role == "INVITADO":
                        self.notifier.send_alert(
                            "⛔ *Acceso Restringido*: El procesamiento de comprobantes bancarios está reservado para Traders y Administradores.",
                            chat_id=chat_id,
                        )
                    else:
                        file_id = str(photos[-1].get("file_id", ""))
                        if file_id:
                            img_bytes = self.notifier.get_file_bytes(file_id)
                            if img_bytes:
                                ocr_reply, voucher_id = self.notifier.process_receipt_photo(img_bytes, user_id=user_id)
                                markup = None
                                if voucher_id:
                                    markup = {
                                        "inline_keyboard": [
                                            [
                                                {"text": "🟢 Venta (Recibí VES)", "callback_data": f"/vtype:{voucher_id}:CREDIT"},
                                                {"text": "🔴 Compra (Pagué VES)", "callback_data": f"/vtype:{voucher_id}:DEBIT"},
                                            ]
                                        ]
                                    }
                                self.notifier.send_alert(ocr_reply, chat_id=chat_id, reply_markup=markup)
                            else:

                                self.notifier.send_alert("⚠️ No se pudo descargar la imagen del comprobante.", chat_id=chat_id)

                    processed += 1
                    continue

                text = str(msg.get("text", "")).strip()
                role = self.notifier.get_user_role(user_id)

                if role == "NONE":
                    lower_txt = text.lower()
                    if lower_txt.startswith(("/id", "/mi_id", "/myid", "/start id")):
                        self.notifier.send_alert(
                            "🪪 *Tu ID de Telegram para Registro Web*\n\n"
                            f"• Tu ID numérico es:\n👉 `{user_id}`\n\n"
                            "Toca el número para copiarlo y pégalo en el formulario de registro de la web.",
                            chat_id=chat_id,
                        )
                    else:
                        self._notify_unauthorized_user(user_id, from_user, chat_id)
                    processed += 1
                    continue

                if text.startswith("/") or text.lower().startswith(("📈", "🏛️", "📊", "📑", "⚖️", "🔄", "❓")):
                    cmd = text.strip().lower()
                    if cmd in ("/keys", "/claves", "/ai_status") and self.ai_agent and hasattr(self.ai_agent, "key_pool"):
                        if role == "INVITADO":
                            self.notifier.send_alert(
                                "⛔ *Acceso Restringido*: Esta opción está reservada para Traders y Administradores.",
                                chat_id=chat_id,
                            )
                        else:
                            summary = self.ai_agent.key_pool.format_status_summary()
                            self.notifier.send_alert(summary, chat_id=chat_id)
                        processed += 1
                        continue

                    response = self.notifier.handle_command(user_id=user_id, command=text)
                    markup = (
                        self.notifier.get_persistent_menu_markup(role=role)
                        if text.lower().startswith(("/start", "/ayuda", "/menu", "/help"))
                        else self.notifier.get_quick_actions_markup(role=role)
                    )
                    self.notifier.send_alert(response, chat_id=chat_id, reply_markup=markup)
                    processed += 1
                elif text:
                    # Consulta en lenguaje natural
                    if role == "INVITADO":
                        self.notifier.send_alert(
                            "ℹ️ *Modo Invitado*: Solo puedes consultar spreads (`/spread`) y tasa BCV (`/bcv`).\n"
                            "Usa los botones táctiles del teclado inferior.",
                            chat_id=chat_id,
                            reply_markup=self.notifier.get_persistent_menu_markup(role="INVITADO"),
                        )
                    else:
                        if self.ai_agent:
                            ai_response = self.ai_agent.ask(text)
                            self.notifier.send_alert(ai_response, chat_id=chat_id)
                        else:
                            self.notifier.send_alert(
                                "ℹ️ *Asistente de IA no configurado*.\n"
                                "Configura `AI_API_KEY` en `config/.env` para habilitar preguntas en lenguaje natural, "
                                "o utiliza comandos directos como `/status`, `/report` o `/ayuda`.",
                                chat_id=chat_id,
                            )
                    processed += 1
            return processed
        except (httpx.RequestError, ValueError, TypeError, OSError) as e:
            logger.debug(f"Error consultando getUpdates: {e}")
            return 0

    def _run_loop(self) -> None:
        while self._is_running:
            self.poll_once()
            time.sleep(self.poll_interval)

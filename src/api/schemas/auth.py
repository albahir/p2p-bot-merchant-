"""Modelos de datos Pydantic para autenticación, roles y Telegram SSO."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.reporting.islr_calculator import is_user_spe_qualified


class LoginRequest(BaseModel):
    """Credenciales para inicio de sesión clásico con usuario, correo o Telegram ID."""
    username: str = Field(..., min_length=3, max_length=150)
    password: str = Field(..., min_length=6)


class RegisterRequest(BaseModel):
    """Datos para registro de una cuenta nueva con perfil de recuperación segura."""
    username: str = Field(..., min_length=3, max_length=50)
    password: str = Field(..., min_length=8, description="Contraseña de al menos 8 caracteres")
    full_name: str | None = Field(default=None, max_length=120, description="Nombre completo o razón comercial")
    tax_id: str | None = Field(default=None, max_length=30, description="Cédula de Identidad o RIF (ej. V-12345678 o J-12345678-9)")
    email: str | None = Field(default=None, max_length=150, description="Correo electrónico de respaldo y recuperación")
    email_verification_token: str | None = Field(default=None, description="Token firmado tras verificar correo por OTP")
    telegram_id: str | None = Field(default=None, description="ID numérico de Telegram para vincular cuenta")
    google_sheet_id: str | None = Field(default=None, description="ID o URL de Google Sheets opcional")
    binance_nickname: str | None = Field(default=None, max_length=80, description="Alias público del comerciante en Binance P2P")
    preferred_banks: list[str] = Field(default_factory=list, description="Bancos venezolanos con los que opera el usuario")
    security_question: str | None = Field(default=None, max_length=200, description="Pregunta secreta de recuperación")
    security_answer: str | None = Field(default=None, max_length=120, description="Respuesta secreta de recuperación")


class EmailSendCodeRequest(BaseModel):
    """Solicitud para enviar código OTP de 6 dígitos al correo durante registro."""
    email: str = Field(..., min_length=5, max_length=150)


class EmailVerifyCodeRequest(BaseModel):
    """Solicitud para validar el código OTP de 6 dígitos recibido en el correo."""
    email: str = Field(..., min_length=5, max_length=150)
    code: str = Field(..., min_length=6, max_length=6)


class PasswordRecoveryRequest(BaseModel):
    """Solicitud de recuperación de contraseña."""
    username: str = Field(..., description="Alias de usuario, correo electrónico o ID de Telegram registrado")
    channel: str = Field(
        default="telegram",
        pattern="^(telegram|email)$",
        description="Canal para envío del código OTP de recuperación",
    )


class RecoveryOptionsResponse(BaseModel):
    """Métodos de recuperación disponibles para un perfil."""
    has_email: bool = False
    has_telegram: bool = False
    has_security_question: bool = False
    security_question: str | None = None
    has_recovery_key: bool = False
    is_locked: bool = False


class PasswordResetRequest(BaseModel):
    """Restablecimiento de contraseña multi-método."""
    username: str = Field(..., description="Alias de usuario, correo electrónico o ID de Telegram")
    reset_code: str = Field(..., min_length=3, max_length=120, description="Código OTP, respuesta secreta o Llave Maestra")
    new_password: str = Field(..., min_length=8, description="Nueva contraseña segura")
    method: str = Field(
        default="telegram_otp",
        pattern="^(telegram_otp|email_otp|security_question|recovery_key)$",
        description="Método de recuperación utilizado",
    )


class RecoveryProfileUpdateRequest(BaseModel):
    """Actualización de datos de respaldo y recuperación para usuarios existentes."""
    full_name: str | None = Field(default=None, max_length=120)
    tax_id: str | None = Field(default=None, max_length=30)
    spe_qualified: bool | None = Field(default=None, description="Calificación tributaria SPE explícita (None=auto por RIF, True=SPE, False=Ordinario)")
    telegram_id: str | None = Field(default=None, max_length=30)
    email: str | None = Field(default=None, max_length=150)
    email_verification_token: str | None = Field(default=None)
    binance_nickname: str | None = Field(default=None, max_length=80)
    preferred_banks: list[str] | None = Field(default=None)
    current_password: str | None = Field(default=None)
    password: str | None = Field(default=None, min_length=8)
    security_question: str | None = Field(default=None, max_length=200)
    security_answer: str | None = Field(default=None, max_length=120)
    regenerate_recovery_key: bool = Field(default=False)


class GoogleAuthCallbackRequest(BaseModel):
    """Payload enviado por /login tras completar la autorización Google Sign-In."""
    code: str = Field(..., min_length=4, max_length=2048)
    state: str = Field(..., min_length=8, max_length=512)
    redirect_uri: str | None = Field(default=None, max_length=512)


class TelegramAuthData(BaseModel):
    """Datos recibidos del widget oficial de Telegram Login."""
    id: str | int
    first_name: str
    last_name: str | None = None
    username: str | None = None
    photo_url: str | None = None
    auth_date: str | int
    hash: str


class TelegramWebAppAuthData(BaseModel):
    """Datos de validación para Telegram Mini App (TMA)."""
    init_data: str = Field(..., description="Query string con los parámetros de Telegram WebApp")


class UserPublicResponse(BaseModel):
    """Representación pública del usuario (sin hash, claves ni saldos privados)."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    full_name: str | None = None
    tax_id: str | None = None
    spe_qualified: bool | None = None
    is_special_taxpayer: bool = False
    email: str | None = None
    email_verified: bool = False
    role: str
    telegram_id: str | None = None
    google_sheet_id: str | None = None
    google_auth_type: str | None = None
    google_oauth_connected: bool = False
    google_account_email: str | None = None
    permission_source: str = "Base de Datos"
    telegram_linked: bool = False
    has_security_question: bool = False
    has_recovery_key: bool = False
    needs_profile_completion: bool = False
    binance_api_configured: bool = False
    binance_key_type: str | None = None
    binance_nickname: str | None = None
    can_use_positioning_alerts: bool = False
    google_sheet_configured: bool = False
    preferred_banks: list[str] = Field(default_factory=list)
    bank_initial_balances: dict[str, float] = Field(default_factory=dict)
    is_active: bool
    created_at: datetime

    @model_validator(mode="before")
    @classmethod
    def _populate_derived_connection_flags(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return data
        sheet_id_raw = getattr(data, "google_sheet_id", None)
        sheet_id = str(sheet_id_raw).strip() if sheet_id_raw else None
        auth_type = str(getattr(data, "google_auth_type", None) or "SERVICE_ACCOUNT")
        raw_marker = str(getattr(data, "google_refresh_token_enc", "") or "").strip()
        has_marker = bool(raw_marker)
        account_email: str | None = None
        if raw_marker.startswith("vault:"):
            account_email = raw_marker.split("vault:", 1)[1].strip() or None
        oauth_connected = auth_type == "OAUTH2" and has_marker
        tg_id = getattr(data, "telegram_id", None)

        pref_banks = list(getattr(data, "preferred_banks", []) or [])
        bank_bals = dict(getattr(data, "bank_initial_balances", {}) or {})
        full_name_val = getattr(data, "full_name", None)
        email_val = getattr(data, "email", None)
        sec_q_val = getattr(data, "security_question", None)
        needs_profile = not (
            bool(full_name_val and str(full_name_val).strip())
            and bool(email_val and str(email_val).strip())
            and bool(tg_id and str(tg_id).strip())
            and bool(sec_q_val and str(sec_q_val).strip())
        )

        return {
            "id": getattr(data, "id", 0),
            "username": getattr(data, "username", ""),
            "full_name": full_name_val,
            "tax_id": getattr(data, "tax_id", None),
            "spe_qualified": getattr(data, "spe_qualified", None),
            "is_special_taxpayer": is_user_spe_qualified(
                tax_id=getattr(data, "tax_id", None),
                spe_qualified=getattr(data, "spe_qualified", None),
            ),
            "email": email_val,
            "email_verified": bool(getattr(data, "email_verified", False)),
            "role": getattr(data, "role", "INVITADO"),
            "telegram_id": tg_id,
            "google_sheet_id": sheet_id,
            "google_auth_type": auth_type,
            "google_oauth_connected": oauth_connected,
            "google_account_email": account_email,
            "permission_source": getattr(data, "permission_source", "Base de Datos"),
            "telegram_linked": bool(tg_id and str(tg_id).strip()),
            "has_security_question": bool(sec_q_val),
            "has_recovery_key": bool(getattr(data, "recovery_key_hash", None)),
            "needs_profile_completion": needs_profile,
            "binance_api_configured": bool(getattr(data, "binance_api_configured", False)),
            "binance_key_type": getattr(data, "binance_key_type", None),
            "binance_nickname": getattr(data, "binance_nickname", None),
            "can_use_positioning_alerts": bool(
                getattr(data, "role", None) == "ADMIN"
                or getattr(data, "can_use_positioning_alerts", False)
            ),
            "google_sheet_configured": bool(sheet_id or oauth_connected),
            "preferred_banks": pref_banks,
            "bank_initial_balances": bank_bals,
            "is_active": bool(getattr(data, "is_active", True)),
            "created_at": getattr(data, "created_at", None),
        }


class TokenResponse(BaseModel):
    """Respuesta con token JWT de acceso y datos del usuario autenticado."""
    access_token: str
    token_type: str = "bearer"
    expires_in_seconds: int
    user: UserPublicResponse
    recovery_key: str | None = Field(
        default=None,
        description="Llave Maestra de un solo uso emitida únicamente al crear el perfil",
    )


class RoleUpdateRequest(BaseModel):
    """Solicitud para actualizar el rol RBAC de un usuario."""
    role: str = Field(..., pattern="^(ADMIN|TRADER|INVITADO)$")


class StatusUpdateRequest(BaseModel):
    """Solicitud para activar o desactivar un usuario."""
    is_active: bool


class PositioningAlertsUpdateRequest(BaseModel):
    """Solicitud para habilitar o restringir alertas personalizadas P2P de un usuario."""
    can_use_positioning_alerts: bool


class AuthorizeTelegramRequest(BaseModel):
    """Solicitud para autorizar o registrar un operador por ID de Telegram desde la web."""
    telegram_id: str = Field(..., min_length=4, max_length=30)
    username: str | None = Field(default=None, max_length=50)
    role: str = Field(default="TRADER", pattern="^(ADMIN|TRADER|INVITADO)$")


class UpdateUserSheetRequest(BaseModel):
    """Solicitud de administrador para vincular/editar la hoja Google Sheets de un operador."""
    google_sheet_id: str | None = Field(default=None, max_length=255)


class BoardPanelPrefItem(BaseModel):
    """Configuración individual persistida de un panel del Libro de Anuncios P2P."""
    id: str = Field(..., min_length=1, max_length=64)
    tradeType: Literal["BUY", "SELL"] = "BUY"
    asset: Literal["USDT", "USDC"] = "USDT"
    fiat: Literal["VES"] = "VES"
    bank: str = Field(default="Todos", min_length=1, max_length=80)
    amountVes: float | None = Field(default=None, ge=0, le=10_000_000_000)
    merchantOnly: bool = False
    hidePromoted: bool = False
    maxTimeMin: int | None = Field(default=None, ge=1, le=180)
    sortBy: Literal["PRICE", "ORDERS", "COMPLETION"] = "PRICE"
    rows: int = Field(default=10, ge=1, le=20)
    alertsEnabled: bool = True

    @field_validator("bank", mode="before")
    @classmethod
    def _clean_bank(cls, value: object) -> str:
        clean = str(value or "").strip()
        return clean[:80] if clean else "Todos"


class UserBoardPrefsPayload(BaseModel):
    """Preferencias completas del tablero multi-panel P2P sincronizadas por usuario."""
    panels: list[BoardPanelPrefItem] = Field(default_factory=list, max_length=16)
    layout_rows: Literal[1, 2] = 1
    is_clean_view: bool = False
    refresh_rate_ms: Literal[0, 2000] = 2000
    goal_rank: Literal[1, 2, 3, 5] = 1
    hud_open: bool = True
    sound_enabled: bool = True
    followed_nicks: list[str] = Field(default_factory=list, max_length=25)

    @field_validator("followed_nicks", mode="before")
    @classmethod
    def _clean_followed_nicks(cls, value: object) -> list[str]:
        if not isinstance(value, list):
            return []
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in value:
            nick = str(item or "").strip()[:80]
            if not nick:
                continue
            low = nick.lower()
            if low in seen:
                continue
            seen.add(low)
            cleaned.append(nick)
            if len(cleaned) >= 25:
                break
        return cleaned


class UserBoardPrefsResponse(UserBoardPrefsPayload):
    """Respuesta del estado sincronizado de preferencias del tablero P2P."""
    has_saved_prefs: bool = False
    updated_at: str | None = None

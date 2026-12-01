"""Pruebas TDD para login por correo, Google Sign-In (scopes no sensibles) y perfil obligatorio SSO."""

from unittest.mock import MagicMock, patch
from urllib.parse import urlparse

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from config.settings import Settings
from src.api.routes.auth import complete_google_login, start_google_login, update_recovery_profile
from src.api.schemas.auth import (
    GoogleAuthCallbackRequest,
    LoginRequest,
    RecoveryProfileUpdateRequest,
    UserPublicResponse,
)
from src.data.database import Base
from src.data.repositories import UserRepository
from src.integrations.google_oauth import (
    LOGIN_SCOPES,
    GoogleOAuthError,
    build_login_authorization_url,
    create_state,
    exchange_login_code,
)
from src.security.auth_service import AuthService

TEST_SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()


def _oauth_settings() -> Settings:
    return Settings(
        MASTER_ENCRYPTION_KEY=TEST_SECRET,
        JWT_SECRET_KEY=TEST_SECRET,
        GOOGLE_OAUTH_CLIENT_ID="test-client-id.apps.googleusercontent.com",
        GOOGLE_OAUTH_CLIENT_SECRET="test-client-secret",
        GOOGLE_OAUTH_REDIRECT_URI="http://localhost:3000/sheets",
        CORS_ORIGINS="http://localhost:3000,https://sistemap2pmerchant.com",
    )


def test_authenticate_accepts_email_case_insensitive_and_long_email(db_session):
    repo = UserRepository(db_session)
    pw_hash = AuthService.hash_password("ClaveSegura2026!")
    long_email = "operador.p2p.comercio.venezuela.largo.nombre@gmail.com"
    repo.create_user(
        username="op_venezuela",
        password_hash=pw_hash,
        role="TRADER",
        email=long_email,
        telegram_id="555123456",
        is_active=True,
    )

    req = LoginRequest(username=long_email.upper(), password="ClaveSegura2026!")
    assert len(req.username) > 50

    auth = AuthService(db_session=db_session)
    assert auth.authenticate("  OPERADOR.P2P.COMERCIO.VENEZUELA.LARGO.NOMBRE@GMAIL.COM ", "ClaveSegura2026!") is not None
    assert auth.authenticate("op_venezuela", "ClaveSegura2026!") is not None
    assert auth.authenticate("555123456", "ClaveSegura2026!") is not None
    assert auth.authenticate(long_email, "ClaveIncorrecta!") is None


def test_google_login_url_uses_only_non_sensitive_scopes():
    settings = _oauth_settings()
    url = build_login_authorization_url(settings, state="abc.sig", redirect_uri="http://localhost:3000/login")

    assert LOGIN_SCOPES == ["openid", "email", "profile"]
    assert "drive.file" not in url
    assert "spreadsheets" not in url
    assert "openid+email+profile" in url or "openid%20email%20profile" in url
    assert "redirect_uri=http%3A%2F%2Flocalhost%3A3000%2Flogin" in url


def test_exchange_login_code_requires_verified_email():
    settings = _oauth_settings()
    mock_client = MagicMock()
    token_resp = MagicMock(status_code=200)
    token_resp.json.return_value = {"access_token": "ya29.fake-access-token"}
    userinfo_resp = MagicMock(status_code=200)
    userinfo_resp.json.return_value = {
        "sub": "google-sub-1",
        "email": "usuario@gmail.com",
        "email_verified": False,
        "name": "Usuario Prueba",
    }
    mock_client.post.return_value = token_resp
    mock_client.get.return_value = userinfo_resp

    with pytest.raises(GoogleOAuthError, match="verificado"):
        exchange_login_code(settings, code="auth-code-123", redirect_uri="http://localhost:3000/login", http_client=mock_client)


def test_google_login_creates_user_with_mandatory_profile_completion_flag(db_session):
    settings = _oauth_settings()
    start_res = start_google_login(
        redirect_uri="http://localhost:3000/login",
        settings=settings,
        db=db_session,
    )
    parsed_auth_url = urlparse(start_res.authorization_url)
    assert parsed_auth_url.scheme == "https"
    assert parsed_auth_url.hostname == "accounts.google.com"

    state = create_state(user_id=0, secret=settings.jwt_secret)
    with patch(
        "src.api.routes.auth.exchange_login_code",
        return_value={
            "sub": "google-sub-99",
            "email": "TraderNuevo@gmail.com",
            "email_verified": True,
            "name": "Trader Nuevo",
        },
    ):
        res = complete_google_login(
            payload=GoogleAuthCallbackRequest(
                code="valid-code",
                state=state,
                redirect_uri="http://localhost:3000/login",
            ),
            db=db_session,
            settings=settings,
        )

    from src.api.security import decode_access_token

    assert res.access_token
    claims = decode_access_token(res.access_token, secret_key=settings.jwt_secret, algorithm=settings.JWT_ALGORITHM)
    assert claims is not None
    assert str(claims.get("sub")) == str(res.user.id)
    assert claims.get("role") == res.user.role
    assert res.user.email == "tradernuevo@gmail.com"
    assert res.user.email_verified is True
    assert res.user.full_name == "Trader Nuevo"
    assert res.user.needs_profile_completion is True

    # Completar perfil obligatorio (incluyendo telegram_id inicial sin OTP extra porque Google verificó el correo)
    user_db = UserRepository(db_session).get_by_id(res.user.id)
    assert user_db is not None
    upd = update_recovery_profile(
        req=RecoveryProfileUpdateRequest(
            full_name="Trader Nuevo",
            tax_id="V-19456789",
            telegram_id="88997766",
            preferred_banks=["Banesco", "Pago Móvil"],
            security_question="¿En qué ciudad naciste?",
            security_answer="Caracas",
            password="MiClaveNueva2026!",
        ),
        db=db_session,
        current_user=user_db,
        settings=settings,
    )
    updated_user = upd["user"]
    assert isinstance(updated_user, UserPublicResponse)
    assert updated_user.needs_profile_completion is False
    assert updated_user.telegram_id == "88997766"
    assert updated_user.preferred_banks == ["Banesco", "Pago Móvil"]
    assert upd["recovery_key"] and upd["recovery_key"].startswith("P2P-")

    # Verificar que ahora puede iniciar sesión con correo + contraseña
    auth = AuthService(db_session=db_session)
    assert auth.authenticate("tradernuevo@gmail.com", "MiClaveNueva2026!") is not None


def test_google_login_rejects_unverified_account_merge_and_state_replay(db_session):
    from fastapi import HTTPException

    from src.data.models import User

    settings = _oauth_settings()
    pending_user = User(
        username="pendiente_local",
        password_hash=AuthService.hash_password("ClavePrev2026!"),
        role="TRADER",
        email="victima@gmail.com",
        email_verified=False,
        is_active=True,
    )
    db_session.add(pending_user)
    db_session.commit()

    state = create_state(user_id=0, secret=settings.jwt_secret)
    with patch(
        "src.api.routes.auth.exchange_login_code",
        return_value={
            "sub": "google-sub-victim",
            "email": "victima@gmail.com",
            "email_verified": True,
            "name": "Google User",
        },
    ):
        with pytest.raises(HTTPException) as exc_409:
            complete_google_login(
                payload=GoogleAuthCallbackRequest(
                    code="code-1",
                    state=state,
                    redirect_uri="http://localhost:3000/login",
                ),
                db=db_session,
                settings=settings,
            )
        assert exc_409.value.status_code == 409

        # Estado de login es de un solo uso even tras respuesta; segundo intento con mismo state debe fallar
        with pytest.raises(HTTPException) as exc_replay:
            complete_google_login(
                payload=GoogleAuthCallbackRequest(
                    code="code-2",
                    state=state,
                    redirect_uri="http://localhost:3000/login",
                ),
                db=db_session,
                settings=settings,
            )
        assert exc_replay.value.status_code == 400

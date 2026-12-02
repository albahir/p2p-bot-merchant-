"""Pruebas TDD para login por correo electrónico y Continuar con Google (scopes no sensibles)."""

from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from config.settings import Settings
from src.api.deps import get_db, get_settings
from src.api.main import create_app
from src.data.database import Base
from src.data.repositories import UserRepository
from src.integrations.google_oauth import (
    LOGIN_SCOPES,
    GoogleOAuthError,
    build_login_authorization_url,
    create_state,
    verify_state,
)
from src.security.auth_service import AuthService

TEST_SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"


@pytest.fixture
def test_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def oauth_settings() -> Settings:
    return Settings(
        MASTER_ENCRYPTION_KEY=TEST_SECRET,
        JWT_SECRET_KEY=TEST_SECRET,
        GOOGLE_OAUTH_CLIENT_ID="test-client-id.apps.googleusercontent.com",
        GOOGLE_OAUTH_CLIENT_SECRET="test-client-secret",
        GOOGLE_OAUTH_REDIRECT_URI="http://localhost:3000/sheets",
        CORS_ORIGINS="http://localhost:3000,https://sistemap2pmerchant.com",
    )


@pytest.fixture
def client(test_db, oauth_settings):
    app = create_app(skip_lifespan=True)
    app.dependency_overrides[get_db] = lambda: test_db
    app.dependency_overrides[get_settings] = lambda: oauth_settings
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()


def test_authenticate_accepts_email_username_and_telegram_id(test_db):
    repo = UserRepository(test_db)
    pw_hash = AuthService.hash_password("ClaveSegura123!")
    repo.create_user(
        username="operador_p2p",
        password_hash=pw_hash,
        role="TRADER",
        email="jkjkjkjkjk@gmail.com",
        telegram_id="555999111",
        is_active=True,
    )

    svc = AuthService(user_repo=repo)
    assert svc.authenticate("operador_p2p", "ClaveSegura123!") is not None
    assert svc.authenticate("jkjkjkjkjk@gmail.com", "ClaveSegura123!") is not None
    assert svc.authenticate("JKJKJKJKJK@GMAIL.COM", "ClaveSegura123!") is not None
    assert svc.authenticate("555999111", "ClaveSegura123!") is not None
    assert svc.authenticate("jkjkjkjkjk@gmail.com", "WrongPass!") is None


def test_login_route_accepts_long_email_and_password(client, test_db):
    repo = UserRepository(test_db)
    long_email = "comerciante.p2p.venezuela.testing.cuenta.larga.2026@gmail.com"
    repo.create_user(
        username="trader_largo",
        password_hash=AuthService.hash_password("ClaveSegura123!"),
        role="TRADER",
        email=long_email,
        is_active=True,
    )

    resp = client.post("/api/auth/login", json={"username": long_email, "password": "ClaveSegura123!"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["access_token"]
    assert body["user"]["username"] == "trader_largo"
    assert body["user"]["email"] == long_email


def test_google_login_url_uses_only_non_sensitive_scopes(oauth_settings):
    assert set(LOGIN_SCOPES) == {"openid", "email", "profile"}
    state = create_state(0, TEST_SECRET, now=1_700_000_000)
    assert verify_state(state, TEST_SECRET, now=1_700_000_010) == 0

    url = build_login_authorization_url(
        oauth_settings,
        state=state,
        redirect_uri="http://localhost:3000/login",
    )
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    scopes = set(qs["scope"][0].split())
    assert scopes == {"openid", "email", "profile"}
    assert "drive" not in qs["scope"][0]
    assert "spreadsheets" not in qs["scope"][0]
    assert qs["redirect_uri"] == ["http://localhost:3000/login"]

    sheets_state = create_state(user_id=7, secret=TEST_SECRET, now=1_700_000_000)
    assert verify_state(sheets_state, TEST_SECRET, now=1_700_000_010) == 7
    with pytest.raises(GoogleOAuthError):
        verify_state(f"{sheets_state}x", TEST_SECRET, now=1_700_000_010)


def test_google_login_start_rejects_open_redirect_and_builds_url(client):
    bad = client.get("/api/auth/google/start", params={"redirect_uri": "https://evil.example/login"})
    assert bad.status_code == 400

    bad_path = client.get("/api/auth/google/start", params={"redirect_uri": "http://localhost:3000/sheets"})
    assert bad_path.status_code == 400

    ok = client.get("/api/auth/google/start", params={"redirect_uri": "http://localhost:3000/login"})
    assert ok.status_code == 200
    auth_url = ok.json()["authorization_url"]
    parsed_auth = urlparse(auth_url)
    assert parsed_auth.scheme == "https"
    assert parsed_auth.hostname == "accounts.google.com"
    assert parsed_auth.path == "/o/oauth2/v2/auth"
    assert "drive.file" not in auth_url
    assert "spreadsheets" not in auth_url


def test_google_login_callback_existing_and_new_user(client, test_db):
    repo = UserRepository(test_db)
    existing = repo.create_user(
        username="trader_existente",
        password_hash=AuthService.hash_password("ClaveSegura123!"),
        role="TRADER",
        email="jkjkjkjkjk@gmail.com",
        is_active=True,
        email_verified=True,
    )

    state = create_state(0, TEST_SECRET)
    with patch(
        "src.api.routes.auth.exchange_login_code",
        return_value={"email": "jkjkjkjkjk@gmail.com", "name": "Trader Existente", "email_verified": True},
    ):
        resp_existing = client.post(
            "/api/auth/google",
            json={"code": "fake-code-1", "state": state, "redirect_uri": "http://localhost:3000/login"},
        )
    assert resp_existing.status_code == 200
    data_existing = resp_existing.json()
    assert data_existing["user"]["id"] == existing.id
    assert data_existing["user"]["role"] == "TRADER"

    state2 = create_state(0, TEST_SECRET)
    with patch(
        "src.api.routes.auth.exchange_login_code",
        return_value={"email": "nuevo.usuario@gmail.com", "name": "Nuevo Usuario", "email_verified": True},
    ):
        resp_new = client.post(
            "/api/auth/google",
            json={"code": "fake-code-2", "state": state2, "redirect_uri": "http://localhost:3000/login"},
        )
    assert resp_new.status_code == 200
    data_new = resp_new.json()
    assert data_new["user"]["email"] == "nuevo.usuario@gmail.com"
    assert data_new["user"]["role"] == "INVITADO"
    assert data_new["access_token"]


def test_google_login_rejects_unverified_and_sub_mismatch_and_requires_pw_proof(client, test_db):
    repo = UserRepository(test_db)
    unverified = repo.create_user(
        username="trader_noverif",
        password_hash=AuthService.hash_password("ClaveSegura123!"),
        role="TRADER",
        email="noverif@gmail.com",
        is_active=True,
        email_verified=False,
    )
    assert unverified.email_verified is False

    state_u = create_state(0, TEST_SECRET)
    with patch(
        "src.api.routes.auth.exchange_login_code",
        return_value={"email": "noverif@gmail.com", "name": "No Verif", "email_verified": True, "sub": "sub-u"},
    ):
        resp_u = client.post(
            "/api/auth/google",
            json={"code": "code-u", "state": state_u, "redirect_uri": "http://localhost:3000/login"},
        )
    assert resp_u.status_code == 409

    verified = repo.create_user(
        username="trader_sub_bound",
        password_hash=AuthService.hash_password("ClaveSegura123!"),
        role="TRADER",
        email="bound@gmail.com",
        telegram_id="555000111",
        is_active=True,
        email_verified=True,
    )
    state_b1 = create_state(0, TEST_SECRET)
    with patch(
        "src.api.routes.auth.exchange_login_code",
        return_value={"email": "bound@gmail.com", "name": "Bound", "email_verified": True, "sub": "sub-111"},
    ):
        resp_b1 = client.post(
            "/api/auth/google",
            json={"code": "code-b1", "state": state_b1, "redirect_uri": "http://localhost:3000/login"},
        )
    assert resp_b1.status_code == 200
    token = resp_b1.json()["access_token"]
    assert verified.id == resp_b1.json()["user"]["id"]

    state_b2 = create_state(0, TEST_SECRET)
    with patch(
        "src.api.routes.auth.exchange_login_code",
        return_value={"email": "bound@gmail.com", "name": "Bound", "email_verified": True, "sub": "sub-222"},
    ):
        resp_b2 = client.post(
            "/api/auth/google",
            json={"code": "code-b2", "state": state_b2, "redirect_uri": "http://localhost:3000/login"},
        )
    assert resp_b2.status_code == 409

    # Actualizar contraseña fuera de onboarding inicial requiere current_password u OTP
    headers = {"Authorization": f"Bearer {token}"}
    resp_pw_fail = client.post(
        "/api/auth/recovery-profile",
        headers=headers,
        json={"password": "NuevaClaveSegura456!"},
    )
    assert resp_pw_fail.status_code == 400

    resp_pw_ok = client.post(
        "/api/auth/recovery-profile",
        headers=headers,
        json={"current_password": "ClaveSegura123!", "password": "NuevaClaveSegura456!"},
    )
    assert resp_pw_ok.status_code == 200

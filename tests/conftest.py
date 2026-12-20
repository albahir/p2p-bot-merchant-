"""Configuración global y fixtures compartidas de pytest."""

import os

import pytest

# Garantizar variables de entorno requeridas a nivel de módulo durante la fase de recolección de pytest en CI
os.environ.setdefault(
    "MASTER_ENCRYPTION_KEY",
    "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
)
os.environ.setdefault(
    "JWT_SECRET_KEY",
    "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
)
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "123456:fake_token_for_tests")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")


@pytest.fixture(autouse=True)
def setup_test_master_key(monkeypatch):
    """Asegura que MASTER_ENCRYPTION_KEY esté presente en entornos CI sin config/.env."""
    monkeypatch.setenv(
        "MASTER_ENCRYPTION_KEY",
        "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    )
    monkeypatch.setenv(
        "JWT_SECRET_KEY",
        "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    )


@pytest.fixture(autouse=True)
def clear_ledger_cache_between_tests():
    """Limpia cachés en memoria de módulo entre pruebas con SQLite aislado."""
    from src.api.routes import accounting as acc_routes
    from src.api.routes import fiscal as fiscal_routes
    from src.reporting import bcv_service as bcv_mod
    from src.reporting.period_continuity import invalidate_opening_cache

    acc_routes._LEDGER_CACHE.clear()
    fiscal_routes.invalidate_fiscal_summary_cache()
    invalidate_opening_cache()
    bcv_mod._MODULE_BCV_RATE = None
    bcv_mod._MODULE_BCV_DICT = None
    bcv_mod._MODULE_BCV_FAIL_TS = 0.0
    yield
    acc_routes._LEDGER_CACHE.clear()
    invalidate_opening_cache()
    bcv_mod._MODULE_BCV_RATE = None
    bcv_mod._MODULE_BCV_DICT = None
    bcv_mod._MODULE_BCV_FAIL_TS = 0.0

"""Pruebas unitarias TDD para Fase 2: push WebSocket de paneles P2P con deduplicación."""

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import pytest


class _FakeWebSocket:
    def __init__(self) -> None:
        self.accepted = False
        self.sent_texts: list[str] = []

    async def accept(self) -> None:
        self.accepted = True

    async def send_text(self, data: str) -> None:
        self.sent_texts.append(data)


def test_connection_manager_deduplicates_and_pushes_subscribed_panels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dos clientes suscritos al mismo panel deben disparar 1 sola consulta y ambos recibir panels_update."""
    from src.api.routes.websockets import ConnectionManager

    mgr = ConnectionManager()
    ws1 = _FakeWebSocket()
    ws2 = _FakeWebSocket()

    panel_a = {
        "panel_id": "p1",
        "asset": "USDT",
        "fiat": "VES",
        "trade_type": "SELL",
        "bank": "Banesco",
        "amount_ves": 100000,
        "merchant_only": False,
        "hide_promoted": False,
        "max_time_min": None,
        "sort_by": "PRICE",
        "rows": 10,
    }

    calls: list[list[dict[str, Any]]] = []

    class _FakeMonitor:
        def fetch_multi_panels(self, panel_specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
            calls.append(panel_specs)
            return [
                {
                    "panel_id": spec["panel_id"],
                    "asset": spec["asset"],
                    "fiat": spec["fiat"],
                    "trade_type": spec["trade_type"],
                    "bank": spec["bank"],
                    "best_price": 1095.5,
                    "ads": [],
                    "source": "live_panel",
                    "timestamp": datetime.now(UTC),
                }
                for spec in panel_specs
            ]

    async def _run() -> None:
        await mgr.connect(ws1)  # type: ignore[arg-type]
        await mgr.connect(ws2)  # type: ignore[arg-type]
        mgr.set_panel_subscription(ws1, [panel_a])  # type: ignore[arg-type]
        mgr.set_panel_subscription(ws2, [panel_a])  # type: ignore[arg-type]
        await mgr.broadcast_subscribed_panels_once(monitor=_FakeMonitor())

    asyncio.run(_run())

    # Solo 1 especificación deduplicada enviada al monitor
    assert len(calls) == 1
    assert len(calls[0]) == 1

    # Ambos clientes reciben su payload panels_update
    assert len(ws1.sent_texts) == 1
    assert len(ws2.sent_texts) == 1
    msg1 = json.loads(ws1.sent_texts[0])
    msg2 = json.loads(ws2.sent_texts[0])
    assert msg1["type"] == "panels_update"
    assert msg1["panels"][0]["panel_id"] == "p1"
    assert msg1["panels"][0]["best_price"] == 1095.5
    assert msg2["type"] == "panels_update"
    assert msg2["panels"][0]["panel_id"] == "p1"


def test_connection_manager_push_client_panels_now_updates_single_client_without_reconnecting() -> None:
    """Al actualizar filtros sobre WS abierto, push_client_panels_now responde solo a ese cliente al instante."""
    from src.api.routes.websockets import ConnectionManager

    mgr = ConnectionManager()
    ws1 = _FakeWebSocket()
    ws2 = _FakeWebSocket()

    panel_buy = {
        "panel_id": "p1",
        "asset": "USDT",
        "fiat": "VES",
        "trade_type": "BUY",
        "bank": "Banesco",
        "amount_ves": 100000,
        "merchant_only": False,
        "hide_promoted": True,
        "max_time_min": 15,
        "sort_by": "PRICE",
        "rows": 10,
    }
    panel_other = {
        "panel_id": "p2",
        "asset": "USDT",
        "fiat": "VES",
        "trade_type": "SELL",
        "bank": "Mercantil",
        "amount_ves": 50000,
    }

    class _FakeMonitor:
        def fetch_multi_panels(self, panel_specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
            return [
                {
                    "panel_id": spec["panel_id"],
                    "best_price": 1096.25,
                    "ads": [],
                    "source": "binance_bapi",
                    "timestamp": datetime.now(UTC),
                }
                for spec in panel_specs
            ]

    async def _run() -> None:
        await mgr.connect(ws1)  # type: ignore[arg-type]
        await mgr.connect(ws2)  # type: ignore[arg-type]
        mgr.set_panel_subscription(ws1, [panel_buy])  # type: ignore[arg-type]
        mgr.set_panel_subscription(ws2, [panel_other])  # type: ignore[arg-type]
        await mgr.push_client_panels_now(ws1, monitor=_FakeMonitor())  # type: ignore[arg-type]

    asyncio.run(_run())

    assert len(ws1.sent_texts) == 1
    assert len(ws2.sent_texts) == 0
    payload = json.loads(ws1.sent_texts[0])
    assert payload["type"] == "panels_update"
    assert payload["panels"][0]["panel_id"] == "p1"
    assert payload["panels"][0]["best_price"] == 1096.25

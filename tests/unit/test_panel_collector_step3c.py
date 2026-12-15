"""Pruebas unitarias Paso 3c: métricas completas del colector y log JSON estructurado cada 10 ticks."""

import asyncio
import json
import logging

import httpx
import pytest

from src.api.routes.websockets import ConnectionManager
from src.core.panel_collector import PanelCollector, ProxyConfig


class _FakeWS:
    def __init__(self) -> None:
        self.sent_texts: list[str] = []

    async def accept(self) -> None:
        return None

    async def send_text(self, data: str) -> None:
        self.sent_texts.append(data)


def test_metrics_and_structured_log_every_10_ticks(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verifica contadores por tick, deque tick_duration_ms, escape_rate y evento JSON cada 10 ticks."""
    monkeypatch.setenv("P2P_USE_PANEL_COLLECTOR", "1")

    async def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"code": "000000", "data": [], "total": 0})

    async def _run() -> PanelCollector:
        collector = PanelCollector(
            proxies=[ProxyConfig("direct", None)],
            transport_factory=lambda _p: httpx.MockTransport(handler),
        )
        await collector.startup()
        try:
            mgr = ConnectionManager()
            mgr._panel_collector = collector
            ws = _FakeWS()
            await mgr.connect(ws)  # type: ignore[arg-type]
            mgr.set_panel_subscription(
                ws,  # type: ignore[arg-type]
                [
                    {"panel_id": "p1", "asset": "USDT", "fiat": "VES", "trade_type": "SELL", "bank": "Banesco"},
                    {"panel_id": "p2", "asset": "USDT", "fiat": "VES", "trade_type": "SELL", "bank": "Todos"},
                ],
            )

            with caplog.at_level(logging.INFO, logger="api_websockets"):
                for idx in range(10):
                    await mgr._broadcast_tick_v2(collector=collector)
                    mgr._record_and_maybe_log_tick_stats(0.015 + idx * 0.001)

            snap = collector.get_metrics_snapshot(active_ws_clients=len(mgr.active_connections))
            assert snap["unique_keys_per_tick"] == 1
            assert snap["total_panels_per_tick"] == 2
            assert snap["active_ws_clients"] == 1
            assert len(snap["tick_duration_ms"]) == 10
            assert snap["tick_p50_ms"] > 0
            assert snap["tick_p95_ms"] >= snap["tick_p50_ms"]
            assert snap["escape_rate"] >= 0.0

            stats_logs = [
                json.loads(rec.message)
                for rec in caplog.records
                if "panel_tick_stats" in rec.message
            ]
            assert len(stats_logs) == 1
            log_evt = stats_logs[0]
            assert log_evt["event"] == "panel_tick_stats"
            assert log_evt["unique_keys"] == 1
            assert log_evt["total_panels"] == 2
            assert "p50_ms" in log_evt and "p95_ms" in log_evt
            return collector
        finally:
            await collector.aclose()

    asyncio.run(_run())

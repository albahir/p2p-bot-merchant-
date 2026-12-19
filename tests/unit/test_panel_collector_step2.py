"""Pruebas unitarias Paso 2: PanelCollector.fetch_deduped, singleflight, pacing, jitter, cooldowns y health-check."""

import asyncio
import json
import time
from typing import Any

import httpx

from src.core.panel_collector import (
    CanonicalKey,
    PanelCollector,
    ProxyConfig,
    parse_proxy_pool,
)


def _ok_response(ads: list[dict[str, Any]] | None = None) -> httpx.Response:
    return httpx.Response(
        200,
        json={"code": "000000", "data": ads or [{"advNo": "1"}], "total": 1},
    )


def test_parse_proxy_pool_labels() -> None:
    pool = parse_proxy_pool("direct,socks5://warp2:1080,socks5://warp3:1080")
    assert [p.label for p in pool] == ["direct", "warp2", "warp3"]
    assert pool[0].proxy_url is None
    assert pool[1].proxy_url == "socks5://warp2:1080"
    assert pool[2].proxy_url == "socks5://warp3:1080"


def test_fetch_deduped_singleflight_identical_keys_and_parallel_distinct_keys() -> None:
    """2 keys iguales -> 1 sola llamada HTTP; 2 keys distintas -> 2 llamadas en paralelo."""
    calls: list[str] = []
    in_flight_now = 0
    max_parallel = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight_now, max_parallel
        body = json.loads(request.content.decode("utf-8"))
        assert body["transAmount"] == 0
        assert body["payTypes"] == []
        assert body["countries"] == []
        assert body["publisherType"] is None

        in_flight_now += 1
        max_parallel = max(max_parallel, in_flight_now)
        calls.append(f"{body['asset']}:{body['tradeType']}")
        await asyncio.sleep(0.12)
        in_flight_now -= 1
        return _ok_response([{"advNo": body["tradeType"]}])

    async def _run() -> None:
        nonlocal max_parallel
        collector = PanelCollector(
            proxies=[ProxyConfig("direct", None)],
            transport_factory=lambda _p: httpx.MockTransport(handler),
        )
        await collector.startup()
        try:
            k_sell = CanonicalKey("USDT", "VES", "SELL", 1, 20)
            # Dos llamadas concurrentes por la misma key -> 1 sola petición HTTP
            r1, r2 = await asyncio.gather(
                collector.fetch_deduped([k_sell]),
                collector.fetch_deduped([k_sell]),
            )
            assert len(calls) == 1
            assert r1[k_sell].ads == [{"advNo": "SELL"}]
            assert r2[k_sell].ads == [{"advNo": "SELL"}]
            assert r1[k_sell].stale is False

            # 2 keys distintas -> corren en paralelo
            calls.clear()
            max_parallel = 0
            k_buy = CanonicalKey("USDT", "VES", "BUY", 1, 20)
            res_both = await collector.fetch_deduped([k_buy, k_sell])
            assert len(calls) == 2
            assert max_parallel == 2
            assert res_both[k_buy].ads == [{"advNo": "BUY"}]
            assert res_both[k_sell].ads == [{"advNo": "SELL"}]
        finally:
            await collector.aclose()

    asyncio.run(_run())


def test_rate_limit_cooldown_backoff_cap_and_reset_on_200() -> None:
    """429 aplica backoff 10s -> 30s -> 90s (cap), rota al proxy2 y resetea nivel a 0 al recibir 200."""
    statuses: dict[str, list[int]] = {
        "direct": [429, 429, 429, 200],
        "warp2": [200, 200],
    }
    used_by: list[str] = []

    def make_transport(proxy: ProxyConfig) -> httpx.MockTransport:
        async def handler(_req: httpx.Request) -> httpx.Response:
            used_by.append(proxy.label)
            code = statuses[proxy.label].pop(0) if statuses[proxy.label] else 200
            if code == 200:
                return _ok_response([{"proxy": proxy.label}])
            return httpx.Response(code, json={"code": "429"})

        return httpx.MockTransport(handler)

    async def _run() -> None:
        collector = PanelCollector(
            proxies=[ProxyConfig("direct", None), ProxyConfig("warp2", "socks5://warp2:1080")],
            transport_factory=make_transport,
        )
        await collector.startup()
        try:
            k1 = CanonicalKey("USDT", "VES", "BUY", 1, 20)
            # 1er 429 en direct -> cooldown_level=1 (10s)
            res1 = await collector.fetch_deduped([k1])
            assert res1[k1].ads is None
            assert res1[k1].stale is False
            assert collector._cooldown_level["direct"] == 1
            assert collector._metrics["cooldown_remaining_sec"]["direct"] > 5.0
            assert collector._metrics["requests_429"]["direct"] == 1

            # Siguiente request va por warp2
            res2 = await collector.fetch_deduped([k1])
            assert res2[k1].ads == [{"proxy": "warp2"}]
            assert res2[k1].stale is False
            assert used_by[-1] == "warp2"

            # Forzamos 2do y 3er 429 en direct para validar cap en 90s
            collector._cooldowns["direct"] = 0.0
            collector._cooldowns["warp2"] = time.monotonic() + 300.0
            await collector.fetch_deduped([k1])
            assert collector._cooldown_level["direct"] == 2
            assert 20.0 < collector._metrics["cooldown_remaining_sec"]["direct"] <= 30.0

            collector._cooldowns["direct"] = 0.0
            await collector.fetch_deduped([k1])
            assert collector._cooldown_level["direct"] == 3
            assert 80.0 < collector._metrics["cooldown_remaining_sec"]["direct"] <= 90.0

            # 4to 429 simulado mantiene cap en nivel 3 (90s)
            collector._apply_cooldown("direct", is_timeout=False)
            assert collector._cooldown_level["direct"] == 3

            # Todos en cooldown -> devuelve ads=None (o stale si había caché previa; aquí limpiamos stale para probar error total)
            collector._stale_cache.clear()
            res_none = await collector.fetch_deduped([k1])
            assert res_none[k1].ads is None
            assert res_none[k1].stale is False

            # Al expirar cooldown de direct y recibir 200 -> reset nivel a 0 (sin health-check para direct)
            collector._cooldowns["direct"] = 0.0
            res_ok = await collector.fetch_deduped([k1])
            assert res_ok[k1].ads == [{"proxy": "direct"}]
            assert collector._cooldown_level["direct"] == 0
            assert collector._metrics["requests_200"]["direct"] == 1
        finally:
            await collector.aclose()

    asyncio.run(_run())


def test_semaphore_caps_in_flight_at_5_per_proxy_and_jitter_applies() -> None:
    """10 keys simultáneas en 1 proxy -> máx 5 en vuelo; 2 concurrentes aplican jitter >= 30ms."""
    current_active = 0
    max_active = 0
    call_times: list[float] = []
    gate = asyncio.Event()

    async def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal current_active, max_active
        call_times.append(time.monotonic())
        current_active += 1
        max_active = max(max_active, current_active)
        await gate.wait()
        current_active -= 1
        return _ok_response()

    async def _run() -> None:
        collector = PanelCollector(
            proxies=[ProxyConfig("direct", None)],
            transport_factory=lambda _p: httpx.MockTransport(handler),
        )
        await collector.startup()
        try:
            keys = [CanonicalKey("USDT", "VES", "SELL", page=i, rows=20) for i in range(1, 11)]
            task = asyncio.create_task(collector.fetch_deduped(keys))
            await asyncio.sleep(0.15)
            assert max_active == 5
            assert collector._metrics["in_flight"]["direct"] == 5
            gate.set()
            res = await task
            assert len(res) == 10
            assert all(v.ads is not None for v in res.values())
            assert max_active == 5
            # Jitter >= 30ms entre la 1ra y 2da petición concurrente
            assert len(call_times) >= 2
            assert (call_times[1] - call_times[0]) >= 0.025
        finally:
            await collector.aclose()

    asyncio.run(_run())


def test_warp_health_check_reentry_and_timeout_backoff() -> None:
    """warp2 hace health-check (rows=1) tras expirar cooldown; timeout aplica backoff 5s."""
    warp_calls: list[int] = []
    warp_responses: list[Any] = [
        httpx.Response(429, json={"code": "429"}),  # fallo inicial
        httpx.Response(403, json={"code": "403"}),  # health-check fallido
        _ok_response([{"advNo": "hc"}]),           # health-check exitoso
        _ok_response([{"advNo": "real"}]),         # petición real tras reintegrar
    ]

    def make_transport(proxy: ProxyConfig) -> httpx.MockTransport:
        async def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            if proxy.label == "warp2":
                warp_calls.append(int(body["rows"]))
                nxt = warp_responses.pop(0)
                if isinstance(nxt, BaseException):
                    raise nxt
                return nxt
            raise httpx.ReadTimeout("Simulated 4s timeout", request=request)

        return httpx.MockTransport(handler)

    async def _run() -> None:
        collector = PanelCollector(
            proxies=[ProxyConfig("warp2", "socks5://warp2:1080"), ProxyConfig("direct", None)],
            transport_factory=make_transport,
        )
        await collector.startup()
        try:
            k = CanonicalKey("USDT", "VES", "BUY", 1, 20)
            # 1) warp2 recibe 429 -> cooldown nivel 1 (10s) y _needs_health_check=True
            assert (await collector.fetch_deduped([k]))[k].ads is None
            assert collector._needs_health_check["warp2"] is True

            # 2) Expira cooldown de warp2 -> health check falla (403), extiende cooldown; luego direct da timeout (5s)
            collector._cooldowns["warp2"] = 0.0
            res_fail = await collector.fetch_deduped([k])
            assert res_fail[k].ads is None
            assert warp_calls == [20, 1]
            assert collector._metrics["health_check_fail"]["warp2"] == 1
            assert collector._metrics["cooldown_remaining_sec"]["warp2"] > 5.0
            assert collector._metrics["timeouts"]["direct"] == 1
            assert 2.0 < collector._metrics["cooldown_remaining_sec"]["direct"] <= 5.0

            # 3) Expira cooldown de warp2 otra vez -> health check (rows=1) da 200 -> reintegra y ejecuta petición real (rows=20)
            collector._cooldowns["warp2"] = 0.0
            res_ok = await collector.fetch_deduped([k])
            assert res_ok[k].ads == [{"advNo": "real"}]
            assert warp_calls == [20, 1, 1, 20]
            assert collector._metrics["health_check_success"]["warp2"] == 1
            assert collector._needs_health_check["warp2"] is False
            assert collector._cooldown_level["warp2"] == 0
        finally:
            await collector.aclose()

    asyncio.run(_run())


def test_all_proxies_in_cooldown_returns_none_without_exception() -> None:
    """Si todos los proxies están en cooldown, fetch_deduped devuelve {key: None} sin lanzar excepción."""
    called = False

    async def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return _ok_response()

    async def _run() -> None:
        collector = PanelCollector(
            proxies=[
                ProxyConfig("direct", None),
                ProxyConfig("warp2", "socks5://warp2:1080"),
                ProxyConfig("warp3", "socks5://warp3:1080"),
            ],
            transport_factory=lambda _p: httpx.MockTransport(handler),
        )
        await collector.startup()
        try:
            future_ts = time.monotonic() + 60.0
            collector._cooldowns = {"direct": future_ts, "warp2": future_ts, "warp3": future_ts}
            k1 = CanonicalKey("USDT", "VES", "BUY", 1, 20)
            k2 = CanonicalKey("USDT", "VES", "SELL", 1, 20)
            res = await collector.fetch_deduped([k1, k2])
            assert res[k1].ads is None and res[k1].stale is False
            assert res[k2].ads is None and res[k2].stale is False
            assert called is False
        finally:
            await collector.aclose()

    asyncio.run(_run())


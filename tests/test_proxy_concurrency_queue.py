import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

import httpx

import src.core.spread_monitor as sm


def _build_mock_item(route: str) -> SimpleNamespace:
    return SimpleNamespace(
        adv=SimpleNamespace(
            advNo=f"A-{route}",
            price="1058.35",
            surplusAmount="500.0",
            tradableQuantity="500.0",
            minSingleTransAmount="5000.0",
            maxSingleTransAmount="500000.0",
            tradeMethods=[],
            payTimeLimit=15,
        ),
        bank_names=["Banesco"],
        advertiser=SimpleNamespace(
            userNo="U1",
            nickName="Tester",
            monthOrderCount=100,
            monthFinishRate=0.99,
            positiveRate=0.99,
            userType="merchant",
            userGrade=2,
        ),
    )


def test_per_ip_concurrency_queue_simulation_30_panels(monkeypatch):
    sm.reset_panel_runtime_state()
    monkeypatch.setenv("P2P_BAPI_PROXY_URLS", "direct,socks5://warp2:1080,socks5://warp3:1080")

    lock = threading.Lock()
    active_by_proxy: dict[str, int] = {}
    peak_by_proxy: dict[str, int] = {}
    total_by_proxy: dict[str, int] = {}

    def fake_search_ads(self, **kwargs):
        route = self.proxy_url or "direct"
        with lock:
            cur = active_by_proxy.get(route, 0) + 1
            active_by_proxy[route] = cur
            peak_by_proxy[route] = max(peak_by_proxy.get(route, 0), cur)
            total_by_proxy[route] = total_by_proxy.get(route, 0) + 1
        try:
            if route == "socks5://warp2:1080" and total_by_proxy[route] == 1:
                raise httpx.ConnectTimeout("Simulated CloudFront timeout on warp2")
            time.sleep(0.15)
            return SimpleNamespace(total=1, data=[_build_mock_item(route)])
        finally:
            with lock:
                active_by_proxy[route] = max(0, active_by_proxy.get(route, 1) - 1)

    banks = ["Banesco", "Mercantil", "BancoDeVenezuela", "PagoMovil", "BBVAProvincial", "BNC"]
    amounts = [10000.0, 25000.0, 50000.0, 100000.0, 250000.0]
    tasks = [(b, a) for b in banks for a in amounts]

    t0 = time.perf_counter()
    monitor = sm.SpreadMonitor()
    with (
        patch.object(sm.BinanceP2PClient, "search_p2p_ads", fake_search_ads),
        ThreadPoolExecutor(max_workers=30) as pool,
    ):
        futs = [
            pool.submit(
                monitor.fetch_single_panel_ads,
                asset="USDT",
                fiat="VES",
                trade_type="SELL",
                bank=b,
                amount_ves=a,
                merchant_only=False,
                rows=5,
            )
            for b, a in tasks
        ]
        results = [f.result() for f in futs]
    elapsed = time.perf_counter() - t0

    print(f"\n[SIMULACION 30 PANELES] Tiempo: {elapsed:.2f}s | Picos/IP: {peak_by_proxy} | Hits: {total_by_proxy}")
    assert len(results) == 30
    assert all(peak <= sm.MAX_BAPI_CONCURRENCY_PER_IP for peak in peak_by_proxy.values()), peak_by_proxy
    assert sm._PROXY_COOLDOWN_UNTIL.get("socks5://warp2:1080", 0.0) > 0.0

    before_warp2 = total_by_proxy.get("socks5://warp2:1080", 0)
    with patch.object(sm.BinanceP2PClient, "search_p2p_ads", fake_search_ads):
        monitor.fetch_single_panel_ads(
            asset="USDT",
            fiat="VES",
            trade_type="SELL",
            bank="Banesco",
            amount_ves=999000.0,
            merchant_only=False,
            rows=5,
        )
    assert total_by_proxy.get("socks5://warp2:1080", 0) == before_warp2


def test_stress_15_users_x_8_capture_panels_zero_cache_banner(monkeypatch):
    """Simula 15 usuarios simultáneos abriendo los 8 paneles reales (P1-P8) con variaciones únicas."""
    sm.reset_panel_runtime_state()
    monkeypatch.setenv("P2P_BAPI_PROXY_URLS", "direct,socks5://warp2:1080,socks5://warp3:1080")

    lock = threading.Lock()
    active_by_proxy: dict[str, int] = {}
    peak_by_proxy: dict[str, int] = {}
    upstream_calls = 0

    def fake_search_ads(self, **kwargs):
        nonlocal upstream_calls
        route = self.proxy_url or "direct"
        with lock:
            upstream_calls += 1
            cur = active_by_proxy.get(route, 0) + 1
            active_by_proxy[route] = cur
            peak_by_proxy[route] = max(peak_by_proxy.get(route, 0), cur)
        try:
            time.sleep(0.14)
            return SimpleNamespace(total=1, data=[_build_mock_item(route)])
        finally:
            with lock:
                active_by_proxy[route] = max(0, active_by_proxy.get(route, 1) - 1)

    base_panels = [
        ("USDT", "SELL", "Banesco", 20000.0),
        ("USDT", "SELL", "Banesco", 60000.0),
        ("USDT", "SELL", "Banesco", 180000.0),
        ("USDT", "SELL", "PagoMovil", 50000.0),
        ("USDC", "SELL", "PagoMovil", 150000.0),
        ("USDC", "SELL", "Banesco", 120000.0),
        ("USDT", "SELL", "Todos", 0.0),
        ("USDT", "BUY", "Banesco", 500000.0),
    ]

    all_requests = [
        (asset, side, bank, base_amt + (u * 2500.0 if base_amt > 0 else 0.0))
        for u in range(15)
        for asset, side, bank, base_amt in base_panels
    ]

    latencies: list[float] = []
    t0 = time.perf_counter()
    monitor = sm.SpreadMonitor()

    def run_one(req: tuple[str, str, str, float]) -> dict:
        asset, side, bank, amt = req
        ts = time.perf_counter()
        res = monitor.fetch_single_panel_ads(
            asset=asset,
            fiat="VES",
            trade_type=side,
            bank=bank,
            amount_ves=amt,
            merchant_only=False,
            rows=5,
        )
        latencies.append(time.perf_counter() - ts)
        return res

    with (
        patch.object(sm.BinanceP2PClient, "search_p2p_ads", fake_search_ads),
        ThreadPoolExecutor(max_workers=len(all_requests)) as pool,
    ):
        responses = list(pool.map(run_one, all_requests))

    total_elapsed = time.perf_counter() - t0
    latencies.sort()
    p50_ms = latencies[len(latencies) // 2] * 1000
    p95_ms = latencies[int(len(latencies) * 0.95)] * 1000
    stale_or_error = sum(1 for r in responses if r.get("source") != "binance_bapi")

    print(
        f"\n[ESTRES 15 USUARIOS x 8 PANELES = 120 REQS] "
        f"Tiempo: {total_elapsed:.2f}s | P50: {p50_ms:.0f}ms | P95: {p95_ms:.0f}ms | "
        f"BAPI reales: {upstream_calls}/120 (dedup: {120 - upstream_calls}) | "
        f"Banner caché: {stale_or_error}/120 | Picos/IP: {peak_by_proxy}"
    )

    assert len(responses) == 120
    assert stale_or_error == 0
    assert all(peak <= sm.MAX_BAPI_CONCURRENCY_PER_IP for peak in peak_by_proxy.values()), peak_by_proxy

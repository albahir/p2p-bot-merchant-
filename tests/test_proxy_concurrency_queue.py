import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import httpx

import src.core.spread_monitor as sm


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
            from types import SimpleNamespace
            item = SimpleNamespace(
                adv=SimpleNamespace(
                    advNo=f"A-{route}",
                    price="1050.0",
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
            return SimpleNamespace(total=1, data=[item])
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
    # Una petición nueva después de la falla de warp2 debe enrutar directo a direct o warp3 sin tocar warp2
    before_warp2 = total_by_proxy.get("socks5://warp2:1080", 0)
    with patch.object(sm.BinanceP2PClient, "search_p2p_ads", fake_search_ads):
        monitor.fetch_single_panel_ads(asset="USDT", fiat="VES", trade_type="SELL", bank="Banesco", amount_ves=999000.0, merchant_only=False, rows=5)
    assert total_by_proxy.get("socks5://warp2:1080", 0) == before_warp2
    assert elapsed < 2.2

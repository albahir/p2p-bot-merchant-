"""Canal de WebSockets en tiempo real para transmisión de spreads, paneles P2P, tasas y alertas."""

import asyncio
import contextlib
import json
import logging
import os
import time
from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from src.core.panel_collector import (
    HIGH_AMOUNT_THRESHOLD,
    MIN_RESULTS_THRESHOLD,
    CanonicalKey,
    PanelCollector,
    PanelSub,
    apply_panel_filters,
    build_panel_sub_from_spec,
)

logger = logging.getLogger("api_websockets")

router = APIRouter(tags=["WebSockets"])

PANEL_BROADCAST_INTERVAL_SECONDS = 2.0
MAX_WS_PANELS_PER_CONNECTION = 16


def is_panel_collector_enabled() -> bool:
    """Feature flag P2P_USE_PANEL_COLLECTOR (default '0' OFF para rollback instantáneo sin redeploy)."""
    return os.getenv("P2P_USE_PANEL_COLLECTOR", "0") == "1"


def _ws_json_default(obj: Any) -> Any:
    """Serializa tipos no nativos de JSON (como datetime/Decimal) sin romper tramas WebSocket."""
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, Decimal):
        return float(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def _serialize_ws_message(payload: dict[str, Any]) -> str:
    return json.dumps(payload, default=_ws_json_default)


def _panel_dedup_key(spec: dict[str, Any]) -> tuple[Any, ...]:
    return (
        str(spec.get("asset") or "USDT").upper(),
        str(spec.get("fiat") or "VES").upper(),
        str(spec.get("trade_type") or "SELL").upper(),
        str(spec.get("bank") or "Todos"),
        spec.get("amount_ves"),
        bool(spec.get("merchant_only", False)),
        bool(spec.get("hide_promoted", False)),
        spec.get("max_time_min"),
        str(spec.get("sort_by") or "PRICE").upper(),
        int(spec.get("rows") or 10),
    )


class ConnectionManager:
    """Administrador de conexiones WebSocket activas con capacidad de broadcast y suscripción de paneles."""

    def __init__(self) -> None:
        self.active_connections: list[WebSocket] = []
        self.panel_subscriptions: dict[WebSocket, list[dict[str, Any]]] = {}
        self._broadcaster_task: asyncio.Task[None] | None = None
        self._client_push_tasks: dict[WebSocket, asyncio.Task[None]] = {}
        self._panel_collector: PanelCollector | None = None
        self._tick_counter: int = 0

    def _get_panel_collector(self) -> PanelCollector:
        return self._panel_collector if self._panel_collector is not None else PanelCollector.get_instance()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self.active_connections.append(websocket)
        logger.debug("Nueva conexión WebSocket establecida. Total activas: %d", len(self.active_connections))

    def disconnect(self, websocket: WebSocket) -> None:
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
            logger.debug("Conexión WebSocket cerrada. Total activas: %d", len(self.active_connections))
        self.panel_subscriptions.pop(websocket, None)
        pending_task = self._client_push_tasks.pop(websocket, None)
        if pending_task is not None and not pending_task.done():
            pending_task.cancel()

    def set_panel_subscription(self, websocket: WebSocket, panels: list[dict[str, Any]]) -> None:
        """Registra o actualiza la lista de paneles P2P suscritos para una conexión."""
        sanitized: list[dict[str, Any]] = []
        for item in panels[:MAX_WS_PANELS_PER_CONNECTION]:
            if not isinstance(item, dict):
                continue
            panel_id = str(item.get("panel_id") or "").strip()
            if not panel_id:
                continue
            sanitized.append({
                "panel_id": panel_id,
                "asset": str(item.get("asset") or "USDT").upper(),
                "fiat": str(item.get("fiat") or "VES").upper(),
                "trade_type": str(item.get("trade_type") or "SELL").upper(),
                "bank": str(item.get("bank") or "Todos"),
                "amount_ves": item.get("amount_ves"),
                "merchant_only": bool(item.get("merchant_only", False)),
                "hide_promoted": bool(item.get("hide_promoted", False)),
                "max_time_min": item.get("max_time_min"),
                "sort_by": str(item.get("sort_by") or "PRICE").upper(),
                "rows": max(5, min(20, int(item.get("rows") or 10))),
            })
        if sanitized:
            self.panel_subscriptions[websocket] = sanitized
        else:
            self.panel_subscriptions.pop(websocket, None)

    def collect_active_subscribers(self) -> dict[CanonicalKey, list[PanelSub]]:
        """Agrupa todas las suscripciones de paneles activas por su CanonicalKey mínima."""
        grouped: dict[CanonicalKey, list[PanelSub]] = {}
        for ws_conn, specs in list(self.panel_subscriptions.items()):
            for spec in specs:
                sub = build_panel_sub_from_spec(spec, ws_conn)
                grouped.setdefault(sub.canonical_key, []).append(sub)
        return grouped

    def is_panel_broadcaster_running(self) -> bool:
        """Indica si el bucle periódico de difusión de paneles está activo."""
        return self._broadcaster_task is not None and not self._broadcaster_task.done()

    def ensure_panel_broadcaster_running(self) -> None:
        """Inicia la tarea de difusión periódica de paneles si hay suscriptores y no está corriendo."""
        if self.is_panel_broadcaster_running():
            return
        with contextlib.suppress(RuntimeError):
            loop = asyncio.get_running_loop()
            self._broadcaster_task = loop.create_task(self._panel_broadcast_loop())

    async def _panel_broadcast_loop(self) -> None:
        while self.panel_subscriptions:
            tick_t0 = time.monotonic()
            use_v2 = is_panel_collector_enabled()
            try:
                if use_v2:
                    await self._broadcast_tick_v2()
                else:
                    await self._broadcast_tick_v1()
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - protección de bucle en vivo ante fallos transitorios
                logger.exception("panel broadcast tick failed")
            elapsed = time.monotonic() - tick_t0
            interval = PANEL_BROADCAST_INTERVAL_SECONDS
            if use_v2:
                self._record_and_maybe_log_tick_stats(elapsed)
                interval = self._get_panel_collector().recommended_tick_interval(
                    PANEL_BROADCAST_INTERVAL_SECONDS
                )
            await asyncio.sleep(max(0.0, interval - elapsed))

    def _record_and_maybe_log_tick_stats(self, elapsed_seconds: float) -> None:
        collector = self._get_panel_collector()
        collector.record_tick_duration(elapsed_seconds * 1000.0)
        self._tick_counter += 1
        if self._tick_counter % 10 == 0:
            snap = collector.get_metrics_snapshot()
            logger.info(
                json.dumps({
                    "event": "panel_tick_stats",
                    "emergency_mode": snap["emergency_mode"],
                    "unique_keys": snap["unique_keys_per_tick"],
                    "total_panels": snap["total_panels_per_tick"],
                    "stale_hits": snap["stale_cache_hits"],
                    "error_count": snap["error_fallback_count"],
                    "escape_rate": snap["escape_rate"],
                    "p50_ms": snap["tick_p50_ms"],
                    "p95_ms": snap["tick_p95_ms"],
                })
            )

    async def _broadcast_tick_v1(self, monitor: Any = None) -> None:
        """Ruta heredada v1 intacta (se ejecuta cuando P2P_USE_PANEL_COLLECTOR=0)."""
        await self.broadcast_subscribed_panels_once(monitor=monitor)

    async def _try_escape(
        self,
        collector: PanelCollector,
        panel: PanelSub,
        key: CanonicalKey,
        filtered: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], bool]:
        """Ejecuta fetch específico (con escape_cache 10s). Retorna (ads_filtrados, escape_failed)."""
        ads = await collector.fetch_escape(panel.filters, key)
        if ads is None:
            return filtered, True
        return apply_panel_filters(ads, panel.filters, trade_type=key.trade_type), False

    async def _broadcast_tick_v2(self, collector: PanelCollector | None = None) -> None:
        """Ruta v2 deduplicada por CanonicalKey con stale_cache (60s), escape hatch y fanout filtrado."""
        subs = self.collect_active_subscribers()
        if not subs:
            return

        active_collector = collector if collector is not None else self._get_panel_collector()
        unique_keys = list(subs.keys())
        total_panels = sum(len(v) for v in subs.values())
        active_collector._metrics["unique_keys_per_tick"] = len(unique_keys)
        active_collector._metrics["total_panels_per_tick"] = total_panels
        active_collector._metrics["active_ws_clients"] = len(self.active_connections)
        active_collector._metrics["escape_fetches_per_tick"] = 0

        results = await active_collector.fetch_deduped(unique_keys)

        from src.core.spread_monitor import SpreadMonitor

        monitor = SpreadMonitor()
        panels_by_ws: dict[WebSocket, list[dict[str, Any]]] = {}

        ordered_entries: list[tuple[PanelSub, CanonicalKey, list[dict[str, Any]], bool, bool, bool] | None] = []
        pending_escape_items: list[tuple[int, PanelSub, CanonicalKey, list[dict[str, Any]], bool]] = []

        for key, panel_subs in subs.items():
            res = results.get(key)
            if res is None or res.ads is None:
                for p in panel_subs:
                    bank_label = p.filters.bank or "Todos"
                    pay_types = monitor.resolve_binance_pay_types(bank_label)
                    panel_payload = monitor._build_panel_response(
                        panel_id=p.panel_id,
                        asset=key.asset,
                        fiat=key.fiat,
                        trade_type=key.trade_type,
                        bank_filter=bank_label,
                        pay_types=pay_types,
                        trans_amount_ves=p.filters.amount_ves,
                        merchant_only=p.filters.merchant_only,
                        hide_promoted=p.filters.hide_promoted,
                        max_time_min=p.filters.max_time_min,
                        sort_by=p.filters.sort_by.upper(),
                        target_rows=p.target_rows,
                        raw_total=0,
                        raw_ads=[],
                        source_label="error_fallback",
                    )
                    panels_by_ws.setdefault(p.websocket, []).append(panel_payload)
                continue

            for p in panel_subs:
                filtered = apply_panel_filters(res.ads, p.filters, trade_type=key.trade_type)
                slot_idx = len(ordered_entries)
                if len(filtered) < MIN_RESULTS_THRESHOLD or p.filters.amount_ves >= HIGH_AMOUNT_THRESHOLD:
                    ordered_entries.append(None)
                    pending_escape_items.append((slot_idx, p, key, filtered, res.stale))
                else:
                    ordered_entries.append((p, key, filtered, res.stale, False, False))

        if pending_escape_items:
            escape_outcomes = await asyncio.gather(
                *(
                    self._try_escape(active_collector, p, key, filtered)
                    for _slot_idx, p, key, filtered, _stale in pending_escape_items
                )
            )
            for (slot_idx, p, key, _orig_filtered, res_stale), (esc_filtered, escape_failed) in zip(
                pending_escape_items, escape_outcomes, strict=True
            ):
                ordered_entries[slot_idx] = (
                    p,
                    key,
                    esc_filtered,
                    res_stale,
                    escape_failed,
                    not escape_failed,
                )

        for entry in ordered_entries:
            assert entry is not None
            p, key, filtered, res_stale, escape_failed, escape_succeeded = entry
            bank_label = p.filters.bank or "Todos"
            pay_types = monitor.resolve_binance_pay_types(bank_label)
            if escape_failed and len(filtered) == 0:
                source_label = "error_fallback"
            elif escape_succeeded:
                source_label = "binance_bapi"
            else:
                source_label = "stale_cache" if res_stale else "binance_bapi"

            panel_payload = monitor._build_panel_response(
                panel_id=p.panel_id,
                asset=key.asset,
                fiat=key.fiat,
                trade_type=key.trade_type,
                bank_filter=bank_label,
                pay_types=pay_types,
                trans_amount_ves=p.filters.amount_ves,
                merchant_only=p.filters.merchant_only,
                hide_promoted=p.filters.hide_promoted,
                max_time_min=p.filters.max_time_min,
                sort_by=p.filters.sort_by.upper(),
                target_rows=p.target_rows,
                raw_total=len(filtered),
                raw_ads=filtered,
                source_label=source_label,
            )
            panels_by_ws.setdefault(p.websocket, []).append(panel_payload)

        if not panels_by_ws:
            return

        server_tick_ms = int(time.time() * 1000)
        send_coros = [
            self._send_ws_payload(
                ws_conn,
                _serialize_ws_message({
                    "type": "panels_update",
                    "panels": client_panels,
                    "server_tick_ms": server_tick_ms,
                }),
            )
            for ws_conn, client_panels in panels_by_ws.items()
            if client_panels
        ]
        if send_coros:
            failed = await asyncio.gather(*send_coros)
            for dead in failed:
                if dead is not None:
                    self.disconnect(dead)

    async def _send_ws_payload(
        self,
        connection: WebSocket,
        payload_str: str,
        *,
        timeout_seconds: float = 1.5,
    ) -> WebSocket | None:
        """Envía payload JSON a un socket individual con timeout acotado para no bloquear a otros clientes."""
        try:
            await asyncio.wait_for(connection.send_text(payload_str), timeout=timeout_seconds)
        except (TimeoutError, RuntimeError, OSError, ValueError, TypeError) as err:
            logger.warning("Error enviando mensaje por WebSocket: %s", err)
            return connection
        return None

    async def broadcast_subscribed_panels_once(self, monitor: Any = None) -> None:
        """Consulta una sola vez los libros únicos suscritos y empuja el resultado a cada cliente."""
        if not self.panel_subscriptions:
            return

        unique_specs_by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
        for specs in self.panel_subscriptions.values():
            for spec in specs:
                key = _panel_dedup_key(spec)
                if key not in unique_specs_by_key:
                    unique_specs_by_key[key] = dict(spec)

        if not unique_specs_by_key:
            return

        unique_list = list(unique_specs_by_key.values())
        try:
            if monitor is None:
                from src.core.spread_monitor import SpreadMonitor

                real_monitor = SpreadMonitor()
                results = await asyncio.wait_for(
                    asyncio.to_thread(
                        real_monitor.fetch_multi_panels,
                        unique_list,
                        cache_ttl_seconds=1.35,
                        max_panels=128,
                    ),
                    timeout=12.0,
                )
            else:
                results = await asyncio.wait_for(
                    asyncio.to_thread(monitor.fetch_multi_panels, unique_list),
                    timeout=12.0,
                )
        except TimeoutError:
            logger.warning("Timeout en consulta global WS de %d libros únicos (12s).", len(unique_list))
            return

        result_by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
        for spec, res in zip(unique_list, results, strict=False):
            result_by_key[_panel_dedup_key(spec)] = res

        server_tick_ms = int(time.time() * 1000)
        send_coros: list[Any] = []
        for connection, specs in list(self.panel_subscriptions.items()):
            client_panels: list[dict[str, Any]] = []
            for spec in specs:
                base_res = result_by_key.get(_panel_dedup_key(spec))
                if base_res is not None:
                    panel_payload = dict(base_res)
                    panel_payload["panel_id"] = spec["panel_id"]
                    client_panels.append(panel_payload)
            if not client_panels:
                continue
            send_coros.append(
                self._send_ws_payload(
                    connection,
                    _serialize_ws_message({
                        "type": "panels_update",
                        "panels": client_panels,
                        "server_tick_ms": server_tick_ms,
                    }),
                )
            )

        if send_coros:
            failed = await asyncio.gather(*send_coros)
            for dead in failed:
                if dead is not None:
                    self.disconnect(dead)

    async def push_client_panels_now(
        self,
        websocket: WebSocket,
        monitor: Any = None,
    ) -> None:
        """Actualiza de inmediato los paneles suscritos de un cliente reutilizando caché y Singleflight."""
        specs = self.panel_subscriptions.get(websocket)
        if not specs:
            return
        client_specs = [dict(spec) for spec in specs]
        try:
            if monitor is None:
                from src.core.spread_monitor import SpreadMonitor

                real_monitor = SpreadMonitor()
                results = await asyncio.wait_for(
                    asyncio.to_thread(
                        real_monitor.fetch_multi_panels,
                        client_specs,
                        max_panels=128,
                    ),
                    timeout=12.0,
                )
            else:
                results = await asyncio.wait_for(
                    asyncio.to_thread(monitor.fetch_multi_panels, client_specs),
                    timeout=12.0,
                )
        except TimeoutError:
            logger.warning("Timeout en push inmediato WS de paneles (12s).")
            return

        dead = await self._send_ws_payload(
            websocket,
            _serialize_ws_message({
                "type": "panels_update",
                "panels": results,
                "server_tick_ms": int(time.time() * 1000),
            }),
        )
        if dead is not None:
            self.disconnect(dead)

    def schedule_client_panels_push(self, websocket: WebSocket) -> None:
        """Encola con micro-coalescencia (60ms) una actualización inmediata sin desperdiciar hilos ante clics rápidos."""
        prev_task = self._client_push_tasks.pop(websocket, None)
        if prev_task is not None and not prev_task.done():
            prev_task.cancel()
        with contextlib.suppress(RuntimeError):
            loop = asyncio.get_running_loop()

            async def _debounced_push() -> None:
                await asyncio.sleep(0.06)
                await self.push_client_panels_now(websocket)

            task = loop.create_task(_debounced_push())
            self._client_push_tasks[websocket] = task

            def _cleanup(done_task: asyncio.Task[None]) -> None:
                if self._client_push_tasks.get(websocket) is done_task:
                    self._client_push_tasks.pop(websocket, None)

            task.add_done_callback(_cleanup)

    async def broadcast(self, message: dict[str, Any]) -> None:
        """Transmite un mensaje en formato JSON a todos los clientes conectados."""
        payload_str = _serialize_ws_message(message)
        dead_connections: list[WebSocket] = []
        for connection in self.active_connections:
            try:
                await connection.send_text(payload_str)
            except (RuntimeError, OSError, ValueError) as err:
                logger.debug("Error enviando mensaje por WebSocket: %s", err)
                dead_connections.append(connection)

        for dead in dead_connections:
            self.disconnect(dead)


manager = ConnectionManager()


@router.websocket("/ws/live")
async def websocket_live_endpoint(websocket: WebSocket) -> None:
    """Canal bidireccional en tiempo real para cotizaciones P2P, paneles, alertas y estado."""
    await manager.connect(websocket)
    try:
        await websocket.send_json({
            "type": "connected",
            "message": "Conectado al canal en tiempo real de P2P Merchant.",
        })

        while True:
            data_text = await websocket.receive_text()
            if len(data_text) > 8192:
                continue
            try:
                msg = json.loads(data_text)
                if not isinstance(msg, dict):
                    continue
                action = msg.get("action")
                if action == "ping":
                    await websocket.send_json({"type": "pong"})
                elif action == "subscribe_panels":
                    panels = msg.get("panels")
                    if isinstance(panels, list):
                        was_running = manager.is_panel_broadcaster_running()
                        manager.set_panel_subscription(websocket, panels)
                        manager.ensure_panel_broadcaster_running()
                        if was_running:
                            manager.schedule_client_panels_push(websocket)
                elif action == "unsubscribe_panels":
                    manager.set_panel_subscription(websocket, [])
            except json.JSONDecodeError:
                pass
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except (RuntimeError, OSError, ValueError) as err:
        logger.debug("Excepción en conexión WebSocket: %s", err)
        manager.disconnect(websocket)

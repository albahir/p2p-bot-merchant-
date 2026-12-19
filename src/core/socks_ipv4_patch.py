"""Fuerza resolución IPv4 local para proxies SOCKS5 sync y async (evita 0x02 por DOMAINNAME)."""

from __future__ import annotations

import asyncio
import socket
from typing import Any


def _needs_ipv4_resolution(host: bytes | str) -> str | None:
    """Retorna el hostname ASCII a resolver si `host` no es ya una IPv4 literal."""
    host_str = host.decode("ascii") if isinstance(host, bytes) else str(host)
    try:
        socket.inet_aton(host_str)
        return None
    except OSError:
        return host_str


def _format_resolved_host(original: bytes | str, ipv4_str: str) -> bytes | str:
    return ipv4_str.encode("ascii") if isinstance(original, bytes) else ipv4_str


def _patch_sync() -> None:
    try:
        import httpcore._sync.socks_proxy as sync_sp
    except ImportError:
        return

    if getattr(sync_sp, "_ipv4_patch_applied", False):
        return

    orig_sync = sync_sp._init_socks5_connection

    def _patched_sync_init_socks5_connection(
        stream: Any,
        *,
        host: bytes,
        port: int,
        auth: tuple[bytes, bytes] | None = None,
    ) -> Any:
        hostname = _needs_ipv4_resolution(host)
        if hostname is not None:
            ipv4 = socket.gethostbyname(hostname)
            host = _format_resolved_host(host, ipv4)  # type: ignore[assignment]
        return orig_sync(stream=stream, host=host, port=port, auth=auth)

    sync_sp._init_socks5_connection = _patched_sync_init_socks5_connection  # type: ignore[assignment]
    sync_sp._ipv4_patch_applied = True  # type: ignore[attr-defined]


def _patch_async() -> None:
    try:
        import httpcore._async.socks_proxy as async_sp
    except ImportError:
        return

    if getattr(async_sp, "_ipv4_patch_applied", False):
        return

    orig_async = async_sp._init_socks5_connection

    async def _patched_async_init_socks5_connection(
        stream: Any,
        *,
        host: bytes,
        port: int,
        auth: tuple[bytes, bytes] | None = None,
    ) -> Any:
        hostname = _needs_ipv4_resolution(host)
        if hostname is not None:
            loop = asyncio.get_running_loop()
            infos = await loop.getaddrinfo(hostname, None, family=socket.AF_INET)
            if infos:
                ipv4 = str(infos[0][4][0])
                host = _format_resolved_host(host, ipv4)  # type: ignore[assignment]
        return await orig_async(stream=stream, host=host, port=port, auth=auth)

    async_sp._init_socks5_connection = _patched_async_init_socks5_connection  # type: ignore[assignment]
    async_sp._ipv4_patch_applied = True  # type: ignore[attr-defined]


def apply() -> None:
    """Aplica el parche IPv4 a httpcore SOCKS5 síncrono y asíncrono de forma idempotente."""
    _patch_sync()
    _patch_async()


apply()

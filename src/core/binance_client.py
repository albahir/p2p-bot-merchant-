"""Cliente de conexión oficial a Binance P2P con firma Ed25519, monitor de weight y sincronización de hora.
Cumple con la Constitución:
- Header x-mbx-used-weight vigilado proactivamente (< 5,000).
- Fail-closed ante 401, 403, 429 y 5xx.
- recvWindow configurado en 5000ms con compensación de deriva horaria (Clock Drift).
- Validación de respuestas con esquemas Pydantic tipados.
"""

import base64
import hashlib
import hmac
import logging
import threading
import time
import urllib.parse
from typing import Any, Self, cast

import httpx
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

import src.core.socks_ipv4_patch  # noqa: F401
from src.core.binance_schemas import (
    BinanceOrderHistoryResponse,
    BinanceSearchResponse,
    BinanceServerTime,
)

logger = logging.getLogger("binance_client")

MAX_ALLOWED_WEIGHT = 5000
WEIGHT_COOLDOWN_SECONDS = 60


class BinanceWeightExceededError(Exception):
    """Excepción lanzada cuando el peso consumido de la API supera el umbral seguro."""


class BinanceAuthError(Exception):
    """Excepción crítica lanzada cuando la API Key o firma es rechazada (Fail-Closed)."""


class BinanceTransientError(Exception):
    """Excepción transitoria (5xx, timeout o deriva -1021 recuperable) apta para reintento."""


class BinanceP2PClient:
    """Cliente oficial para operaciones P2P en Binance con firma Ed25519 y compensación de drift."""

    def __init__(
        self,
        api_key: str = "",
        private_key_pem: str = "",
        base_url: str = "https://api.binance.com",
        recv_window: int = 5000,
        proxy_url: str | None = None,
    ):
        self.api_key = api_key
        self.private_key_pem = private_key_pem
        self.base_url = base_url.rstrip("/")
        self.recv_window = recv_window
        self.proxy_url = proxy_url.strip() if proxy_url and proxy_url.strip() else None
        self.last_used_weight = 0
        self.time_offset_ms = 0  # serverTime - localTime
        self._http_client: httpx.Client | None = None
        self._http_lock = threading.Lock()

    def _get_http_client(self, timeout: float = 15.0) -> httpx.Client:
        """Retorna una sesión HTTP persistente y thread-safe (Keep-Alive pool) para evitar handshakes TLS repetidos."""
        if self._http_client is None or self._http_client.is_closed:
            with self._http_lock:
                if self._http_client is None or self._http_client.is_closed:
                    client_kwargs: dict[str, Any] = {
                        "timeout": httpx.Timeout(connect=2.5, read=timeout, write=2.5, pool=1.5),
                        "limits": httpx.Limits(max_connections=32, max_keepalive_connections=16),
                    }
                    if self.proxy_url:
                        client_kwargs["proxy"] = self.proxy_url
                    self._http_client = httpx.Client(**client_kwargs)
        return self._http_client

    def close(self) -> None:
        """Cierra limpiamente la sesión HTTP subyacente si está abierta."""
        if self._http_client is not None and not self._http_client.is_closed:
            self._http_client.close()
        self._http_client = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def sync_time(self) -> int:
        """Sincroniza el reloj local con el servidor de Binance para evitar el error -1021."""
        url = f"{self.base_url}/api/v3/time"
        try:
            client = self._get_http_client(timeout=6.0)
            res = client.get(url)
            if res.status_code == 200:
                data = BinanceServerTime.model_validate(res.json())
                local_now = int(time.time() * 1000)
                self.time_offset_ms = data.serverTime - local_now
                logger.info(f"Sincronización horaria con Binance exitosa. Offset: {self.time_offset_ms}ms")
                return self.time_offset_ms
        except (httpx.RequestError, ValueError) as e:
            logger.warning(f"No se pudo consultar /api/v3/time ({e}). Usando hora local.")
        return 0

    def get_synced_timestamp(self) -> int:
        """Devuelve el timestamp en milisegundos compensado con la hora del servidor."""
        return int(time.time() * 1000) + self.time_offset_ms

    def sign_params(self, params: dict[str, Any]) -> dict[str, Any]:
        """Calcula y agrega el parámetro 'signature' obligatorio utilizando la clave privada (Ed25519/RSA) o secret (HMAC)."""
        query_string = urllib.parse.urlencode(params)
        signature = self._generate_signature(query_string)
        signed = dict(params)
        signed["signature"] = signature
        return signed

    def _generate_signature(self, data: str) -> str:
        """Genera la firma criptográfica exigida por Binance sobre la cadena de parámetros urlencoded."""
        cleaned_key = self.private_key_pem.strip()
        data_bytes = data.encode("utf-8")

        # 1. Si es formato PEM (Ed25519 o RSA)
        if "-----BEGIN" in cleaned_key:
            try:
                priv_key = load_pem_private_key(cleaned_key.encode("utf-8"), password=None)
                if isinstance(priv_key, Ed25519PrivateKey):
                    raw_sig = priv_key.sign(data_bytes)
                    return base64.b64encode(raw_sig).decode("utf-8")
                elif isinstance(priv_key, RSAPrivateKey):
                    raw_sig = priv_key.sign(
                        data_bytes,
                        padding.PKCS1v15(),
                        hashes.SHA256()
                    )
                    return base64.b64encode(raw_sig).decode("utf-8")
                raise BinanceAuthError("Tipo de clave PEM no admitido: se requiere Ed25519 o RSA.")
            except Exception as e:
                raise BinanceAuthError(f"FAIL-CLOSED: Error al firmar petición con clave PEM: {e}") from e

        # 2. Si es clave secreta simétrica HMAC-SHA256 estándar de Binance
        return hmac.new(cleaned_key.encode("utf-8"), data_bytes, hashlib.sha256).hexdigest()

    def check_weight(self, headers: httpx.Headers) -> None:
        """Monitorea el header x-mbx-used-weight y aplica fail-closed preventivo si es necesario."""
        weight_str = headers.get("x-mbx-used-weight-1m") or headers.get("x-mbx-used-weight")
        if weight_str and weight_str.isdigit():
            self.last_used_weight = int(weight_str)
            logger.debug(f"API Used Weight: {self.last_used_weight}")
            if self.last_used_weight >= MAX_ALLOWED_WEIGHT:
                logger.warning(
                    f"ALERTA WEIGHT: {self.last_used_weight} >= {MAX_ALLOWED_WEIGHT}. "
                    f"Pausando por {WEIGHT_COOLDOWN_SECONDS} segundos."
                )
                time.sleep(WEIGHT_COOLDOWN_SECONDS)
                raise BinanceWeightExceededError(
                    f"FAIL-CLOSED: Límite de peso alcanzado ({self.last_used_weight})."
                )

    def _handle_response_errors(self, response: httpx.Response) -> dict[str, Any]:
        """Procesa y clasifica de forma segura los códigos de error de Binance (incluyendo 4xx con JSON)."""
        if response.status_code == 451:
            raise BinanceAuthError(
                "FAIL-CLOSED: Binance restringió el acceso desde la región/IP de este servidor (HTTP 451)."
            )

        if response.status_code in (418, 429):
            raise BinanceWeightExceededError(
                f"FAIL-CLOSED: Límite de tasa o bloqueo temporal de Binance (HTTP {response.status_code})."
            )

        if response.status_code in (401, 403):
            detail_msg = response.text
            try:
                err_body = response.json()
                if isinstance(err_body, dict):
                    err_code = str(err_body.get("code", ""))
                    err_txt = str(err_body.get("msg") or err_body.get("message") or detail_msg)
                    detail_msg = f"[{err_code}] {err_txt}" if err_code else err_txt
            except ValueError:
                pass
            raise BinanceAuthError(
                f"FAIL-CLOSED: Rechazo de autenticación Binance (HTTP {response.status_code}): {detail_msg}"
            )

        if response.status_code >= 500:
            response.raise_for_status()

        # En 400/4xx Binance suele enviar JSON estructurado con códigos (-2015, -1021, -1022, etc.)
        data: dict[str, Any] | None = None
        try:
            parsed = response.json()
            if isinstance(parsed, dict):
                data = cast(dict[str, Any], parsed)
        except ValueError:
            data = None

        if response.status_code >= 400:
            if data is None:
                raise RuntimeError(f"Error HTTP {response.status_code} de Binance.")
            code = str(data.get("code", response.status_code))
            msg = str(data.get("message") or data.get("msg") or f"Error HTTP {response.status_code}")
            if code in ("-1003", "100001003"):
                raise BinanceWeightExceededError(f"Rate limit de Binance alcanzado: {msg}")
            if code in ("-2014", "-2015", "-1022", "100001004", "100001005"):
                raise BinanceAuthError(f"FAIL-CLOSED: Clave rechazada, firma inválida o IP no autorizada ({code}): {msg}")
            if code in ("-1021", "100001006"):
                self.sync_time()
                raise BinanceTransientError(f"Desfase de reloj con Binance [{code}]: {msg}")
            raise RuntimeError(f"Error Binance [{code}]: {msg}")

        if data is None:
            raise RuntimeError("Respuesta JSON inválida de Binance API.")

        code = str(data.get("code", "000000"))
        if code not in ("000000", "0", "200"):
            msg = str(data.get("message") or data.get("msg") or "Error desconocido de API Binance")
            if code in ("-1003", "100001003"):
                raise BinanceWeightExceededError(f"Rate limit de Binance alcanzado: {msg}")
            if code in ("-2014", "-2015", "-1022", "100001004", "100001005"):
                raise BinanceAuthError(f"FAIL-CLOSED: Clave rechazada, firma inválida o IP no autorizada ({code}): {msg}")
            if code in ("-1021", "100001006"):
                self.sync_time()
                raise BinanceTransientError(f"Desfase de reloj con Binance [{code}]: {msg}")
            raise RuntimeError(f"Error Binance [{code}]: {msg}")
        return data

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type((httpx.RequestError, httpx.HTTPStatusError)),
        reraise=True
    )
    def search_p2p_ads(
        self,
        asset: str = "USDT",
        fiat: str = "VES",
        trade_type: str = "BUY",
        page: int = 1,
        rows: int = 10,
        pay_types: list[str] | None = None,
        trans_amount: float | None = None,
        merchant_check: bool = False,
        use_public_bapi: bool = False,
    ) -> BinanceSearchResponse:
        """Consulta y valida el order book de Binance P2P con filtros bancarios y esquemas tipados."""
        if use_public_bapi:
            url = "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search"
        else:
            url = f"{self.base_url}/sapi/v1/c2c/orderMatch/search"

        payload: dict[str, Any] = {
            "asset": asset,
            "fiat": fiat,
            "tradeType": trade_type,
            "page": page,
            "rows": rows,
            "payTypes": pay_types or [],
            "transAmount": str(trans_amount) if trans_amount is not None else "",
            "merchantCheck": merchant_check,
            "publisherType": "merchant" if merchant_check else None,
        }
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Content-Type": "application/json",
        }
        if self.api_key:
            headers["X-MBX-APIKEY"] = self.api_key

        http_client = self._get_http_client(timeout=3.5 if use_public_bapi else 10.0)
        response = http_client.post(url, json=payload, headers=headers)
        self.check_weight(response.headers)
        raw_data = self._handle_response_errors(response)
        validated = BinanceSearchResponse.model_validate(raw_data)
        return cast(BinanceSearchResponse, validated)

    def get_order_book(
        self,
        asset: str = "USDT",
        fiat: str = "VES",
        trade_type: str = "BUY",
        page: int = 1,
        rows: int = 10,
        pay_types: list[str] | None = None,
        trans_amount: float | None = None,
        merchant_check: bool = False,
    ) -> BinanceSearchResponse:
        """Alias retrocompatible para search_p2p_ads."""
        return self.search_p2p_ads(
            asset=asset,
            fiat=fiat,
            trade_type=trade_type,
            page=page,
            rows=rows,
            pay_types=pay_types,
            trans_amount=trans_amount,
            merchant_check=merchant_check,
        )

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        retry=retry_if_exception_type((httpx.RequestError, httpx.HTTPStatusError, BinanceTransientError)),
        reraise=True,
    )
    def get_order_history(
        self,
        trade_type: str,
        start_timestamp: int,
        end_timestamp: int,
        page: int = 1,
        rows: int = 100
    ) -> BinanceOrderHistoryResponse:
        """Consulta el histórico de órdenes con paginación de 30 días, Keep-Alive y reintento ante fallos transitorios."""
        thirty_days_ms = 30 * 24 * 60 * 60 * 1000
        if (end_timestamp - start_timestamp) > thirty_days_ms:
            raise ValueError("FAIL-CLOSED: La ventana de consulta histórica no puede superar los 30 días.")

        safe_rows = max(1, min(int(rows), 100))
        url = f"{self.base_url}/sapi/v1/c2c/orderMatch/listUserOrderHistory"
        params: dict[str, Any] = {
            "tradeType": trade_type,
            "startTimestamp": start_timestamp,
            "endTimestamp": end_timestamp,
            "page": page,
            "rows": safe_rows,
            "recvWindow": self.recv_window,
            "timestamp": self.get_synced_timestamp()
        }
        signed_params = self.sign_params(params)
        headers = {"X-MBX-APIKEY": self.api_key}

        client = self._get_http_client(timeout=15.0)
        response = client.get(url, params=signed_params, headers=headers)
        self.check_weight(response.headers)
        raw_data = self._handle_response_errors(response)
        validated_history = BinanceOrderHistoryResponse.model_validate(raw_data)
        return cast(BinanceOrderHistoryResponse, validated_history)

    @staticmethod
    def extract_payment_method_from_order_detail(raw_payload: dict[str, Any] | None) -> str | None:
        """Extrae el banco/método de pago real desde la respuesta getUserOrderDetail de Binance C2C."""
        if not isinstance(raw_payload, dict):
            return None
        data = raw_payload.get("data") if isinstance(raw_payload.get("data"), dict) else raw_payload
        if not isinstance(data, dict):
            return None

        direct = str(data.get("payMethodName") or "").strip()
        if direct:
            return direct[:50]

        names: list[str] = []
        raw_methods = data.get("payMethods") or data.get("payMethodList") or []
        if isinstance(raw_methods, list):
            for pm in raw_methods:
                if not isinstance(pm, dict):
                    continue
                lbl = str(
                    pm.get("payMethodName")
                    or pm.get("tradeMethodName")
                    or pm.get("identifier")
                    or ""
                ).strip()
                if lbl and lbl not in names:
                    names.append(lbl)
        if names:
            return " / ".join(names)[:50]
        return None

    @retry(
        stop=stop_after_attempt(2),
        wait=wait_exponential(multiplier=1, min=1, max=4),
        retry=retry_if_exception_type((httpx.TimeoutException, httpx.TransportError, BinanceTransientError)),
        reraise=True,
    )
    def get_user_order_detail(self, order_number: str) -> dict[str, Any]:
        """Consulta el detalle de una orden P2P en Binance para desambiguar su método de pago/banco."""
        url = f"{self.base_url}/sapi/v1/c2c/orderMatch/getUserOrderDetail"
        params: dict[str, Any] = {
            "orderNumber": str(order_number).strip(),
            "recvWindow": self.recv_window,
            "timestamp": self.get_synced_timestamp(),
        }
        signed_payload = self.sign_params(params)
        headers = {"X-MBX-APIKEY": self.api_key}
        client = self._get_http_client(timeout=10.0)
        response = client.post(url, json=signed_payload, headers=headers)
        self.check_weight(response.headers)
        return self._handle_response_errors(response)

    def create_ad(self, ad_payload: dict[str, Any]) -> dict[str, Any]:
        """Crea un anuncio en Binance P2P."""
        url = f"{self.base_url}/sapi/v1/c2c/ads/post"
        headers = {"X-MBX-APIKEY": self.api_key}
        payload: dict[str, Any] = {
            "recvWindow": self.recv_window,
            "timestamp": self.get_synced_timestamp(),
            **ad_payload
        }
        signed_payload = self.sign_params(payload)
        with httpx.Client(timeout=10.0) as client:
            response = client.post(url, json=signed_payload, headers=headers)
            self.check_weight(response.headers)
            return self._handle_response_errors(response)

    def update_ad(self, ad_no: str, update_payload: dict[str, Any]) -> dict[str, Any]:
        """Actualiza el precio o inventario de un anuncio."""
        url = f"{self.base_url}/sapi/v1/c2c/ads/update"
        headers = {"X-MBX-APIKEY": self.api_key}
        payload: dict[str, Any] = {
            "advNo": ad_no,
            "recvWindow": self.recv_window,
            "timestamp": self.get_synced_timestamp(),
            **update_payload
        }
        signed_payload = self.sign_params(payload)
        with httpx.Client(timeout=10.0) as client:
            response = client.post(url, json=signed_payload, headers=headers)
            self.check_weight(response.headers)
            return self._handle_response_errors(response)

    def pause_ad(self, ad_no: str) -> dict[str, Any]:
        """Pausa un anuncio propio."""
        return self.update_ad(ad_no=ad_no, update_payload={"advStatus": "PAUSED"})

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.2, min=0.1, max=1),
        retry=retry_if_exception_type(BinanceTransientError),
        reraise=True,
    )
    def _fetch_pay_transactions_page(
        self,
        start_timestamp: int | None = None,
        end_timestamp: int | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        url = f"{self.base_url}/sapi/v1/pay/transactions"
        params: dict[str, Any] = {
            "limit": max(1, min(int(limit), 100)),
            "recvWindow": self.recv_window,
            "timestamp": self.get_synced_timestamp(),
        }
        if start_timestamp is not None:
            params["startTime"] = int(start_timestamp)
        if end_timestamp is not None:
            params["endTime"] = int(end_timestamp)

        signed_params = self.sign_params(params)
        headers = {"X-MBX-APIKEY": self.api_key}

        with httpx.Client(timeout=12.0) as client:
            response = client.get(url, params=signed_params, headers=headers)
            self.check_weight(response.headers)
            raw_data = self._handle_response_errors(response)
            items = raw_data.get("data")
            if isinstance(items, list):
                return [item for item in items if isinstance(item, dict)]
            raise RuntimeError("Respuesta inválida de Binance Pay: el campo 'data' no es un array.")

    def get_pay_transactions(
        self,
        start_timestamp: int | None = None,
        end_timestamp: int | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Consulta el historial completo de Binance Pay paginando por ventana temporal.

        Endpoint oficial: GET /sapi/v1/pay/transactions (ventana máxima 90 días, max 100/página).
        """
        ninety_days_ms = 90 * 24 * 60 * 60 * 1000
        if (
            start_timestamp is not None
            and end_timestamp is not None
            and (end_timestamp - start_timestamp) > ninety_days_ms
        ):
            raise ValueError("FAIL-CLOSED: La consulta de Binance Pay no puede superar 90 días.")

        eff_limit = max(1, min(int(limit), 100))
        curr_start = start_timestamp
        all_items: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        max_pages = 25
        completed_cleanly = False

        for _ in range(max_pages):
            batch = self._fetch_pay_transactions_page(
                start_timestamp=curr_start,
                end_timestamp=end_timestamp,
                limit=eff_limit,
            )
            if not batch:
                completed_cleanly = True
                break

            max_tx_ms: int | None = None
            new_in_batch = 0
            for item in batch:
                tx_key = str(item.get("transactionId") or item.get("orderId") or "").strip()
                if tx_key and tx_key in seen_ids:
                    continue
                if tx_key:
                    seen_ids.add(tx_key)
                all_items.append(item)
                new_in_batch += 1
                raw_ts = item.get("transactionTime")
                if raw_ts is not None:
                    try:
                        ts_int = int(float(raw_ts))
                        if max_tx_ms is None or ts_int > max_tx_ms:
                            max_tx_ms = ts_int
                    except (ValueError, TypeError):
                        pass

            if len(batch) < eff_limit:
                completed_cleanly = True
                break
            if new_in_batch == 0 or max_tx_ms is None:
                raise RuntimeError(
                    "FAIL-CLOSED: Paginación de Binance Pay estancada sin registros nuevos o sin cursor temporal."
                )
            next_start = max_tx_ms + 1
            if curr_start is not None and next_start <= curr_start:
                raise RuntimeError(
                    "FAIL-CLOSED: El cursor temporal de Binance Pay no avanzó tras una página completa."
                )
            if end_timestamp is not None and next_start > int(end_timestamp):
                completed_cleanly = True
                break
            curr_start = next_start

        if not completed_cleanly:
            raise RuntimeError(
                "FAIL-CLOSED: El historial de Binance Pay supera el límite de 25 páginas; acota el período de búsqueda."
            )
        return all_items

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.2, min=0.1, max=1),
        retry=retry_if_exception_type(BinanceTransientError),
        reraise=True,
    )
    def _fetch_deposit_history_page(
        self,
        start_timestamp: int | None = None,
        end_timestamp: int | None = None,
        coin: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        url = f"{self.base_url}/sapi/v1/capital/deposit/hisrec"
        params: dict[str, Any] = {
            "status": 1,  # Solo depósitos acreditados / completados
            "limit": max(1, min(int(limit), 1000)),
            "offset": max(0, int(offset)),
            "recvWindow": self.recv_window,
            "timestamp": self.get_synced_timestamp(),
        }
        if coin:
            params["coin"] = coin.strip().upper()
        if start_timestamp is not None:
            params["startTime"] = int(start_timestamp)
        if end_timestamp is not None:
            params["endTime"] = int(end_timestamp)

        signed_params = self.sign_params(params)
        headers = {"X-MBX-APIKEY": self.api_key}
        with httpx.Client(timeout=12.0) as client:
            response = client.get(url, params=signed_params, headers=headers)
            self.check_weight(response.headers)
            if response.status_code != 200:
                self._handle_response_errors(response)
            raw = response.json()
            if isinstance(raw, list):
                return [item for item in raw if isinstance(item, dict)]
            if isinstance(raw, dict):
                self._handle_response_errors(response)
            raise RuntimeError("Respuesta inválida de Binance Depósitos: se esperaba un array.")

    def get_deposit_history(
        self,
        start_timestamp: int | None = None,
        end_timestamp: int | None = None,
        coin: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Consulta el historial de depósitos cripto on-chain / internos en Binance (GET /sapi/v1/capital/deposit/hisrec)."""
        eff_limit = max(1, min(int(limit), 1000))
        all_items: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        offset = 0
        max_pages = 25
        completed_cleanly = False

        for _ in range(max_pages):
            batch = self._fetch_deposit_history_page(
                start_timestamp=start_timestamp,
                end_timestamp=end_timestamp,
                coin=coin,
                limit=eff_limit,
                offset=offset,
            )
            if not batch:
                completed_cleanly = True
                break
            new_in_batch = 0
            for item in batch:
                key = str(item.get("id") or item.get("txId") or "").strip()
                if key and key in seen_ids:
                    continue
                if key:
                    seen_ids.add(key)
                all_items.append(item)
                new_in_batch += 1
            if len(batch) < eff_limit:
                completed_cleanly = True
                break
            if new_in_batch == 0:
                raise RuntimeError(
                    "FAIL-CLOSED: Paginación de depósitos Binance estancada sin nuevos registros."
                )
            offset += len(batch)

        if not completed_cleanly:
            raise RuntimeError(
                "FAIL-CLOSED: El historial de depósitos supera el límite de 25 páginas; acota el período de búsqueda."
            )
        return all_items

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.2, min=0.1, max=1),
        retry=retry_if_exception_type(BinanceTransientError),
        reraise=True,
    )
    def _fetch_withdraw_history_page(
        self,
        start_timestamp: int | None = None,
        end_timestamp: int | None = None,
        coin: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        url = f"{self.base_url}/sapi/v1/capital/withdraw/history"
        params: dict[str, Any] = {
            "status": 6,  # Solo retiros completados
            "limit": max(1, min(int(limit), 1000)),
            "offset": max(0, int(offset)),
            "recvWindow": self.recv_window,
            "timestamp": self.get_synced_timestamp(),
        }
        if coin:
            params["coin"] = coin.strip().upper()
        if start_timestamp is not None:
            params["startTime"] = int(start_timestamp)
        if end_timestamp is not None:
            params["endTime"] = int(end_timestamp)

        signed_params = self.sign_params(params)
        headers = {"X-MBX-APIKEY": self.api_key}
        with httpx.Client(timeout=12.0) as client:
            response = client.get(url, params=signed_params, headers=headers)
            self.check_weight(response.headers)
            if response.status_code != 200:
                self._handle_response_errors(response)
            raw = response.json()
            if isinstance(raw, list):
                return [item for item in raw if isinstance(item, dict)]
            if isinstance(raw, dict):
                self._handle_response_errors(response)
            raise RuntimeError("Respuesta inválida de Binance Retiros: se esperaba un array.")

    def get_withdraw_history(
        self,
        start_timestamp: int | None = None,
        end_timestamp: int | None = None,
        coin: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Consulta el historial de retiros/salidas cripto en Binance (GET /sapi/v1/capital/withdraw/history)."""
        eff_limit = max(1, min(int(limit), 1000))
        all_items: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        offset = 0
        max_pages = 25
        completed_cleanly = False

        for _ in range(max_pages):
            batch = self._fetch_withdraw_history_page(
                start_timestamp=start_timestamp,
                end_timestamp=end_timestamp,
                coin=coin,
                limit=eff_limit,
                offset=offset,
            )
            if not batch:
                completed_cleanly = True
                break
            new_in_batch = 0
            for item in batch:
                key = str(item.get("id") or item.get("txId") or "").strip()
                if key and key in seen_ids:
                    continue
                if key:
                    seen_ids.add(key)
                all_items.append(item)
                new_in_batch += 1
            if len(batch) < eff_limit:
                completed_cleanly = True
                break
            if new_in_batch == 0:
                raise RuntimeError(
                    "FAIL-CLOSED: Paginación de depósitos Binance estancada sin nuevos registros."
                )
            offset += len(batch)

        if not completed_cleanly:
            raise RuntimeError(
                "FAIL-CLOSED: El historial de retiros supera el límite de 25 páginas; acota el período de búsqueda."
            )
        return all_items

    def get_convert_trade_flow_page(
        self,
        start_timestamp: int | None = None,
        end_timestamp: int | None = None,
        limit: int = 100,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Consulta una página de Binance Convert (GET /sapi/v1/convert/tradeFlow) y devuelve (items, moreData)."""
        import time as _time

        now_ms = int(_time.time() * 1000)
        end_ms = int(end_timestamp) if end_timestamp is not None else now_ms
        # Binance Convert exige startTime y endTime (ventana máx. 30 días por consulta)
        start_ms = int(start_timestamp) if start_timestamp is not None else (end_ms - 30 * 24 * 3600 * 1000)
        eff_limit = max(1, min(int(limit), 1000))

        url = f"{self.base_url}/sapi/v1/convert/tradeFlow"
        params: dict[str, Any] = {
            "startTime": start_ms,
            "endTime": end_ms,
            "limit": eff_limit,
            "recvWindow": self.recv_window,
            "timestamp": self.get_synced_timestamp(),
        }
        signed_params = self.sign_params(params)
        headers = {"X-MBX-APIKEY": self.api_key}
        with httpx.Client(timeout=12.0) as client:
            response = client.get(url, params=signed_params, headers=headers)
            self.check_weight(response.headers)
            if response.status_code != 200:
                self._handle_response_errors(response)
            raw = response.json()
            if isinstance(raw, dict):
                items = raw.get("list")
                more_data = bool(raw.get("moreData"))
                if isinstance(items, list):
                    return (
                        [
                            item
                            for item in items
                            if isinstance(item, dict)
                            and str(item.get("orderStatus") or "SUCCESS").upper() == "SUCCESS"
                        ],
                        more_data,
                    )
                if "code" in raw and raw.get("code") not in (0, 200):
                    self._handle_response_errors(response)
                return [], False
            if isinstance(raw, list):
                return [item for item in raw if isinstance(item, dict)], False
            raise RuntimeError("Respuesta inválida de Binance Convert: se esperaba un objeto con 'list'.")

    def get_convert_trade_flow(
        self,
        start_timestamp: int | None = None,
        end_timestamp: int | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Consulta el historial de conversiones internas Binance Convert (GET /sapi/v1/convert/tradeFlow)."""
        items, _ = self.get_convert_trade_flow_page(
            start_timestamp=start_timestamp,
            end_timestamp=end_timestamp,
            limit=limit,
        )
        return items

"""Rutas de gestión, sincronización y descarga de órdenes de Binance P2P."""

import logging
import secrets
import threading
import time
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session, sessionmaker

from config.settings import Settings
from src.api.deps import get_db, get_settings, require_authenticated, require_trader
from src.api.schemas.orders import (
    OrderItemResponse,
    OrderListResponse,
    SyncOrdersRequest,
    SyncOrdersResponse,
)
from src.core.binance_history_syncer import BinanceHistorySyncer
from src.data.models import BankVoucher, Order, User
from src.data.repositories import OrderRepository, _apply_user_scope, parse_vet_date_bounds
from src.security.file_guards import MAX_ORDERS_UPLOAD_BYTES, read_upload_bounded

router = APIRouter(prefix="/api/orders", tags=["Órdenes P2P"])


def _compute_effective_unit_price(o: Order) -> float:
    """Precio efectivo real por USDT incorporando la comisión cobrada directamente por Binance."""
    crypto = float(getattr(o, "crypto_amount", 0.0) or 0.0)
    fiat = float(getattr(o, "fiat_amount", 0.0) or 0.0)
    fee_crypto = max(0.0, float(getattr(o, "fee_crypto", 0.0) or 0.0))
    unit_px = float(getattr(o, "unit_price", 0.0) or 0.0)
    if fiat <= 0.0 or crypto <= 0.0:
        return round(unit_px, 4)
    trade_type = str(getattr(o, "trade_type", "") or "").upper()
    if trade_type == "BUY" and fee_crypto > 0.0 and crypto > fee_crypto:
        return round(fiat / (crypto - fee_crypto), 4)
    if trade_type == "SELL" and fee_crypto > 0.0:
        return round(fiat / (crypto + fee_crypto), 4)
    return round(unit_px if unit_px > 0.0 else (fiat / crypto), 4)



@router.get("", response_model=OrderListResponse)
def list_orders(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_authenticated)],
    page: Annotated[int, Query(ge=1, description="Número de página")] = 1,
    page_size: Annotated[int, Query(ge=1, le=200, description="Cantidad de registros por página")] = 50,
    trade_type: Annotated[str | None, Query(pattern="^(BUY|SELL)$")] = None,
    order_status: Annotated[str | None, Query()] = None,
    payment_method: Annotated[str | None, Query(max_length=64, description="Filtro por banco o método de pago")] = None,
    date_from: Annotated[str | None, Query(description="Fecha inicio YYYY-MM-DD (Hora VET UTC-4)")] = None,
    date_to: Annotated[str | None, Query(description="Fecha fin YYYY-MM-DD (Hora VET UTC-4)")] = None,
    min_amount: Annotated[float | None, Query(ge=0.0, description="Cantidad mínima en USDT")] = None,
    max_amount: Annotated[float | None, Query(ge=0.0, description="Cantidad máxima en USDT")] = None,
    sort_by: Annotated[
        str,
        Query(pattern="^(date_desc|date_asc|amount_desc|amount_asc|price_desc|price_asc)$"),
    ] = "date_desc",
    search: Annotated[str | None, Query(description="Búsqueda por número de orden, contraparte o banco")] = None,
    bank_reconciliation: Annotated[
        str | None,
        Query(pattern="^(ALL|RECONCILED|UNRECONCILED)$", description="Estado de conciliación bancaria"),
    ] = None,
    asset: Annotated[str | None, Query(max_length=20, description="Filtro de criptoactivo (ALL, USDT, USDC, BTC)")] = None,
) -> OrderListResponse:
    """Retorna el listado paginado y filtrado de órdenes registradas por el operador autenticado."""
    try:
        start_dt, end_dt = parse_vet_date_bounds(date_from, date_to)
    except ValueError as err:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(err),
        ) from err

    uid = int(current_user.id) if current_user and current_user.id is not None else None
    repo = OrderRepository(db, user_id=uid)
    skip = (page - 1) * page_size
    total, items = repo.list_paginated(
        skip=skip,
        limit=page_size,
        trade_type=trade_type,
        order_status=order_status,
        start_date=start_dt,
        end_date=end_dt,
        search=search,
        user_id=uid,
        payment_method=payment_method,
        min_amount=min_amount,
        max_amount=max_amount,
        sort_by=sort_by,
        bank_reconciliation=bank_reconciliation,
        asset=asset,
    )
    comp_count, vol_usdt, vol_ves, avg_px = repo.get_completed_aggregates(
        trade_type=trade_type,
        order_status=order_status,
        start_date=start_dt,
        end_date=end_dt,
        search=search,
        user_id=uid,
        payment_method=payment_method,
        min_amount=min_amount,
        max_amount=max_amount,
        bank_reconciliation=bank_reconciliation,
    )

    page_order_nums = [str(o.order_number) for o in items if getattr(o, "order_number", None)]
    bank_stats_by_order: dict[str, tuple[bool, float]] = {}
    if page_order_nums:
        vq: Any = (
            db.query(
                BankVoucher.associated_order_number,
                func.coalesce(func.sum(BankVoucher.bank_fee_ves), 0.0),
                func.count(BankVoucher.id),
            )
            .filter(
                BankVoucher.verification_status == "MATCHED",
                BankVoucher.associated_order_number.in_(page_order_nums),
            )
            .group_by(BankVoucher.associated_order_number)
        )
        vq = _apply_user_scope(db, vq, BankVoucher, uid)
        for ord_num, fee_sum, v_cnt in vq.all():
            if ord_num:
                bank_stats_by_order[str(ord_num)] = (
                    int(v_cnt or 0) > 0,
                    round(float(fee_sum or 0.0), 2),
                )

    enriched_items: list[OrderItemResponse] = []
    for o in items:
        item_res = OrderItemResponse.model_validate(o)
        b_recon, b_fee = bank_stats_by_order.get(str(o.order_number), (False, 0.0))
        item_res.effective_unit_price = _compute_effective_unit_price(o)
        item_res.bank_reconciled = b_recon
        item_res.bank_fee_ves = b_fee
        enriched_items.append(item_res)

    return OrderListResponse(
        total=total,
        page=page,
        page_size=page_size,
        filtered_completed_count=comp_count,
        filtered_volume_usdt=vol_usdt,
        filtered_volume_ves=vol_ves,
        filtered_avg_unit_price=avg_px,
        items=enriched_items,
    )


class SyncOrdersJobStartResponse(BaseModel):
    job_id: str
    status: Literal["PENDING", "RUNNING", "COMPLETED", "FAILED"]


class SyncOrdersJobStatusResponse(BaseModel):
    job_id: str
    status: Literal["PENDING", "RUNNING", "COMPLETED", "FAILED"]
    stage: str = "Iniciando"
    error: str | None = None
    result: SyncOrdersResponse | None = None


_ORDER_SYNC_JOBS: dict[str, dict[str, Any]] = {}
_ORDER_SYNC_JOBS_LOCK = threading.Lock()
_ORDER_SYNC_JOB_TTL_SECONDS = 900.0
_ORDER_SYNC_JOB_DELIVERED_TTL_SECONDS = 60.0
_ORDER_SYNC_JOB_MAX_ITEMS = 16


def _prune_order_sync_jobs(now_ts: float) -> None:
    expired = [
        jid
        for jid, info in _ORDER_SYNC_JOBS.items()
        if (now_ts - float(info.get("updated_at", 0.0))) > _ORDER_SYNC_JOB_TTL_SECONDS
        or (
            info.get("delivered_at") is not None
            and (now_ts - float(info["delivered_at"])) > _ORDER_SYNC_JOB_DELIVERED_TTL_SECONDS
        )
    ]
    for jid in expired:
        _ORDER_SYNC_JOBS.pop(jid, None)
    if len(_ORDER_SYNC_JOBS) > _ORDER_SYNC_JOB_MAX_ITEMS:
        ordered = sorted(
            _ORDER_SYNC_JOBS.items(),
            key=lambda kv: float(kv[1].get("updated_at", 0.0)),
        )
        for jid, _ in ordered[: len(_ORDER_SYNC_JOBS) - _ORDER_SYNC_JOB_MAX_ITEMS]:
            _ORDER_SYNC_JOBS.pop(jid, None)


def _resolve_user_binance_keys(db: Session, settings: Settings, uid: int | None) -> tuple[str, str]:
    from src.api.routes.settings import _user_binance_key_names
    from src.security.api_key_manager import ApiKeyManager

    k_api, k_priv, _ = _user_binance_key_names(uid)
    api_key = ""
    private_key = ""
    try:
        factory = sessionmaker(bind=db.get_bind())
        km = ApiKeyManager(master_key=settings.MASTER_ENCRYPTION_KEY, db_session_factory=factory)
        api_key = (km.get_secret(k_api) or "").strip()
        private_key = (km.get_secret(k_priv) or "").strip()
    except (ValueError, KeyError, OSError, RuntimeError, TypeError):
        pass
    if not api_key or not private_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "No tienes configuradas tus credenciales de Binance API. "
                "Ve a Configuración → API de Binance, guarda tu API Key y clave secreta/privada, y vuelve a intentar."
            ),
        )
    return api_key, private_key


def _sync_convert_365d_chain(bind: Any, uid: int | None, settings: Settings) -> tuple[int, str | None, str | None]:
    """Ejecuta Convert API últimos 180d + encadenado automático +180d previos hasta cubrir 365d."""
    from datetime import UTC, datetime, timedelta, timezone

    from src.api.routes import accounting as acc_routes

    vet_now = datetime.now(UTC).astimezone(timezone(timedelta(hours=-4)))
    eff_uid = uid or 0
    acc_routes._BINANCE_PAY_SYNC_COOLDOWN.pop((eff_uid, "convert_180d"), None)
    acc_routes._BINANCE_PAY_SYNC_COOLDOWN.pop((eff_uid, "convert_prev_180d"), None)

    conv_session_factory = sessionmaker(bind=bind, autocommit=False, autoflush=False)
    conv_db = conv_session_factory()
    total_pairs = 0
    oldest_at: str | None = None
    warn_msg: str | None = None
    try:
        r1 = acc_routes._execute_sync_binance_pay_movements(
            acc_routes.SyncBinancePayRequest(
                year=vet_now.year,
                month=vet_now.month,
                include_spot_transfers=True,
                sync_scope="convert_180d",
            ),
            conv_db,
            eff_uid,
            settings,
        )
        total_pairs += int(getattr(r1, "inserted", 0) or 0)
        oldest_at = getattr(r1, "convert_oldest_at", None) or oldest_at
        r2 = acc_routes._execute_sync_binance_pay_movements(
            acc_routes.SyncBinancePayRequest(
                year=vet_now.year,
                month=vet_now.month,
                include_spot_transfers=True,
                sync_scope="convert_prev_180d",
            ),
            conv_db,
            eff_uid,
            settings,
        )
        total_pairs += int(getattr(r2, "inserted", 0) or 0)
        oldest_at = getattr(r2, "convert_oldest_at", None) or oldest_at
    except Exception as exc:  # noqa: BLE001
        warn_msg = f"Convert 365d parcial: {str(exc)[:140]}"
    finally:
        conv_db.close()
    return total_pairs, oldest_at, warn_msg


def _prewarm_fiscal_cache_async(bind: Any, uid: int | None) -> None:
    """Precalienta /api/fiscal/summary en segundo plano tras sincronizar (solo fuera de SQLite en memoria)."""
    if bind is None or getattr(getattr(bind, "dialect", None), "name", "") == "sqlite" or uid is None:
        return

    def _runner() -> None:
        from src.api.routes.fiscal import get_fiscal_summary

        s = sessionmaker(bind=bind, autocommit=False, autoflush=False)()
        try:
            u = s.query(User).filter(User.id == uid).first()
            if u is not None:
                get_fiscal_summary(db=s, current_user=u, all_time=True, cost_method="FIFO")
        except Exception as exc:  # noqa: BLE001
            logging.getLogger("orders_route").debug("Prewarm fiscal cache diferido: %s", exc)
        finally:
            s.close()

    threading.Thread(target=_runner, name=f"prewarm-fiscal-{uid}", daemon=True).start()


def _execute_sync_binance_orders(
    req: SyncOrdersRequest,
    db: Session,
    uid: int | None,
    settings: Settings,
) -> SyncOrdersResponse:
    from concurrent.futures import ThreadPoolExecutor
    from datetime import date as date_cls

    from src.core.binance_client import BinanceP2PClient
    from src.data.models import AccountingPeriodBalance

    api_key, private_key = _resolve_user_binance_keys(db, settings, uid)

    eff_start_date: date_cls | None = None
    if req.start_date:
        try:
            eff_start_date = date_cls.fromisoformat(req.start_date.strip())
        except ValueError as err:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Formato inválido para start_date (use YYYY-MM-DD).",
            ) from err
    elif req.year is not None and req.month is not None:
        period_str = f"{req.year}-{req.month:02d}"
        cfg_q = db.query(AccountingPeriodBalance).filter(AccountingPeriodBalance.period == period_str)
        if uid is not None:
            cfg_q = cfg_q.filter(AccountingPeriodBalance.user_id == uid)
        cfg_row = cfg_q.first()
        if cfg_row is not None and cfg_row.cutoff_start_date is not None:
            eff_start_date = cfg_row.cutoff_start_date  # type: ignore[assignment]

    syncer = BinanceHistorySyncer()
    smart_365d = bool(req.days > 180 and req.year is None and req.month is None)
    bind = db.get_bind()
    use_parallel = smart_365d and getattr(getattr(bind, "dialect", None), "name", "") != "sqlite"

    convert_pairs_synced = 0
    convert_oldest_at: str | None = None
    convert_warn: str | None = None

    def _run_p2p():
        with BinanceP2PClient(api_key=api_key, private_key_pem=private_key) as client:
            return syncer.sync_orders(
                client=client,
                db=db,
                days=req.days,
                trade_type=req.trade_type or "ALL",
                page_size=100,
                user_id=uid,
                year=req.year,
                month=req.month,
                start_date=eff_start_date,
                only_completed=req.only_completed,
                include_exports=False,
                auto_reconcile=True,
            )

    if use_parallel:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_conv = pool.submit(_sync_convert_365d_chain, bind, uid, settings)
            result = _run_p2p()
            convert_pairs_synced, convert_oldest_at, convert_warn = f_conv.result()
    else:
        result = _run_p2p()
        if smart_365d:
            convert_pairs_synced, convert_oldest_at, convert_warn = _sync_convert_365d_chain(bind, uid, settings)

    if not result.success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=result.error_message or "Error sincronizando con Binance API.",
        )

    import json as _json
    from datetime import UTC, datetime, timedelta, timezone

    from src.data.models import FiscalPeriodSnapshot, SystemState
    from src.reporting.accounting_engine import AccountingEngine

    vet_tz = timezone(timedelta(hours=-4))
    vet_now = datetime.now(UTC).astimezone(vet_tz)
    pending_key = f"pending_retro_adj:{uid if uid is not None else 0}"
    pending_row = db.query(SystemState).filter(SystemState.key == pending_key).first()
    pending_periods: set[tuple[int, int]] = set()
    if pending_row and pending_row.value:
        try:
            for item_p in _json.loads(str(pending_row.value)):
                if isinstance(item_p, str) and "-" in item_p:
                    py, pm = item_p.split("-", 1)
                    pending_periods.add((int(py), int(pm)))
        except (ValueError, TypeError):
            pass

    affected_months: set[tuple[int, int]] = set(pending_periods)
    if result.orders_inserted > 0 or result.orders_updated > 0 or result.reconciled_vouchers > 0:
        if req.year is not None and req.month is not None:
            affected_months.add((int(req.year), int(req.month)))
        for ord_item in result.orders or []:
            dt_ord = getattr(ord_item, "created_at", None)
            if dt_ord is not None:
                aware = dt_ord.replace(tzinfo=UTC) if dt_ord.tzinfo is None else dt_ord
                vet_dt = aware.astimezone(vet_tz)
                affected_months.add((vet_dt.year, vet_dt.month))
        if not affected_months:
            affected_months.add((vet_now.year, vet_now.month))

    if affected_months:
        eng = AccountingEngine(db=db, user_id=uid)
        remaining_pending: set[tuple[int, int]] = set(affected_months)
        try:
            for target_y, target_m in sorted(affected_months):
                per_str = f"{target_y:04d}-{target_m:02d}"
                snap_q = db.query(FiscalPeriodSnapshot).filter(FiscalPeriodSnapshot.period == per_str)
                if uid is not None:
                    snap_q = snap_q.filter(FiscalPeriodSnapshot.user_id == uid)
                if snap_q.first() is None:
                    eng.reconcile_retroactive_sell_adjustments(target_y, target_m)
                remaining_pending.discard((target_y, target_m))
        finally:
            if pending_row is not None:
                if remaining_pending:
                    pending_row.value = _json.dumps(sorted(f"{y:04d}-{m:02d}" for y, m in remaining_pending))  # type: ignore[assignment]
                else:
                    db.delete(pending_row)
                db.commit()

    if uid is not None:
        from src.api.routes.accounting import invalidate_ledger_cache

        invalidate_ledger_cache(uid)
        _prewarm_fiscal_cache_async(bind, uid)

    all_warnings = list(result.warnings or [])
    if convert_warn:
        all_warnings.append(convert_warn)

    parts = [f"Sincronización completada ({result.effective_days}d P2P): {result.orders_inserted} nuevas órdenes"]
    if result.orders_updated > 0:
        parts.append(f"{result.orders_updated} actualizadas")
    if result.cancelled_skipped > 0:
        parts.append(f"{result.cancelled_skipped} canceladas omitidas")
    if result.reconciled_vouchers > 0:
        parts.append(f"{result.reconciled_vouchers} comprobante(s) auto-conciliado(s)")
    if smart_365d:
        cov_hint = f" (desde {convert_oldest_at})" if convert_oldest_at else ""
        parts.append(f"Convert 365d: {convert_pairs_synced} pares nuevos{cov_hint}")
    summary_msg = ", ".join(parts) + "."
    if all_warnings:
        summary_msg = f"{summary_msg} {all_warnings[0]}"

    return SyncOrdersResponse(
        success=True,
        total_fetched=result.total_fetched,
        orders_inserted=result.orders_inserted,
        orders_existing=result.orders_existing,
        orders_updated=result.orders_updated,
        cancelled_skipped=result.cancelled_skipped,
        reconciled_vouchers=result.reconciled_vouchers,
        buy_orders=result.buy_orders,
        sell_orders=result.sell_orders,
        total_volume_usdt=result.total_volume_usdt,
        total_volume_fiat=result.total_volume_fiat,
        effective_days=result.effective_days,
        days_clamped=result.days_clamped,
        convert_pairs_synced=convert_pairs_synced,
        convert_oldest_at=convert_oldest_at,
        needs_csv_over_180d=bool(result.days_clamped or smart_365d),
        warnings=all_warnings,
        message=summary_msg,
    )


@router.post("/sync", response_model=SyncOrdersResponse)
def sync_binance_orders(
    req: SyncOrdersRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SyncOrdersResponse:
    """Extrae el historial oficial de órdenes de Binance P2P vía API oficial."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    return _execute_sync_binance_orders(req, db, uid, settings)


@router.post("/sync/jobs", response_model=SyncOrdersJobStartResponse)
def start_sync_binance_orders_job(
    req: SyncOrdersRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SyncOrdersJobStartResponse:
    """Inicia la sincronización de órdenes P2P en segundo plano (inmune a HTTP 524 de Cloudflare)."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    _resolve_user_binance_keys(db, settings, uid)

    job_id = secrets.token_urlsafe(16)
    now_ts = time.monotonic()
    with _ORDER_SYNC_JOBS_LOCK:
        _prune_order_sync_jobs(now_ts)
        _ORDER_SYNC_JOBS[job_id] = {
            "user_id": uid,
            "status": "PENDING",
            "stage": "Consultando órdenes P2P en Binance",
            "error": None,
            "result": None,
            "updated_at": now_ts,
        }

    session_factory = sessionmaker(bind=db.get_bind(), autocommit=False, autoflush=False)

    def _worker() -> None:
        bg_db = session_factory()
        try:
            with _ORDER_SYNC_JOBS_LOCK:
                if job_id in _ORDER_SYNC_JOBS:
                    _ORDER_SYNC_JOBS[job_id]["status"] = "RUNNING"
                    _ORDER_SYNC_JOBS[job_id]["updated_at"] = time.monotonic()
            res = _execute_sync_binance_orders(req, bg_db, uid, settings)
            with _ORDER_SYNC_JOBS_LOCK:
                info = _ORDER_SYNC_JOBS.get(job_id)
                if info is not None:
                    info["status"] = "COMPLETED"
                    info["stage"] = "Completado"
                    info["result"] = res
                    info["updated_at"] = time.monotonic()
        except HTTPException as exc:
            with _ORDER_SYNC_JOBS_LOCK:
                info = _ORDER_SYNC_JOBS.get(job_id)
                if info is not None:
                    info["status"] = "FAILED"
                    info["stage"] = "Error"
                    info["error"] = str(exc.detail)
                    info["updated_at"] = time.monotonic()
        except Exception as exc:  # noqa: BLE001
            logging.getLogger("orders_route").error(
                "Error en sync asíncrono de órdenes (%s): %s",
                type(exc).__name__,
                str(exc)[:180],
            )
            with _ORDER_SYNC_JOBS_LOCK:
                info = _ORDER_SYNC_JOBS.get(job_id)
                if info is not None:
                    info["status"] = "FAILED"
                    info["stage"] = "Error"
                    info["error"] = f"Error sincronizando órdenes ({type(exc).__name__}): {str(exc)[:180]}"
                    info["updated_at"] = time.monotonic()
        finally:
            bg_db.close()

    threading.Thread(target=_worker, name=f"orders-sync-{job_id[:8]}", daemon=True).start()
    return SyncOrdersJobStartResponse(job_id=job_id, status="PENDING")


@router.get("/sync/jobs/{job_id}", response_model=SyncOrdersJobStatusResponse)
def get_sync_binance_orders_job(
    job_id: str,
    current_user: Annotated[User, Depends(require_trader)],
) -> SyncOrdersJobStatusResponse:
    """Consulta el progreso o resultado de un trabajo de sincronización de órdenes (aislado por usuario)."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    with _ORDER_SYNC_JOBS_LOCK:
        info = _ORDER_SYNC_JOBS.get(job_id)
        if info is None or info.get("user_id") != uid:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Trabajo de sincronización no encontrado o expirado.",
            )
        if info["status"] in ("COMPLETED", "FAILED") and info.get("delivered_at") is None:
            info["delivered_at"] = time.monotonic()
        return SyncOrdersJobStatusResponse(
            job_id=job_id,
            status=info["status"],
            stage=str(info.get("stage", "Procesando")),
            error=info.get("error"),
            result=info.get("result"),
        )


def _build_upload_orders_response(result: Any) -> SyncOrdersResponse:
    parts = [f"Archivo importado: {result.orders_inserted} órdenes completadas nuevas"]
    if result.orders_updated > 0:
        parts.append(f"{result.orders_updated} actualizadas")
    if result.orders_existing > 0:
        parts.append(f"{result.orders_existing} ya existentes")
    if result.cancelled_skipped > 0:
        parts.append(f"{result.cancelled_skipped} canceladas omitidas automáticamente")
    if result.reconciled_vouchers > 0:
        parts.append(f"{result.reconciled_vouchers} comprobante(s) auto-conciliado(s)")
    if result.warnings:
        parts.extend(result.warnings)

    return SyncOrdersResponse(
        success=True,
        total_fetched=result.total_fetched,
        orders_inserted=result.orders_inserted,
        orders_existing=result.orders_existing,
        orders_updated=result.orders_updated,
        cancelled_skipped=result.cancelled_skipped,
        reconciled_vouchers=result.reconciled_vouchers,
        buy_orders=result.buy_orders,
        sell_orders=result.sell_orders,
        total_volume_usdt=result.total_volume_usdt,
        total_volume_fiat=result.total_volume_fiat,
        warnings=list(result.warnings or []),
        message=", ".join(parts) + ".",
    )


@router.post("/upload", response_model=SyncOrdersResponse)
def upload_orders_file(
    file: Annotated[UploadFile, File()],
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    only_completed: bool = Query(default=True, description="Omitir órdenes canceladas al importar el archivo"),
) -> SyncOrdersResponse:
    """Importa órdenes de Binance P2P directamente desde un archivo Excel (.xlsx) o CSV descargado."""
    content = read_upload_bounded(file, MAX_ORDERS_UPLOAD_BYTES)

    uid = int(current_user.id) if current_user and current_user.id is not None else None
    syncer = BinanceHistorySyncer()
    result = syncer.import_orders_file(
        file_bytes=content,
        filename=file.filename or "orders.xlsx",
        db=db,
        user_id=uid,
        only_completed=only_completed,
    )

    if not result.success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=result.error_message or "Error procesando archivo de órdenes.",
        )

    if uid is not None:
        from src.api.routes.accounting import invalidate_ledger_cache

        invalidate_ledger_cache(uid)

    return _build_upload_orders_response(result)


@router.post("/upload/jobs", response_model=SyncOrdersJobStartResponse)
def start_upload_orders_job(
    file: Annotated[UploadFile, File()],
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    only_completed: bool = Query(default=True, description="Omitir órdenes canceladas al importar el archivo"),
) -> SyncOrdersJobStartResponse:
    """Inicia la importación de CSV/Excel de órdenes en hilo de segundo plano (inmune a HTTP 502/524)."""
    content = read_upload_bounded(file, MAX_ORDERS_UPLOAD_BYTES)
    fname = file.filename or "orders.csv"
    uid = int(current_user.id) if current_user and current_user.id is not None else None

    job_id = secrets.token_urlsafe(16)
    now_ts = time.monotonic()
    with _ORDER_SYNC_JOBS_LOCK:
        _prune_order_sync_jobs(now_ts)
        _ORDER_SYNC_JOBS[job_id] = {
            "user_id": uid,
            "status": "PENDING",
            "stage": "Procesando archivo de órdenes",
            "error": None,
            "result": None,
            "updated_at": now_ts,
        }

    session_factory = sessionmaker(bind=db.get_bind(), autocommit=False, autoflush=False)

    def _worker() -> None:
        bg_db = session_factory()
        try:
            with _ORDER_SYNC_JOBS_LOCK:
                if job_id in _ORDER_SYNC_JOBS:
                    _ORDER_SYNC_JOBS[job_id]["status"] = "RUNNING"
                    _ORDER_SYNC_JOBS[job_id]["updated_at"] = time.monotonic()
            result = BinanceHistorySyncer().import_orders_file(
                file_bytes=content,
                filename=fname,
                db=bg_db,
                user_id=uid,
                only_completed=only_completed,
            )
            if not result.success:
                with _ORDER_SYNC_JOBS_LOCK:
                    if job_id in _ORDER_SYNC_JOBS:
                        _ORDER_SYNC_JOBS[job_id]["status"] = "FAILED"
                        _ORDER_SYNC_JOBS[job_id]["error"] = result.error_message or "Error procesando archivo de órdenes."
                        _ORDER_SYNC_JOBS[job_id]["updated_at"] = time.monotonic()
                return
            if uid is not None:
                from src.api.routes.accounting import invalidate_ledger_cache

                invalidate_ledger_cache(uid)
            resp = _build_upload_orders_response(result)
            with _ORDER_SYNC_JOBS_LOCK:
                if job_id in _ORDER_SYNC_JOBS:
                    _ORDER_SYNC_JOBS[job_id]["status"] = "COMPLETED"
                    _ORDER_SYNC_JOBS[job_id]["stage"] = "Completado"
                    _ORDER_SYNC_JOBS[job_id]["result"] = resp
                    _ORDER_SYNC_JOBS[job_id]["updated_at"] = time.monotonic()
        except Exception as exc:  # noqa: BLE001
            with _ORDER_SYNC_JOBS_LOCK:
                if job_id in _ORDER_SYNC_JOBS:
                    _ORDER_SYNC_JOBS[job_id]["status"] = "FAILED"
                    _ORDER_SYNC_JOBS[job_id]["error"] = str(exc) or "Error importando archivo de órdenes."
                    _ORDER_SYNC_JOBS[job_id]["updated_at"] = time.monotonic()
        finally:
            bg_db.close()

    threading.Thread(target=_worker, name=f"order-upload-{job_id[:8]}", daemon=True).start()
    return SyncOrdersJobStartResponse(job_id=job_id, status="PENDING")


@router.get("/upload/jobs/{job_id}", response_model=SyncOrdersJobStatusResponse)
def get_upload_orders_job(
    job_id: str,
    current_user: Annotated[User, Depends(require_trader)],
) -> SyncOrdersJobStatusResponse:
    """Consulta el estado de un trabajo de importación CSV/Excel de órdenes."""
    return get_sync_binance_orders_job(job_id=job_id, current_user=current_user)



@router.get("/export")
def export_orders(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_authenticated)],
    format: str = Query(default="xlsx", pattern="^(xlsx|csv_semicolon|csv_comma)$"),
    trade_type: Annotated[str | None, Query(pattern="^(BUY|SELL)$")] = None,
    order_status: Annotated[str | None, Query()] = None,
    payment_method: Annotated[str | None, Query(max_length=64)] = None,
    date_from: Annotated[str | None, Query()] = None,
    date_to: Annotated[str | None, Query()] = None,
    search: Annotated[str | None, Query()] = None,
) -> Response:
    """Genera y descarga el archivo con el historial de órdenes del operador autenticado (VET) en Excel o CSV."""
    from datetime import UTC, datetime, timedelta, timezone
    from datetime import date as date_cls

    uid = int(current_user.id) if current_user and current_user.id is not None else None
    repo = OrderRepository(db, user_id=uid)

    if any([trade_type, order_status, payment_method, date_from, date_to, search]):
        vet_tz = timezone(timedelta(hours=-4))
        start_dt: datetime | None = None
        end_dt: datetime | None = None
        if date_from and date_from.strip():
            d_f = date_cls.fromisoformat(date_from.strip())
            start_dt = datetime(d_f.year, d_f.month, d_f.day, 0, 0, 0, tzinfo=vet_tz).astimezone(UTC).replace(tzinfo=None)
        if date_to and date_to.strip():
            d_t = date_cls.fromisoformat(date_to.strip())
            end_dt = datetime(d_t.year, d_t.month, d_t.day, 23, 59, 59, 999999, tzinfo=vet_tz).astimezone(UTC).replace(tzinfo=None)
        _, orders = repo.list_paginated(
            skip=0,
            limit=10_000,
            trade_type=trade_type,
            order_status=order_status or "COMPLETED",
            start_date=start_dt,
            end_date=end_dt,
            search=search,
            user_id=uid,
            payment_method=payment_method,
            sort_by="date_desc",
        )
    else:
        orders = repo.list_completed(user_id=uid)

    if format == "xlsx":
        file_bytes = BinanceHistorySyncer.generate_orders_excel(orders)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        filename = "ordenes_binance_p2p.xlsx"
    elif format == "csv_semicolon":
        file_bytes = BinanceHistorySyncer.generate_orders_csv(orders, sep=";")
        media_type = "text/csv; charset=utf-8"
        filename = "ordenes_binance_p2p_excel.csv"
    else:
        file_bytes = BinanceHistorySyncer.generate_orders_csv(orders, sep=",")
        media_type = "text/csv; charset=utf-8"
        filename = "ordenes_binance_p2p_comma.csv"

    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Content-Type": media_type,
    }
    return Response(content=file_bytes, media_type=media_type, headers=headers)

const API_CACHE_TTL_MS = 120_000; // 120s de navegación (se invalida al sincronizar o importar CSV)
const SESSION_CACHE_PREFIX = "p2p_swr_cache:";
const apiResponseCache = new Map<string, { data: any; ts: number }>();

export function getCachedApiData<T>(key: string): T | null {
  const entry = apiResponseCache.get(key);
  if (entry) {
    return entry.data as T; // Stale-while-revalidate: devolver dato previo mientras refresca
  }
  if (typeof window !== "undefined") {
    try {
      const raw = window.sessionStorage.getItem(SESSION_CACHE_PREFIX + key);
      if (raw) {
        const parsed = JSON.parse(raw) as { data: T; ts: number };
        apiResponseCache.set(key, parsed);
        return parsed.data;
      }
    } catch {
      // Ignorar si sessionStorage no está disponible o el JSON es inválido
    }
  }
  return null;
}

export function setCachedApiData<T>(key: string, data: T): void {
  const entry = { data, ts: Date.now() };
  apiResponseCache.set(key, entry);
  if (typeof window !== "undefined") {
    try {
      window.sessionStorage.setItem(SESSION_CACHE_PREFIX + key, JSON.stringify(entry));
    } catch {
      // Ignorar errores de cuota de sessionStorage
    }
  }
}

export function invalidateApiCache(prefix: string): void {
  for (const key of Array.from(apiResponseCache.keys())) {
    if (key.includes(prefix)) {
      apiResponseCache.delete(key);
    }
  }
  if (typeof window !== "undefined") {
    try {
      const toRemove: string[] = [];
      for (let i = 0; i < window.sessionStorage.length; i++) {
        const k = window.sessionStorage.key(i);
        if (k && k.startsWith(SESSION_CACHE_PREFIX) && k.includes(prefix)) {
          toRemove.push(k);
        }
      }
      toRemove.forEach((k) => window.sessionStorage.removeItem(k));
    } catch {
      // Ignorar errores de acceso a sessionStorage
    }
  }
}

/**
 * Cliente de API tipado para comunicarse con FastAPI.
 */

function getApiBaseUrl(): string {
  const configured = process.env.NEXT_PUBLIC_API_URL?.trim();
  if (configured) {
    return configured.replace(/\/+$/, "");
  }
  if (typeof window !== "undefined" && window.location?.hostname) {
    const port = window.location.port;
    // Detrás de Caddy / Cloudflare (puertos estándar 80/443), usar mismo origen para /api/*
    if (!port || port === "80" || port === "443") {
      return "";
    }
    return `${window.location.protocol}//${window.location.hostname}:8000`;
  }
  return "http://127.0.0.1:8000";
}

export interface User {
  id: number;
  username: string;
  full_name?: string | null;
  tax_id?: string | null;
  spe_qualified?: boolean | null;
  is_special_taxpayer?: boolean;
  email?: string | null;
  role: "ADMIN" | "TRADER" | "INVITADO";
  telegram_id?: string | null;
  google_sheet_id?: string | null;
  email_verified?: boolean;
  google_auth_type?: "OAUTH2" | "SERVICE_ACCOUNT" | string | null;
  google_oauth_connected?: boolean;
  google_account_email?: string | null;
  permission_source?: string;
  telegram_linked?: boolean;
  has_security_question?: boolean;
  has_recovery_key?: boolean;
  needs_profile_completion?: boolean;
  binance_api_configured?: boolean;
  binance_key_type?: "HMAC" | "Ed25519" | string | null;
  binance_nickname?: string | null;
  can_use_positioning_alerts?: boolean;
  google_sheet_configured?: boolean;
  preferred_banks?: string[];
  bank_initial_balances?: Record<string, number>;
  is_active: boolean;
  created_at: string;
}

export {
  VENEZUELAN_BANK_CATALOG,
  bankMatchesProfile,
  canonicalBankName,
  resolveUserBankBalance,
} from "./bank-names";
import {
  canonicalBankName,
} from "./bank-names";

export interface AuthResponse {
  access_token: string;
  token_type: string;
  expires_in_seconds: number;
  user: User;
  recovery_key?: string | null;
}

export interface BCVRates {
  usd: number;
  eur?: number | null;
  cny?: number | null;
  fecha_valor?: string | null;
  p2p_usdt_ref: number;
  brecha_pct: number;
  timestamp: string;
}

export interface RateQuote {
  bank_name: string;
  buy_rate: number;
  sell_rate: number;
  spread_ves: number;
  spread_pct: number;
  total_ads: number;
  liquidity_pct: number;
  updated_at: string;
}

export interface BestArbitrage {
  buy_bank: string;
  buy_rate: number;
  sell_bank: string;
  sell_rate: number;
  spread_ves: number;
  spread_pct: number;
  net_profit_ves: number;
  is_viable: boolean;
  warning_message: string;
}

export interface ArbitrageMatrix {
  quotes: RateQuote[];
  best_arbitrage?: BestArbitrage | null;
  bcv_official_usd: number;
  bcv_brecha_pct: number;
  timestamp: string;
}

export interface OrderbookAd {
  adv_no: string;
  trade_type: "BUY" | "SELL" | string;
  asset?: string;
  fiat?: string;
  price: number;
  surplus_usdt: number;
  min_ves: number;
  max_ves: number;
  min_usdt: number;
  max_usdt: number;
  nick_name: string;
  month_orders: number;
  finish_rate_pct: number;
  is_merchant: boolean;
  is_pro_merchant?: boolean;
  user_grade?: number | null;
  merchant_tier?: "BRONZE" | "SILVER" | "GOLD" | "NONE" | string;
  is_promoted?: boolean;
  positive_rate_pct?: number | null;
  pay_time_limit_min?: number | null;
  avg_release_min?: number | null;
  avg_pay_min?: number | null;
  effective_time_min?: number | null;
  active_seconds_ago?: number | null;
  is_tradable?: boolean;
  banks: string[];
}

export interface PanelQueryRequestItem {
  panel_id: string;
  asset: "USDT" | "USDC" | string;
  fiat?: string;
  trade_type: "BUY" | "SELL";
  bank: string;
  banks?: string[] | null;
  amount_ves?: number | null;
  amount_usdt?: number | null;
  merchant_only?: boolean;
  hide_promoted?: boolean;
  max_time_min?: number | null;
  sort_by?: "PRICE" | "ORDERS" | "COMPLETION" | string;
  rows?: number;
}

export interface PanelDepthRankItem {
  nick_name: string;
  price: number;
  is_promoted: boolean;
  is_merchant: boolean;
  merchant_tier?: "BRONZE" | "SILVER" | "GOLD" | "NONE" | string;
  month_orders: number;
  finish_rate_pct: number;
  rank_overall: number;
  rank_organic?: number | null;
}

export interface PanelOrderbookResult {
  panel_id: string;
  asset: string;
  fiat: string;
  trade_type: "BUY" | "SELL" | string;
  bank_filter: string;
  pay_types: string[];
  trans_amount_ves: number;
  merchant_only: boolean;
  hide_promoted: boolean;
  max_time_min?: number | null;
  min_available_time_min?: number | null;
  sort_by: string;
  total_ads: number;
  best_price: number;
  vwap_price: number;
  visible_liquidity_crypto: number;
  verified_count: number;
  unverified_count: number;
  ads: OrderbookAd[];
  depth_ranks?: PanelDepthRankItem[];
  source: string;
  timestamp: string;
}

export interface BatchPanelsApiResponse {
  panels: PanelOrderbookResult[];
  timestamp: string;
}

export interface FilteredOrderbook {
  amount_usdt: number;
  trans_amount_ves: number;
  bank_filter: string;
  pay_types: string[];
  merchant_only: boolean;
  best_buy_price: number;
  best_sell_price: number;
  price_spread_ves: number;
  price_spread_pct: number;
  taker_spread_ves: number;
  taker_spread_pct: number;
  maker_spread_ves: number;
  maker_spread_pct: number;
  recommended_mode: "MAKER" | "TAKER" | "NONE" | string;
  net_profit_ves: number;
  net_profit_usdt: number;
  total_buy_ads?: number;
  total_sell_ads?: number;
  buy_ads_share_pct?: number;
  sell_ads_share_pct?: number;
  buy_merchants_count?: number;
  sell_merchants_count?: number;
  buy_month_orders_sum?: number;
  sell_month_orders_sum?: number;
  market_pressure_label?: string;
  buy_ads: OrderbookAd[];
  sell_ads: OrderbookAd[];
  source: string;
  timestamp: string;
}

export interface OrderItem {
  id: number;
  order_number: string;
  trade_type: "BUY" | "SELL";
  asset: string;
  fiat: string;
  fiat_amount: number;
  crypto_amount: number;
  unit_price: number;
  fee_fiat: number;
  fee_crypto: number;
  bcv_rate: number;
  order_status: string;
  counterparty_name?: string | null;
  payment_method?: string | null;
  created_at: string;
  effective_unit_price?: number;
  bank_reconciled?: boolean;
  bank_fee_ves?: number;
}

export interface OrderListResponse {
  total: number;
  page: number;
  page_size: number;
  filtered_completed_count?: number;
  filtered_volume_usdt?: number;
  filtered_volume_ves?: number;
  filtered_avg_unit_price?: number;
  items: OrderItem[];
}

export interface BotStatus {
  is_running: boolean;
  is_paused: boolean;
  use_sandbox: boolean;
  active_alerts_count: number;
  environment: string;
  timestamp: string;
}

function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem("p2p_token");
}

function formatApiErrorDetail(rawDetail: unknown, fallback: string): string {
  if (!rawDetail) return fallback;
  if (typeof rawDetail === "string") return rawDetail;
  if (Array.isArray(rawDetail)) {
    return rawDetail
      .map((item: any) => item?.msg || JSON.stringify(item))
      .join("; ");
  }
  return String(rawDetail);
}

export interface ApiRequestOptions extends RequestInit {
  /** Ignorar caché en memoria y forzar petición real a red. */
  fresh?: boolean;
  /** Tiempo de vida en caché en memoria para GET (ms). 0 desactiva caché. */
  cacheTtlMs?: number;
  /** Prioridad Fetch API nativa ('high' | 'low' | 'auto'). */
  priority?: "high" | "low" | "auto";
}

const DEFAULT_GET_CACHE_TTL_MS = 15_000;
const STALE_GET_CACHE_MAX_AGE_MS = 10 * 60_000;
const _inFlightGets = new Map<string, Promise<unknown>>();
const _responseCache = new Map<string, { data: unknown; expiresAt: number; staleUntil: number }>();

export function clearClientSessionStorage(): void {
  _responseCache.clear();
  if (typeof window !== "undefined") {
    localStorage.removeItem("p2p_token");
    localStorage.removeItem("p2p_user");
    localStorage.removeItem("p2p_sheets_config");
    localStorage.removeItem("p2p_user_banks_config");
  }
}

export function clearApiCache(endpointPrefix?: string): void {
  if (!endpointPrefix) {
    _responseCache.clear();
    return;
  }
  for (const key of _responseCache.keys()) {
    if (key.includes(endpointPrefix)) {
      _responseCache.delete(key);
    }
  }
}

function isPublicApiEndpoint(endpoint: string): boolean {
  return (
    endpoint.startsWith("/api/spreads/") ||
    endpoint.startsWith("/api/market/candles") ||
    endpoint.startsWith("/api/market/analytics") ||
    endpoint.startsWith("/api/auth/login") ||
    endpoint.startsWith("/api/auth/register") ||
    endpoint.startsWith("/api/auth/email/") ||
    endpoint.startsWith("/api/auth/telegram-bot-info") ||
    endpoint.startsWith("/api/auth/recover-") ||
    endpoint.startsWith("/api/auth/reset-password")
  );
}

function resolveCacheKey(endpoint: string): string {
  const isPublicEndpoint = isPublicApiEndpoint(endpoint);
  const token = getToken();
  const tokenScope = isPublicEndpoint ? "public" : token ? token.slice(-12) : "anon";
  return `GET:${tokenScope}:${endpoint}`;
}

/** Lectura síncrona de caché en memoria (incluye ventana stale-while-revalidate) para hidratar vistas en 0 ms. */
export function getCachedApiResponse<T>(endpoint: string, allowStale = true): T | null {
  const key = resolveCacheKey(endpoint);
  const cached = _responseCache.get(key);
  const now = Date.now();
  if (cached && (now < cached.expiresAt || (allowStale && now < cached.staleUntil))) {
    return cached.data as T;
  }
  return null;
}

/** Busca la entrada más reciente en caché que coincida con un prefijo de endpoint (ej. "/api/orders?"). */
export function getCachedApiResponseByPrefix<T>(endpointPrefix: string): T | null {
  const token = getToken();
  const tokenScope = isPublicApiEndpoint(endpointPrefix) ? "public" : token ? token.slice(-12) : "anon";
  const fullPrefix = `GET:${tokenScope}:${endpointPrefix}`;
  const now = Date.now();
  let latest: { data: unknown; staleUntil: number } | null = null;
  for (const [k, entry] of _responseCache.entries()) {
    if (k.startsWith(fullPrefix) && now < entry.staleUntil) {
      if (!latest || entry.staleUntil >= latest.staleUntil) {
        latest = entry;
      }
    }
  }
  return latest ? (latest.data as T) : null;
}

/** Planifica tareas no bloqueantes con Prioritized Task Scheduling API (`scheduler.postTask`) y fallback a `setTimeout`. */
function scheduleBackgroundTask(task: () => void): void {
  if (typeof window === "undefined") return;
  const win = window as unknown as {
    scheduler?: {
      postTask?: (cb: () => void, opts?: { priority?: string }) => Promise<unknown>;
    };
  };
  if (win.scheduler && typeof win.scheduler.postTask === "function") {
    void win.scheduler.postTask(task, { priority: "background" }).catch(() => {});
  } else {
    setTimeout(task, 0);
  }
}

export async function apiRequest<T>(
  endpoint: string,
  options: ApiRequestOptions = {}
): Promise<T> {
  const { fresh = false, cacheTtlMs, priority, ...fetchInit } = options;
  const method = (fetchInit.method || "GET").toUpperCase();
  const token = getToken();
  const headers = new Headers(fetchInit.headers || {});

  if (
    method !== "GET" &&
    method !== "HEAD" &&
    !headers.has("Content-Type") &&
    !(fetchInit.body instanceof FormData)
  ) {
    headers.set("Content-Type", "application/json");
  }
  const isPublicEndpoint = isPublicApiEndpoint(endpoint);

  if (token && !isPublicEndpoint && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  // Las mutaciones invalidan la caché en memoria para reflejar los datos nuevos al instante
  if (method !== "GET") {
    _responseCache.clear();
  }

  const effectiveTtl =
    method === "GET" ? (cacheTtlMs !== undefined ? cacheTtlMs : DEFAULT_GET_CACHE_TTL_MS) : 0;
  const tokenScope = isPublicEndpoint ? "public" : token ? token.slice(-12) : "anon";
  const cacheKey = `${method}:${tokenScope}:${endpoint}`;

  if (method === "GET" && !fresh && effectiveTtl > 0) {
    const cached = _responseCache.get(cacheKey);
    if (cached && Date.now() < cached.expiresAt) {
      return cached.data as T;
    }
  }

  if (method === "GET" && !fresh && !fetchInit.signal) {
    const inFlight = _inFlightGets.get(cacheKey);
    if (inFlight) {
      return inFlight as Promise<T>;
    }
  }

  const requestInit: RequestInit & { priority?: "high" | "low" | "auto" } = {
    ...fetchInit,
    method,
    headers,
  };
  if (priority) {
    requestInit.priority = priority;
  }

  const executeFetch = async (): Promise<T> => {
    const response = await fetch(`${getApiBaseUrl()}${endpoint}`, requestInit);

    if (!response.ok) {
      if (
        response.status === 401 &&
        typeof window !== "undefined" &&
        !endpoint.startsWith("/api/auth/")
      ) {
        clearClientSessionStorage();
      }
      let errorDetail = `Error en la petición (HTTP ${response.status})`;
      if (response.status === 413) {
        errorDetail = "El archivo supera el tamaño máximo permitido (HTTP 413).";
      } else if (response.status === 502 || response.status === 503) {
        errorDetail =
          "Reconectando con el servicio (HTTP " +
          response.status +
          "). Reintentando automáticamente...";
      } else if (response.status === 504 || response.status === 524) {
        errorDetail =
          "La operación excedió el tiempo de espera del servidor/proxy (HTTP " +
          response.status +
          ").";
      }
      try {
        const errJson = await response.json();
        errorDetail = formatApiErrorDetail(errJson.detail, errorDetail);
      } catch {
        // Ignorar fallo de parseo JSON (ej. 502/524 HTML de proxy)
      }
      throw new Error(errorDetail);
    }

    const payload = (await response.json()) as T;
    if (method === "GET" && effectiveTtl > 0) {
      _responseCache.set(cacheKey, {
        data: payload,
        expiresAt: Date.now() + effectiveTtl,
        staleUntil: Date.now() + Math.max(effectiveTtl, STALE_GET_CACHE_MAX_AGE_MS),
      });
    }
    return payload;
  };

  if (method === "GET" && !fresh && !fetchInit.signal) {
    const promise = executeFetch().finally(() => {
      _inFlightGets.delete(cacheKey);
    });
    _inFlightGets.set(cacheKey, promise);
    return promise;
  }

  return executeFetch();
}

export async function downloadAuthenticatedFile(
  endpoint: string,
  fallbackFilename: string
): Promise<void> {
  const token = getToken();
  const headers = new Headers();
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const response = await fetch(`${getApiBaseUrl()}${endpoint}`, {
    method: "GET",
    headers,
  });

  if (!response.ok) {
    let errorDetail = "No se pudo descargar el archivo solicitado.";
    try {
      const errJson = await response.json();
      errorDetail = formatApiErrorDetail(errJson.detail, errorDetail);
    } catch {
      // Ignorar fallo de parseo JSON
    }
    throw new Error(errorDetail);
  }

  const blob = await response.blob();
  let filename = fallbackFilename;
  const disposition = response.headers.get("content-disposition");
  if (disposition) {
    const match = disposition.match(/filename="?([^";]+)"?/i);
    if (match?.[1]) {
      filename = match[1];
    }
  }

  const blobUrl = window.URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = blobUrl;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.URL.revokeObjectURL(blobUrl);
}

// Métodos de autenticación
function persistAuthenticatedSession(res: AuthResponse, warm = true): void {
  if (typeof window === "undefined") return;
  clearClientSessionStorage();
  localStorage.setItem("p2p_token", res.access_token);
  localStorage.setItem("p2p_user", JSON.stringify(res.user));
  if (warm) {
    warmAuthenticatedSession();
  }
}

export async function login(username: string, password: string): Promise<AuthResponse> {
  const res = await apiRequest<AuthResponse>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
  persistAuthenticatedSession(res, true);
  return res;
}

export async function loginTelegram(data: Record<string, any>): Promise<AuthResponse> {
  const res = await apiRequest<AuthResponse>("/api/auth/telegram", {
    method: "POST",
    body: JSON.stringify(data),
  });
  persistAuthenticatedSession(res, true);
  return res;
}

export async function loginTelegramWebApp(initData: string): Promise<AuthResponse> {
  const res = await apiRequest<AuthResponse>("/api/auth/telegram-webapp", {
    method: "POST",
    body: JSON.stringify({ init_data: initData }),
  });
  persistAuthenticatedSession(res, true);
  return res;
}

export async function startGoogleLogin(redirectUri: string): Promise<{ authorization_url: string }> {
  return apiRequest<{ authorization_url: string }>(
    `/api/auth/google/start?redirect_uri=${encodeURIComponent(redirectUri)}`
  );
}

export async function loginGoogle(
  code: string,
  state: string,
  redirectUri: string
): Promise<AuthResponse> {
  const res = await apiRequest<AuthResponse>("/api/auth/google", {
    method: "POST",
    body: JSON.stringify({ code, state, redirect_uri: redirectUri }),
  });
  persistAuthenticatedSession(res, true);
  return res;
}

export function getCurrentUser(): User | null {
  if (typeof window === "undefined") return null;
  const token = localStorage.getItem("p2p_token");
  const raw = localStorage.getItem("p2p_user");
  if (!token || !raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export function logout(): void {
  if (typeof window !== "undefined") {
    clearClientSessionStorage();
    window.location.href = "/login";
  }
}

/**
 * Precarga segura y despriorizada (`priority: 'low'` + `scheduler.postTask` background)
 * de todas las conexiones e indicadores existentes tras iniciar sesión, sin exponer secretos.
 */
export function warmAuthenticatedSession(): void {
  if (typeof window === "undefined") return;
  const user = getCurrentUser();
  const hasTrader = Boolean(user && (user.role === "ADMIN" || user.role === "TRADER"));

  scheduleBackgroundTask(() => {
    void getBCVRates(false).catch(() => {});
    void apiRequest("/api/spreads/matrix?amount_usdt=100&merchant_only=false", {
      priority: "low",
      cacheTtlMs: 30_000,
    }).catch(() => {});

    if (!hasTrader) return;

    void getSheetsSettings(false).catch(() => {});
    void apiRequest("/api/settings/binance", { priority: "low", cacheTtlMs: 45_000 }).catch(() => {});
    void apiRequest("/api/settings/telegram", { priority: "low", cacheTtlMs: 45_000 }).catch(() => {});
    void apiRequest("/api/orders?page=1&page_size=20&order_status=COMPLETED", { priority: "low", cacheTtlMs: 30_000 }).catch(() => {});
    void apiRequest("/api/fiscal/summary?cost_method=FIFO", { priority: "low", cacheTtlMs: 30_000 }).catch(() => {});

    const now = new Date();
    const year = now.getFullYear();
    const month = now.getMonth() + 1;
    void apiRequest(
      `/api/accounting/balances/live?year=${year}&month=${month}&initial_usdt=0&initial_ves=0`,
      { priority: "low", cacheTtlMs: 30_000 }
    ).catch(() => {});
    void apiRequest("/api/accounting/journal?", { priority: "low", cacheTtlMs: 30_000 }).catch(() => {});
  });
}

/** Pre-calienta los GET iniciales de una ruta con prioridad baja al hacer hover en la barra. */
export function prefetchRouteData(href: string): void {
  if (typeof window === "undefined") return;
  const user = getCurrentUser();
  const hasTrader = Boolean(user && (user.role === "ADMIN" || user.role === "TRADER"));

  if (href === "/" || href === "/calculator") {
    void apiRequest("/api/spreads/matrix?amount_usdt=100&merchant_only=false", { priority: "low" }).catch(() => {});
    return;
  }
  if (href === "/market") {
    void apiRequest("/api/market/candles?side=sell&timeframe=5m&bank=*&ticket_ves=1000000&limit=240", {
      priority: "low",
    }).catch(() => {});
    void apiRequest("/api/market/analytics?bank=*&ticket_ves=1000000", {
      priority: "low",
    }).catch(() => {});
    return;
  }
  if (!hasTrader) return;
  if (href === "/orders") {
    void apiRequest("/api/orders?page=1&page_size=20&order_status=COMPLETED", { priority: "low" }).catch(() => {});
    void apiRequest("/api/fiscal/summary?cost_method=FIFO", { priority: "low" }).catch(() => {});
  } else if (href === "/sheets") {
    void getSheetsSettings(false).catch(() => {});
  } else if (href === "/settings") {
    void apiRequest("/api/settings/binance", { priority: "low" }).catch(() => {});
    void apiRequest("/api/settings/telegram", { priority: "low" }).catch(() => {});
  } else if (href === "/accounting") {
    const now = new Date();
    void apiRequest(
      `/api/accounting/balances/live?year=${now.getFullYear()}&month=${now.getMonth() + 1}&initial_usdt=0&initial_ves=0`,
      { priority: "low" }
    ).catch(() => {});
    void apiRequest("/api/accounting/journal?", { priority: "low" }).catch(() => {});
  }
}

// Caché en memoria y deduplicación de peticiones en vuelo para tasas BCV
// (Evita consultas duplicadas entre AppShell y las páginas dado que el BCV cambia 1 vez por día hábil)
let _bcvCacheData: BCVRates | null = null;
let _bcvCacheTimestamp = 0;
let _bcvInFlight: Promise<BCVRates> | null = null;
const BCV_CLIENT_CACHE_TTL_MS = 5 * 60 * 1000; // 5 minutos

// Métodos de mercado y spreads
export async function getBCVRates(forceRefresh = false): Promise<BCVRates> {
  const now = Date.now();
  if (!forceRefresh && _bcvCacheData && now - _bcvCacheTimestamp < BCV_CLIENT_CACHE_TTL_MS) {
    return _bcvCacheData;
  }
  if (!forceRefresh && _bcvInFlight) {
    return _bcvInFlight;
  }
  _bcvInFlight = apiRequest<BCVRates>("/api/spreads/bcv")
    .then((data) => {
      _bcvCacheData = data;
      _bcvCacheTimestamp = Date.now();
      return data;
    })
    .finally(() => {
      _bcvInFlight = null;
    });
  return _bcvInFlight;
}

export async function getArbitrageMatrix(
  amountUsdt = 100,
  merchantOnly = false
): Promise<ArbitrageMatrix> {
  const query = new URLSearchParams({
    amount_usdt: String(amountUsdt),
    merchant_only: String(merchantOnly),
  });
  return apiRequest<ArbitrageMatrix>(`/api/spreads/matrix?${query.toString()}`);
}

export async function getFilteredOrderbook(params: {
  amount_usdt?: number;
  amount_ves?: number | null;
  bank?: string;
  merchant_only?: boolean;
  hide_promoted?: boolean;
  rows?: number;
}): Promise<FilteredOrderbook> {
  const query = new URLSearchParams();
  if (params.amount_usdt !== undefined) {
    query.set("amount_usdt", String(params.amount_usdt));
  }
  if (params.amount_ves !== undefined && params.amount_ves !== null && params.amount_ves > 0) {
    query.set("amount_ves", String(params.amount_ves));
  }
  if (params.bank) {
    query.set("bank", params.bank);
  }
  if (params.merchant_only !== undefined) {
    query.set("merchant_only", String(params.merchant_only));
  }
  if (params.rows !== undefined) {
    query.set("rows", String(params.rows));
  }
  return apiRequest<FilteredOrderbook>(`/api/spreads/orderbook?${query.toString()}`);
}

export async function getBatchOrderbookPanels(
  panels: PanelQueryRequestItem[],
  options?: { signal?: AbortSignal }
): Promise<BatchPanelsApiResponse> {
  return apiRequest<BatchPanelsApiResponse>("/api/spreads/panels", {
    method: "POST",
    body: JSON.stringify({ panels }),
    signal: options?.signal,
  });
}

export interface SyncOrdersResponse {
  success: boolean;
  total_fetched: number;
  orders_inserted: number;
  orders_existing: number;
  orders_updated?: number;
  cancelled_skipped?: number;
  reconciled_vouchers?: number;
  buy_orders: number;
  sell_orders: number;
  total_volume_usdt: number;
  total_volume_fiat: number;
  effective_days?: number;
  days_clamped?: boolean;
  convert_pairs_synced?: number;
  convert_oldest_at?: string | null;
  needs_csv_over_180d?: boolean;
  warnings?: string[];
  message: string;
}

export type OrderSortBy =
  | "date_desc"
  | "date_asc"
  | "amount_desc"
  | "amount_asc"
  | "price_desc"
  | "price_asc";

// Métodos de órdenes
export async function getOrders(params: {
  page?: number;
  page_size?: number;
  trade_type?: string;
  order_status?: string;
  payment_method?: string;
  date_from?: string;
  date_to?: string;
  min_amount?: number;
  max_amount?: number;
  sort_by?: OrderSortBy;
  search?: string;
  bank_reconciliation?: "ALL" | "RECONCILED" | "UNRECONCILED";
  asset?: string;
  fresh?: boolean;
  signal?: AbortSignal;
}): Promise<OrderListResponse> {
  const query = new URLSearchParams();
  if (params.page) query.set("page", params.page.toString());
  if (params.page_size) query.set("page_size", params.page_size.toString());
  if (params.trade_type) query.set("trade_type", params.trade_type);
  if (params.order_status) query.set("order_status", params.order_status);
  if (params.payment_method) query.set("payment_method", params.payment_method);
  if (params.date_from) query.set("date_from", params.date_from);
  if (params.date_to) query.set("date_to", params.date_to);
  if (params.min_amount !== undefined && !Number.isNaN(params.min_amount)) {
    query.set("min_amount", String(params.min_amount));
  }
  if (params.max_amount !== undefined && !Number.isNaN(params.max_amount)) {
    query.set("max_amount", String(params.max_amount));
  }
  if (params.sort_by && params.sort_by !== "date_desc") {
    query.set("sort_by", params.sort_by);
  }
  if (params.search) query.set("search", params.search);
  if (params.bank_reconciliation && params.bank_reconciliation !== "ALL") {
    query.set("bank_reconciliation", params.bank_reconciliation);
  }
  if (params.asset && params.asset !== "ALL") {
    query.set("asset", params.asset);
  }
  return apiRequest<OrderListResponse>(`/api/orders?${query.toString()}`, {
    fresh: params.fresh,
    signal: params.signal,
  });
}

export async function syncOrders(
  days = 30,
  trade_type?: string,
  year?: number,
  month?: number,
  start_date?: string | null,
  only_completed = true
): Promise<SyncOrdersResponse> {
  const start = await apiRequest<{ job_id: string; status: string }>("/api/orders/sync/jobs", {
    method: "POST",
    body: JSON.stringify({
      days,
      trade_type,
      year: year ?? undefined,
      month: month ?? undefined,
      start_date: start_date || undefined,
      only_completed,
    }),
  });
  for (let i = 0; i < 400; i += 1) {
    await new Promise((r) => setTimeout(r, 1500));
    const st = await apiRequest<{
      job_id: string;
      status: "PENDING" | "RUNNING" | "COMPLETED" | "FAILED";
      error?: string | null;
      result?: SyncOrdersResponse | null;
    }>(`/api/orders/sync/jobs/${encodeURIComponent(start.job_id)}`);
    if (st.status === "COMPLETED" && st.result) {
      return st.result;
    }
    if (st.status === "FAILED") {
      throw new Error(st.error || "Error sincronizando órdenes P2P.");
    }
  }
  throw new Error("La sincronización de órdenes excedió el tiempo de espera.");
}

export async function uploadOrdersFile(
  file: File,
  options?: { onlyCompleted?: boolean }
): Promise<any> {
  const formData = new FormData();
  formData.append("file", file);
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const qs =
    options?.onlyCompleted !== undefined
      ? `?only_completed=${options.onlyCompleted ? "true" : "false"}`
      : "";
  const startRes = await fetch(`${getApiBaseUrl()}/api/orders/upload/jobs${qs}`, {
    method: "POST",
    headers,
    body: formData,
  });
  if (!startRes.ok) {
    let detail = "Error al subir archivo de órdenes";
    try {
      const errJson = await startRes.json();
      detail = formatApiErrorDetail(errJson.detail, detail);
    } catch {
      // Ignorar fallo de parseo JSON
    }
    throw new Error(detail);
  }
  const started = (await startRes.json()) as { job_id: string };
  const deadline = Date.now() + 10 * 60 * 1000;
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 900));
    const statusRes = await fetch(`${getApiBaseUrl()}/api/orders/upload/jobs/${encodeURIComponent(started.job_id)}`, {
      method: "GET",
      headers,
    });
    if (!statusRes.ok) {
      let detail = "Error consultando progreso de importación";
      try {
        const errJson = await statusRes.json();
        detail = formatApiErrorDetail(errJson.detail, detail);
      } catch {
        // Ignorar
      }
      throw new Error(detail);
    }
    const job = (await statusRes.json()) as { status: string; error?: string | null; result?: any };
    if (job.status === "COMPLETED" && job.result) {
      return job.result;
    }
    if (job.status === "FAILED") {
      throw new Error(job.error || "No se pudo procesar el archivo de órdenes.");
    }
  }
  throw new Error("La importación del archivo excedió el tiempo de espera.");
}

export async function downloadOrdersExport(
  format: "xlsx" | "csv_semicolon" | "csv_comma",
  filters?: {
    trade_type?: string;
    order_status?: string;
    payment_method?: string;
    date_from?: string;
    date_to?: string;
    search?: string;
  }
): Promise<void> {
  const ext = format === "xlsx" ? "xlsx" : "csv";
  const query = new URLSearchParams({ format });
  if (filters?.trade_type && filters.trade_type !== "ALL") {
    query.set("trade_type", filters.trade_type);
  }
  if (filters?.order_status && filters.order_status !== "ALL") {
    query.set("order_status", filters.order_status);
  }
  if (filters?.payment_method) {
    query.set("payment_method", filters.payment_method);
  }
  if (filters?.date_from) {
    query.set("date_from", filters.date_from);
  }
  if (filters?.date_to) {
    query.set("date_to", filters.date_to);
  }
  if (filters?.search?.trim()) {
    query.set("search", filters.search.trim());
  }
  return downloadAuthenticatedFile(
    `/api/orders/export?${query.toString()}`,
    `ordenes_p2p.${ext}`
  );
}

// Métodos de autenticación adicional (Registro y Recuperación)
export interface RegisterData {
  username: string;
  password: string;
  full_name?: string;
  tax_id?: string;
  email?: string;
  email_verification_token?: string;
  telegram_id?: string;
  google_sheet_id?: string;
  preferred_banks?: string[];
  security_question?: string;
  security_answer?: string;
}

export interface RecoveryOptions {
  has_email?: boolean;
  has_telegram: boolean;
  has_security_question: boolean;
  security_question?: string | null;
  has_recovery_key: boolean;
  is_locked: boolean;
}

export type RecoveryMethod =
  | "email_otp"
  | "telegram_otp"
  | "security_question"
  | "recovery_key";

export interface RecoveryProfileUpdateData {
  full_name?: string;
  tax_id?: string;
  spe_qualified?: boolean | null;
  telegram_id?: string;
  email?: string;
  email_verification_token?: string;
  binance_nickname?: string;
  preferred_banks?: string[];
  password?: string;
  security_question?: string;
  security_answer?: string;
  regenerate_recovery_key?: boolean;
}

export interface TelegramBotInfo {
  available: boolean;
  bot_username: string | null;
  bot_mention: string | null;
  bot_name: string;
  bot_url: string | null;
  command: string;
}

export async function getTelegramBotInfo(): Promise<TelegramBotInfo> {
  return apiRequest<TelegramBotInfo>("/api/auth/telegram-bot-info", {
    cacheTtlMs: 300_000,
  });
}

export async function sendEmailVerificationCode(email: string): Promise<{
  sent: boolean;
  smtp_configured: boolean;
  cooldown_seconds?: number;
  message: string;
}> {
  return apiRequest("/api/auth/email/send-code", {
    method: "POST",
    body: JSON.stringify({ email }),
  });
}

export async function verifyEmailCode(
  email: string,
  code: string
): Promise<{
  verified: boolean;
  email: string;
  verification_token: string;
  message: string;
}> {
  return apiRequest("/api/auth/email/verify-code", {
    method: "POST",
    body: JSON.stringify({ email, code }),
  });
}

export async function sendProfileEmailOtp(): Promise<{
  sent: boolean;
  smtp_configured: boolean;
  cooldown_seconds?: number;
  message: string;
}> {
  return apiRequest("/api/auth/profile/send-email-otp", {
    method: "POST",
  });
}

export async function registerUser(data: RegisterData): Promise<AuthResponse> {
  const res = await apiRequest<AuthResponse>("/api/auth/register", {
    method: "POST",
    body: JSON.stringify(data),
  });
  persistAuthenticatedSession(res, false);
  return res;
}

export async function getRecoveryOptions(usernameOrEmail: string): Promise<RecoveryOptions> {
  return apiRequest<RecoveryOptions>("/api/auth/recover-options", {
    method: "POST",
    body: JSON.stringify({ username: usernameOrEmail }),
  });
}

export async function recoverPassword(
  username: string,
  channel: "telegram" | "email" = "telegram"
): Promise<{
  success: boolean;
  message: string;
  has_telegram?: boolean;
  has_email?: boolean;
  debug_code?: string;
}> {
  return apiRequest("/api/auth/recover-password", {
    method: "POST",
    body: JSON.stringify({ username, channel }),
  });
}

export async function resetPassword(
  username: string,
  reset_code: string,
  new_password: string,
  method: RecoveryMethod = "telegram_otp"
): Promise<{ success: boolean; message: string; new_recovery_key?: string | null }> {
  return apiRequest("/api/auth/reset-password", {
    method: "POST",
    body: JSON.stringify({ username, reset_code, new_password, method }),
  });
}

export async function getMyProfile(fresh = false): Promise<User> {
  const user = await apiRequest<User>("/api/auth/me", {
    fresh,
    cacheTtlMs: 15_000,
    priority: fresh ? "high" : "low",
  });
  if (typeof window !== "undefined" && user) {
    try {
      localStorage.setItem("p2p_user", JSON.stringify(user));
    } catch {
      // Ignorar fallo de almacenamiento local
    }
  }
  return user;
}

export async function updateRecoveryProfile(data: RecoveryProfileUpdateData): Promise<{
  success: boolean;
  message: string;
  user: User;
  recovery_key?: string | null;
}> {
  const res = await apiRequest<{
    success: boolean;
    message: string;
    user: User;
    recovery_key?: string | null;
  }>("/api/auth/recovery-profile", {
    method: "POST",
    body: JSON.stringify(data),
  });
  if (typeof window !== "undefined" && res.user) {
    localStorage.setItem("p2p_user", JSON.stringify(res.user));
  }
  return res;
}

export interface BoardPanelPrefItem {
  id: string;
  tradeType: "BUY" | "SELL";
  asset: "USDT" | "USDC";
  fiat: "VES";
  bank: string;
  amountVes: number | null;
  merchantOnly: boolean;
  hidePromoted: boolean;
  maxTimeMin: number | null;
  sortBy: "PRICE" | "ORDERS" | "COMPLETION";
  rows: number;
  alertsEnabled?: boolean;
}

export interface UserBoardPrefsPayload {
  panels: BoardPanelPrefItem[];
  layout_rows: 1 | 2;
  is_clean_view: boolean;
  refresh_rate_ms: 0 | 2000;
  goal_rank: 1 | 2 | 3 | 5;
  hud_open: boolean;
  sound_enabled: boolean;
  followed_nicks: string[];
}

export interface UserBoardPrefsResponse extends UserBoardPrefsPayload {
  has_saved_prefs: boolean;
  updated_at?: string | null;
}

export async function getMyBoardPrefs(fresh = true): Promise<UserBoardPrefsResponse> {
  return apiRequest<UserBoardPrefsResponse>("/api/users/me/board-prefs", {
    fresh,
    cacheTtlMs: 0,
  });
}

export async function saveMyBoardPrefs(
  payload: UserBoardPrefsPayload
): Promise<UserBoardPrefsResponse> {
  return apiRequest<UserBoardPrefsResponse>("/api/users/me/board-prefs", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

// Métodos de configuración y diagnóstico de Binance API
export interface BinanceStatusResponse {
  is_configured: boolean;
  api_key_masked: string;
  key_type: "HMAC" | "Ed25519" | string;
  is_connected: boolean;
  latency_ms: number;
  clock_drift_ms: number;
  used_weight: number;
  max_weight: number;
  permissions: string[];
  message: string;
}

export interface SaveBinanceKeysRequest {
  api_key: string;
  secret_key: string;
  key_type: "HMAC" | "Ed25519";
}

export interface VerifyBinanceResponse {
  success: boolean;
  is_connected: boolean;
  latency_ms: number;
  clock_drift_ms: number;
  used_weight: number;
  max_weight: number;
  is_weight_safe: boolean;
  server_time_utc?: string | null;
  message: string;
}

export async function getBinanceSettings(): Promise<BinanceStatusResponse> {
  return apiRequest<BinanceStatusResponse>("/api/settings/binance");
}

export async function saveBinanceSettings(data: SaveBinanceKeysRequest): Promise<BinanceStatusResponse> {
  return apiRequest<BinanceStatusResponse>("/api/settings/binance", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function verifyBinanceConnection(): Promise<VerifyBinanceResponse> {
  return apiRequest<VerifyBinanceResponse>("/api/settings/binance/verify", {
    method: "POST",
  });
}

export async function getBotStatus(): Promise<BotStatus> {
  return apiRequest<BotStatus>("/api/bot/status");
}

export async function pauseBot(): Promise<any> {
  return apiRequest("/api/bot/pause", { method: "POST" });
}

export async function resumeBot(): Promise<any> {
  return apiRequest("/api/bot/resume", { method: "POST" });
}

// Métodos de administración RBAC
export async function listUsers(): Promise<User[]> {
  return apiRequest<User[]>("/api/users");
}

export async function updateUserRole(userId: number, role: "ADMIN" | "TRADER" | "INVITADO"): Promise<User> {
  return apiRequest<User>(`/api/users/${userId}/role`, {
    method: "PATCH",
    body: JSON.stringify({ role }),
  });
}

export async function updateUserStatus(userId: number, isActive: boolean): Promise<User> {
  return apiRequest<User>(`/api/users/${userId}/status`, {
    method: "PATCH",
    body: JSON.stringify({ is_active: isActive }),
  });
}

export async function authorizeTelegramUser(data: {
  telegram_id: string;
  username?: string;
  role?: "ADMIN" | "TRADER" | "INVITADO";
}): Promise<User> {
  return apiRequest<User>("/api/users/authorize-telegram", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function updateUserSheet(userId: number, googleSheetId: string | null): Promise<User> {
  return apiRequest<User>(`/api/users/${userId}/sheet`, {
    method: "PATCH",
    body: JSON.stringify({ google_sheet_id: googleSheetId }),
  });
}

export async function updateUserPositioningAlerts(
  userId: number,
  enabled: boolean
): Promise<User> {
  return apiRequest<User>(`/api/users/${userId}/positioning-alerts`, {
    method: "PATCH",
    body: JSON.stringify({ can_use_positioning_alerts: enabled }),
  });
}

// Métodos de Google Sheets y Telegram
export interface GoogleSheetsConfigResponse {
  google_sheet_id?: string | null;
  google_sheet_url?: string | null;
  google_auth_type: "SERVICE_ACCOUNT" | "OAUTH2" | string;
  service_account_email?: string | null;
  oauth_available?: boolean;
  oauth_connected?: boolean;
  google_account_email?: string | null;
  oauth_custom_configured?: boolean;
  is_connected: boolean;
  message: string;
}

export interface GoogleSheetsSyncResponse {
  success: boolean;
  google_sheet_id?: string | null;
  google_sheet_url?: string | null;
  period?: string | null;
  rows_exported: number;
  journal_entries_exported: number;
  service_account_email?: string | null;
  oauth_connected?: boolean;
  message: string;
}

export interface TelegramStatusResponse {
  is_configured: boolean;
  bot_token_masked: string;
  linked_chat_id?: string | null;
  fail_closed_5xx_enabled: boolean;
  weight_pause_enabled: boolean;
  log_sanitization_enabled: boolean;
  message: string;
}

const SHEETS_CONFIG_STORAGE_KEY = "p2p_sheets_config";

function persistSheetsConfigCache(cfg: GoogleSheetsConfigResponse): GoogleSheetsConfigResponse {
  if (typeof window !== "undefined") {
    try {
      localStorage.setItem(SHEETS_CONFIG_STORAGE_KEY, JSON.stringify(cfg));
      const current = getCurrentUser();
      if (current) {
        const updatedUser: User = {
          ...current,
          google_sheet_id: cfg.google_sheet_id ?? null,
          google_auth_type: cfg.google_auth_type,
          google_oauth_connected: Boolean(cfg.oauth_connected),
          google_account_email: cfg.google_account_email ?? null,
          google_sheet_configured: Boolean(cfg.google_sheet_id || cfg.oauth_connected),
        };
        localStorage.setItem("p2p_user", JSON.stringify(updatedUser));
      }
    } catch {
      // Ignorar fallo de cuota en localStorage
    }
  }
  return cfg;
}

export function getCachedSheetsSettings(): GoogleSheetsConfigResponse | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = localStorage.getItem(SHEETS_CONFIG_STORAGE_KEY);
    if (raw) {
      return JSON.parse(raw) as GoogleSheetsConfigResponse;
    }
  } catch {
    // Fallback a datos derivados del usuario en sesión
  }

  const user = getCurrentUser();
  if (!user) return null;
  const hasSheet = Boolean(user.google_sheet_id);
  const oauthConnected = Boolean(user.google_oauth_connected);
  if (!hasSheet && !oauthConnected) return null;

  return {
    google_sheet_id: user.google_sheet_id ?? null,
    google_sheet_url: user.google_sheet_id
      ? `https://docs.google.com/spreadsheets/d/${user.google_sheet_id}`
      : null,
    google_auth_type: user.google_auth_type || (oauthConnected ? "OAUTH2" : "SERVICE_ACCOUNT"),
    oauth_connected: oauthConnected,
    google_account_email: user.google_account_email ?? null,
    is_connected: hasSheet || oauthConnected,
    message: "Google Sheets listo para sincronizar.",
  };
}

export async function getSheetsSettings(fresh = false): Promise<GoogleSheetsConfigResponse> {
  const res = await apiRequest<GoogleSheetsConfigResponse>("/api/settings/sheets", {
    fresh,
    cacheTtlMs: 45_000,
  });
  return persistSheetsConfigCache(res);
}

export async function saveSheetsSettings(data: {
  google_sheet_id: string | null;
  google_auth_type?: "SERVICE_ACCOUNT" | "OAUTH2";
}): Promise<GoogleSheetsConfigResponse> {
  const res = await apiRequest<GoogleSheetsConfigResponse>("/api/settings/sheets", {
    method: "POST",
    body: JSON.stringify({
      google_sheet_id: data.google_sheet_id,
      google_auth_type: data.google_auth_type || "SERVICE_ACCOUNT",
    }),
  });
  return persistSheetsConfigCache(res);
}

export async function startGoogleOAuth(redirectUri?: string): Promise<{ authorization_url: string }> {
  const qs = redirectUri ? `?redirect_uri=${encodeURIComponent(redirectUri)}` : "";
  return apiRequest<{ authorization_url: string }>(`/api/settings/sheets/oauth/start${qs}`);
}

export async function completeGoogleOAuth(data: {
  code: string;
  state: string;
  redirect_uri?: string;
}): Promise<GoogleSheetsConfigResponse> {
  const res = await apiRequest<GoogleSheetsConfigResponse>("/api/settings/sheets/oauth/callback", {
    method: "POST",
    body: JSON.stringify(data),
  });
  return persistSheetsConfigCache(res);
}

export async function saveGoogleOAuthClientConfig(data: {
  client_id: string;
  client_secret: string;
  redirect_uri?: string;
}): Promise<GoogleSheetsConfigResponse> {
  const res = await apiRequest<GoogleSheetsConfigResponse>("/api/settings/sheets/oauth/credentials", {
    method: "POST",
    body: JSON.stringify(data),
  });
  return persistSheetsConfigCache(res);
}

export async function disconnectGoogleOAuth(): Promise<GoogleSheetsConfigResponse> {
  const res = await apiRequest<GoogleSheetsConfigResponse>("/api/settings/sheets/oauth/disconnect", {
    method: "POST",
  });
  return persistSheetsConfigCache(res);
}

export async function syncSheetsNow(params?: {
  year?: number;
  month?: number;
  cost_method?: string;
}): Promise<GoogleSheetsSyncResponse> {
  const hasParams =
    params && (params.year !== undefined || params.month !== undefined || params.cost_method !== undefined);
  return apiRequest<GoogleSheetsSyncResponse>("/api/settings/sheets/sync", {
    method: "POST",
    ...(hasParams ? { body: JSON.stringify(params) } : {}),
  });
}

export async function getTelegramSettings(): Promise<TelegramStatusResponse> {
  return apiRequest<TelegramStatusResponse>("/api/settings/telegram");
}

export async function sendTelegramTestAlert(): Promise<{ success: boolean; message: string }> {
  return apiRequest<{ success: boolean; message: string }>("/api/settings/telegram/test", {
    method: "POST",
  });
}

// Perfil Bancario del Operador (Bancos con los que trabaja y Saldos Iniciales por Banco)
export interface UserBanksConfigResponse {
  preferred_banks: string[];
  bank_initial_balances: Record<string, number>;
  total_initial_ves: number;
  message: string;
}

const USER_BANKS_STORAGE_KEY = "p2p_user_banks_config";

function persistUserBanksCache(cfg: UserBanksConfigResponse): UserBanksConfigResponse {
  if (typeof window !== "undefined") {
    try {
      localStorage.setItem(USER_BANKS_STORAGE_KEY, JSON.stringify(cfg));
      const current = getCurrentUser();
      if (current) {
        const updatedUser: User = {
          ...current,
          preferred_banks: cfg.preferred_banks,
          bank_initial_balances: cfg.bank_initial_balances,
        };
        localStorage.setItem("p2p_user", JSON.stringify(updatedUser));
      }
    } catch {
      // Ignorar fallo de cuota en localStorage
    }
  }
  return cfg;
}

export function getCachedUserBanks(): UserBanksConfigResponse {
  if (typeof window !== "undefined") {
    const user = getCurrentUser();
    if (
      user &&
      ((user.preferred_banks && user.preferred_banks.length > 0) ||
        (user.bank_initial_balances && Object.keys(user.bank_initial_balances).length > 0))
    ) {
      const prefs = (user.preferred_banks || []).map(canonicalBankName).filter(Boolean);
      const bals: Record<string, number> = {};
      for (const [k, v] of Object.entries(user.bank_initial_balances || {})) {
        const c = canonicalBankName(k);
        if (c) bals[c] = Number(v) || 0;
      }
      for (const b of prefs) {
        if (!(b in bals)) bals[b] = 0;
      }
      const total = Object.values(bals).reduce((acc, n) => acc + (Number(n) || 0), 0);
      return {
        preferred_banks: prefs,
        bank_initial_balances: bals,
        total_initial_ves: total,
        message: "Perfil bancario hidratado de sesión.",
      };
    }

    try {
      const raw = localStorage.getItem(USER_BANKS_STORAGE_KEY);
      if (raw) {
        return JSON.parse(raw) as UserBanksConfigResponse;
      }
    } catch {
      // Ignorar errores de parseo
    }
  }
  return {
    preferred_banks: [],
    bank_initial_balances: {},
    total_initial_ves: 0,
    message: "",
  };
}

export async function getUserBanksSettings(): Promise<UserBanksConfigResponse> {
  const res = await apiRequest<UserBanksConfigResponse>("/api/settings/banks");
  return persistUserBanksCache(res);
}

export async function saveUserBanksSettings(data: {
  preferred_banks: string[];
  bank_initial_balances: Record<string, number>;
}): Promise<UserBanksConfigResponse> {
  const cleanPrefs = Array.from(
    new Set((data.preferred_banks || []).map(canonicalBankName).filter(Boolean))
  );
  const cleanBals: Record<string, number> = {};
  for (const b of cleanPrefs) {
    cleanBals[b] = Math.max(0, Number(data.bank_initial_balances?.[b] ?? 0));
  }
  // Persistir localmente de inmediato (0 ms) incluso para usuarios sin sesión o mientras responde el servidor
  const optimistic: UserBanksConfigResponse = {
    preferred_banks: cleanPrefs,
    bank_initial_balances: cleanBals,
    total_initial_ves: Object.values(cleanBals).reduce((acc, v) => acc + v, 0),
    message: "Guardado localmente.",
  };
  persistUserBanksCache(optimistic);

  const token = getToken();
  if (!token) {
    return optimistic;
  }

  try {
    const res = await apiRequest<UserBanksConfigResponse>("/api/settings/banks", {
      method: "POST",
      body: JSON.stringify({
        preferred_banks: cleanPrefs,
        bank_initial_balances: cleanBals,
      }),
    });
    return persistUserBanksCache(res);
  } catch {
    return optimistic;
  }
}

// Métodos de Reconciliación Fiscal P2P (6 Piezas)
export interface FiscalSummary {
  period: string;
  initial_balance: number;
  inflows_deposits?: number;
  inflows_p2p_buys: number;
  total_inflows: number;
  outflows_withdrawals?: number;
  outflows_p2p_sells: number;
  total_outflows: number;
  volume_operated: number;
  volume_operated_ves?: number;
  total_fees: number;
  total_fees_ves?: number;
  calculated_final_balance: number;
  actual_final_balance: number;
  discrepancy: number;
  gross_revenue_ves: number;
  acquisition_cost_ves: number;
  net_profit_ves: number;
  net_profit_usd: number;
  status: string;
  orders_count: number;
  message: string;
  bcv_rate: number;
  cost_method?: string;
  bank_fees_ves?: number;
  exchange_fees_ves?: number;
  unique_counterparties?: number;
  inventory_warnings?: string[];
  taxpayer_type?: string;
  form_code?: string;
  estimated_islr_ves?: number;
  tcmv_rate_ves?: number;
  avg_unit_price?: number;
  q1_gross_revenue_ves?: number;
  q1_advance_1pct_ves?: number;
  q2_gross_revenue_ves?: number;
  q2_advance_1pct_ves?: number;
  igtf_taxable_usdt?: number;
  igtf_3pct_estimated_ves?: number;
  igtf_unvalued_count?: number;
  fee_valuation_policy?: string;
  ledger_cost_drift_ves?: number;
  ledger_drift_warning?: string | null;
  spe_advance_applicable?: boolean;
  effective_q1_advance_1pct_ves?: number;
  effective_q2_advance_1pct_ves?: number;
  net_margin_pct?: number;
  spe_advance_exceeds_margin?: boolean;
  spe_regime_warning?: string;
  deductible_fees_ves?: number;
  informative_cost_fees_ves?: number;
  buy_exchange_fees_ves?: number;
  sell_exchange_fees_ves?: number;
  reconciled_orders_count?: number;
  unreconciled_orders_count?: number;
  reconciled_buy_orders_count?: number;
  unreconciled_buy_orders_count?: number;
  gross_peps_profit_ves?: number;
  deductibles_ves?: number;
  uncovered_usdt?: number;
  has_missing_cost_basis?: boolean;
  gross_operating_profit_usdt?: number;
  net_operating_profit_usdt?: number;
  binance_fees_usdt?: number;
  pending_classification_count?: number;
  direct_income_ves?: number;
  operating_expenses_ves?: number;
  non_deductible_penalties_ves?: number;
  uncovered_date_from?: string | null;
  uncovered_date_to?: string | null;
  uncovered_orders_count?: number;
  pending_deposits_count?: number;
  pending_deposits_crypto?: number;
  pending_withdrawals_count?: number;
  pending_withdrawals_crypto?: number;
  convert_shortfall_count?: number;
  convert_shortfall_crypto?: number;
  needs_csv_over_180d?: boolean;
  aged_peps_lots_warning?: boolean;
  max_consumed_lot_age_days?: number;
  avg_consumed_lot_age_days?: number;
  aged_lots_pct?: number;
  has_period_operating_ref?: boolean;
  period_operating_margin_ves?: number;
  period_operating_margin_pct?: number;
  period_buy_avg_price?: number;
  period_sell_avg_price?: number;
}

export function buildFiscalSummaryPath(
  period?: string,
  initial_balance?: number,
  actual_final_balance?: number,
  cost_method: "FIFO" | "AVG" = "FIFO",
  filters?: {
    date_from?: string;
    date_to?: string;
    payment_method?: string;
    trade_type?: string;
    all_time?: boolean;
    min_amount?: number;
    max_amount?: number;
    search?: string;
    order_status?: string;
    asset?: string;
  }
): string {
  const query = new URLSearchParams();
  if (period) query.set("period", period);
  if (initial_balance !== undefined) query.set("initial_balance", initial_balance.toString());
  if (actual_final_balance !== undefined) query.set("actual_final_balance", actual_final_balance.toString());
  query.set("cost_method", cost_method);
  if (filters?.date_from) query.set("date_from", filters.date_from);
  if (filters?.date_to) query.set("date_to", filters.date_to);
  if (filters?.payment_method) query.set("payment_method", filters.payment_method);
  if (filters?.trade_type) query.set("trade_type", filters.trade_type);
  if (filters?.all_time) query.set("all_time", "true");
  if (filters?.min_amount !== undefined) query.set("min_amount", filters.min_amount.toString());
  if (filters?.max_amount !== undefined) query.set("max_amount", filters.max_amount.toString());
  if (filters?.search) query.set("search", filters.search);
  if (filters?.order_status) query.set("order_status", filters.order_status);
  if (filters?.asset) query.set("asset", filters.asset);
  return `/api/fiscal/summary?${query.toString()}`;
}

export async function getFiscalSummary(
  period?: string,
  initial_balance?: number,
  actual_final_balance?: number,
  cost_method: "FIFO" | "AVG" = "FIFO",
  filters?: {
    date_from?: string;
    date_to?: string;
    payment_method?: string;
    trade_type?: string;
    all_time?: boolean;
    min_amount?: number;
    max_amount?: number;
    search?: string;
    order_status?: string;
    asset?: string;
  },
  requestOpts?: {
    signal?: AbortSignal;
    fresh?: boolean;
  }
): Promise<FiscalSummary> {
  return apiRequest<FiscalSummary>(
    buildFiscalSummaryPath(period, initial_balance, actual_final_balance, cost_method, filters),
    requestOpts
  );
}

export async function closeFiscalPeriod(data: {
  period: string;
  initial_balance: number;
  actual_final_balance?: number;
  asset?: string;
  cost_method?: "FIFO" | "AVG";
}): Promise<FiscalSummary> {
  return apiRequest<FiscalSummary>("/api/fiscal/reconcile", {
    method: "POST",
    body: JSON.stringify({
      period: data.period,
      initial_balance: data.initial_balance,
      actual_final_balance: data.actual_final_balance,
      asset: data.asset || "USDT",
      cost_method: data.cost_method || "FIFO",
    }),
  });
}

export async function getFiscalSnapshot(period: string): Promise<{
  period: string;
  is_closed: boolean;
  snapshot?: Record<string, any> | null;
}> {
  const query = new URLSearchParams({ period });
  return apiRequest(`/api/fiscal/snapshot?${query.toString()}`);
}

// Métodos de Contabilidad P2P (Libro Diario y Libro Mayor - SPEC-017)
export interface JournalEntryItem {
  id?: number | null;
  entry_number: number;
  date_time: string;
  account_code: string;
  account_name: string;
  debit: number;
  credit: number;
  reference: string;
  description: string;
  voucher_id?: number | null;
  order_number?: string | null;
  entry_hash: string;
}

export interface LedgerSummaryItem {
  account_code: string;
  account_name: string;
  year: number;
  month: number;
  initial_balance: number;
  total_debit: number;
  total_credit: number;
  final_balance: number;
  entries_count: number;
}

export interface UploadVoucherResponse {
  voucher_id: number;
  bank_name: string;
  reference_number: string;
  amount_ves: number;
  bank_fee_ves: number;
  payment_method: string;
  verification_status: string;
  matched_order_number?: string | null;
}

export async function getJournalEntries(
  startDate?: string,
  endDate?: string,
  accountCode?: string
): Promise<JournalEntryItem[]> {
  const query = new URLSearchParams();
  if (startDate) query.set("start_date", startDate);
  if (endDate) query.set("end_date", endDate);
  if (accountCode) query.set("account_code", accountCode);
  return apiRequest<JournalEntryItem[]>(`/api/accounting/journal?${query.toString()}`);
}

export async function getLedgerSummaries(
  year: number,
  month: number,
  accountCode?: string,
  initialBalance?: number
): Promise<LedgerSummaryItem[]> {
  const query = new URLSearchParams();
  query.set("year", year.toString());
  query.set("month", month.toString());
  if (accountCode) query.set("account_code", accountCode);
  if (initialBalance !== undefined) query.set("initial_balance", initialBalance.toString());
  return apiRequest<LedgerSummaryItem[]>(`/api/accounting/ledger?${query.toString()}`);
}

export async function downloadAccountingExcel(
  year: number,
  month: number,
  costMethod: "FIFO" | "AVG" = "FIFO"
): Promise<void> {
  const padded = String(month).padStart(2, "0");
  return downloadAuthenticatedFile(
    `/api/accounting/export/excel?year=${year}&month=${month}&cost_method=${costMethod}`,
    `reporte_contable_p2p_${year}_${padded}.xlsx`
  );
}

export async function downloadAccountingPdf(
  year: number,
  month: number,
  costMethod: "FIFO" | "AVG" = "FIFO"
): Promise<void> {
  const padded = String(month).padStart(2, "0");
  return downloadAuthenticatedFile(
    `/api/accounting/export/pdf?year=${year}&month=${month}&cost_method=${costMethod}`,
    `reporte_contable_${year}_${padded}.pdf`
  );
}

export async function matchVoucherWithOrder(voucherId: number, orderNumber: string): Promise<any> {
  return apiRequest(`/api/accounting/vouchers/${voucherId}/match`, {
    method: "POST",
    body: JSON.stringify({ order_number: orderNumber }),
  });
}

export interface AccountingPeriodConfig {
  period: string;
  year: number;
  month: number;
  cutoff_start_date?: string | null;
  source: "saved" | "carried_over" | "profile_default" | "empty";
  carried_from?: string | null;
  is_closed: boolean;
  is_historical_month: boolean;
  initial_usdt: number;
  initial_usdt_cost_ves: number;
  initial_banks: Record<string, number>;
  actual_final_usdt: number | null;
  actual_final_banks: Record<string, number> | null;
  bcv_day1_rate: number;
  orders_count_in_period: number;
  pending_classification_count?: number;
  convert_oldest_at?: string | null;
  convert_newest_at?: string | null;
  convert_total_pairs?: number;
}

export interface OpeningDiagnosticResponse {
  period: string;
  has_deficit: boolean;
  suggested_min_initial_usdt: number;
  first_deficit_date_vet?: string | null;
  deficit_date_from?: string | null;
  deficit_date_to?: string | null;
  pending_deposits_count?: number;
  pending_deposits_usdt?: number;
  pending_withdrawals_count?: number;
  pending_withdrawals_usdt?: number;
  needs_csv_over_180d?: boolean;
  convert_oldest_at?: string | null;
  current_initial_usdt: number;
  orders_evaluated: number;
  note: string;
}

export async function getOpeningDiagnostic(
  year: number,
  month: number
): Promise<OpeningDiagnosticResponse> {
  const query = new URLSearchParams({ year: String(year), month: String(month) });
  return apiRequest<OpeningDiagnosticResponse>(`/api/accounting/opening-diagnostic?${query.toString()}`, {
    fresh: true,
  });
}

export async function getAccountingPeriodConfig(
  year: number,
  month: number
): Promise<AccountingPeriodConfig> {
  const query = new URLSearchParams({ year: String(year), month: String(month) });
  return apiRequest<AccountingPeriodConfig>(
    `/api/accounting/period-config?${query.toString()}`,
    { fresh: true }
  );
}

export async function saveAccountingPeriodConfig(payload: {
  year: number;
  month: number;
  cutoff_start_date?: string | null;
  initial_usdt: number;
  initial_usdt_cost_ves?: number;
  initial_banks: Record<string, number>;
  actual_final_usdt?: number | null;
  actual_final_banks?: Record<string, number> | null;
  mark_closed?: boolean;
}): Promise<AccountingPeriodConfig> {
  return apiRequest<AccountingPeriodConfig>("/api/accounting/period-config", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export type WalletClassificationStatus = "PENDING" | "CLASSIFIED";

export type WalletFiscalCategory =
  | "OWN_TRANSFER"
  | "CAPITAL_CONTRIBUTION"
  | "LOAN_RECEIVED"
  | "DIRECT_INCOME"
  | "BUSINESS_EXPENSE"
  | "THIRD_PARTY_PAYMENT"
  | "OWNER_DRAW"
  | "LOAN_REPAYMENT"
  | "NON_DEDUCTIBLE_PENALTY";

export interface WalletMovementItem {
  id: number;
  movement_type: "DEPOSIT" | "WITHDRAWAL";
  asset: string;
  amount: number;
  fee: number;
  channel: string;
  counterparty?: string | null;
  note?: string | null;
  txid?: string | null;
  status: string;
  date_vet: string;
  transfer_scope?: "UNCLASSIFIED" | "SELF_TRANSFER" | "THIRD_PARTY_PAYMENT";
  classification_status?: WalletClassificationStatus;
  fiscal_category?: WalletFiscalCategory | null;
  igtf_applicable?: boolean;
  unit_cost_ves?: number | null;
}

export interface CreateWalletMovementPayload {
  movement_type: "DEPOSIT" | "WITHDRAWAL";
  asset?: string;
  amount: number;
  fee?: number;
  channel: "BINANCE_PAY" | "BINANCE_ID" | "TRC20" | "BSC" | "INTERNAL" | "MANUAL";
  counterparty?: string;
  note?: string;
  date_vet?: string;
  transfer_scope?: "UNCLASSIFIED" | "SELF_TRANSFER" | "THIRD_PARTY_PAYMENT";
  fiscal_category?: WalletFiscalCategory;
  igtf_applicable?: boolean;
  unit_cost_ves?: number;
}

export interface ClassifyWalletMovementPayload {
  fiscal_category: WalletFiscalCategory;
  igtf_applicable?: boolean;
  unit_cost_ves?: number | null;
  note?: string;
}

export interface SyncBinancePayResponse {
  success: boolean;
  fetched: number;
  inserted: number;
  existing: number;
  message: string;
  pay_count?: number;
  pay_in_count?: number;
  pay_out_count?: number;
  deposits_count?: number;
  withdrawals_count?: number;
  pending_classification_count?: number;
  warnings?: string[];
  convert_oldest_at?: string | null;
  convert_newest_at?: string | null;
  convert_total_pairs?: number;
}

export type ConvertPurposeType = "WORK_P2P" | "NON_P2P_OWNER_DRAW" | "NON_P2P_EXPENSE";

export interface ConvertAuditItem {
  movement_in_id: number;
  movement_out_id?: number | null;
  txid_base: string;
  timestamp_vet: string;
  date_vet: string;
  bcv_rate_day: number;
  from_asset: string;
  from_amount: number;
  to_asset: string;
  to_amount: number;
  purpose: ConvertPurposeType;
  fiscal_category: string;
  src_fifo_before: number;
  src_fifo_covered: number;
  src_shortfall_bcv: number;
  usdt_fifo_before: number;
  usdt_fifo_before_cost_ves: number;
  convert_total_cost_ves: number;
  convert_unit_cost_ves: number;
  usdt_added_by_convert: number;
  usdt_bought_after: number;
  usdt_sold_after: number;
  usdt_withdrawn_after: number;
  post_convert_deficit: number;
  usdt_fifo_after: number;
  audit_status: "CUADRADO" | "SIN_ORIGEN_SRC_BCV" | "DEFICIT_POST_CONVERT" | "NON_P2P_EXCLUDED";
}

export interface ConvertAuditResponse {
  period_scope: string;
  total_converts: number;
  work_p2p_count: number;
  non_p2p_count: number;
  squared_count: number;
  bcv_fallback_count: number;
  post_deficit_count: number;
  total_from_crypto: number;
  total_to_usdt: number;
  total_bcv_estimated_crypto: number;
  assumptions_note: string;
  items: ConvertAuditItem[];
}

export async function classifyWalletMovement(
  movementId: number,
  payload: ClassifyWalletMovementPayload
): Promise<WalletMovementItem> {
  return apiRequest<WalletMovementItem>(
    `/api/accounting/wallet-movements/${movementId}/classify`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    }
  );
}

export async function classifyWalletMovementsBulk(payload: {
  movement_ids: number[];
  fiscal_category: WalletFiscalCategory;
  igtf_applicable?: boolean;
  unit_cost_ves?: number;
  note?: string;
}): Promise<{ classified_count: number; items: WalletMovementItem[] }> {
  return apiRequest<{ classified_count: number; items: WalletMovementItem[] }>(
    "/api/accounting/wallet-movements/classify-bulk",
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function getConvertAudit(
  year?: number,
  month?: number
): Promise<ConvertAuditResponse> {
  const q = new URLSearchParams();
  if (year !== undefined && month !== undefined) {
    q.set("year", String(year));
    q.set("month", String(month));
  }
  const qs = q.toString();
  return apiRequest<ConvertAuditResponse>(
    `/api/accounting/convert-audit${qs ? `?${qs}` : ""}`,
    { fresh: true }
  );
}

export async function updateConvertPurpose(payload: {
  movement_in_id: number;
  purpose: ConvertPurposeType;
  igtf_applicable?: boolean;
  note?: string;
}): Promise<{
  movement_in_id: number;
  purpose: ConvertPurposeType;
  fiscal_category: WalletFiscalCategory;
  igtf_applicable: boolean;
  journal_entries_created: number;
}> {
  return apiRequest("/api/accounting/wallet-movements/convert-purpose", {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function listWalletMovements(
  year: number,
  month: number
): Promise<WalletMovementItem[]> {
  const query = new URLSearchParams({ year: String(year), month: String(month) });
  return apiRequest<WalletMovementItem[]>(
    `/api/accounting/wallet-movements?${query.toString()}`,
    { fresh: true }
  );
}

export async function createWalletMovement(
  payload: CreateWalletMovementPayload
): Promise<WalletMovementItem> {
  return apiRequest<WalletMovementItem>("/api/accounting/wallet-movements", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function deleteWalletMovement(
  movementId: number
): Promise<{ deleted: boolean; id: number }> {
  return apiRequest<{ deleted: boolean; id: number }>(
    `/api/accounting/wallet-movements/${movementId}`,
    { method: "DELETE" }
  );
}

export async function adjustRetroactiveSellCosts(
  year: number,
  month: number
): Promise<{
  success: boolean;
  year: number;
  month: number;
  adjusted_entries: number;
  message: string;
}> {
  return apiRequest(
    `/api/accounting/adjust-retroactive-costs?year=${year}&month=${month}`,
    { method: "POST" }
  );
}

export interface IntegrityAuditFinding {
  severity: "CRITICO" | "ALTO" | "MEDIO" | "INFO";
  area: string;
  period: string;
  title: string;
  what_failed: string;
  why_it_happened: string;
  recommended_action: string;
  href: string;
}

export interface IntegrityAuditMonthlyRow {
  period: string;
  source: string;
  has_activity: boolean;
  initial_usdt: number;
  closing_usdt: number;
  continuity_jump_usdt: number;
  peps_profit_ves: number;
  ledger_drift_ves: number;
  pending_count: number;
  is_closed: boolean;
  is_manual_opening: boolean;
  status_flags: string[];
}

export interface IntegrityAuditReport {
  user_id: number;
  cost_method: string;
  generated_at_vet: string;
  scorecards: {
    rates_status: "OK" | "WARN" | "CRITICAL";
    journal_status: "OK" | "WARN" | "CRITICAL";
    assets_status: "OK" | "WARN" | "CRITICAL";
    continuity_status: "OK" | "WARN" | "CRITICAL";
  };
  rates_summary: {
    total_completed_orders: number;
    orders_zero_bcv: number;
    orders_bcv_drift: number;
    non_ves_orders: Record<string, number>;
    orders_missing_payment_method: number;
    missing_pm_by_month: Record<string, string>;
  };
  journal_summary: {
    total_rows: number;
    total_entries: number;
    total_debit_ves: number;
    total_credit_ves: number;
    unbalanced_entries: number;
    hash_breaks_count: number;
    missing_order_journal_count: number;
    cancelled_in_journal_count: number;
    convert_3101_residual_count: number;
    convert_3101_residual_ves: number;
    suspense_accounts: Record<string, number>;
    vouchers_by_status: Record<string, number>;
  };
  assets_summary: {
    total_movements: number;
    pending_count: number;
    pending_by_month_map: Record<string, number>;
    classified_deposits_zero_cost: number;
    convert_in_count: number;
    convert_out_count: number;
    convert_orphan_count: number;
  };
  monthly_continuity: IntegrityAuditMonthlyRow[];
  sum_monthly_peps_ves: number;
  fiscal_parity: {
    fiscal_all_time_peps_ves: number;
    orders_audit_all_time_peps_ves: number;
    peps_audit_diff_ves: number;
    closing_fifo_qty: number;
    uncovered_crypto_qty: number;
  };
  findings: IntegrityAuditFinding[];
  conclusion_summary: string;
}

export async function runIntegrityAuditJob(
  costMethod: string = "FIFO",
  force: boolean = false,
  onProgress?: (stage: string, pct: number) => void
): Promise<IntegrityAuditReport> {
  const start = await apiRequest<{
    job_id: string;
    status: "PENDING" | "RUNNING" | "COMPLETED" | "FAILED";
    progress_pct: number;
    stage: string;
    result?: IntegrityAuditReport | null;
  }>(
    `/api/accounting/integrity-audit/jobs?cost_method=${encodeURIComponent(costMethod)}&force=${force ? "true" : "false"}`,
    { method: "POST" }
  );
  if (start.status === "COMPLETED" && start.result) {
    return start.result;
  }
  onProgress?.(start.stage || "Iniciando auditoría...", start.progress_pct || 5);
  const deadline = Date.now() + 90_000;
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 800));
    const st = await apiRequest<{
      job_id: string;
      status: "PENDING" | "RUNNING" | "COMPLETED" | "FAILED";
      progress_pct: number;
      stage: string;
      error?: string | null;
      result?: IntegrityAuditReport | null;
    }>(`/api/accounting/integrity-audit/jobs/${encodeURIComponent(start.job_id)}`, { fresh: true });
    onProgress?.(st.stage || "Auditando...", st.progress_pct || 0);
    if (st.status === "COMPLETED" && st.result) {
      return st.result;
    }
    if (st.status === "FAILED") {
      throw new Error(st.error || "Falló la auditoría contable integral.");
    }
  }
  throw new Error("Tiempo de espera agotado ejecutando la auditoría contable integral.");
}

export async function downloadIntegrityAuditCsv(costMethod: string = "FIFO"): Promise<void> {
  await downloadAuthenticatedFile(
    `/api/accounting/integrity-audit/export?cost_method=${encodeURIComponent(costMethod)}`,
    "auditoria_contable_integral.csv"
  );
}

export type BinanceSyncScope = "month" | "convert_180d" | "convert_prev_180d";

export async function syncBinancePayMovements(
  year: number,
  month: number,
  includeSpotTransfers = true,
  syncScope: BinanceSyncScope = "month"
): Promise<SyncBinancePayResponse> {
  const start = await apiRequest<{ job_id: string; status: string }>(
    "/api/accounting/wallet-movements/sync-binance-pay/jobs",
    {
      method: "POST",
      body: JSON.stringify({
        year,
        month,
        include_spot_transfers: includeSpotTransfers,
        sync_scope: syncScope,
      }),
    }
  );
  for (let i = 0; i < 400; i += 1) {
    await new Promise((r) => setTimeout(r, 1500));
    const st = await apiRequest<{
      job_id: string;
      status: "PENDING" | "RUNNING" | "COMPLETED" | "FAILED";
      error?: string | null;
      result?: SyncBinancePayResponse | null;
    }>(`/api/accounting/wallet-movements/sync-binance-pay/jobs/${encodeURIComponent(start.job_id)}`);
    if (st.status === "COMPLETED" && st.result) {
      return st.result;
    }
    if (st.status === "FAILED") {
      throw new Error(st.error || "Error sincronizando Binance Pay / Convert.");
    }
  }
  throw new Error("La sincronización de Binance Pay / Convert excedió el tiempo de espera.");
}

export async function getLiveBalance(
  year: number,
  month: number,
  initialUsdt: number = 0,
  initialVes: number = 0,
  bankBalances?: Record<string, number>
): Promise<any> {
  const query = new URLSearchParams();
  query.set("year", year.toString());
  query.set("month", month.toString());
  query.set("initial_usdt", initialUsdt.toString());
  query.set("initial_ves", initialVes.toString());
  if (bankBalances && Object.keys(bankBalances).length > 0) {
    query.set("bank_balances_json", JSON.stringify(bankBalances));
  }
  return apiRequest(`/api/accounting/balances/live?${query.toString()}`);
}

export async function reconcileOrphanVouchers(toleranceHours: number = 48): Promise<any> {
  return apiRequest(`/api/accounting/vouchers/reconcile-orphans?tolerance_hours=${toleranceHours}`, {
    method: "POST",
  });
}

export interface ManualVoucherPayload {
  bank_name: string;
  reference_number: string;
  amount_ves: number;
  movement_type: "DEBIT" | "CREDIT";
  payment_method: "PAGO_MOVIL" | "TRANSFER" | "INTERBANK";
  sender_name?: string;
  sender_id?: string;
  bank_fee_ves?: number;
  order_number?: string;
  date_vet?: string;
  action?: "P2P" | "BANK_FEE" | "INTERNAL_TRANSFER" | "TAX_PENALTY";
}

export async function createManualVoucher(
  data: ManualVoucherPayload
): Promise<UploadVoucherResponse> {
  return apiRequest<UploadVoucherResponse>("/api/accounting/vouchers/manual", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function uploadVoucherFile(file: File): Promise<UploadVoucherResponse> {

  const formData = new FormData();
  formData.append("file", file);
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(`${getApiBaseUrl()}/api/accounting/vouchers/upload`, {
    method: "POST",
    headers,
    body: formData,
  });
  if (!res.ok) {
    let detail = "Error al subir comprobante";
    try {
      const errJson = await res.json();
      detail = formatApiErrorDetail(errJson.detail, detail);
    } catch {
      // Ignorar fallo de parseo JSON
    }
    throw new Error(detail);
  }
  return res.json();
}

export type StatementAction =
  | "P2P_MATCH"
  | "P2P_UNMATCHED"
  | "BANK_FEE"
  | "DUPLICATE_EXISTING"
  | "INTERNAL_TRANSFER"
  | "IGNORE";

export interface StatementMatchScoreBreakdown {
  date_pts: number;
  bank_pts: number;
  time_pts: number;
  counterparty_pts: number;
  ref_pts: number;
  amount_pts?: number;
  amt_diff_ves?: number;
  total_score: number;
}

export interface StatementMatchCandidateAudit {
  order_number: string;
  trade_type: string;
  fiat_amount: number;
  payment_method: string;
  counterparty_name: string;
  date_vet: string;
  day_diff: number;
  time_diff_sec: number;
  date_pts: number;
  bank_pts: number;
  time_pts: number;
  counterparty_pts: number;
  ref_pts: number;
  amount_pts?: number;
  amt_diff_ves?: number;
  total_score: number;
  selected: boolean;
  rejection_note: string;
}

export interface StatementCancelledOrderMatch {
  order_number: string;
  trade_type: string;
  order_status: string;
  fiat_amount: number;
  counterparty_name: string;
  date_vet: string;
  day_diff: number;
  amt_diff_ves: number;
  refund_pair_detected: boolean;
  role: string;
}

export interface StatementOwnTransferSuspect {
  matched_tax_id: string;
  account_hints: string[];
  question: string;
}

export interface StatementRowMatchAudit {
  stage: StatementAction | string;
  decision_reason: string;
  candidates_checked: number;
  pool_size?: number;
  rejected_counts?: Record<string, number>;
  score_breakdown?: StatementMatchScoreBreakdown | null;
  top_candidates?: StatementMatchCandidateAudit[];
  third_party_alert?: boolean;
  cancelled_order_match?: StatementCancelledOrderMatch | null;
  own_transfer_suspect?: StatementOwnTransferSuspect | null;
}

export interface StatementDiscardedRow {
  line?: number | null;
  page?: number | null;
  reason: string;
  detail: string;
  raw_text: string;
}

export interface StatementAuditSummary {
  column_role_map?: Record<string, string>;
  unmapped_columns?: string[];
  extraction_method?: string;
  header_line?: number;
  bank_name?: string;
  file_type?: string;
  orders_in_window?: number;
  already_matched_orders_count?: number;
  existing_vouchers_in_window?: number;
  enriched_orders_count?: number;
  rows_extracted?: number;
  rows_discarded_total?: number;
  p2p_matched_count?: number;
  unmatched_count?: number;
  duplicate_count?: number;
  bank_fee_count?: number;
  cancelled_order_alerts_count?: number;
  own_transfer_suspects_count?: number;
  refund_pairs_count?: number;
  single_bank_mode?: boolean;
  unmatched_unknown_concepts?: Array<{
    concept: string;
    movement_type: "DEBIT" | "CREDIT";
    count: number;
    total_ves: number;
    sample_raw?: string;
  }>;
  daily_binance_reconciliation?: Array<{
    date_vet: string;
    first_time_vet: string;
    last_time_vet: string;
    total_orders: number;
    buy_count: number;
    buy_ves: number;
    sell_count: number;
    sell_ves: number;
    matched_now_count: number;
    matched_now_buy_ves: number;
    matched_now_sell_ves: number;
    matched_prev_count: number;
    matched_prev_buy_ves: number;
    matched_prev_sell_ves: number;
    pending_count: number;
    pending_buy_ves: number;
    pending_sell_ves: number;
    coverage_pct: number;
    orders: Array<{
      order_number: string;
      time_vet: string;
      trade_type: "BUY" | "SELL" | string;
      fiat_amount: number;
      payment_method: string;
      counterparty_name: string;
      status: "MATCHED_NOW" | "MATCHED_PREV" | "PENDING";
      bank_date_vet?: string | null;
      bank_ref?: string | null;
    }>;
  }>;
}

export interface StatementPreviewRow {
  row_index: number;
  date_vet: string;
  reference_number: string;
  concept: string;
  movement_type: "DEBIT" | "CREDIT";
  amount_ves: number;
  bank_fee_ves: number;
  balance_ves?: number | null;
  balance_ok?: boolean | null;
  balance_discrepancy: number;
  payment_method: string;
  suggested_action: StatementAction;
  matched_order_number?: string | null;
  matched_order_type?: string | null;
  matched_order_crypto?: number | null;
  matched_order_fiat?: number | null;
  match_confidence: number;
  notes: string;
  third_party_alert?: boolean;
  third_party_detail?: string | null;
  matched_transfer_bank?: string | null;
  matched_transfer_voucher_id?: number | null;
  transfer_badge?: string | null;
  match_audit?: StatementRowMatchAudit | null;
}

export interface StatementAvailableOrder {
  order_number: string;
  trade_type: "BUY" | "SELL" | string;
  fiat_amount: number;
  crypto_amount: number;
  date_vet: string;
}

export interface StatementPreviewResponse {
  bank_name: string;
  file_type: string;
  extraction_method: string;
  detected_columns: string[];
  needs_column_mapping: boolean;
  detected_order: string;
  opening_balance?: number | null;
  closing_balance?: number | null;
  balance_verified: boolean;
  balance_mismatch_count: number;
  total_rows: number;
  p2p_matched_count: number;
  bank_fee_count: number;
  duplicate_count: number;
  unmatched_count: number;
  rows: StatementPreviewRow[];
  warnings: string[];
  available_orders: StatementAvailableOrder[];
  discarded_rows?: StatementDiscardedRow[];
  discard_summary?: Record<string, number>;
  audit_summary?: StatementAuditSummary;
}

export interface StatementCommitRowPayload {
  row_index: number;
  date_vet: string;
  reference_number: string;
  concept: string;
  movement_type: "DEBIT" | "CREDIT";
  amount_ves: number;
  payment_method: string;
  action: StatementAction;
  order_number?: string | null;
  bank_fee_ves?: number;
}

export interface StatementCommitResponse {
  status: string;
  bank_name: string;
  created_vouchers: number;
  matched_orders: number;
  bank_fees_recorded: number;
  internal_transfers_recorded: number;
  unmatched_recorded: number;
  ignored_rows: number;
  journal_entries_created: number;
  periods_affected: string[];
}

export interface StatementPreviewProgress {
  pagesDone: number;
  pagesTotal: number;
  stage: string;
}

interface StatementPreviewJobStartResponse {
  job_id: string;
  status: "PENDING" | "RUNNING" | "COMPLETED" | "FAILED";
}

interface StatementPreviewJobStatusResponse {
  job_id: string;
  status: "PENDING" | "RUNNING" | "COMPLETED" | "FAILED";
  pages_done: number;
  pages_total: number;
  stage: string;
  error?: string | null;
  result?: StatementPreviewResponse | null;
}

export async function previewBankStatement(
  file: File,
  options?: {
    bank_name?: string;
    column_mapping?: Record<string, string>;
    year_hint?: number;
    onProgress?: (progress: StatementPreviewProgress) => void;
  }
): Promise<StatementPreviewResponse> {
  const formData = new FormData();
  formData.append("file", file);
  if (options?.bank_name?.trim()) {
    formData.append("bank_name", options.bank_name.trim());
  }
  if (options?.column_mapping && Object.keys(options.column_mapping).length > 0) {
    formData.append("column_mapping_json", JSON.stringify(options.column_mapping));
  }
  if (options?.year_hint) {
    formData.append("year_hint", String(options.year_hint));
  }

  const started = await apiRequest<StatementPreviewJobStartResponse>(
    "/api/accounting/statements/preview/start",
    {
      method: "POST",
      body: formData,
    }
  );

  const maxWaitMs = 12 * 60 * 1000;
  const startedAt = Date.now();
  let consecutiveNetworkErrors = 0;
  while (Date.now() - startedAt < maxWaitMs) {
    let job: StatementPreviewJobStatusResponse;
    try {
      job = await apiRequest<StatementPreviewJobStatusResponse>(
        `/api/accounting/statements/preview/jobs/${encodeURIComponent(started.job_id)}`,
        { method: "GET", fresh: true, cacheTtlMs: 0 }
      );
      consecutiveNetworkErrors = 0;
    } catch (err: any) {
      const msg = String(err?.message || "");
      const isTransient =
        err instanceof TypeError ||
        /failed to fetch|networkerror|load failed|HTTP 502|HTTP 503|HTTP 504|HTTP 524/i.test(msg);
      consecutiveNetworkErrors += 1;
      if (!isTransient || consecutiveNetworkErrors >= 30) {
        throw new Error(
          isTransient
            ? "Se perdió la conexión con el servidor. Verifique su conexión a internet e intente de nuevo."
            : (err?.message || "No se pudo consultar el estado del análisis.")
        );
      }
      if (options?.onProgress) {
        options.onProgress({
          pagesDone: 0,
          pagesTotal: 0,
          stage: `Reconectando (${consecutiveNetworkErrors}/30)`,
        });
      }
      await new Promise((resolve) => setTimeout(resolve, 2000));
      continue;
    }
    if (options?.onProgress) {
      options.onProgress({
        pagesDone: job.pages_done || 0,
        pagesTotal: job.pages_total || 0,
        stage: job.stage || "Procesando",
      });
    }
    if (job.status === "COMPLETED" && job.result) {
      return job.result;
    }
    if (job.status === "FAILED") {
      throw new Error(job.error || "No se pudo leer el estado de cuenta bancario.");
    }
    await new Promise((resolve) => setTimeout(resolve, 1200));
  }
  throw new Error("El análisis del estado bancario excedió el tiempo máximo de espera.");
}

export async function commitBankStatement(data: {
  bank_name: string;
  rows: StatementCommitRowPayload[];
}): Promise<StatementCommitResponse> {
  return apiRequest<StatementCommitResponse>("/api/accounting/statements/commit", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

// ---------- Terminal de Velas P2P y Predictor Estadístico (SPEC-025) ----------

export type MarketSideMode = "sell" | "buy" | "bank" | "evolucion" | "brecha";
export type MarketTimeframe = "1m" | "5m" | "15m" | "1h" | "4h" | "1D";

export interface MarketCandlePoint {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number | null;
}

export interface MarketLinePoint {
  time: number;
  value: number | null;
}

export interface MarketPercentileBand {
  floor: number;
  ceiling: number;
  coverage: number;
  r_low_pct: number;
  r_high_pct: number;
}

export interface MarketBandBacktest {
  hits: number;
  evaluated: number;
  hit_rate_pct: number;
}

export interface MarketCandlesResponse {
  side: MarketSideMode;
  timeframe: MarketTimeframe;
  bank: string;
  ticket_ves: number;
  candles: MarketCandlePoint[];
  ema9: MarketLinePoint[];
  ema21: MarketLinePoint[];
  rsi14: MarketLinePoint[];
  bcv_series: MarketLinePoint[];
  band: MarketPercentileBand | null;
  mature_days: number;
  samples_total: number;
  bank_options: string[];
  warnings: string[];
}

export interface MarketDepthBucket {
  buy_usdt: number;
  sell_usdt: number;
  top1_share_pct: number;
  imbalance: number;
}

export interface MarketDepthSummary {
  top5: MarketDepthBucket;
  top10: MarketDepthBucket;
  top20: MarketDepthBucket;
  imbalance: number;
}

export interface MarketTicketVwap {
  fillable: boolean;
  vwap_price: number;
  best_price: number;
  slippage_pct: number;
  top_price_covers_ticket: boolean;
  covered_ves: number;
  ads_needed: number;
}

export interface MarketLiquidityAlert {
  detected: boolean;
  ratio_pct: number | null;
  baseline_median_usdt: number | null;
  status: string;
}

export interface MarketBankCell {
  bank: string;
  sell_best: number;
  sell_avg: number;
  buy_best: number;
  buy_avg: number;
  sustained_high_pc: number | null;
  vol_buy: number;
  vol_sell: number;
  buy_ads_count?: number;
  sell_ads_count?: number;
}

export interface MarketOrderFlow {
  bank_filter: string;
  total_buy_ads: number;
  total_sell_ads: number;
  buy_ads_share_pct: number;
  sell_ads_share_pct: number;
  buy_merchants_count: number;
  sell_merchants_count: number;
  buy_month_orders_sum: number;
  sell_month_orders_sum: number;
  pressure_label: string;
}

export interface MarketAnalyticsResponse {
  rsi14_current: number | null;
  ema4_vs_ema12_pct: number | null;
  ema5_vs_ema20_pct: number | null;
  brecha_velocity: number | null;
  depth_summary: MarketDepthSummary;
  order_flow?: MarketOrderFlow;
  vwap_buy: MarketTicketVwap;
  vwap_sell: MarketTicketVwap;
  liquidity_alert: MarketLiquidityAlert;
  band: MarketPercentileBand | null;
  band_backtest: MarketBandBacktest | null;
  samples_total: number;
  days_count: number;
  min_prediction_days: number;
  live_bcv: number;
  live_p2p_buy: number;
  live_p2p_sell: number;
  brecha_pct: number;
  banks_snapshot: MarketBankCell[];
  verdict_label: string;
  warnings: string[];
}

export interface MarketCollectResponse {
  captured: boolean;
  cooldown_remaining_s: number;
  message: string;
  snapshot_timestamp?: string | null;
}

export async function getMarketCandles(params: {
  side?: MarketSideMode;
  timeframe?: MarketTimeframe;
  bank?: string;
  ticketVes?: number;
  limit?: number;
  fresh?: boolean;
  signal?: AbortSignal;
} = {}): Promise<MarketCandlesResponse> {
  const query = new URLSearchParams();
  query.set("side", params.side ?? "sell");
  query.set("timeframe", params.timeframe ?? "5m");
  query.set("bank", params.bank ?? "*");
  query.set("ticket_ves", String(params.ticketVes ?? 1_000_000));
  query.set("limit", String(params.limit ?? 240));
  return apiRequest<MarketCandlesResponse>(`/api/market/candles?${query.toString()}`, {
    fresh: params.fresh,
    signal: params.signal,
  });
}

export async function getMarketAnalytics(params: {
  bank?: string;
  ticketVes?: number;
  side?: MarketSideMode;
  fresh?: boolean;
  signal?: AbortSignal;
} = {}): Promise<MarketAnalyticsResponse> {
  const query = new URLSearchParams();
  query.set("bank", params.bank ?? "*");
  query.set("ticket_ves", String(params.ticketVes ?? 1_000_000));
  if (params.side) {
    query.set("side", params.side);
  }
  return apiRequest<MarketAnalyticsResponse>(`/api/market/analytics?${query.toString()}`, {
    fresh: params.fresh,
    signal: params.signal,
  });
}

export async function triggerMarketCollect(params: {
  bank?: string;
  ticketVes?: number;
} = {}): Promise<MarketCollectResponse> {
  const query = new URLSearchParams();
  if (params.bank) query.set("bank", params.bank);
  if (params.ticketVes && params.ticketVes > 0) {
    query.set("ticket_ves", String(params.ticketVes));
  }
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return apiRequest<MarketCollectResponse>(`/api/market/collect${suffix}`, {
    method: "POST",
  });
}


export interface ConvertCryptoPayload {
  from_asset: string;
  to_asset?: string;
  from_amount: number;
  to_amount: number;
  timestamp_vet?: string;
  note?: string;
}

export interface ConvertCryptoResponse {
  withdrawal: WalletMovementItem;
  deposit: WalletMovementItem;
  historical_cost_ves: number;
  implied_unit_cost_ves: number;
}

export async function convertCryptoMovement(
  payload: ConvertCryptoPayload
): Promise<ConvertCryptoResponse> {
  return apiRequest<ConvertCryptoResponse>("/api/accounting/wallet-movements/convert", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}


export async function importBinanceConvertFile(file: File): Promise<{
  imported_conversions: number;
  skipped_duplicates: number;
  skipped_invalid: number;
}> {
  const formData = new FormData();
  formData.append("file", file);
  const token = typeof window !== "undefined" ? localStorage.getItem("p2p_token") : null;
  const res = await fetch(`${getApiBaseUrl()}/api/accounting/wallet-movements/import-convert`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    body: formData,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || `Error ${res.status} importando archivo Convert.`);
  }
  return res.json();
}

export interface WalletHistoryPreviewRow {
  timestamp: string;
  direction: "IN" | "OUT";
  asset: string;
  amount: number;
  fee: number;
  channel: string;
  txid: string;
  status: "READY" | "DUPLICATE";
}

export interface WalletHistoryImportResult {
  detected_type: string;
  dry_run?: boolean;
  imported_movements: number;
  skipped_duplicates: number;
  skipped_invalid: number;
  skipped_convert?: number;
  warnings?: string[];
  preview_rows?: WalletHistoryPreviewRow[];
}

export async function importWalletHistoryFile(file: File, dryRun = false): Promise<WalletHistoryImportResult> {
  const formData = new FormData();
  formData.append("file", file);
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  const res = await fetch(`${getApiBaseUrl()}/api/accounting/wallet-movements/import-history${dryRun ? "?dry_run=true" : ""}`, {
    method: "POST",
    headers,
    body: formData,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || `Error ${res.status} importando historial.`);
  }
  invalidateApiCache("/api/accounting");
  invalidateApiCache("/api/fiscal");
  return res.json();
}


export interface IslrProjection {
  taxpayer_type: "NATURAL" | "JURIDICA";
  ut_value_ves: number;
  net_profit_ves: number;
  extra_deductions_ves: number;
  prior_loss_ves: number;
  desgravamen_ut: number;
  desgravamen_ves: number;
  taxable_income_ves: number;
  taxable_income_ut: number;
  rate_pct: number;
  subtrahend_ut: number;
  rebates_ut: number;
  gross_tax_ves: number;
  retentions_ves: number;
  estimated_tax_ut: number;
  estimated_tax_ves: number;
  effective_rate_pct: number;
  is_preliminary: boolean;
  warnings: string[];
  period_days?: number | null;
  annualized_net_profit_ves?: number | null;
  annualized_estimated_tax_ves?: number | null;
}

export async function recomputeConvertCosts(): Promise<{
  checked_pairs: number;
  updated_pairs: number;
  seeded_bcv_rates: number;
}> {
  return apiRequest("/api/accounting/convert-recompute", {
    method: "POST",
  });
}

export interface OrdersAuditRow {
  seq: number;
  event_kind: "BUY" | "SELL" | "DEPOSIT" | "WITHDRAWAL" | string;
  reference: string;
  timestamp_vet: string;
  date_vet: string;
  asset: string;
  counterparty: string;
  payment_method: string;
  bcv_rate: number;
  fifo_qty_before: number;
  fifo_cost_before_ves: number;
  delta_qty: number;
  delta_cost_ves: number;
  unit_price_ves: number;
  effective_unit_price_ves: number;
  fifo_qty_after: number;
  fifo_cost_after_ves: number;
  order_revenue_ves: number;
  order_peps_cost_ves: number;
  order_gross_peps_ves: number;
  uncovered_crypto: number;
  max_lot_age_days: number;
  fee_binance_crypto: number;
  fee_binance_deductible_ves: number;
  fee_binance_buy_info_ves: number;
  fee_bank_ves: number;
  bank_reconciled: boolean;
  cum_gross_peps_ves: number;
  cum_fee_binance_crypto: number;
  cum_fee_binance_deductible_ves: number;
  cum_fee_bank_ves: number;
  cum_deductible_fees_ves: number;
  cum_fee_binance_buy_info_ves: number;
  cum_net_profit_ves: number;
  audit_status: "OK" | "SIN_COSTO_PEPS" | "LOTE_ENVEJECIDO" | "MARGEN_NEGATIVO" | "MOV_CARGA" | "MOV_SALIDA" | string;
}

export interface OrdersAuditSummary {
  period_scope: string;
  cost_method: string;
  total_items: number;
  total_orders_in_scope: number;
  total_movements_in_scope: number;
  scoped_gross_peps_ves: number;
  scoped_fee_binance_deductible_ves: number;
  scoped_fee_bank_orders_ves: number;
  scoped_unlinked_bank_fees_ves: number;
  scoped_deductible_fees_ves: number;
  scoped_fee_binance_buy_info_ves: number;
  scoped_net_profit_ves: number;
  scoped_binance_fees_crypto: number;
  scoped_uncovered_crypto: number;
  closing_fifo_qty: number;
  closing_fifo_cost_ves: number;
}

export interface OrdersAuditResponse {
  summary: OrdersAuditSummary;
  page: number;
  page_size: number;
  total_filtered: number;
  total_pages: number;
  items: OrdersAuditRow[];
}

export interface OrdersAuditQueryParams {
  period?: string;
  cost_method?: string;
  date_from?: string;
  date_to?: string;
  payment_method?: string;
  trade_type?: string;
  all_time?: boolean;
  min_amount?: number;
  max_amount?: number;
  search?: string;
  order_status?: string;
  asset?: string;
  event_kind?: string;
  audit_status?: string;
  audit_query?: string;
  sort_order?: "asc" | "desc";
  page?: number;
  page_size?: number;
}

export async function getOrdersCalculationAudit(
  params: OrdersAuditQueryParams
): Promise<OrdersAuditResponse> {
  const qs = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && String(v).trim() !== "") {
      qs.set(k, String(v));
    }
  });
  return apiRequest<OrdersAuditResponse>(`/api/fiscal/orders-audit?${qs.toString()}`, {
    fresh: true,
  });
}

export async function downloadOrdersAuditCsv(
  params: OrdersAuditQueryParams
): Promise<void> {
  const qs = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (k === "page" || k === "page_size") return;
    if (v !== undefined && v !== null && String(v).trim() !== "") {
      qs.set(k, String(v));
    }
  });
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  const res = await fetch(`${getApiBaseUrl()}/api/fiscal/orders-audit/csv?${qs.toString()}`, {
    headers,
    credentials: "include",
  });
  if (!res.ok) {
    throw new Error("No se pudo descargar el CSV del auditor PEPS y comisiones.");
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "auditoria_peps_comisiones_ordenes.csv";
  a.click();
  URL.revokeObjectURL(url);
}

export async function getIslrProjection(params: {
  net_profit_ves: number;
  taxpayer_type?: "NATURAL" | "JURIDICA";
  ut_value_ves?: number;
  extra_deductions_ves?: number;
  prior_loss_ves?: number;
  dependents_count?: number;
  retentions_ves?: number;
  missing_cost_basis_qty?: number;
  bank_reconciled?: boolean;
  period_days?: number;
}): Promise<IslrProjection> {
  const qs = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null) qs.set(k, String(v));
  });
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  const res = await fetch(`${getApiBaseUrl()}/api/accounting/islr-projection?${qs.toString()}`, {
    headers,
    credentials: "include",
  });
  if (!res.ok) {
    throw new Error("Error calculando proyección de ISLR.");
  }
  return res.json();
}

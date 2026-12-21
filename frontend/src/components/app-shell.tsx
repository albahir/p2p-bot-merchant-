"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  logout,
  pauseBot,
  prefetchRouteData,
  resumeBot,
} from "@/lib/api";
import { useTheme } from "@/lib/theme-context";
import { useTelemetry } from "@/lib/telemetry-context";
import {
  type AppNotificationItem,
  NOTIFY_EVENT,
  clearAppNotifications,
  loadNotifications,
  markAllNotificationsClassified,
  markNotificationClassified,
} from "@/lib/notifications";

interface NavItem {
  href: string;
  label: string;
  shortLabel: string;
  icon: string;
  requiresTrader?: boolean;
}

const NAV_ITEMS: NavItem[] = [
  {
    href: "/",
    label: "Matriz",
    shortLabel: "Matriz",
    icon: "grid_view",
  },
  {
    href: "/calculator",
    label: "Calculadora",
    shortLabel: "Calculadora",
    icon: "calculate",
  },
  {
    href: "/market",
    label: "Velas P2P",
    shortLabel: "Velas",
    icon: "candlestick_chart",
  },
  {
    href: "/orders",
    label: "Órdenes",
    shortLabel: "Órdenes",
    icon: "receipt_long",
    requiresTrader: true,
  },
  {
    href: "/accounting",
    label: "Contabilidad",
    shortLabel: "Contabilidad",
    icon: "menu_book",
    requiresTrader: true,
  },
  {
    href: "/sheets",
    label: "Google Sheets",
    shortLabel: "Sheets",
    icon: "sync_alt",
    requiresTrader: true,
  },
  {
    href: "/settings",
    label: "Configuración",
    shortLabel: "Ajustes",
    icon: "tune",
    requiresTrader: true,
  },
];

interface AppShellProps {
  children: React.ReactNode;
  title?: string;
  subtitle?: string;
  badge?: string;
  actions?: React.ReactNode;
}

export function AppShell({ children, title, subtitle, badge, actions }: AppShellProps) {
  const pathname = usePathname();
  const { theme, setTheme } = useTheme();
  const { user, bcv, botStatus, binanceStatus, wsConnected, refreshTelemetry } = useTelemetry();

  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [togglingBot, setTogglingBot] = useState(false);
  const [notifications, setNotifications] = useState<AppNotificationItem[]>([]);
  const [notifOpen, setNotifOpen] = useState(false);
  const [notifTab, setNotifTab] = useState<"pending" | "classified">("pending");
  const [activeToasts, setActiveToasts] = useState<AppNotificationItem[]>([]);
  const toastTimersRef = useRef<Map<string, number>>(new Map());
  const notifDropdownRef = useRef<HTMLDivElement | null>(null);
  const collapseBtnRef = useRef<HTMLButtonElement | null>(null);
  const expandBtnRef = useRef<HTMLButtonElement | null>(null);

  const scheduleToastDismiss = (id: string, delayMs = 7500) => {
    const existing = toastTimersRef.current.get(id);
    if (existing !== undefined) {
      window.clearTimeout(existing);
    }
    const timerId = window.setTimeout(() => {
      toastTimersRef.current.delete(id);
      setActiveToasts((prev) => prev.filter((t) => t.id !== id));
    }, delayMs);
    toastTimersRef.current.set(id, timerId);
  };

  const pauseToastDismiss = (id: string) => {
    const existing = toastTimersRef.current.get(id);
    if (existing !== undefined) {
      window.clearTimeout(existing);
      toastTimersRef.current.delete(id);
    }
  };

  useEffect(() => {
    setNotifications(loadNotifications());
    const timersMap = toastTimersRef.current;
    const onNotify = (ev: Event) => {
      const custom = ev as CustomEvent<{
        item?: AppNotificationItem;
        items?: AppNotificationItem[];
        showToast?: boolean;
      }>;
      if (Array.isArray(custom.detail?.items)) {
        setNotifications(custom.detail.items);
      } else {
        setNotifications(loadNotifications());
      }
      if (custom.detail?.showToast && custom.detail?.item) {
        const toastItem = custom.detail.item;
        setActiveToasts((prev) => [toastItem, ...prev.filter((t) => t.id !== toastItem.id)].slice(0, 3));
        scheduleToastDismiss(toastItem.id, 7500);
      }
    };
    window.addEventListener(NOTIFY_EVENT, onNotify as EventListener);
    return () => {
      window.removeEventListener(NOTIFY_EVENT, onNotify as EventListener);
      timersMap.forEach((tid) => window.clearTimeout(tid));
      timersMap.clear();
    };
  }, []);

  useEffect(() => {
    if (!notifOpen) return;
    const onDocClick = (ev: MouseEvent) => {
      if (notifDropdownRef.current && !notifDropdownRef.current.contains(ev.target as Node)) {
        setNotifOpen(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, [notifOpen]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const key = `p2p_scroll_restore_${window.location.pathname}`;
    const saved = sessionStorage.getItem(key);
    if (saved) {
      const y = Number(saved);
      if (!Number.isNaN(y) && y > 0) {
        requestAnimationFrame(() => window.scrollTo({ top: y, behavior: "instant" as ScrollBehavior }));
      }
    }
    const onScroll = () => {
      sessionStorage.setItem(key, String(window.scrollY));
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  useEffect(() => {
    try {
      if (localStorage.getItem("p2p_sidebar_collapsed") === "1") {
        setSidebarCollapsed(true);
      }
    } catch {
      // Ignorar si localStorage no está disponible
    }
  }, []);

  function setDesktopSidebarCollapsed(next: boolean, fromKeyboard = false) {
    setSidebarCollapsed(next);
    try {
      localStorage.setItem("p2p_sidebar_collapsed", next ? "1" : "0");
    } catch {
      // Ignorar si localStorage no está disponible
    }
    if (fromKeyboard && typeof window !== "undefined") {
      window.requestAnimationFrame(() => {
        if (next) {
          expandBtnRef.current?.focus();
        } else {
          collapseBtnRef.current?.focus();
        }
      });
    }
  }

  useEffect(() => {
    if (
      typeof window !== "undefined" &&
      user?.needs_profile_completion &&
      pathname !== "/complete-profile" &&
      pathname !== "/login" &&
      pathname !== "/register"
    ) {
      window.location.replace("/complete-profile");
    }
  }, [user, pathname]);

  async function handleToggleBot() {
    if (!user || user.role !== "ADMIN" || togglingBot) return;
    setTogglingBot(true);
    try {
      if (botStatus?.is_paused) {
        await resumeBot();
      } else {
        await pauseBot();
      }
      await refreshTelemetry(true);
    } catch {
      // Ignorar error visualmente, mantenido fail-closed
    } finally {
      setTogglingBot(false);
    }
  }

  const usedWeight = binanceStatus?.used_weight ?? 0;
  const maxWeight = binanceStatus?.max_weight ?? 6000;
  const weightColor =
    usedWeight >= 5000
      ? "text-error border-error/40 bg-error/10"
      : usedWeight >= 3500
      ? "text-primary border-primary-container/40 bg-primary-container/10"
      : "text-slate-300 border-[#1e2430] bg-surface-container";

  const isPaused = botStatus?.is_paused ?? false;

  const roleBadgeStyle =
    user?.role === "ADMIN"
      ? "bg-primary-container/10 text-primary border-primary-container/25"
      : user?.role === "TRADER"
      ? "bg-surface-container-high text-slate-300 border-[#283140]"
      : "bg-slate-800 text-slate-400 border-slate-700";

  const roleLabel =
    user?.role === "ADMIN"
      ? "ADMINISTRADOR"
      : user?.role === "TRADER"
      ? "COMERCIANTE"
      : "INVITADO";

  return (
    <div
      className={`min-h-screen min-h-dvh max-w-full overflow-x-clip bg-background text-on-surface flex flex-col lg:flex-row ${
        isPaused ? "border-t-4 border-error" : ""
      }`}
    >
      {/* Overlay móvil */}
      {mobileMenuOpen && (
        <div
          className="fixed inset-0 z-40 bg-black/70 backdrop-blur-xs lg:hidden"
          onClick={() => setMobileMenuOpen(false)}
        />
      )}

      {/* Sidebar Institucional */}
      <aside
        id="primary-navigation-drawer"
        aria-label="Navegación principal"
        className={`fixed inset-y-0 left-0 z-50 w-64 h-dvh max-h-dvh bg-surface border-r border-[#1e2430] flex flex-col overflow-hidden transition-[transform,width] duration-200 motion-reduce:transition-none lg:translate-x-0 ${
          sidebarCollapsed ? "lg:w-[72px]" : "lg:w-64"
        } ${
          mobileMenuOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div className="flex-1 min-h-0 overflow-y-auto overscroll-y-contain touch-pan-y">
          {/* Identidad de Marca */}
          <div
            className={`h-16 flex items-center border-b border-[#1e2430] ${
              sidebarCollapsed ? "px-5 justify-between lg:px-0 lg:justify-center" : "px-5 justify-between"
            }`}
          >
            <Link
              href="/"
              onClick={() => setMobileMenuOpen(false)}
              title={sidebarCollapsed ? "Comerciante P2P — Matriz" : undefined}
              className="flex items-center gap-3 group min-w-0"
            >
              <div className="w-9 h-9 rounded-lg bg-primary-container/15 border border-primary-container/30 flex items-center justify-center text-primary-container group-hover:bg-primary-container/25 transition-colors shrink-0">
                <span className="material-symbols-outlined text-[20px]" aria-hidden="true">bolt</span>
              </div>
              <div className={sidebarCollapsed ? "lg:sr-only" : ""}>
                <div className="text-sm font-bold tracking-tight text-white leading-none">
                  Comerciante P2P
                </div>
              </div>
            </Link>
            {!sidebarCollapsed && (
              <button
                ref={collapseBtnRef}
                type="button"
                onClick={(e) => setDesktopSidebarCollapsed(true, e.detail === 0)}
                className="hidden lg:inline-flex items-center justify-center p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-surface-container focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-container transition-colors shrink-0"
                aria-label="Retraer menú lateral"
                aria-expanded={true}
                aria-controls="primary-navigation-drawer"
                title="Retraer menú"
              >
                <span className="material-symbols-outlined text-[18px]" aria-hidden="true">
                  left_panel_close
                </span>
              </button>
            )}
            <button
              type="button"
              onClick={() => setMobileMenuOpen(false)}
              className="lg:hidden text-slate-400 hover:text-white p-1"
              aria-label="Cerrar menú"
            >
              <span className="material-symbols-outlined text-[20px]" aria-hidden="true">close</span>
            </button>
          </div>

          {/* Menú Operativo de 7 Módulos */}
          <div className="px-3 py-2.5 sm:py-3.5">
            <div
              className={`px-3 mb-1.5 text-[10px] font-mono uppercase tracking-widest text-slate-500 ${
                sidebarCollapsed ? "lg:hidden" : ""
              }`}
            >
              Menú
            </div>
            <nav className="space-y-0.5 sm:space-y-1">
              {NAV_ITEMS.map((item) => {
                const isActive =
                  item.href === "/"
                    ? pathname === "/"
                    : pathname === item.href || pathname?.startsWith(`${item.href}/`);
                const isRestricted =
                  item.requiresTrader && (!user || user.role === "INVITADO");

                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    prefetch={true}
                    onMouseEnter={() => prefetchRouteData(item.href)}
                    onFocus={() => prefetchRouteData(item.href)}
                    aria-current={isActive ? "page" : undefined}
                    onClick={() => setMobileMenuOpen(false)}
                    title={
                      sidebarCollapsed
                        ? isRestricted
                          ? `${item.label} (requiere rol comerciante)`
                          : item.label
                        : undefined
                    }
                    className={`flex items-center justify-between px-3 py-2 rounded-lg text-xs transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-container ${
                      sidebarCollapsed ? "lg:px-0 lg:justify-center" : ""
                    } ${
                      isActive
                        ? "bg-primary-container/12 text-primary font-semibold border-r-2 border-primary-container"
                        : "text-slate-400 hover:text-white hover:bg-surface-container-low font-medium"
                    }`}
                  >
                    <div className={`flex items-center gap-3 min-w-0 ${sidebarCollapsed ? "lg:gap-0 lg:justify-center" : ""}`}>
                      <span
                        aria-hidden="true"
                        className={`material-symbols-outlined text-[18px] ${
                          isActive ? "text-primary-container" : "text-slate-500"
                        }`}
                      >
                        {item.icon}
                      </span>
                      <span className={sidebarCollapsed ? "truncate lg:sr-only" : "truncate"}>
                        {item.label}
                      </span>
                    </div>
                    {isRestricted && (
                      <span
                        className={`material-symbols-outlined text-[14px] text-slate-600 ${
                          sidebarCollapsed ? "lg:hidden" : ""
                        }`}
                        title="Requiere rol comerciante"
                        aria-hidden={sidebarCollapsed ? true : undefined}
                      >
                        lock
                      </span>
                    )}
                  </Link>
                );
              })}
            </nav>
          </div>
        </div>

        {/* Pie del Sidebar: Seguridad + Operador RBAC */}
        <div className={`shrink-0 p-2.5 sm:p-3 border-t border-[#1e2430] space-y-2 ${sidebarCollapsed ? "lg:px-2" : ""}`}>
          <div
            title={wsConnected ? "En vivo" : "Sin conexión — actualización periódica"}
            className={`px-3 py-2 rounded-lg bg-surface-container-low border border-[#1e2430] flex items-center justify-between ${
              sidebarCollapsed ? "lg:px-0 lg:justify-center" : ""
            }`}
          >
            <div className={`flex items-center gap-2 ${sidebarCollapsed ? "lg:hidden" : ""}`}>
              <span className="material-symbols-outlined text-[15px] text-tertiary" aria-hidden="true">
                verified_user
              </span>
              <span className="text-[10px] font-mono text-slate-300">
                {wsConnected ? "En vivo" : "Sin conexión"}
              </span>
            </div>
            <span className={sidebarCollapsed ? "hidden lg:sr-only" : "hidden"}>
              {wsConnected ? "Estado: En vivo" : "Estado: Sin conexión"}
            </span>
            <span
              aria-hidden="true"
              className={`w-2 h-2 rounded-full ${
                wsConnected ? "bg-tertiary animate-pulse motion-reduce:animate-none" : "bg-primary-container"
              }`}
            />
          </div>

          {user ? (
            <div
              className={`p-2.5 rounded-lg bg-surface-container border border-[#1e2430] flex items-center justify-between gap-2 ${
                sidebarCollapsed ? "lg:p-2 lg:flex-col lg:items-center lg:gap-2" : ""
              }`}
            >
              <div className="flex items-center gap-2.5 min-w-0">
                <div
                  title={`${user.username} (${roleLabel})`}
                  className="w-8 h-8 rounded-lg bg-primary-container/20 border border-primary-container/30 flex items-center justify-center font-mono text-xs font-bold text-primary shrink-0"
                >
                  {user.username.slice(0, 2).toUpperCase()}
                </div>
                <div className={`min-w-0 ${sidebarCollapsed ? "lg:hidden" : ""}`}>
                  <div className="text-xs font-semibold text-white truncate">
                    {user.username}
                  </div>
                  <span
                    className={`inline-block mt-0.5 px-1.5 py-0.2 text-[9px] font-mono font-bold uppercase rounded border ${roleBadgeStyle}`}
                  >
                    {roleLabel}
                  </span>
                </div>
              </div>
              <button
                type="button"
                onClick={logout}
                className="p-1.5 rounded-md text-slate-400 hover:text-error hover:bg-error/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-error/60 transition-colors shrink-0"
                title="Cerrar sesión"
                aria-label="Cerrar sesión"
              >
                <span className="material-symbols-outlined text-[18px]" aria-hidden="true">logout</span>
              </button>
            </div>
          ) : (
            <div className={`grid grid-cols-2 gap-2 ${sidebarCollapsed ? "lg:grid-cols-1 lg:gap-1.5" : ""}`}>
              <Link
                href="/login"
                title="Ingresar"
                className="px-3 py-2 lg:px-2 rounded-lg bg-primary-container text-on-primary font-semibold text-xs flex items-center justify-center hover:brightness-110 transition-[filter] duration-150"
              >
                <span
                  className={`material-symbols-outlined text-[16px] ${
                    sidebarCollapsed ? "hidden lg:inline-block" : "hidden"
                  }`}
                  aria-hidden="true"
                >
                  login
                </span>
                <span className={sidebarCollapsed ? "lg:sr-only" : ""}>Ingresar</span>
              </Link>
              <Link
                href="/register"
                title="Registro"
                className="px-3 py-2 lg:px-2 rounded-lg bg-surface-container border border-[#1e2430] text-slate-300 font-medium text-xs flex items-center justify-center hover:text-white hover:border-slate-600 transition-colors duration-150"
              >
                <span
                  className={`material-symbols-outlined text-[16px] ${
                    sidebarCollapsed ? "hidden lg:inline-block" : "hidden"
                  }`}
                  aria-hidden="true"
                >
                  person_add
                </span>
                <span className={sidebarCollapsed ? "lg:sr-only" : ""}>Registro</span>
              </Link>
            </div>
          )}
        </div>
      </aside>

      {/* Contenedor Principal */}
      <div
        className={`flex-1 flex flex-col min-w-0 transition-[padding-left] duration-200 motion-reduce:transition-none ${
          sidebarCollapsed ? "lg:pl-[72px]" : "lg:pl-64"
        }`}
      >
        {/* Indicador Global Constante de Parada de Seguridad en todas las pestañas */}
        {isPaused && (
          <div
            role="alert"
            aria-live="assertive"
            className="sticky top-0 z-40 w-full bg-[#3a161b] border-b border-error px-4 lg:px-6 py-2 flex items-center justify-between gap-3 text-xs text-rose-200"
          >
            <div className="flex items-center gap-2 font-mono font-bold">
              <span className="material-symbols-outlined text-[18px] animate-pulse">
                warning
              </span>
              <span>
                Sistema en pausa
              </span>
            </div>
            {user?.role === "ADMIN" && (
              <button
                type="button"
                onClick={handleToggleBot}
                disabled={togglingBot}
                className="px-2.5 py-1 rounded bg-error text-white font-mono text-[11px] font-bold hover:brightness-110 transition-[filter] duration-150 shrink-0 cursor-pointer"
              >
                Reanudar
              </button>
            )}
          </div>
        )}

        {/* Topbar de Telemetría en Tiempo Real */}
        <header
          className={`sticky ${
            isPaused ? "top-9" : "top-0"
          } z-30 h-16 bg-surface border-b border-[#2b3648] px-3 sm:px-4 lg:px-6 flex items-center justify-between gap-2 sm:gap-3 landscape-compact-header`}
        >
          <div className="flex-1 flex items-center gap-2 sm:gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              aria-expanded={mobileMenuOpen}
              aria-controls="primary-navigation-drawer"
              className="lg:hidden p-1.5 rounded-lg bg-surface-container border border-[#1e2430] text-slate-300 hover:text-white shrink-0"
              aria-label="Abrir navegación"
            >
              <span className="material-symbols-outlined text-[20px]" aria-hidden="true">menu</span>
            </button>
            {sidebarCollapsed && (
              <button
                ref={expandBtnRef}
                type="button"
                onClick={(e) => setDesktopSidebarCollapsed(false, e.detail === 0)}
                aria-expanded={false}
                aria-controls="primary-navigation-drawer"
                aria-label="Expandir menú lateral"
                title="Expandir menú"
                className="hidden lg:inline-flex items-center justify-center p-1.5 rounded-lg bg-surface-container border border-[#1e2430] text-slate-300 hover:text-white hover:border-slate-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-container transition-colors shrink-0"
              >
                <span className="material-symbols-outlined text-[20px]" aria-hidden="true">
                  left_panel_open
                </span>
              </button>
            )}

            {/* Telemetría BCV, USDT/VES y Weight */}
            <div className="flex-1 min-w-0 flex items-center gap-1.5 sm:gap-2 overflow-x-auto overscroll-x-contain touch-pan-x no-scrollbar py-1">
              <div className="px-2 sm:px-2.5 py-1 rounded-md bg-surface-container border border-[#1e2430] flex items-center gap-1 sm:gap-1.5 shrink-0">
                <span className="text-[10px] font-mono uppercase text-slate-400">BCV</span>
                <span className="text-[11px] sm:text-xs font-mono font-semibold text-slate-100 tabular-nums">
                  {bcv?.usd ? `Bs. ${bcv.usd.toFixed(2)}` : "Bs. --"}
                </span>
              </div>

              <div className="px-2 sm:px-2.5 py-1 rounded-md bg-surface-container border border-[#1e2430] flex items-center gap-1 sm:gap-1.5 shrink-0">
                <span className="text-[10px] font-mono uppercase text-slate-400">
                  <span className="sm:hidden">P2P</span>
                  <span className="hidden sm:inline">USDT/VES</span>
                </span>
                <span className="text-[11px] sm:text-xs font-mono font-semibold text-slate-100 tabular-nums">
                  {bcv?.p2p_usdt_ref ? `Bs. ${bcv.p2p_usdt_ref.toFixed(2)}` : "Bs. --"}
                </span>
                {typeof bcv?.brecha_pct === "number" && (
                  <span className="text-[10px] font-mono text-slate-400 hidden sm:inline tabular-nums">
                    ({bcv.brecha_pct >= 0 ? "+" : ""}
                    {bcv.brecha_pct.toFixed(1)}%)
                  </span>
                )}
              </div>

              {usedWeight >= 3500 && (
                <div
                  className={`hidden md:flex px-2.5 py-1 rounded-md border items-center gap-1.5 shrink-0 ${weightColor}`}
                  title="Cuota API (pausa > 5.000)"
                >
                  <span className="material-symbols-outlined text-[14px]">speed</span>
                  <span className="text-[11px] font-mono tabular-nums">
                    API {usedWeight}/{maxWeight}
                  </span>
                </div>
              )}
            </div>
          </div>

          {/* Controles Derechos: Campana Notificaciones + Estado del Motor + Tema [OSCURO | ATENUADO] */}
          <div className="flex items-center gap-1.5 sm:gap-2.5 shrink-0">
            <div ref={notifDropdownRef} className="relative">
              <button
                type="button"
                onClick={() => setNotifOpen((prev) => !prev)}
                aria-label="Notificaciones"
                aria-expanded={notifOpen}
                title="Notificaciones pendientes y clasificadas"
                className="relative p-1.5 rounded-md bg-surface-container border border-[#1e2430] hover:border-slate-600 text-slate-200 flex items-center justify-center transition-colors cursor-pointer"
              >
                <span className="material-symbols-outlined text-[16px]" aria-hidden="true">
                  notifications
                </span>
                {notifications.filter((n) => n.status === "pending").length > 0 && (
                  <span className="absolute -top-1.5 -right-1.5 min-w-[16px] h-4 px-1 rounded-full bg-amber-500 text-slate-950 text-[9px] font-bold flex items-center justify-center tabular-nums shadow">
                    {notifications.filter((n) => n.status === "pending").length}
                  </span>
                )}
              </button>

              {notifOpen && (
                <div className="fixed sm:absolute right-2 sm:right-0 top-16 sm:top-full sm:mt-2 w-[min(460px,calc(100vw-1rem))] sm:w-[460px] rounded-xl bg-[#0f1520] border border-[#2d384c] shadow-2xl z-50 overflow-hidden">
                  <div className="px-4 py-3 border-b border-[#1e2430] flex items-center justify-between gap-2 bg-[#121927]">
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => setNotifTab("pending")}
                        className={`px-2.5 py-1 rounded-md text-xs font-semibold cursor-pointer ${
                          notifTab === "pending"
                            ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                            : "text-slate-400 hover:text-white"
                        }`}
                      >
                        Pendientes ({notifications.filter((n) => n.status === "pending").length})
                      </button>
                      <button
                        type="button"
                        onClick={() => setNotifTab("classified")}
                        className={`px-2.5 py-1 rounded-md text-xs font-semibold cursor-pointer ${
                          notifTab === "classified"
                            ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40"
                            : "text-slate-400 hover:text-white"
                        }`}
                      >
                        Clasificadas ({notifications.filter((n) => n.status === "classified").length})
                      </button>
                    </div>
                    <div className="flex items-center gap-2.5 text-xs">
                      {notifications.some((n) => n.status === "pending") && (
                        <button
                          type="button"
                          onClick={() => setNotifications(markAllNotificationsClassified())}
                          className="text-sky-400 hover:underline font-medium cursor-pointer"
                        >
                          Marcar leídas
                        </button>
                      )}
                      {notifications.length > 0 && (
                        <button
                          type="button"
                          onClick={() => setNotifications(clearAppNotifications())}
                          className="text-slate-400 hover:text-white cursor-pointer"
                        >
                          Limpiar
                        </button>
                      )}
                    </div>
                  </div>
                  <div className="max-h-[min(74vh,560px)] overflow-y-auto divide-y divide-[#1e2430]">
                    {notifications.filter((n) => n.status === notifTab).length === 0 ? (
                      <div className="px-4 py-8 text-center text-xs text-slate-400">
                        Sin notificaciones {notifTab === "pending" ? "pendientes" : "clasificadas"}.
                      </div>
                    ) : (
                      notifications
                        .filter((n) => n.status === notifTab)
                        .map((item) => {
                          const toneBadge =
                            item.tone === "error"
                              ? "bg-rose-500/20 text-rose-300 border-rose-500/40"
                              : item.tone === "warning"
                              ? "bg-amber-500/20 text-amber-200 border-amber-500/40"
                              : item.tone === "success"
                              ? "bg-emerald-500/20 text-emerald-300 border-emerald-500/40"
                              : "bg-sky-500/20 text-sky-300 border-sky-500/40";
                          const detailBorder =
                            item.tone === "error"
                              ? "border-rose-400/50"
                              : item.tone === "warning"
                              ? "border-amber-400/50"
                              : item.tone === "success"
                              ? "border-emerald-400/50"
                              : "border-sky-400/50";
                          return (
                            <div key={item.id} className="px-4 py-3.5 hover:bg-white/[0.03] space-y-2">
                              <div className="flex items-start justify-between gap-2">
                                <div className="text-[13px] font-bold text-white leading-snug">
                                  {item.title}
                                </div>
                                <span className={`px-1.5 py-0.5 rounded border text-[10px] font-mono font-semibold uppercase shrink-0 ${toneBadge}`}>
                                  {item.tone === "error" ? "Crítico" : item.tone === "warning" ? "Aviso" : item.tone === "success" ? "Listo" : "Info"}
                                </span>
                              </div>
                              <p className="text-xs text-slate-200 leading-relaxed">{item.message}</p>
                              {item.details && item.details.length > 0 && (
                                <ul className={`space-y-1.5 text-[11.5px] font-mono text-slate-200 bg-[#0a0f17] rounded-lg px-3 py-2 border-l-2 ${detailBorder}`}>
                                  {item.details.slice(0, 6).map((d, dIdx) => (
                                    <li key={dIdx} className="leading-relaxed break-words">{d}</li>
                                  ))}
                                </ul>
                              )}
                              <div className="flex items-center gap-2.5 pt-1">
                                {item.href && (
                                  <Link
                                    href={item.href}
                                    onClick={() => {
                                      setNotifications(markNotificationClassified(item.id));
                                      setNotifOpen(false);
                                    }}
                                    className="px-2.5 py-1 rounded-md bg-primary-container/15 border border-primary-container/40 text-xs font-semibold text-primary hover:bg-primary-container/25"
                                  >
                                    Abrir
                                  </Link>
                                )}
                                {item.status === "pending" && (
                                  <button
                                    type="button"
                                    onClick={() => setNotifications(markNotificationClassified(item.id))}
                                    className="px-2.5 py-1 rounded-md border border-[#2a3345] text-xs font-medium text-slate-300 hover:text-white hover:border-slate-500 cursor-pointer"
                                  >
                                    Clasificar / Leída
                                  </button>
                                )}
                              </div>
                            </div>
                          );
                        })
                    )}
                  </div>
                </div>
              )}
            </div>
            <button
              type="button"
              onClick={handleToggleBot}
              disabled={user?.role !== "ADMIN" || togglingBot}
              title={
                user?.role === "ADMIN"
                  ? isPaused
                    ? "Reanudar motor"
                    : "Pausar motor"
                  : "Estado del motor"
              }
              className={`px-2 sm:px-2.5 py-1 rounded-md border text-[11px] font-mono font-medium flex items-center gap-1.5 transition-colors ${
                isPaused
                  ? "bg-error/15 border-error/40 text-error"
                  : "bg-surface-container border-[#1e2430] text-slate-200"
              } ${user?.role === "ADMIN" ? "cursor-pointer hover:border-slate-600" : "cursor-default"}`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${
                  isPaused ? "bg-error" : "bg-tertiary"
                }`}
              />
              <span className="hidden sm:inline">
                {isPaused ? "PAUSADO" : "ACTIVO"}
              </span>
            </button>

            {/* Conmutador compacto en móvil + completo en escritorio */}
            <button
              type="button"
              onClick={() => setTheme(theme === "dark" ? "dim" : "dark")}
              aria-label={`Cambiar tema (actual: ${theme === "dark" ? "Oscuro" : "Atenuado"})`}
              className="sm:hidden px-2 py-1 rounded-md bg-surface-container-low border border-[#1e2430] flex items-center gap-1 text-[10px] font-mono font-semibold text-slate-200"
            >
              <span className="material-symbols-outlined text-[14px]">
                {theme === "dark" ? "dark_mode" : "contrast"}
              </span>
              <span>{theme === "dark" ? "OSC" : "ATN"}</span>
            </button>

            <div className="hidden sm:flex p-0.5 rounded-lg bg-surface-container-low border border-[#1e2430] items-center text-[10px] font-mono">
              <button
                type="button"
                onClick={() => setTheme("dark")}
                className={`px-2 py-1 rounded-md transition-colors ${
                  theme === "dark"
                    ? "bg-surface-container-high text-white font-semibold"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                OSCURO
              </button>
              <button
                type="button"
                onClick={() => setTheme("dim")}
                className={`px-2 py-1 rounded-md transition-colors ${
                  theme === "dim"
                    ? "bg-surface-container-high text-white font-semibold"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                ATENUADO
              </button>
            </div>
          </div>
        </header>

        {/* Encabezado Contextual Opcional de la Vista */}
        {(title || actions) && (
          <div className="px-4 lg:px-6 pt-5 pb-2 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
            <div>
              <div className="flex items-center gap-2.5 flex-wrap">
                {title && (
                  <h1 className="text-lg lg:text-xl font-bold tracking-tight text-white">
                    {title}
                  </h1>
                )}
                {badge && (
                  <span className="px-2 py-0.5 rounded text-[10px] font-mono font-semibold uppercase tracking-wider bg-primary-container/15 text-primary border border-primary-container/30">
                    {badge}
                  </span>
                )}
              </div>
              {subtitle && <p className="text-xs text-slate-400 mt-0.5">{subtitle}</p>}
            </div>
            {actions && <div className="w-full sm:w-auto flex items-center gap-2 flex-wrap">{actions}</div>}
          </div>
        )}

        {/* Área de Contenido Denso */}
        <main className="flex-1 min-w-0 px-4 lg:px-6 py-4 pb-24 lg:pb-8 landscape-compact-main">{children}</main>

        <footer className="hidden lg:flex items-center justify-between px-6 py-3 border-t border-[#1e2430]/70 text-[11px] text-slate-500">
          <span>Comerciante P2P</span>
          <div className="flex items-center gap-4">
            <Link href="/privacy" className="hover:text-slate-300 transition-colors">
              Política de Privacidad
            </Link>
            <Link href="/terms" className="hover:text-slate-300 transition-colors">
              Condiciones del Servicio
            </Link>
          </div>
        </footer>

        {/* Barra Táctica Móvil Simplificada (Calculadora + Confirmación de Fondos + Matriz + Menú) */}
        <nav
          aria-label="Navegación rápida móvil"
          className="lg:hidden fixed bottom-0 inset-x-0 z-30 h-16 bg-surface border-t border-[#2b3648] grid grid-cols-4 px-2 landscape-hide-nav"
        >
          <Link
            href="/calculator"
            aria-current={pathname?.startsWith("/calculator") ? "page" : undefined}
            className={`flex flex-col items-center justify-center gap-0.5 text-[10px] font-semibold transition-colors ${
              pathname?.startsWith("/calculator")
                ? "text-primary"
                : "text-slate-300 hover:text-white"
            }`}
          >
            <span className="material-symbols-outlined text-[20px]">calculate</span>
            <span className="truncate">Calculadora</span>
          </Link>
          <Link
            href="/accounting"
            aria-current={pathname?.startsWith("/accounting") ? "page" : undefined}
            className={`flex flex-col items-center justify-center gap-0.5 text-[10px] font-semibold transition-colors ${
              pathname?.startsWith("/accounting")
                ? "text-tertiary"
                : "text-slate-300 hover:text-white"
            }`}
          >
            <span className="material-symbols-outlined text-[20px]">menu_book</span>
            <span className="truncate">Contabilidad</span>
          </Link>
          <Link
            href="/"
            aria-current={pathname === "/" ? "page" : undefined}
            className={`flex flex-col items-center justify-center gap-0.5 text-[10px] font-semibold transition-colors ${
              pathname === "/" ? "text-primary" : "text-slate-300 hover:text-white"
            }`}
          >
            <span className="material-symbols-outlined text-[20px]">grid_view</span>
            <span className="truncate">Matriz</span>
          </Link>
          <button
            type="button"
            onClick={() => setMobileMenuOpen(true)}
            aria-expanded={mobileMenuOpen}
            aria-controls="primary-navigation-drawer"
            className="flex flex-col items-center justify-center gap-0.5 text-[10px] font-semibold text-slate-300 hover:text-white"
          >
            <span className="material-symbols-outlined text-[20px]">apps</span>
            <span className="truncate">Menú</span>
          </button>
        </nav>
      </div>

      {activeToasts.length > 0 && (
        <div
          aria-live="polite"
          className="fixed bottom-20 lg:bottom-5 right-4 z-[95] flex flex-col gap-2.5 w-[min(460px,calc(100vw-1.5rem))] pointer-events-none"
        >
          {activeToasts.map((toast) => {
            const borderTone =
              toast.tone === "success"
                ? "border-emerald-500/50"
                : toast.tone === "warning"
                ? "border-amber-500/50"
                : toast.tone === "error"
                ? "border-rose-500/50"
                : "border-sky-500/50";
            const iconTone =
              toast.tone === "success"
                ? "text-emerald-400"
                : toast.tone === "warning"
                ? "text-amber-400"
                : toast.tone === "error"
                ? "text-rose-400"
                : "text-sky-400";
            const detailBorderTone =
              toast.tone === "success"
                ? "border-emerald-400/50"
                : toast.tone === "warning"
                ? "border-amber-400/50"
                : toast.tone === "error"
                ? "border-rose-400/50"
                : "border-sky-400/50";
            const iconName =
              toast.tone === "success"
                ? "check_circle"
                : toast.tone === "warning"
                ? "notifications_active"
                : toast.tone === "error"
                ? "error"
                : "info";

            return (
              <div
                key={toast.id}
                onMouseEnter={() => pauseToastDismiss(toast.id)}
                onMouseLeave={() => scheduleToastDismiss(toast.id, 4500)}
                onFocus={() => pauseToastDismiss(toast.id)}
                onBlur={() => scheduleToastDismiss(toast.id, 4500)}
                className={`pointer-events-auto rounded-xl bg-[#101724]/95 backdrop-blur-md border ${borderTone} shadow-2xl px-4 py-3.5 flex items-start gap-3 animate-panel-enter`}
              >
                <span className={`material-symbols-outlined text-[22px] mt-0.5 shrink-0 ${iconTone}`} aria-hidden="true">
                  {iconName}
                </span>
                <div className="flex-1 min-w-0 space-y-1.5">
                  <div className="text-sm font-bold text-white leading-snug">{toast.title}</div>
                  <p className="text-xs text-slate-200 leading-relaxed">{toast.message}</p>
                  {toast.details && toast.details.length > 0 && (
                    <ul className={`space-y-1 text-[11.5px] font-mono text-slate-200 bg-[#0a0f17]/90 rounded-lg px-3 py-2 border-l-2 ${detailBorderTone}`}>
                      {toast.details.slice(0, 5).map((d, dIdx) => (
                        <li key={dIdx} className="leading-relaxed break-words">{d}</li>
                      ))}
                    </ul>
                  )}
                  <div className="flex items-center gap-2.5 pt-1">
                    {toast.href && (
                      <Link
                        href={toast.href}
                        onClick={() => {
                          pauseToastDismiss(toast.id);
                          setNotifications(markNotificationClassified(toast.id));
                          setActiveToasts((prev) => prev.filter((t) => t.id !== toast.id));
                        }}
                        className="px-2.5 py-1 rounded-md bg-primary-container/15 border border-primary-container/40 text-xs font-semibold text-primary hover:bg-primary-container/25"
                      >
                        Abrir
                      </Link>
                    )}
                    <button
                      type="button"
                      onClick={() => {
                        pauseToastDismiss(toast.id);
                        setNotifications(markNotificationClassified(toast.id));
                        setActiveToasts((prev) => prev.filter((t) => t.id !== toast.id));
                      }}
                      className="px-2.5 py-1 rounded-md border border-[#2a3345] text-xs font-medium text-slate-300 hover:text-white hover:border-slate-500 cursor-pointer"
                    >
                      Entendido
                    </button>
                  </div>
                </div>
                <button
                  type="button"
                  aria-label="Cerrar notificación"
                  onClick={() => {
                    pauseToastDismiss(toast.id);
                    setActiveToasts((prev) => prev.filter((t) => t.id !== toast.id));
                  }}
                  className="text-slate-400 hover:text-white p-0.5 cursor-pointer shrink-0"
                >
                  <span className="material-symbols-outlined text-[17px]" aria-hidden="true">
                    close
                  </span>
                </button>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

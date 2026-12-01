"use client";

import React, { useEffect, useState } from "react";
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
  const [togglingBot, setTogglingBot] = useState(false);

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

  return (
    <div
      className={`min-h-dvh bg-background text-on-surface flex flex-col lg:flex-row ${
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
        className={`fixed inset-y-0 left-0 z-50 w-64 bg-surface border-r border-[#1e2430] flex flex-col justify-between overflow-y-auto overscroll-contain touch-pan-y transition-transform duration-200 lg:translate-x-0 ${
          mobileMenuOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div>
          {/* Identidad de Marca */}
          <div className="h-16 px-5 flex items-center justify-between border-b border-[#1e2430]">
            <Link href="/" className="flex items-center gap-3 group">
              <div className="w-9 h-9 rounded-lg bg-primary-container/15 border border-primary-container/30 flex items-center justify-center text-primary-container group-hover:bg-primary-container/25 transition-colors">
                <span className="material-symbols-outlined text-[20px]">bolt</span>
              </div>
              <div>
                <div className="text-sm font-bold tracking-tight text-white leading-none">
                  Comerciante P2P
                </div>
              </div>
            </Link>
            <button
              type="button"
              onClick={() => setMobileMenuOpen(false)}
              className="lg:hidden text-slate-400 hover:text-white p-1"
              aria-label="Cerrar menú"
            >
              <span className="material-symbols-outlined text-[20px]">close</span>
            </button>
          </div>

          {/* Menú Operativo de 6 Módulos */}
          <div className="px-3 py-4">
            <div className="px-3 mb-2 text-[10px] font-mono uppercase tracking-widest text-slate-500">
              Menú
            </div>
            <nav className="space-y-1">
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
                    className={`flex items-center justify-between px-3 py-2.5 rounded-lg text-xs transition-colors duration-150 ${
                      isActive
                        ? "bg-primary-container/12 text-primary font-semibold border-r-2 border-primary-container"
                        : "text-slate-400 hover:text-white hover:bg-surface-container-low font-medium"
                    }`}
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <span
                        className={`material-symbols-outlined text-[18px] ${
                          isActive ? "text-primary-container" : "text-slate-500"
                        }`}
                      >
                        {item.icon}
                      </span>
                      <span className="truncate">{item.label}</span>
                    </div>
                    {isRestricted && (
                      <span
                        className="material-symbols-outlined text-[14px] text-slate-600"
                        title="Requiere rol comerciante"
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
        <div className="p-3 border-t border-[#1e2430] space-y-2.5">
          <div className="px-3 py-2 rounded-lg bg-surface-container-low border border-[#1e2430] flex items-center justify-between">
            <div className="flex items-center gap-2">
              <span className="material-symbols-outlined text-[15px] text-tertiary">
                verified_user
              </span>
              <span className="text-[10px] font-mono text-slate-300">
                {wsConnected ? "En vivo" : "Sin conexión"}
              </span>
            </div>
            <span
              className={`w-2 h-2 rounded-full ${
                wsConnected ? "bg-tertiary animate-pulse" : "bg-primary-container"
              }`}
              title={wsConnected ? "En vivo" : "Actualización periódica"}
            />
          </div>

          {user ? (
            <div className="p-2.5 rounded-lg bg-surface-container border border-[#1e2430] flex items-center justify-between gap-2">
              <div className="flex items-center gap-2.5 min-w-0">
                <div className="w-8 h-8 rounded-lg bg-primary-container/20 border border-primary-container/30 flex items-center justify-center font-mono text-xs font-bold text-primary shrink-0">
                  {user.username.slice(0, 2).toUpperCase()}
                </div>
                <div className="min-w-0">
                  <div className="text-xs font-semibold text-white truncate">
                    {user.username}
                  </div>
                  <span
                    className={`inline-block mt-0.5 px-1.5 py-0.2 text-[9px] font-mono font-bold uppercase rounded border ${roleBadgeStyle}`}
                  >
                    {user.role === "ADMIN"
                      ? "ADMINISTRADOR"
                      : user.role === "TRADER"
                      ? "COMERCIANTE"
                      : "INVITADO"}
                  </span>
                </div>
              </div>
              <button
                type="button"
                onClick={logout}
                className="p-1.5 rounded-md text-slate-400 hover:text-error hover:bg-error/10 transition-colors shrink-0"
                title="Cerrar sesión"
              >
                <span className="material-symbols-outlined text-[18px]">logout</span>
              </button>
            </div>
          ) : (
            <div className="grid grid-cols-2 gap-2">
              <Link
                href="/login"
                className="px-3 py-2 rounded-lg bg-primary-container text-on-primary font-semibold text-xs text-center hover:brightness-110 transition-[filter] duration-150"
              >
                Ingresar
              </Link>
              <Link
                href="/register"
                className="px-3 py-2 rounded-lg bg-surface-container border border-[#1e2430] text-slate-300 font-medium text-xs text-center hover:text-white hover:border-slate-600 transition-colors duration-150"
              >
                Registro
              </Link>
            </div>
          )}
        </div>
      </aside>

      {/* Contenedor Principal */}
      <div className="flex-1 flex flex-col lg:pl-64 min-w-0">
        {/* Indicador Global Constante de Parada de Seguridad en todas las pestañas */}
        {isPaused && (
          <div
            role="alert"
            aria-live="assertive"
            className="sticky top-0 z-40 w-full bg-error/20 border-b border-error/50 backdrop-blur-md px-4 lg:px-6 py-2 flex items-center justify-between gap-3 text-xs text-error"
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
          } z-30 h-16 bg-surface/95 backdrop-blur-md border-b border-[#1e2430] px-3 sm:px-4 lg:px-6 flex items-center justify-between gap-2 sm:gap-3`}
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
              <span className="material-symbols-outlined text-[20px]">menu</span>
            </button>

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

          {/* Controles Derechos: Estado del Motor + Tema [OSCURO | ATENUADO] */}
          <div className="flex items-center gap-1.5 sm:gap-2.5 shrink-0">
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
        <main className="flex-1 px-4 lg:px-6 py-4 pb-24 lg:pb-8">{children}</main>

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
          className="lg:hidden fixed bottom-0 inset-x-0 z-30 h-16 bg-surface/95 backdrop-blur-md border-t border-[#1e2430] grid grid-cols-4 px-2"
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
    </div>
  );
}

"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  RecoveryMethod,
  RecoveryOptions,
  getRecoveryOptions,
  login,
  loginGoogle,
  loginTelegram,
  loginTelegramWebApp,
  recoverPassword,
  resetPassword,
  startGoogleLogin,
} from "@/lib/api";
import { useTheme } from "@/lib/theme-context";

type AuthMode = "login" | "recover_request" | "recover_reset";

export default function LoginPage() {
  const router = useRouter();
  const { theme, setTheme } = useTheme();
  const telegramWidgetRef = useRef<HTMLDivElement>(null);
  const googleHandledRef = useRef(false);

  const [mode, setMode] = useState<AuthMode>("login");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);

  // Recuperación Multi-Método (Telegram OTP / Pregunta Secreta / Llave Maestra)
  const [recoveryMethod, setRecoveryMethod] = useState<RecoveryMethod>("email_otp");
  const [showOtherMethods, setShowOtherMethods] = useState(false);
  const [recoveryOptions, setRecoveryOptions] = useState<RecoveryOptions | null>(null);
  const [rotatedRecoveryKey, setRotatedRecoveryKey] = useState<string | null>(null);
  const [resetCode, setResetCode] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmNewPassword, setConfirmNewPassword] = useState("");

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [infoMessage, setInfoMessage] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  function clearLoginFieldError(field: string) {
    setFieldErrors((prev) => {
      if (!prev[field]) return prev;
      const next = { ...prev };
      delete next[field];
      return next;
    });
  }

  function validateLoginField(field: string): string {
    let msg = "";
    if (field === "username") {
      const val = username.trim();
      if (val.length < 3) {
        msg = "Ingresa tu alias, correo electrónico o Telegram ID (mínimo 3 caracteres).";
      } else if (/\s/.test(val)) {
        msg = "El identificador no debe contener espacios.";
      }
    } else if (field === "password") {
      if (!password || password.length < 6) {
        msg = "La contraseña debe tener al menos 6 caracteres.";
      }
    } else if (field === "resetCode") {
      const val = resetCode.trim();
      if (recoveryMethod === "telegram_otp" && !/^\d{6}$/.test(val)) {
        msg = "El código OTP debe tener exactamente 6 dígitos numéricos.";
      } else if (recoveryMethod === "security_question" && val.length < 3) {
        msg = "La respuesta secreta debe tener al menos 3 caracteres.";
      } else if (recoveryMethod === "recovery_key" && val.length < 8) {
        msg = "Ingresa la Llave Maestra completa (P2P-XXXX-XXXX-XXXX).";
      }
    } else if (field === "newPassword") {
      if (newPassword.length < 8) {
        msg = "La nueva contraseña debe tener mínimo 8 caracteres.";
      }
    } else if (field === "confirmNewPassword") {
      if (!confirmNewPassword || confirmNewPassword !== newPassword) {
        msg = "Las nuevas contraseñas no coinciden.";
      }
    }

    setFieldErrors((prev) => {
      if (!msg && !prev[field]) return prev;
      const next = { ...prev };
      if (msg) next[field] = msg;
      else delete next[field];
      return next;
    });
    return msg;
  }
  const [hasTelegramMiniApp, setHasTelegramMiniApp] = useState(false);

  useEffect(() => {
    if (typeof window === "undefined") return;

    const tg = (window as any).Telegram?.WebApp;
    if (tg?.initData) {
      setHasTelegramMiniApp(true);
    }

    // Widget oficial de Telegram SSO si está configurado el username del bot
    const botUsername = process.env.NEXT_PUBLIC_TELEGRAM_BOT_USERNAME;
    if (botUsername && telegramWidgetRef.current && mode === "login") {
      (window as any).onTelegramAuth = async (tgUser: Record<string, any>) => {
        setError(null);
        setLoading(true);
        try {
          const authRes = await loginTelegram(tgUser);
          window.location.assign(authRes.user?.needs_profile_completion ? "/complete-profile" : "/");
        } catch (err: any) {
          setError(err.message || "No se pudo autenticar con Telegram.");
        } finally {
          setLoading(false);
        }
      };

      telegramWidgetRef.current.innerHTML = "";
      const script = document.createElement("script");
      script.src = "https://telegram.org/js/telegram-widget.js?22";
      script.async = true;
      script.setAttribute("data-telegram-login", botUsername);
      script.setAttribute("data-size", "large");
      script.setAttribute("data-radius", "8");
      script.setAttribute("data-onauth", "onTelegramAuth(user)");
      script.setAttribute("data-request-access", "write");
      script.setAttribute("data-userpic", "false");
      telegramWidgetRef.current.appendChild(script);
    }

    const searchParams = new URLSearchParams(window.location.search);
    const oauthCode = searchParams.get("code");
    const oauthState = searchParams.get("state");
    const oauthErr = searchParams.get("error");
    if ((oauthCode && oauthState) || oauthErr) {
      if (googleHandledRef.current) return;
      googleHandledRef.current = true;
      const expectedState = sessionStorage.getItem("p2p_google_oauth_state");
      sessionStorage.removeItem("p2p_google_oauth_state");
      window.history.replaceState({}, "", "/login");
      if (oauthErr) {
        setError("Autenticación con Google cancelada o rechazada.");
        return;
      }
      if (oauthCode && oauthState) {
        if (!expectedState || expectedState !== oauthState) {
          setError("Estado OAuth inválido o iniciado desde otro navegador. Intenta iniciar sesión nuevamente.");
          return;
        }
        setLoading(true);
        setError(null);
        loginGoogle(oauthCode, oauthState, `${window.location.origin}/login`)
          .then((authRes) => {
            window.location.assign(authRes.user?.needs_profile_completion ? "/complete-profile" : "/");
          })
          .catch((err: any) => {
            setError(err.message || "No se pudo completar el inicio de sesión con Google.");
          })
          .finally(() => {
            setLoading(false);
          });
      }
    }
  }, [mode, router]);

  async function handleLoginSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setInfoMessage(null);

    if (!username.trim() || !password) {
      setError("Ingresa tu alias de operador y contraseña.");
      return;
    }

    setLoading(true);
    try {
      await login(username.trim(), password);
      window.location.assign("/");
    } catch (err: any) {
      setError(err.message || "Credenciales inválidas o cuenta suspendida.");
    } finally {
      setLoading(false);
    }
  }

  async function handleTelegramMiniAppLogin() {
    const tg = (window as any).Telegram?.WebApp;
    if (!tg?.initData) return;
    setError(null);
    setLoading(true);
    try {
      const authRes = await loginTelegramWebApp(tg.initData);
      window.location.assign(authRes.user?.needs_profile_completion ? "/complete-profile" : "/");
    } catch (err: any) {
      setError(err.message || "Error verificando firma HMAC de Telegram Mini App.");
    } finally {
      setLoading(false);
    }
  }

  async function handleGoogleLogin() {
    setError(null);
    setLoading(true);
    try {
      const { authorization_url } = await startGoogleLogin(`${window.location.origin}/login`);
      const parsed = new URL(authorization_url);
      const oauthState = parsed.searchParams.get("state");
      if (oauthState) {
        sessionStorage.setItem("p2p_google_oauth_state", oauthState);
      }
      window.location.assign(authorization_url);
    } catch (err: any) {
      setError(err.message || "No se pudo iniciar Google Sign-In en este momento.");
      setLoading(false);
    }
  }

  async function handleInspectRecoveryOptions(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setInfoMessage(null);
    setRotatedRecoveryKey(null);

    if (!username.trim()) {
      setError("Ingresa tu alias, correo electrónico o ID de Telegram.");
      return;
    }

    setLoading(true);
    try {
      const opts = await getRecoveryOptions(username.trim());
      setRecoveryOptions(opts);
      if (opts.is_locked) {
        setError(
          "Esta cuenta se encuentra bloqueada temporalmente por múltiples intentos fallidos de recuperación (15 min)."
        );
        return;
      }

      setShowOtherMethods(false);
      if (opts.has_email) {
        setRecoveryMethod("email_otp");
        const res = await recoverPassword(username.trim(), "email");
        if (res.success) {
          setInfoMessage(
            res.message || "Código OTP de 6 dígitos enviado a tu correo vinculado."
          );
        } else {
          setError(res.message || "No se pudo enviar el código por correo.");
        }
      } else if (opts.has_telegram) {
        setRecoveryMethod("telegram_otp");
        const res = await recoverPassword(username.trim(), "telegram");
        if (res.success && res.has_telegram) {
          setInfoMessage(
            res.message ||
              "Se envió un código OTP de 6 dígitos a tu Telegram vinculado."
          );
        } else {
          setError(
            res.message ||
              "No se pudo conectar con Telegram (timeout de red). Usa Pregunta Secreta o Llave Maestra."
          );
        }
      } else if (opts.has_security_question) {
        setRecoveryMethod("security_question");
      } else if (opts.has_recovery_key) {
        setRecoveryMethod("recovery_key");
      } else {
        setRecoveryMethod("email_otp");
        setInfoMessage(
          "Si el perfil existe y dispone de métodos configurados, elige el método de verificación abajo."
        );
      }
      setResetCode("");
      setMode("recover_reset");
    } catch (err: any) {
      setError(err.message || "No fue posible consultar las opciones de recuperación.");
    } finally {
      setLoading(false);
    }
  }

  async function handleSendEmailOtp() {
    setError(null);
    setInfoMessage(null);
    setLoading(true);
    try {
      const res = await recoverPassword(username.trim(), "email");
      if (res.success) {
        setInfoMessage(
          res.message || "Código OTP de 6 dígitos enviado a tu correo vinculado."
        );
      } else {
        setError(res.message || "No se pudo enviar el código OTP por correo.");
      }
    } catch (err: any) {
      setError(err.message || "No se pudo enviar el código OTP por correo.");
    } finally {
      setLoading(false);
    }
  }

  async function handleSendTelegramOtp() {
    setError(null);
    setInfoMessage(null);
    setLoading(true);
    try {
      const res = await recoverPassword(username.trim());
      if (res.success && res.has_telegram) {
        setInfoMessage(
          res.message ||
            "Código OTP de 6 dígitos enviado a tu Telegram vinculado."
        );
      } else {
        setError(
          res.message ||
            "No se pudo enviar el código OTP porque api.telegram.org no respondió (timeout / bloqueo de ISP). Usa Pregunta Secreta o Llave Maestra."
        );
      }
    } catch (err: any) {
      setError(err.message || "No se pudo enviar el código OTP por Telegram.");
    } finally {
      setLoading(false);
    }
  }

  async function handleResetPassword(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setInfoMessage(null);

    if (!resetCode.trim() || newPassword.length < 8) {
      setError(
        "Completa la verificación requerida y define una contraseña de al menos 8 caracteres."
      );
      return;
    }
    if (newPassword !== confirmNewPassword) {
      setError("Las nuevas contraseñas no coinciden.");
      return;
    }

    setLoading(true);
    try {
      const res = await resetPassword(
        username.trim(),
        resetCode.trim(),
        newPassword,
        recoveryMethod
      );
      setInfoMessage(res.message || "Contraseña actualizada exitosamente. Inicia sesión.");
      if (res.new_recovery_key) {
        setRotatedRecoveryKey(res.new_recovery_key);
      }
      setPassword("");
      setResetCode("");
      setNewPassword("");
      setConfirmNewPassword("");
      setMode("login");
    } catch (err: any) {
      setError(err.message || "Verificación fallida o código expirado.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="min-h-screen bg-background text-on-surface flex flex-col justify-between relative overflow-x-hidden">
      {/* Resplandor ambiental sutil Obsidian */}
      <div className="pointer-events-none absolute -top-40 left-1/2 -translate-x-1/2 w-[680px] h-[340px] rounded-full bg-primary-container/8 blur-[130px]" />

      {/* Barra Superior */}
      <header className="sticky top-0 z-20 h-16 px-4 sm:px-5 lg:px-10 flex items-center justify-between border-b border-[#1e2430] bg-surface/85 backdrop-blur-md">
        <Link href="/" className="flex items-center gap-2.5 min-w-0">
          <div className="w-8 h-8 rounded-lg bg-primary-container/15 border border-primary-container/30 flex items-center justify-center text-primary-container shrink-0">
            <span className="material-symbols-outlined text-[18px]" aria-hidden="true">bolt</span>
          </div>
          <span className="text-sm font-bold text-white tracking-tight truncate">
            Comerciante P2P
          </span>
        </Link>

        <div className="flex items-center gap-2.5 sm:gap-3 shrink-0">
          <Link
            href="/"
            aria-label="Matriz pública"
            className="text-xs text-slate-400 hover:text-white flex items-center gap-1 transition-colors"
          >
            <span className="material-symbols-outlined text-[16px]" aria-hidden="true">grid_view</span>
            <span className="hidden sm:inline">Matriz</span>
          </Link>
          <div className="p-0.5 rounded-lg bg-surface-container-low border border-[#1e2430] flex items-center text-[10px] font-mono">
            <button
              type="button"
              onClick={() => setTheme("dark")}
              className={`px-2 py-1 rounded-md transition-colors ${
                theme === "dark"
                  ? "bg-primary-container text-on-primary font-bold"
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
                  ? "bg-primary-container text-on-primary font-bold"
                  : "text-slate-400 hover:text-white"
              }`}
            >
              ATENUADO
            </button>
          </div>
        </div>
      </header>

      {/* Tarjeta Central de Autenticación */}
      <main className="relative z-10 flex-1 flex flex-col items-center justify-center p-4 py-8 sm:py-10">
        <div className="w-full max-w-md rounded-2xl bg-surface-container-low border border-[#1e2430] shadow-2xl p-6 sm:p-8">
          {/* Encabezado */}
          <div className="mb-6">
            <h1 className="text-xl font-bold text-white tracking-tight">
              {mode === "login"
                ? "Iniciar sesión"
                : "Recuperar acceso"}
            </h1>
            {mode !== "login" && (
              <p className="text-xs text-slate-400 mt-1">
                Elige un método para restablecer tu contraseña.
              </p>
            )}
          </div>

          {/* Alerta Condicional de Error (oculta por defecto salvo error real) */}
          {error && (
            <div className="mb-5 p-3 rounded-lg bg-error/10 border border-error/30 flex items-start gap-2.5 text-xs text-red-200 animate-panel-enter">
              <span className="material-symbols-outlined text-[18px] text-error shrink-0 mt-0.5">
                gpp_maybe
              </span>
              <span>{error}</span>
            </div>
          )}

          {infoMessage && (
            <div className="mb-5 p-3 rounded-lg bg-tertiary/10 border border-tertiary/30 flex items-start gap-2.5 text-xs text-emerald-200 animate-panel-enter">
              <span className="material-symbols-outlined text-[18px] text-tertiary shrink-0 mt-0.5">
                check_circle
              </span>
              <span>{infoMessage}</span>
            </div>
          )}

          {rotatedRecoveryKey && (
            <div className="mb-5 p-3.5 rounded-lg bg-primary-container/10 border border-primary-container/35 text-xs space-y-1.5 animate-panel-enter">
              <div className="font-mono font-bold text-primary uppercase text-[10px]">
                Nueva llave maestra (guárdala):
              </div>
              <div className="font-mono font-bold text-white tracking-wider select-all">
                {rotatedRecoveryKey}
              </div>
              <button
                type="button"
                onClick={() => navigator.clipboard?.writeText(rotatedRecoveryKey)}
                className="text-[11px] font-mono text-primary hover:underline"
              >
                Copiar nueva llave
              </button>
            </div>
          )}

          {mode === "login" && (
            <>
              <form onSubmit={handleLoginSubmit} className="space-y-4">
                <div>
                  <label
                    htmlFor="login-username"
                    className="block text-[11px] font-mono uppercase tracking-wider text-slate-400 mb-1.5"
                  >
                    Usuario o correo
                  </label>
                  <div className="relative">
                    <span className="material-symbols-outlined text-[18px] text-slate-500 absolute left-3 top-1/2 -translate-y-1/2">
                      person
                    </span>
                    <input
                      id="login-username"
                      type="text"
                      required
                      autoComplete="username"
                      autoCorrect="off"
                      autoCapitalize="none"
                      spellCheck={false}
                      enterKeyHint="next"
                      aria-invalid={Boolean(fieldErrors.username)}
                      aria-describedby={fieldErrors.username ? "login-username-err" : undefined}
                      value={username}
                      onChange={(e) => {
                        setUsername(e.target.value.replace(/\s+/g, ""));
                        clearLoginFieldError("username");
                      }}
                      onBlur={() => validateLoginField("username")}
                      placeholder="usuario o correo@gmail.com"
                      className={`w-full pl-10 pr-3 py-2.5 rounded-lg bg-surface-container-lowest border focus:outline-hidden text-sm text-white placeholder:text-slate-600 font-mono ${
                        fieldErrors.username
                          ? "border-error focus:border-error"
                          : "border-[#1e2430] focus:border-primary-container"
                      }`}
                    />
                  </div>
                  {fieldErrors.username && (
                    <p id="login-username-err" className="text-[10px] text-error mt-1">
                      {fieldErrors.username}
                    </p>
                  )}
                </div>

                <div>
                  <div className="flex items-center justify-between mb-1.5">
                    <label
                      htmlFor="login-password"
                      className="text-[11px] font-mono uppercase tracking-wider text-slate-400"
                    >
                      Contraseña
                    </label>
                    <button
                      type="button"
                      onClick={() => {
                        setError(null);
                        setInfoMessage(null);
                        setFieldErrors({});
                        setMode("recover_request");
                      }}
                      className="text-[11px] text-primary hover:underline"
                    >
                      ¿Olvidaste tu contraseña?
                    </button>
                  </div>
                  <div className="relative">
                    <span className="material-symbols-outlined text-[18px] text-slate-500 absolute left-3 top-1/2 -translate-y-1/2">
                      key
                    </span>
                    <input
                      id="login-password"
                      type={showPassword ? "text" : "password"}
                      required
                      minLength={6}
                      autoComplete="current-password"
                      enterKeyHint="done"
                      aria-invalid={Boolean(fieldErrors.password)}
                      aria-describedby={fieldErrors.password ? "login-password-err" : undefined}
                      value={password}
                      onChange={(e) => {
                        setPassword(e.target.value);
                        clearLoginFieldError("password");
                      }}
                      onBlur={() => validateLoginField("password")}
                      placeholder="••••••••••••"
                      className={`w-full pl-10 pr-10 py-2.5 rounded-lg bg-surface-container-lowest border focus:outline-hidden text-sm text-white placeholder:text-slate-600 font-mono ${
                        fieldErrors.password
                          ? "border-error focus:border-error"
                          : "border-[#1e2430] focus:border-primary-container"
                      }`}
                    />
                    <button
                      type="button"
                      onClick={() => setShowPassword(!showPassword)}
                      aria-pressed={showPassword}
                      className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-300"
                      aria-label="Mostrar u ocultar contraseña"
                    >
                      <span className="material-symbols-outlined text-[18px]">
                        {showPassword ? "visibility_off" : "visibility"}
                      </span>
                    </button>
                  </div>
                  {fieldErrors.password && (
                    <p id="login-password-err" className="text-[10px] text-error mt-1">
                      {fieldErrors.password}
                    </p>
                  )}
                </div>

                <button
                  type="submit"
                  disabled={loading}
                  className="w-full py-2.5 px-4 rounded-lg bg-primary-container text-on-primary font-bold text-sm hover:brightness-110 disabled:opacity-50 transition-[filter,opacity] duration-150 flex items-center justify-center gap-2 shadow-lg shadow-primary-container/10"
                >
                  <span className="material-symbols-outlined text-[18px]" aria-hidden="true">login</span>
                  <span>{loading ? "Verificando..." : "Iniciar sesión"}</span>
                </button>
              </form>

              {/* SSO con Google y Telegram */}
              <div className="mt-4 pt-4 border-t border-[#1e2430] space-y-2.5">
                <button
                  type="button"
                  onClick={handleGoogleLogin}
                  disabled={loading}
                  className="w-full py-2.5 px-4 rounded-lg bg-surface-container-lowest border border-[#2a3344] text-slate-100 font-semibold text-xs hover:bg-surface-container disabled:opacity-50 transition-colors flex items-center justify-center gap-2.5"
                >
                  <svg className="w-4 h-4 shrink-0" viewBox="0 0 24 24" aria-hidden="true">
                    <path
                      fill="#4285F4"
                      d="M23.745 12.27c0-.7-.06-1.4-.19-2.07H12v4.51h6.6c-.29 1.52-1.14 2.82-2.4 3.68v3.05h3.88c2.27-2.09 3.665-5.17 3.665-9.17Z"
                    />
                    <path
                      fill="#34A853"
                      d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3.05c-1.08.72-2.45 1.16-4.05 1.16-3.12 0-5.77-2.11-6.72-4.96H1.29v3.14C3.26 21.3 7.31 24 12 24Z"
                    />
                    <path
                      fill="#FBBC05"
                      d="M5.28 14.24c-.24-.72-.38-1.49-.38-2.24s.14-1.52.38-2.24V6.62H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.38l3.99-3.14Z"
                    />
                    <path
                      fill="#EA4335"
                      d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.99 3.14c.95-2.85 3.6-4.96 6.72-4.96Z"
                    />
                  </svg>
                  <span>Continuar con Google</span>
                </button>

                {hasTelegramMiniApp && (
                  <button
                    type="button"
                    onClick={handleTelegramMiniAppLogin}
                    disabled={loading}
                    className="w-full py-2.5 px-4 rounded-lg bg-secondary/15 border border-secondary/35 text-secondary font-semibold text-xs hover:bg-secondary/25 transition-[background-color,opacity] duration-150 flex items-center justify-center gap-2"
                  >
                    <span className="material-symbols-outlined text-[18px]">send</span>
                    <span>Acceso con Telegram</span>
                  </button>
                )}

                <div
                  ref={telegramWidgetRef}
                  className="flex justify-center max-w-full overflow-x-auto empty:hidden"
                />
              </div>

              <div className="mt-6 pt-5 border-t border-[#1e2430] flex items-center justify-between text-xs">
                <span className="text-slate-400">¿No tienes cuenta?</span>
                <Link
                  href="/register"
                  className="font-semibold text-primary hover:underline flex items-center gap-1"
                >
                  <span>Crear cuenta</span>
                  <span className="material-symbols-outlined text-[15px]" aria-hidden="true">arrow_forward</span>
                </Link>
              </div>
            </>
          )}

          {mode === "recover_request" && (
            <form onSubmit={handleInspectRecoveryOptions} className="space-y-4 animate-panel-enter">
              <div>
                <label className="block text-[11px] font-mono uppercase tracking-wider text-slate-400 mb-1.5">
                  Usuario, correo o ID Telegram
                </label>
                <input
                  type="text"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="usuario o correo@gmail.com"
                  className="w-full px-3.5 py-2.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-sm text-white font-mono"
                />
              </div>

              <button
                type="submit"
                disabled={loading}
                className="w-full py-2.5 px-4 rounded-lg bg-primary-container text-on-primary font-bold text-sm hover:brightness-110 disabled:opacity-50 transition-[filter,opacity] duration-150"
              >
                {loading ? "Consultando..." : "Continuar"}
              </button>

              <button
                type="button"
                onClick={() => {
                  setError(null);
                  setMode("login");
                }}
                className="w-full py-2 text-xs text-slate-400 hover:text-white transition-colors"
              >
                Volver
              </button>
            </form>
          )}

          {mode === "recover_reset" && (
            <form onSubmit={handleResetPassword} className="space-y-4 animate-panel-enter">
              {recoveryMethod === "email_otp" && (
                <div>
                  <div className="flex items-center justify-between gap-2 mb-1.5">
                    <label
                      htmlFor="login-email-otp"
                      className="text-[11px] font-mono uppercase tracking-wider text-slate-400"
                    >
                      Código de correo
                    </label>
                    <button
                      type="button"
                      onClick={handleSendEmailOtp}
                      disabled={loading}
                      className="text-[11px] font-mono text-primary hover:underline disabled:opacity-50"
                    >
                      Reenviar
                    </button>
                  </div>
                  <input
                    id="login-email-otp"
                    type="text"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    maxLength={6}
                    required
                    value={resetCode}
                    onChange={(e) => {
                      setResetCode(e.target.value.replace(/\D/g, "").slice(0, 6));
                      clearLoginFieldError("resetCode");
                    }}
                    placeholder="000000"
                    className="w-full px-3.5 py-2.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-sm font-mono tracking-[0.25em] text-white"
                  />
                </div>
              )}

              {recoveryMethod === "security_question" && (
                <div className="space-y-2">
                  <div className="p-2.5 rounded-lg bg-surface-container border border-[#1e2430] text-xs text-slate-200">
                    <span className="block text-[10px] font-mono uppercase text-primary mb-0.5">
                      Pregunta secreta
                    </span>
                    {recoveryOptions?.security_question ||
                      "Ingresa la respuesta de tu pregunta secreta registrada."}
                  </div>
                  <div>
                    <label className="block text-[11px] font-mono uppercase tracking-wider text-slate-400 mb-1.5">
                      Respuesta
                    </label>
                    <input
                      type="text"
                      value={resetCode}
                      onChange={(e) => setResetCode(e.target.value)}
                      placeholder="Escribe tu respuesta..."
                      className="w-full px-3.5 py-2.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-sm text-white font-mono"
                    />
                  </div>
                </div>
              )}

              {recoveryMethod === "recovery_key" && (
                <div>
                  <label className="block text-[11px] font-mono uppercase tracking-wider text-slate-400 mb-1.5">
                    Llave maestra
                  </label>
                  <input
                    type="text"
                    value={resetCode}
                    onChange={(e) => setResetCode(e.target.value.toUpperCase())}
                    placeholder="P2P-XXXX-XXXX-XXXX"
                    className="w-full px-3.5 py-2.5 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-center tracking-widest text-sm text-primary font-mono font-bold"
                  />
                </div>
              )}

              {recoveryMethod === "telegram_otp" && (
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <label
                      htmlFor="login-otp"
                      className="block text-[11px] font-mono uppercase tracking-wider text-slate-400"
                    >
                      Código de Telegram
                    </label>
                    <button
                      type="button"
                      onClick={handleSendTelegramOtp}
                      disabled={loading}
                      className="text-[11px] font-mono text-secondary hover:underline"
                    >
                      Reenviar
                    </button>
                  </div>
                  <input
                    id="login-otp"
                    type="text"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    autoCorrect="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    enterKeyHint="next"
                    maxLength={6}
                    aria-invalid={Boolean(fieldErrors.resetCode)}
                    value={resetCode}
                    onChange={(e) => {
                      setResetCode(e.target.value.replace(/\D/g, "").slice(0, 6));
                      clearLoginFieldError("resetCode");
                    }}
                    onBlur={() => validateLoginField("resetCode")}
                    placeholder="000000"
                    className={`w-full px-3.5 py-2.5 rounded-lg bg-surface-container-lowest border focus:outline-hidden text-center tracking-[0.35em] text-base text-primary font-mono font-bold ${
                      fieldErrors.resetCode
                        ? "border-error focus:border-error"
                        : "border-[#1e2430] focus:border-primary-container"
                    }`}
                  />
                  {fieldErrors.resetCode && (
                    <p className="text-[10px] text-error mt-1">{fieldErrors.resetCode}</p>
                  )}
                </div>
              )}

              <div>
                <button
                  type="button"
                  onClick={() => setShowOtherMethods((prev) => !prev)}
                  className="text-xs font-mono text-primary hover:underline cursor-pointer"
                >
                  {showOtherMethods ? "Ocultar métodos" : "Probar otro método"}
                </button>
                {showOtherMethods && (
                  <div className="mt-2 grid grid-cols-2 gap-1.5 p-1.5 rounded-lg bg-surface-container border border-[#1e2430] text-[10px] font-mono animate-panel-enter">
                    {(
                      [
                        ["email_otp", "Código correo"],
                        ["telegram_otp", "Código Telegram"],
                        ["security_question", "Pregunta secreta"],
                        ["recovery_key", "Llave maestra"],
                      ] as Array<[RecoveryMethod, string]>
                    )
                      .filter(([id]) => id !== recoveryMethod)
                      .map(([id, label]) => (
                        <button
                          key={id}
                          type="button"
                          onClick={() => {
                            setRecoveryMethod(id);
                            setResetCode("");
                            setError(null);
                            setInfoMessage(null);
                            setShowOtherMethods(false);
                          }}
                          className="py-1.5 px-2 rounded text-slate-300 hover:text-white hover:bg-surface-container-low transition-colors text-left"
                        >
                          {label}
                        </button>
                      ))}
                  </div>
                )}
              </div>

              <div>
                <label
                  htmlFor="login-new-password"
                  className="block text-[11px] font-mono uppercase tracking-wider text-slate-400 mb-1.5"
                >
                  Nueva contraseña
                </label>
                <input
                  id="login-new-password"
                  type="password"
                  minLength={8}
                  autoComplete="new-password"
                  enterKeyHint="next"
                  aria-invalid={Boolean(fieldErrors.newPassword)}
                  value={newPassword}
                  onChange={(e) => {
                    setNewPassword(e.target.value);
                    clearLoginFieldError("newPassword");
                  }}
                  onBlur={() => validateLoginField("newPassword")}
                  placeholder="Mínimo 8 caracteres"
                  className={`w-full px-3.5 py-2.5 rounded-lg bg-surface-container-lowest border focus:outline-hidden text-sm text-white font-mono ${
                    fieldErrors.newPassword
                      ? "border-error focus:border-error"
                      : "border-[#1e2430] focus:border-primary-container"
                  }`}
                />
                {fieldErrors.newPassword && (
                  <p className="text-[10px] text-error mt-1">{fieldErrors.newPassword}</p>
                )}
              </div>

              <div>
                <label
                  htmlFor="login-confirm-new-password"
                  className="block text-[11px] font-mono uppercase tracking-wider text-slate-400 mb-1.5"
                >
                  Confirmar contraseña
                </label>
                <input
                  id="login-confirm-new-password"
                  type="password"
                  minLength={8}
                  autoComplete="new-password"
                  enterKeyHint="done"
                  aria-invalid={Boolean(fieldErrors.confirmNewPassword)}
                  value={confirmNewPassword}
                  onChange={(e) => {
                    setConfirmNewPassword(e.target.value);
                    clearLoginFieldError("confirmNewPassword");
                  }}
                  onBlur={() => validateLoginField("confirmNewPassword")}
                  placeholder="Repite la nueva contraseña"
                  className={`w-full px-3.5 py-2.5 rounded-lg bg-surface-container-lowest border focus:outline-hidden text-sm text-white font-mono ${
                    fieldErrors.confirmNewPassword
                      ? "border-error focus:border-error"
                      : "border-[#1e2430] focus:border-primary-container"
                  }`}
                />
                {fieldErrors.confirmNewPassword && (
                  <p className="text-[10px] text-error mt-1">{fieldErrors.confirmNewPassword}</p>
                )}
              </div>

              <button
                type="submit"
                disabled={loading}
                className="w-full py-2.5 px-4 rounded-lg bg-tertiary text-on-tertiary font-bold text-sm hover:brightness-110 disabled:opacity-50 transition-[filter,opacity] duration-150"
              >
                {loading ? "Actualizando..." : "Restablecer contraseña"}
              </button>

              <button
                type="button"
                onClick={() => setMode("login")}
                className="w-full py-2 text-xs text-slate-400 hover:text-white transition-colors"
              >
                Cancelar
              </button>
            </form>
          )}
        </div>
        <footer className="mt-5 flex items-center justify-center gap-4 text-[11px] font-mono text-slate-500">
          <Link href="/privacy" className="hover:text-slate-300 transition-colors">
            Política de Privacidad
          </Link>
          <span aria-hidden="true">·</span>
          <Link href="/terms" className="hover:text-slate-300 transition-colors">
            Condiciones del Servicio
          </Link>
        </footer>
      </main>
    </div>
  );
}

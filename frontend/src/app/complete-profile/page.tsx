"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { BankLogo } from "@/components/bank-logo";
import {
  User,
  VENEZUELAN_BANK_CATALOG,
  getCurrentUser,
  getMyProfile,
  logout,
  updateRecoveryProfile,
} from "@/lib/api";

const PRESET_SECURITY_QUESTIONS = [
  "¿Cuál fue tu primer banco en Venezuela?",
  "¿Cuál es el nombre de tu primera mascota?",
  "¿En qué ciudad naciste?",
  "¿Cuál es el segundo apellido de tu madre?",
  "¿Cuál fue el modelo de tu primer teléfono o vehículo?",
];

type TaxDocPrefix = "NONE" | "V" | "E" | "J" | "G" | "P";

const TAX_PREFIX_OPTIONS: Array<{ id: TaxDocPrefix; label: string; placeholder: string }> = [
  { id: "V", label: "V-", placeholder: "19456789" },
  { id: "E", label: "E-", placeholder: "82345678" },
  { id: "J", label: "J-", placeholder: "40123456-7" },
  { id: "G", label: "G-", placeholder: "20001234-5" },
  { id: "P", label: "P-", placeholder: "12345678" },
  { id: "NONE", label: "Sin RIF", placeholder: "Opcional" },
];

export default function CompleteProfilePage() {
  const [user, setUser] = useState<User | null>(null);
  const [loadingProfile, setLoadingProfile] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [recoveryKey, setRecoveryKey] = useState<string | null>(null);

  const [fullName, setFullName] = useState("");
  const [taxPrefix, setTaxPrefix] = useState<TaxDocPrefix>("V");
  const [taxNumber, setTaxNumber] = useState("");
  const [email, setEmail] = useState("");
  const [telegramId, setTelegramId] = useState("");
  const [preferredBanks, setPreferredBanks] = useState<string[]>(["Banesco", "Pago Móvil"]);
  const [securityQuestion, setSecurityQuestion] = useState(PRESET_SECURITY_QUESTIONS[0]);
  const [securityAnswer, setSecurityAnswer] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");

  useEffect(() => {
    const cached = getCurrentUser();
    if (!cached) {
      window.location.replace("/login");
      return;
    }

    (async () => {
      try {
        const fresh = await getMyProfile();
        setUser(fresh);
        if (typeof window !== "undefined") {
          localStorage.setItem("p2p_user", JSON.stringify(fresh));
        }
        if (!fresh.needs_profile_completion) {
          window.location.replace("/");
          return;
        }
        setFullName(fresh.full_name || "");
        setEmail(fresh.email || "");
        setTelegramId(fresh.telegram_id || "");
        if (fresh.tax_id) {
          const m = fresh.tax_id.match(/^([VEJGP])-(.+)$/i);
          if (m) {
            setTaxPrefix(m[1].toUpperCase() as TaxDocPrefix);
            setTaxNumber(m[2]);
          }
        }
        if (fresh.preferred_banks && fresh.preferred_banks.length > 0) {
          setPreferredBanks(fresh.preferred_banks);
        }
      } catch {
        window.location.replace("/login");
      } finally {
        setLoadingProfile(false);
      }
    })();
  }, []);

  function toggleBank(bank: string) {
    setPreferredBanks((prev) =>
      prev.includes(bank) ? prev.filter((item) => item !== bank) : [...prev, bank]
    );
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);

    if (fullName.trim().length < 3) {
      setError("Ingresa tu nombre completo o razón comercial (mínimo 3 caracteres).");
      return;
    }

    const cleanEmail = email.trim().toLowerCase();
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(cleanEmail)) {
      setError("Ingresa un correo electrónico válido.");
      return;
    }

    const cleanTg = telegramId.replace(/\D/g, "");
    if (cleanTg.length < 5 || cleanTg.length > 15) {
      setError("Ingresa tu ID numérico de Telegram (5 a 15 dígitos).");
      return;
    }

    if (preferredBanks.length === 0) {
      setError("Selecciona al menos un banco con el que operas en P2P.");
      return;
    }

    if (securityAnswer.trim().length < 3) {
      setError("Ingresa tu respuesta de seguridad (mínimo 3 caracteres).");
      return;
    }

    if (password.trim()) {
      if (password.trim().length < 8) {
        setError("La contraseña debe tener mínimo 8 caracteres.");
        return;
      }
      if (password !== confirmPassword) {
        setError("Las contraseñas no coinciden.");
        return;
      }
    }

    let formattedTaxId: string | undefined;
    if (taxPrefix !== "NONE" && taxNumber.trim()) {
      formattedTaxId = `${taxPrefix}-${taxNumber.trim().replace(/[^0-9-]/g, "")}`;
    }

    setSaving(true);
    try {
      const res = await updateRecoveryProfile({
        full_name: fullName.trim(),
        tax_id: formattedTaxId,
        email: cleanEmail,
        telegram_id: cleanTg,
        preferred_banks: preferredBanks,
        security_question: securityQuestion.trim(),
        security_answer: securityAnswer.trim(),
        ...(password.trim() ? { password: password.trim() } : {}),
      });
      if (res.recovery_key) {
        setRecoveryKey(res.recovery_key);
      } else {
        window.location.assign("/");
      }
    } catch (err: any) {
      setError(err.message || "No se pudo guardar el perfil. Verifica los datos ingresados.");
    } finally {
      setSaving(false);
    }
  }

  if (loadingProfile) {
    return (
      <div className="min-h-dvh bg-background text-slate-300 flex items-center justify-center font-mono text-xs">
        Verificando perfil del operador...
      </div>
    );
  }

  return (
    <div className="min-h-dvh bg-background text-on-surface flex flex-col">
      <header className="border-b border-[#1e2430] bg-surface px-4 sm:px-6 h-16 flex items-center justify-between">
        <Link href="/login" className="flex items-center gap-3">
          <div className="w-8 h-8 rounded-lg bg-primary-container/15 border border-primary-container/30 flex items-center justify-center text-primary-container">
            <span className="material-symbols-outlined text-[18px]">bolt</span>
          </div>
          <span className="text-sm font-bold text-white">Comerciante P2P</span>
        </Link>
        <button
          type="button"
          onClick={logout}
          className="text-xs font-mono text-slate-400 hover:text-white flex items-center gap-1.5"
        >
          <span className="material-symbols-outlined text-[16px]">logout</span>
          <span>Salir</span>
        </button>
      </header>

      <main className="flex-1 flex items-center justify-center p-4 py-8">
        <div className="w-full max-w-xl rounded-2xl bg-surface-container-low border border-[#1e2430] shadow-2xl p-6 sm:p-8">
          {recoveryKey ? (
            <div className="space-y-4">
              <div className="flex items-center gap-2 text-tertiary">
                <span className="material-symbols-outlined text-[24px]">verified_user</span>
                <h1 className="text-lg font-bold text-white">Perfil completado</h1>
              </div>
              <p className="text-xs text-slate-300">
                Guarda tu Llave Maestra de respaldo. Te permitirá recuperar el acceso incluso si cambias de teléfono o correo:
              </p>
              <div className="p-4 rounded-xl bg-primary-container/10 border border-primary-container/35 font-mono text-sm font-bold text-primary tracking-wider select-all text-center">
                {recoveryKey}
              </div>
              <div className="flex gap-3">
                <button
                  type="button"
                  onClick={() => navigator.clipboard?.writeText(recoveryKey)}
                  className="px-4 py-2.5 rounded-lg border border-[#2a3344] text-xs font-mono text-slate-200 hover:bg-surface-container"
                >
                  Copiar llave
                </button>
                <button
                  type="button"
                  onClick={() => window.location.assign("/")}
                  className="flex-1 py-2.5 px-4 rounded-lg bg-primary-container text-on-primary font-bold text-sm hover:brightness-110"
                >
                  Entrar al panel
                </button>
              </div>
            </div>
          ) : (
            <form onSubmit={handleSubmit} className="space-y-4">
              <div>
                <h1 className="text-xl font-bold text-white">Completa tu perfil de operador</h1>
                <p className="text-xs text-slate-400 mt-1">
                  Antes de operar, registra tus datos fiscales, Telegram, bancos y pregunta secreta.
                </p>
              </div>

              {error && (
                <div className="p-3 rounded-lg bg-error/10 border border-error/30 text-xs text-red-200 flex items-start gap-2">
                  <span className="material-symbols-outlined text-[16px] text-error shrink-0 mt-0.5">
                    gpp_maybe
                  </span>
                  <span>{error}</span>
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                <div className="sm:col-span-2">
                  <label className="block text-[11px] font-mono uppercase text-slate-400 mb-1">
                    Nombre completo o razón comercial *
                  </label>
                  <input
                    type="text"
                    required
                    value={fullName}
                    onChange={(e) => setFullName(e.target.value)}
                    placeholder="Ej. Juan Pérez / Inversiones P2P"
                    className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-sm text-white"
                  />
                </div>

                <div>
                  <label className="block text-[11px] font-mono uppercase text-slate-400 mb-1">
                    Correo electrónico *
                    {user?.email_verified && (
                      <span className="ml-2 text-tertiary normal-case">(verificado)</span>
                    )}
                  </label>
                  <input
                    type="email"
                    required
                    disabled={Boolean(user?.email_verified && user?.email)}
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="correo@gmail.com"
                    className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-sm text-white font-mono disabled:opacity-70"
                  />
                </div>

                <div>
                  <label className="block text-[11px] font-mono uppercase text-slate-400 mb-1">
                    Telegram ID numérico *
                    {user?.telegram_linked && (
                      <span className="ml-2 text-tertiary normal-case">(vinculado)</span>
                    )}
                  </label>
                  <input
                    type="text"
                    required
                    disabled={Boolean(user?.telegram_linked && user?.telegram_id)}
                    value={telegramId}
                    onChange={(e) => setTelegramId(e.target.value.replace(/\D/g, ""))}
                    placeholder="Ej. 123456789"
                    className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] focus:border-primary-container focus:outline-hidden text-sm text-white font-mono disabled:opacity-70"
                  />
                </div>

                <div className="sm:col-span-2">
                  <label className="block text-[11px] font-mono uppercase text-slate-400 mb-1">
                    Cédula / RIF (para reportes DPN-99025 / DPJ-99026)
                  </label>
                  <div className="flex gap-2">
                    <select
                      value={taxPrefix}
                      onChange={(e) => setTaxPrefix(e.target.value as TaxDocPrefix)}
                      className="px-2.5 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-sm text-white font-mono"
                    >
                      {TAX_PREFIX_OPTIONS.map((opt) => (
                        <option key={opt.id} value={opt.id}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                    {taxPrefix !== "NONE" && (
                      <input
                        type="text"
                        value={taxNumber}
                        onChange={(e) => setTaxNumber(e.target.value)}
                        placeholder={TAX_PREFIX_OPTIONS.find((o) => o.id === taxPrefix)?.placeholder}
                        className="flex-1 px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-sm text-white font-mono"
                      />
                    )}
                  </div>
                </div>
              </div>

              <div>
                <label className="block text-[11px] font-mono uppercase text-slate-400 mb-1.5">
                  Bancos de operación *
                </label>
                <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                  {VENEZUELAN_BANK_CATALOG.slice(0, 9).map((bank) => {
                    const active = preferredBanks.includes(bank);
                    return (
                      <button
                        key={bank}
                        type="button"
                        onClick={() => toggleBank(bank)}
                        className={`px-2.5 py-2 rounded-lg border text-left text-xs flex items-center gap-2 transition-colors ${
                          active
                            ? "border-primary-container bg-primary-container/10 text-white"
                            : "border-[#1e2430] bg-surface-container-lowest text-slate-400 hover:text-white"
                        }`}
                      >
                        <BankLogo bankName={bank} size={18} />
                        <span className="truncate">{bank}</span>
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                <div className="sm:col-span-2">
                  <label className="block text-[11px] font-mono uppercase text-slate-400 mb-1">
                    Pregunta secreta de recuperación *
                  </label>
                  <select
                    value={securityQuestion}
                    onChange={(e) => setSecurityQuestion(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-xs text-white"
                  >
                    {PRESET_SECURITY_QUESTIONS.map((q) => (
                      <option key={q} value={q}>
                        {q}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="sm:col-span-2">
                  <label className="block text-[11px] font-mono uppercase text-slate-400 mb-1">
                    Respuesta secreta *
                  </label>
                  <input
                    type="text"
                    required
                    minLength={3}
                    value={securityAnswer}
                    onChange={(e) => setSecurityAnswer(e.target.value)}
                    placeholder="Mínimo 3 caracteres"
                    className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-sm text-white"
                  />
                </div>

                <div>
                  <label className="block text-[11px] font-mono uppercase text-slate-400 mb-1">
                    Contraseña para login con correo (opcional)
                  </label>
                  <input
                    type="password"
                    minLength={8}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="Mínimo 8 caracteres"
                    className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-sm text-white font-mono"
                  />
                </div>

                <div>
                  <label className="block text-[11px] font-mono uppercase text-slate-400 mb-1">
                    Confirmar contraseña
                  </label>
                  <input
                    type="password"
                    minLength={8}
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    placeholder="Repite tu contraseña"
                    className="w-full px-3 py-2 rounded-lg bg-surface-container-lowest border border-[#1e2430] text-sm text-white font-mono"
                  />
                </div>
              </div>

              <button
                type="submit"
                disabled={saving}
                className="w-full py-2.5 px-4 rounded-lg bg-primary-container text-on-primary font-bold text-sm hover:brightness-110 disabled:opacity-50"
              >
                {saving ? "Guardando perfil..." : "Guardar perfil y continuar"}
              </button>
            </form>
          )}
        </div>
      </main>
    </div>
  );
}

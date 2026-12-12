"use client";

import React, { useRef } from "react";

export function formatPagoMovilAmount(value: number, maxDecimals = 2): string {
  const safe = Number.isFinite(value) && value >= 0 ? value : 0;
  if (maxDecimals <= 2) {
    const cents = Math.round(safe * 100);
    const integerPart = Math.floor(cents / 100);
    const decimalPart = String(cents % 100).padStart(2, "0");
    const intFormatted = integerPart
      .toString()
      .replace(/\B(?=(\d{3})+(?!\d))/g, ".");
    return `${intFormatted},${decimalPart}`;
  }
  const factor = 10 ** maxDecimals;
  const rounded = Math.round(safe * factor) / factor;
  const [intStr, fracStr = ""] = rounded.toFixed(maxDecimals).split(".");
  const intFormatted = Number(intStr).toLocaleString("es-VE").replace(/,/g, ".");
  const trimmedFrac = fracStr.replace(/0+$/, "");
  const paddedFrac = trimmedFrac.length >= 2 ? trimmedFrac : trimmedFrac.padEnd(2, "0");
  return `${intFormatted},${paddedFrac}`;
}

interface BankAmountInputProps {
  value: number;
  onChange: (nextValue: number) => void;
  /** Se dispara únicamente cuando el usuario termina de escribir (Enter o Blur). */
  onCommit?: (finalValue: number) => void;
  className?: string;
  placeholder?: string;
  disabled?: boolean;
  required?: boolean;
  autoFocus?: boolean;
  id?: string;
  ariaLabel?: string;
  maxDecimals?: number;
}

/**
 * Entrada numérica estilo Banca Venezolana / Pago Móvil (sin botones spin, con decimales ",00"
 * y desplazamiento de derecha a izquierda: 0,00 -> 0,05 -> 0,50 -> 5,00 -> 50,00).
 * Con maxDecimals > 2 permite capturar decimales extendidos manteniendo formato venezolano.
 */
export function BankAmountInput({
  value,
  onChange,
  onCommit,
  className = "",
  placeholder = "0,00",
  disabled = false,
  required = false,
  autoFocus = false,
  id,
  ariaLabel,
  maxDecimals = 2,
}: BankAmountInputProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const justFocusedRef = useRef<boolean>(false);
  const [freeDraft, setFreeDraft] = React.useState<string | null>(null);

  const isVariablePrecision = maxDecimals > 2;
  const formattedValue = isVariablePrecision
    ? freeDraft !== null
      ? freeDraft
      : value > 0
        ? formatPagoMovilAmount(value, maxDecimals)
        : ""
    : formatPagoMovilAmount(value, 2);

  function parseVariableVeInput(raw: string): number {
    const cleaned = raw.trim().replace(/\s+/g, "");
    if (!cleaned) return 0;
    const normalized = cleaned.includes(",")
      ? cleaned.replace(/\./g, "").replace(",", ".")
      : cleaned.replace(/\.(?=\d{3}(?:[.,]|$))/g, "");
    const num = Number(normalized);
    if (!Number.isFinite(num) || num < 0) return 0;
    const factor = 10 ** maxDecimals;
    return Math.round(num * factor) / factor;
  }

  function moveCaretToEnd(el: HTMLInputElement | null) {
    if (!el || isVariablePrecision) return;
    requestAnimationFrame(() => {
      try {
        const len = el.value.length;
        el.setSelectionRange(len, len);
      } catch {
        // Ignorar si el navegador no soporta setSelectionRange en el elemento
      }
    });
  }

  function handleFocus(e: React.FocusEvent<HTMLInputElement>) {
    justFocusedRef.current = true;
    if (isVariablePrecision) {
      setFreeDraft(value > 0 ? formatPagoMovilAmount(value, maxDecimals).replace(/\./g, "") : "");
      return;
    }
    moveCaretToEnd(e.currentTarget);
  }

  function handleBlur() {
    justFocusedRef.current = false;
    if (isVariablePrecision) {
      const nextVal = freeDraft !== null ? parseVariableVeInput(freeDraft) : Number.isFinite(value) ? value : 0;
      setFreeDraft(null);
      onChange(nextVal);
      onCommit?.(nextVal);
      return;
    }
    onCommit?.(Number.isFinite(value) ? value : 0);
  }

  function handleClick(e: React.MouseEvent<HTMLInputElement>) {
    moveCaretToEnd(e.currentTarget);
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (disabled) return;
    if (isVariablePrecision) {
      if (e.key === "Enter") {
        const nextVal = freeDraft !== null ? parseVariableVeInput(freeDraft) : Number.isFinite(value) ? value : 0;
        setFreeDraft(null);
        onChange(nextVal);
        onCommit?.(nextVal);
        e.currentTarget.blur();
      }
      return;
    }

    if (e.key === "Enter") {
      onCommit?.(Number.isFinite(value) ? value : 0);
      e.currentTarget.blur();
      return;
    }

    // Permitir atajos del sistema (Ctrl+C, Ctrl+V, Ctrl+A, Alt+N, Tab, Enter, Escape)
    if (e.ctrlKey || e.metaKey || e.altKey) {
      return;
    }

    if (/^[0-9]$/.test(e.key)) {
      e.preventDefault();
      const digit = Number(e.key);
      const currentCents = justFocusedRef.current
        ? 0
        : Math.round((Number.isFinite(value) ? value : 0) * 100);
      justFocusedRef.current = false;

      const nextCents = Math.min(999999999999, currentCents * 10 + digit);
      onChange(nextCents / 100);
      moveCaretToEnd(inputRef.current);
      return;
    }

    if (e.key === "Backspace") {
      e.preventDefault();
      justFocusedRef.current = false;
      const currentCents = Math.round((Number.isFinite(value) ? value : 0) * 100);
      const nextCents = Math.floor(currentCents / 10);
      onChange(nextCents / 100);
      moveCaretToEnd(inputRef.current);
      return;
    }

    if (e.key === "Delete") {
      e.preventDefault();
      justFocusedRef.current = false;
      onChange(0);
      moveCaretToEnd(inputRef.current);
      return;
    }

    // Ignorar letras o símbolos de puntuación manuales para mantener formato ,00 estricto
    if (e.key.length === 1) {
      e.preventDefault();
    }
  }

  function handleChange(e: React.ChangeEvent<HTMLInputElement>) {
    if (disabled) return;
    justFocusedRef.current = false;
    if (isVariablePrecision) {
      const sanitized = e.target.value
        .replace(/[^0-9.,]/g, "")
        .replace(".", ",");
      const parts = sanitized.split(",");
      const intPart = parts[0] || "";
      const fracPart = parts.length > 1 ? parts.slice(1).join("").slice(0, maxDecimals) : undefined;
      const nextText = fracPart !== undefined ? `${intPart},${fracPart}` : intPart;
      setFreeDraft(nextText);
      onChange(parseVariableVeInput(nextText));
      return;
    }
    const rawDigits = e.target.value.replace(/\D/g, "").slice(0, 12);
    const cents = rawDigits ? parseInt(rawDigits, 10) : 0;
    onChange(cents / 100);
    moveCaretToEnd(e.currentTarget);
  }

  function handlePaste(e: React.ClipboardEvent<HTMLInputElement>) {
    if (disabled) return;
    e.preventDefault();
    justFocusedRef.current = false;
    const pasted = e.clipboardData.getData("text").trim();
    if (!pasted) return;

    if (isVariablePrecision) {
      const nextVal = parseVariableVeInput(pasted);
      setFreeDraft(nextVal > 0 ? formatPagoMovilAmount(nextVal, maxDecimals).replace(/\./g, "") : "");
      onChange(nextVal);
      return;
    }

    // Si pega un número con separador decimal explícito (ej. "4500,50" o "4500.50")
    const normalized = pasted
      .replace(/\s/g, "")
      .replace(/\.(?=\d{3}(?:[.,]|$))/g, "")
      .replace(",", ".");
    const parsedFloat = Number(normalized);
    if (Number.isFinite(parsedFloat) && parsedFloat >= 0) {
      onChange(Math.round(parsedFloat * 100) / 100);
      moveCaretToEnd(inputRef.current);
      return;
    }

    const digits = pasted.replace(/\D/g, "").slice(0, 12);
    if (digits) {
      onChange(parseInt(digits, 10) / 100);
      moveCaretToEnd(inputRef.current);
    }
  }

  return (
    <input
      ref={inputRef}
      id={id}
      type="text"
      inputMode={isVariablePrecision ? "decimal" : "numeric"}
      autoComplete="off"
      required={required}
      autoFocus={autoFocus}
      disabled={disabled}
      aria-label={ariaLabel}
      placeholder={placeholder}
      value={formattedValue}
      onFocus={handleFocus}
      onBlur={handleBlur}
      onClick={handleClick}
      onKeyDown={handleKeyDown}
      onChange={handleChange}
      onPaste={handlePaste}
      className={className}
    />
  );
}

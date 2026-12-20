"use client";

import React from "react";

interface CryptoIconProps {
  asset?: string | null;
  size?: number;
  className?: string;
}

/**
 * Icono vectorial limpio sin fondo blanco para USDT y USDC.
 */
export function CryptoIcon({ asset, size = 14, className = "" }: CryptoIconProps) {
  const norm = String(asset || "USDT").trim().toUpperCase();

  if (norm === "USDC") {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 32 32"
        fill="none"
        aria-hidden="true"
        className={`shrink-0 inline-block ${className}`}
      >
        <circle cx="16" cy="16" r="15" fill="#2775CA" />
        <path
          d="M12.2 6.8A9.8 9.8 0 0 0 6.2 16a9.8 9.8 0 0 0 6 9.2M19.8 6.8A9.8 9.8 0 0 1 25.8 16a9.8 9.8 0 0 1-6 9.2"
          stroke="#FFFFFF"
          strokeWidth="2.1"
          strokeLinecap="round"
        />
        <path
          d="M16 8.2v15.6M19.1 12.1c-.4-1.3-1.6-2.1-3.2-2.1-1.9 0-3.1 1-3.1 2.4 0 1.4 1 2.1 3.1 2.6 2.2.5 3.4 1.3 3.4 2.9 0 1.7-1.4 2.7-3.4 2.7-1.8 0-3.1-.8-3.5-2.3"
          stroke="#FFFFFF"
          strokeWidth="2.1"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    );
  }

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      aria-hidden="true"
      className={`shrink-0 inline-block ${className}`}
    >
      <circle cx="16" cy="16" r="15" fill="#26A17B" />
      <path
        d="M9.2 9.4h13.6v3.2h-5v3.1c3.5.2 6.1.9 6.1 1.8 0 1-2.6 1.7-6.1 1.9v5.4h-3.6v-5.4c-3.5-.2-6.1-.9-6.1-1.9 0-.9 2.6-1.6 6.1-1.8v-3.1h-5V9.4Zm6.8 6.9c-3.2 0-5.1.5-5.1 1.1 0 .6 1.9 1.1 5.1 1.1 3.2 0 5.1-.5 5.1-1.1 0-.6-1.9-1.1-5.1-1.1Z"
        fill="#FFFFFF"
      />
    </svg>
  );
}

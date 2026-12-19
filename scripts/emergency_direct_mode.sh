#!/usr/bin/env bash
# Script de emergencia para operar solo por `direct` cuando caen todos los proxies externos.
# Uso:
#   bash scripts/emergency_direct_mode.sh on      # Activa modo emergencia en config/.env y recrea api
#   bash scripts/emergency_direct_mode.sh off     # Restaura el pool de proxies previo y vuelve a modo normal
#   bash scripts/emergency_direct_mode.sh status  # Muestra la configuracion actual sin modificar nada

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ROOT_DIR}/config/.env"
BACKUP_STATE="${ROOT_DIR}/config/.env.proxies.pre_emergency"
COMPOSE_FILE="${ROOT_DIR}/docker/docker-compose.yml"

ACTION="${1:-status}"

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "[ERROR] No existe ${ENV_FILE}" >&2
  exit 1
fi

set_env_var() {
  local key="$1"
  local val="$2"
  if grep -q "^${key}=" "${ENV_FILE}"; then
    sed -i "s|^${key}=.*|${key}=${val}|" "${ENV_FILE}"
  else
    echo "${key}=${val}" >> "${ENV_FILE}"
  fi
}

case "${ACTION}" in
  status)
    echo "=== Estado actual en ${ENV_FILE} ==="
    grep -E "^(P2P_USE_PANEL_COLLECTOR|P2P_EMERGENCY_DIRECT_MODE|P2P_BAPI_PROXY_URLS|P2P_BAPI_MAX_CONCURRENCY|P2P_BAPI_MAX_PER_IP)=" "${ENV_FILE}" || true
    ;;

  on)
    cp "${ENV_FILE}" "${ENV_FILE}.bak.emergency.$(date +%Y%m%d_%H%M%S)"
    if [[ ! -f "${BACKUP_STATE}" ]]; then
      grep -E "^(P2P_BAPI_PROXY_URLS|P2P_BAPI_MAX_CONCURRENCY|P2P_BAPI_MAX_PER_IP)=" "${ENV_FILE}" > "${BACKUP_STATE}" || true
    fi
    set_env_var "P2P_USE_PANEL_COLLECTOR" "1"
    set_env_var "P2P_EMERGENCY_DIRECT_MODE" "1"
    set_env_var "P2P_BAPI_PROXY_URLS" "direct"
    set_env_var "P2P_BAPI_MAX_CONCURRENCY" "4"
    set_env_var "P2P_BAPI_MAX_PER_IP" "2"
    echo "[OK] Modo emergencia DIRECT activado (tick=5s, escape_cache=30s, stale_cache=180s, direct_conc=2)."
    docker compose -f "${COMPOSE_FILE}" up -d api
    ;;

  off)
    cp "${ENV_FILE}" "${ENV_FILE}.bak.restore.$(date +%Y%m%d_%H%M%S)"
    set_env_var "P2P_EMERGENCY_DIRECT_MODE" "0"
    if [[ -f "${BACKUP_STATE}" ]]; then
      while IFS='=' read -r k v; do
        [[ -n "${k}" ]] && set_env_var "${k}" "${v}"
      done < "${BACKUP_STATE}"
      rm -f "${BACKUP_STATE}"
      echo "[OK] Pool de proxies y concurrencia previos restaurados desde backup."
    else
      set_env_var "P2P_BAPI_MAX_CONCURRENCY" "24"
      set_env_var "P2P_BAPI_MAX_PER_IP" "3"
      echo "[WARN] No habia backup previo de proxies; se desactivo P2P_EMERGENCY_DIRECT_MODE=0 y se restauro concurrencia."
    fi
    docker compose -f "${COMPOSE_FILE}" up -d api
    ;;

  *)
    echo "Uso: $0 {on|off|status}" >&2
    exit 2
    ;;
esac

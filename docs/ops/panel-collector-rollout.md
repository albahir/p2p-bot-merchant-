# Rollout de `PanelCollector` (`P2P_USE_PANEL_COLLECTOR`)

El nuevo colector deduplicado por `CanonicalKey` permanece **desactivado por defecto** (`P2P_USE_PANEL_COLLECTOR=0`) para permitir activación controlada y rollback inmediato sin cambios de código.

## Procedimiento de Activación

1. **Configurar variables de entorno** en `config/.env`:
   - `P2P_USE_PANEL_COLLECTOR=1`
   - Asegurar que exista al menos un usuario con rol `ADMIN` autenticado vía JWT para consultar el endpoint de telemetría (o `ADMIN_TOKEN` si se usa automatización interna).
2. **Redeploy** del servicio `api` (`docker compose -f docker/docker-compose.yml up -d --build api`).
3. **Monitorear `/api/spreads/bapi-health`** (requiere autenticación `ADMIN`) cada ~30 segundos durante 1 hora.

## Criterios de Rollback Inmediato

Si se observa cualquiera de las siguientes condiciones, revertir inmediatamente a `P2P_USE_PANEL_COLLECTOR=0` y reiniciar el contenedor `api`:

- `tick.escape_rate > 0.30` de forma sostenida.
- `tick.stale_cache_hits / tick.total_panels_per_tick > 0.10`.
- `tick.tick_p95_ms > 1500`.
- Cualquier respuesta HTTP `500` en `GET /api/spreads/bapi-health`.

## Promoción a Todos los Usuarios

- Si tras **24 horas** con 1 usuario interno los criterios anteriores se mantienen saludables, habilitar el tráfico general manteniendo `P2P_USE_PANEL_COLLECTOR=1`.

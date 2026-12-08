#!/usr/bin/env bash
# Production deployment helper. Runs on the server from /opt/nold/backend and never prints secret values.
# Usage:
#   scripts/production-deploy.sh preflight   validate production.env, secret files and enabled features
#   scripts/production-deploy.sh deploy      preflight, pg_dump backup, build, migrate (compose `migrate`), start, verify
#   scripts/production-deploy.sh verify      container readiness check of the running API
# Database migrations run automatically as the compose `migrate` service before the API starts. Their approval flags
# default to 1 here because starting this script is the release approval; set APPROVE_*_SCHEMA=0 in production.env to hold one back.
set -euo pipefail
umask 077

PRODUCTION_ROOT=${PRODUCTION_ROOT:-/opt/nold/backend}
cd "$(dirname "${BASH_SOURCE[0]}")/.."
[[ "$(pwd -P)" == "$PRODUCTION_ROOT" ]] || { echo "Refusing: must run from $PRODUCTION_ROOT" >&2; exit 1; }
ENV_FILE=production.env
[[ -f "$ENV_FILE" && ! -L "$ENV_FILE" ]] || { echo "Missing $ENV_FILE (copy production.env.example)" >&2; exit 1; }
[[ "$(stat -c %a "$ENV_FILE")" =~ ^[46]00$ ]] || { echo "$ENV_FILE must be mode 600" >&2; exit 1; }

# Values are read as data, never sourced or executed.
get() { grep -E "^$1=" "$ENV_FILE" | tail -n1 | cut -d= -f2- || true; }
dc() { docker compose --project-name niknolig-production --env-file "$ENV_FILE" -f compose.production.yaml "$@"; }

need() {
  local name value
  for name in "$@"; do
    value="$(get "$name")"
    [[ -n "$value" ]] || { echo "Missing required variable $name in $ENV_FILE" >&2; exit 1; }
  done
}

need_file() {
  local name path
  for name in "$@"; do
    path="$(get "$name")"
    [[ -n "$path" && -f "$path" && ! -L "$path" && -s "$path" ]] || { echo "$name must point to an existing non-empty regular file" >&2; exit 1; }
  done
}

enabled() { [[ "$(get "$1")" == "1" ]]; }

preflight() {
  command -v docker >/dev/null || { echo "docker is required" >&2; exit 1; }
  need BACKEND_HOSTNAME BACKEND_HOSTNAME_CONFIRMED
  need_file POSTGRES_PASSWORD_SECRET_FILE HEALTH_PASSWORD_SECRET_FILE TLS_CERTIFICATE_FILE TLS_PRIVATE_KEY_FILE
  [[ "$(get BACKEND_HOSTNAME)" == "$(get BACKEND_HOSTNAME_CONFIRMED)" ]] || { echo "BACKEND_HOSTNAME_CONFIRMED must repeat BACKEND_HOSTNAME" >&2; exit 1; }
  if enabled DEVICE_API_ENABLED; then
    need_file DEVICE_API_PASSWORD_SECRET_FILE DEVICE_TOKEN_SECRET_HOST_FILE
  fi
  if enabled ENTITLEMENTS_ENABLED && enabled PLAY_PURCHASES_ENABLED; then
    need PLAY_PRODUCT_ID
    need_file PLAY_SERVICE_ACCOUNT_HOST_FILE
  fi
  if enabled MEMORY_ENABLED; then need_file MEMORY_ENCRYPTION_KEY_HOST_FILE; fi
  if enabled AI_ENABLED; then
    case "$(get AI_PROVIDER)" in
      cloudflare) need CLOUDFLARE_ACCOUNT_ID; need_file CLOUDFLARE_AI_TOKEN_HOST_FILE ;;
      *) need_file OPENAI_API_KEY_HOST_FILE ;;
    esac
  fi
  if enabled CHAT_ENABLED; then
    enabled AI_ENABLED || { echo "CHAT_ENABLED=1 requires AI_ENABLED=1" >&2; exit 1; }
    need_file CHAT_ENCRYPTION_KEY_HOST_FILE
  fi
  if [[ -n "$(get NIKNOLIG_FCM_SERVICE_ACCOUNT_HOST_FILE)" ]]; then need_file NIKNOLIG_FCM_SERVICE_ACCOUNT_HOST_FILE; fi
  if [[ -n "$(get DEFENSE_FCM_SERVICE_ACCOUNT_HOST_FILE)" ]]; then need_file DEFENSE_FCM_SERVICE_ACCOUNT_HOST_FILE; fi
  if [[ -n "$(get ACCOUNT_ADMIN_KEY_HOST_FILE)$(get NIKNOLIG_ACCOUNT_ADMIN_KEY_HOST_FILE)$(get DEFENSE_ACCOUNT_ADMIN_KEY_HOST_FILE)" ]]; then
    for name in ACCOUNT_ADMIN_KEY_HOST_FILE NIKNOLIG_ACCOUNT_ADMIN_KEY_HOST_FILE DEFENSE_ACCOUNT_ADMIN_KEY_HOST_FILE; do
      [[ -z "$(get "$name")" ]] || need_file "$name"
    done
  fi
  if [[ -z "$(get NIKNOLIG_AUTH_ISSUER)$(get AUTH_ISSUER)" || -z "$(get DEFENSE_AUTH_ISSUER)$(get AUTH_ISSUER)" ]]; then
    echo "Supabase issuer settings missing: NIKNOLIG_AUTH_ISSUER/NIKNOLIG_AUTH_JWKS_URL/NIKNOLIG_AUTH_AUDIENCE and DEFENSE_AUTH_* (or AUTH_*)" >&2
    exit 1
  fi
  dc config --quiet
  echo "preflight ok"
}

approvals() {
  local name
  for name in DEVICE_API ENTITLEMENTS MEMORY AI_CHAT DEVICE_PUSH; do
    if [[ -z "$(get "APPROVE_${name}_SCHEMA")" ]]; then export "APPROVE_${name}_SCHEMA=1"; fi
  done
}

backup() {
  mkdir -p backups
  if dc ps --status running --services 2>/dev/null | grep -qx postgres; then
    local out="backups/pre-deploy-$(date -u +%Y%m%dT%H%M%SZ).sql.gz"
    dc exec -T postgres pg_dump -U backend_migrator niknolig_health | gzip > "$out"
    [[ -s "$out" ]] || { echo "Backup is empty; aborting" >&2; rm -f "$out"; exit 1; }
    ls -1t backups/pre-deploy-*.sql.gz | tail -n +15 | xargs -r rm -f --
    echo "backup written"
  else
    echo "no running database; first deployment, backup skipped"
  fi
}

verify() {
  local i
  for i in $(seq 1 30); do
    if dc exec -T api python healthcheck.py >/dev/null 2>&1; then echo "api ready"; return 0; fi
    sleep 5
  done
  dc logs --tail 40 migrate api >&2 || true
  echo "API did not become ready" >&2
  exit 1
}

deploy() {
  preflight
  approvals
  backup
  dc build
  # `up` runs preflight -> postgres -> migrate (service_completed_successfully) -> api -> proxy in dependency order.
  dc up -d --remove-orphans
  verify
}

case "${1:-}" in
  preflight) preflight ;;
  deploy) deploy ;;
  verify) verify ;;
  *) echo "Usage: $0 preflight|deploy|verify" >&2; exit 2 ;;
esac

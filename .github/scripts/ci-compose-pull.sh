#!/usr/bin/env bash
set -euo pipefail

# Only plain Compose pulls on the ephemeral runner use this path. Preserve
# builds, health checks, CLI options and the deployment scripts of older tags.
docker="$(dirname "$0")/docker-real"
if [[ ${RUNNER_ENVIRONMENT:-} != github-hosted || ${1:-} != compose || ${!#} != pull ]]; then
  exec "$docker" "$@"
fi
compose=("${@:1:$#-1}")
for ((i=1; i<${#compose[@]}; i+=2)); do
  case "${compose[i]}" in
    -p|-f|--project-name|--file) ;;
    *) exec "$docker" "$@" ;;
  esac
done

# Reuse successful pulls during the idempotency check. Resolve required
# images from Compose without printing interpolated service configuration.
images="$("$docker" "${compose[@]}" config --images)"
while IFS= read -r image; do
  [[ "$image" != *@* ]] || continue
  repo="${image#docker.io/}"
  [[ "$repo" == */* ]] || repo="library/$repo"
  case "$repo" in
    netboxcommunity/netbox:v4.7.1-5.1.1)
      repo="netboxcommunity/netbox@sha256:59e3e5954d0243d8648f2fa7ba82cf7c7770aaeef392026cca8b21cd67411e74" ;;
    library/postgres:*|library/nginx:*|valkey/valkey:*|oxidized/oxidized:*|zabbix/zabbix-server-pgsql:*|zabbix/zabbix-web-nginx-pgsql:*) ;;
    *) continue ;;
  esac

  if "$docker" image inspect "$image" >/dev/null 2>&1; then
    continue
  fi

  # Try the original registry first. A rate-limited mirror cannot intercept it.
  for delay in 0 10 30; do
    if ((delay)); then sleep "$delay"; fi
    if "$docker" pull "docker.io/$repo"; then
      if [[ "docker.io/$repo" != "$image" ]]; then
        "$docker" tag "docker.io/$repo" "$image"
      fi
      break
    fi
    if "$docker" pull "mirror.gcr.io/$repo"; then
      "$docker" tag "mirror.gcr.io/$repo" "$image"
      break
    fi
    if ((delay == 30)); then
      echo "::error::Unable to pull $image from Docker Hub or Google cache." >&2
      exit 1
    fi
  done
done <<< "$images"

exec "$docker" "$@" --policy missing

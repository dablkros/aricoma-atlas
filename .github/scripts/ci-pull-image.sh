#!/usr/bin/env bash
set -euo pipefail

# Exit 2 only for images outside the Atlas public image list.
docker="$(dirname "$0")/docker-real"
image="${1:?expected image reference}"
[[ "$image" != *@* ]] || exit 2
repo="${image#docker.io/}"
[[ "$repo" == */* ]] || repo="library/$repo"
case "$repo" in
  netboxcommunity/netbox:v4.7.1-5.1.1)
    repo="netboxcommunity/netbox@sha256:59e3e5954d0243d8648f2fa7ba82cf7c7770aaeef392026cca8b21cd67411e74" ;;
  oxidized/oxidized:0.37.0)
    repo="oxidized/oxidized@sha256:07d8d7d669bb210b1100d121bbe214a3d64d621b1768f8f2179a1508a772541e" ;;
  library/postgres:*|library/nginx:*|valkey/valkey:*|zabbix/zabbix-server-pgsql:*|zabbix/zabbix-web-nginx-pgsql:*) ;;
  *) exit 2 ;;
esac

if "$docker" image inspect "$image" >/dev/null 2>&1; then
  exit 0
fi

# Try the original registry first. A rate-limited mirror cannot intercept it.
for delay in 0 10 30; do
  if ((delay)); then sleep "$delay"; fi
  if "$docker" pull "docker.io/$repo"; then
    if [[ "docker.io/$repo" != "$image" ]]; then
      "$docker" tag "docker.io/$repo" "$image"
    fi
    exit 0
  fi
  if "$docker" pull "mirror.gcr.io/$repo"; then
    "$docker" tag "mirror.gcr.io/$repo" "$image"
    exit 0
  fi
done
echo "::error::Unable to pull $image from Docker Hub or Google cache." >&2
exit 1

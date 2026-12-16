#!/usr/bin/env bash
set -euo pipefail

# Only configure the disposable GitHub runner, before starting any services.
[[ "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]
config=/etc/docker/daemon.json
tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
if sudo test -s "$config"; then
  sudo cat "$config"
else
  echo '{}'
fi | jq '."registry-mirrors" = (["https://mirror.gcr.io"] + (."registry-mirrors" // []) | unique)' > "$tmp"
sudo dockerd --validate --config-file "$tmp"
sudo install -D -m 0600 "$tmp" "$config"
sudo systemctl restart docker
docker info >/dev/null

# Compose uses the original tag in both validation and integration jobs.
image="$(docker compose -f deployment/openbao/docker-compose.yml config --images)"
if [[ "$image" != openbao/openbao:2.7.0 ]]; then
  echo "::error::Update the CI OpenBao image and digest together."
  exit 1
fi
digest=sha256:71156a1c6623a5fa3f5e61b0c6a8ead0faf0df29a778339188443551995d1315
source_image="mirror.gcr.io/${image%:*}@$digest"
if ! docker pull "$source_image"; then
  echo "::warning::OpenBao unavailable from Google cache. Trying Docker Hub."
  source_image="docker.io/${image%:*}@$digest"
  docker pull "$source_image"
fi
docker tag "$source_image" "$image"

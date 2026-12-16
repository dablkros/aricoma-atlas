#!/usr/bin/env bash
set -euo pipefail

# Keep Docker Hub independent of mirror.gcr.io, including on HTTP 429.
[[ "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]
# The upgrade job checks out an older release after this step.
bin="$(mktemp -d "$RUNNER_TEMP/atlas-docker.XXXXXX")"
ln -s "$(command -v docker)" "$bin/docker-real"
install -m 0755 .github/scripts/ci-compose-pull.sh "$bin/docker"
install -m 0755 .github/scripts/ci-pull-image.sh "$bin/atlas-ci-pull"
echo "$bin" >> "$GITHUB_PATH"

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

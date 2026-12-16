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
  if "$(dirname "$0")/atlas-ci-pull" "$image"; then
    continue
  else
    status=$?
    # Compose handles references outside the public image list.
    [[ "$status" == 2 ]] || exit "$status"
  fi
done <<< "$images"

exec "$docker" "$@" --policy missing

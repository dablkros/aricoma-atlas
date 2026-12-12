#!/usr/bin/env bash
# No network, customer profile, host mounts or published ports.
set -euo pipefail
profile=/usr/local/lib/atlas-checkpoint/browser-seccomp.json
test -s "$profile"
docker run --rm --pull=never --init --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges:true --security-opt "seccomp=$profile" \
    --user 12001:12001 --pids-limit 256 --memory 1g --memory-swap 1g --cpus 2 \
    --tmpfs /tmp:rw,nosuid,nodev,size=256m,mode=1777 --shm-size=256m --ulimit core=0 \
    --tmpfs /lease:rw,nosuid,nodev,size=1m,mode=0700,uid=12001,gid=12001 \
    atlas-checkpoint-browser:6.7.2 python -B /app/browser.py --self-test

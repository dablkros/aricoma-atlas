#!/usr/bin/env bash
# Run from the reviewed Atlas checkout after deploying the backend.
set -euo pipefail
test "$(id -u)" = 0
test -x /usr/bin/docker
test -s /etc/atlas/checkpoint.json
test -s /etc/atlas/checkpoint-origin
test -d /run
test "$(findmnt -no FSTYPE /run)" = tmpfs
docker image inspect aricoma-atlas-backend:0.5.0-beta >/dev/null
# Kernel checks live only in a throwaway namespace.
unshare --net sh -ec 'ip link add probe0 type xfrm if_id 42; ip xfrm state count >/dev/null; nft list tables >/dev/null'
for role in worker browser collector; do
    docker build --target "$role" -f deployment/checkpoint/Dockerfile -t "atlas-checkpoint-$role:6.7.2" .
done
install -d -m 0755 /usr/local/lib/atlas-checkpoint
install -m 0644 deployment/checkpoint/broker.py /usr/local/lib/atlas-checkpoint/
install -m 0644 deployment/checkpoint/atlas-checkpoint{.socket,@.service} /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now atlas-checkpoint.socket
systemctl is-active --quiet atlas-checkpoint.socket

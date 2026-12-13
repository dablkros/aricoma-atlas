#!/usr/bin/env bash
# Root-owned Runtime Manager installation. Dynamic jobs never install packages.
set -euo pipefail
test "$(id -u)" = 0
test -x /usr/bin/docker
test "$(findmnt -no FSTYPE /run)" = tmpfs
install -d -m 0755 /usr/local/lib/atlas-checkpoint /usr/local/lib/atlas-workstations
install -o root -g root -m 0755 deployment/workstation/{bridge,register,manager,enable}.py /usr/local/lib/atlas-workstations/
install -o root -g root -m 0644 deployment/workstation/sshd.match /usr/local/lib/atlas-workstations/
if [[ -n "${ATLAS_CHECKPOINT_SSH_USER:-}" ]]; then
    [[ "$ATLAS_CHECKPOINT_SSH_USER" =~ ^[a-z_][a-z0-9_-]*$ ]]
    ssh_uid="$(id -u "$ATLAS_CHECKPOINT_SSH_USER")"
    if (( ssh_uid < 1000 || ssh_uid == 65534 )) || [[ "$ssh_uid" == "$(id -u atlas)" ]]; then
        echo "Choose a dedicated operator login for Atlas SSH sign-in." >&2
        exit 1
    fi
    user_file="$(mktemp /usr/local/lib/atlas-checkpoint/.ssh-user.XXXXXXXX)"
    printf '%s\n' "$ATLAS_CHECKPOINT_SSH_USER" > "$user_file"
    mv -fT "$user_file" /usr/local/lib/atlas-checkpoint/ssh-user
fi
python3 -m venv /usr/local/lib/atlas-checkpoint/venv
/usr/local/lib/atlas-checkpoint/venv/bin/python -m pip install --disable-pip-version-check -r deployment/checkpoint/requirements.txt
install -o root -g root -m 0644 deployment/checkpoint/browser-seccomp.json /usr/local/lib/atlas-checkpoint/
for module in broker runtime request runtime_profile ssh_session; do
    install -o root -g root -m 0644 "deployment/checkpoint/${module}.py" /usr/local/lib/atlas-checkpoint/
done
install -o root -g root -m 0644 deployment/checkpoint/atlas-checkpoint{.socket,@.service} /etc/systemd/system/
install -o root -g root -m 0644 deployment/checkpoint/atlas-runtime-reconcile.{service,timer} /etc/systemd/system/
install -o root -g root -m 0644 deployment/workstation/atlas-workstations{.socket,@.service} /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now atlas-workstations.socket
systemctl enable --now atlas-checkpoint.socket
systemctl is-active --quiet atlas-checkpoint.socket
systemctl enable --now atlas-runtime-reconcile.timer
if [[ "${1:-}" != --host-only ]]; then
    /opt/aricoma-atlas/.venv/bin/python /opt/aricoma-atlas/scripts/deploy_checkpoint.py
fi

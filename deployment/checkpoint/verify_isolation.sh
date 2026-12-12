#!/usr/bin/env bash
# Synthetic Linux acceptance check. All link and filter changes are in a fresh namespace.
set -euo pipefail
cd /opt/aricoma-atlas
before=$(ip -j route show table main)
dns_before=$(sha256sum /etc/resolv.conf)
unshare --net -- .venv/bin/python -IB - <<'PY'
import os
import socket
import subprocess
import sys
from pathlib import Path

if os.stat('/proc/self/ns/net').st_ino == os.stat('/proc/1/ns/net').st_ino:
    raise SystemExit('Refusing to modify the host network')
sys.path.insert(0, str(Path('deployment/checkpoint').resolve()))
sys.path.insert(0, str(Path('atlas/vpn').resolve()))
from worker import protect

def ip(*args):
    subprocess.run(['ip', *args], check=True)

ip('link', 'set', 'lo', 'up')
ip('link', 'add', 'snx-xfrm', 'type', 'xfrm', 'if_id', '42')
ip('link', 'delete', 'snx-xfrm')
ip('addr', 'add', '192.0.2.10/32', 'dev', 'lo')

def reachable(uid, addr):
    child = os.fork()
    if child == 0:
        os.setgroups([])
        os.setgid(uid)
        os.setuid(uid)
        try:
            with socket.create_connection((addr, 22), timeout=.5):
                os._exit(0)
        except (TimeoutError, PermissionError):
            os._exit(1)
        except BaseException:
            os._exit(2)
    status = os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])
    if status not in (0, 1):
        raise SystemExit('Probe failed unexpectedly')
    return status == 0

with socket.socket() as v4, socket.socket(socket.AF_INET6) as v6:
    v4.bind(('192.0.2.10', 22))
    v6.bind(('::1', 22))
    v4.listen(8)
    v6.listen(8)
    # A fixture listening outside the tunnel must become unreachable.
    for address in ('192.0.2.10', '::1'):
        if not reachable(12002, address):
            raise SystemExit('Synthetic endpoint unavailable before filtering')
    protect({'hosts': {}, 'gateway_address': '192.0.2.1'}, ['192.0.2.10'])
    for uid in (12002, 12001):
        for address in ('192.0.2.10', '::1'):
            if reachable(uid, address):
                raise SystemExit('Traffic escaped the session policy')
PY
test "$before" = "$(ip -j route show table main)"
test "$dns_before" = "$(sha256sum /etc/resolv.conf)"
echo 'Synthetic IPv4/IPv6 fallback blocked. Host routes and resolver unchanged.'

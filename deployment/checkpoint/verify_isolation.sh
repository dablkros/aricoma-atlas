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
import fcntl
import select
import struct
from worker import protect, ready, tun_available, firewall_counts, route_snapshot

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
    if not tun_available():
        raise SystemExit('TUN unavailable')
    with open('/dev/net/tun', 'r+b', buffering=0) as tun:
        # TUNSETIFF with IFF_TUN | IFF_NO_PI in the disposable namespace.
        fcntl.ioctl(tun, 0x400454ca, struct.pack('16sH22x', b'snx-tun', 0x1001))
        ip('addr', 'add', '198.51.100.1/24', 'dev', 'snx-tun')
        ip('link', 'set', 'snx-tun', 'up')
        target = '198.51.100.10'
        if not ready([target], 'snx-tun'):
            raise SystemExit('Worker did not recognize the synthetic TUN route')
        path = route_snapshot(target, '198.51.100.1', 'snx-tun')
        if not path or path['prefix'] != 24:
            raise SystemExit('Bound route diagnostics missing')
        protect({'connectivity_test': True, 'hosts': {}, 'gateway_address': '192.0.2.1'}, ['192.0.2.10', target], ('snx-tun',))
        if reachable(0, target) or firewall_counts().get("tcp_out", 0) < 1:
            raise SystemExit('Missing authorized test packet counter')
        while select.select([tun], [], [], .1)[0]:
            tun.read(65535)
        # No peer responds. Verify only the authorized collector SYN reaches TUN.
        if reachable(12002, target):
            raise SystemExit('Unexpected fixture connection')
        observed = False
        while select.select([tun], [], [], .1)[0]:
            packet = tun.read(65535)
            if packet[0] >> 4 == 4 and packet[9] == 6 and packet[16:20] == socket.inet_aton(target):
                offset = 4 * (packet[0] & 15)
                observed |= packet[offset+2:offset+4] == b'\x00\x16'
        if not observed:
            raise SystemExit('Collector UID did not reach TUN on TCP/22')
    # Closing the descriptor removes the ephemeral interface.
    if subprocess.run(
            ['ip', 'link', 'show', 'dev', 'snx-tun'], capture_output=True).returncode == 0:
        raise SystemExit('TUN cleanup failed')
    for uid in (12002, 12001):
        for address in ('192.0.2.10', '::1'):
            if reachable(uid, address):
                raise SystemExit('Traffic escaped the session policy')
    if firewall_counts().get('output_drop', 0) < 4:
        raise SystemExit('Missing worker drop counters')
PY
test "$before" = "$(ip -j route show table main)"
test "$dns_before" = "$(sha256sum /etc/resolv.conf)"
echo 'Collector SYN observed on TUN. Synthetic IPv4/IPv6 fallback blocked. Host routes and resolver unchanged.'

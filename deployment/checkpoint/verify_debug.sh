#!/usr/bin/env bash
# No network, host mounts, customers or VPN sessions.
set -euo pipefail
docker run --rm -i --pull=never --network none --read-only --cap-drop ALL --cap-add NET_ADMIN \
    --device /dev/net/tun --security-opt no-new-privileges:true --ulimit core=0 \
    --tmpfs /lease:rw,nosuid,nodev,size=1m,mode=0700 --workdir /app \
    atlas-checkpoint-worker:6.7.2 python -B - <<'CHECK'
import fcntl
import socket
import struct
import subprocess
import time
import worker
from checkpoint import DEBUG_COUNTERS


def checksum(data):
    total = sum(struct.unpack("!%dH" % (len(data) // 2), data))
    while total > 65535:
        total = (total & 65535) + (total >> 16)
    return 65535 - total


def ipv4(src, dst, proto, length):
    header = struct.pack("!BBHHHBBH4s4s", 0x45, 0, length, 1, 0, 64, proto, 0,
                         socket.inet_aton(src), socket.inet_aton(dst))
    return header[:10] + struct.pack("!H", checksum(header)) + header[12:]


def example(port):
    quoted = ipv4("192.0.2.5", "192.0.2.4", 6, 60) + struct.pack("!HHI", 40000, port, 1)
    message = struct.pack("!BBHI", 3, 13, 0, 0) + quoted
    return (ipv4("192.0.2.1", "192.0.2.5", 1, 56) + message[:2] +
            struct.pack("!H", checksum(message)) + message[4:])


with open("/dev/net/tun", "r+b", buffering=0) as tun:
    fcntl.ioctl(tun, 0x400454ca, struct.pack("16sH22x", b"snx-tun", 0x1001))
    subprocess.run(["ip", "addr", "add", "192.0.2.5/24", "dev", "snx-tun"], check=True)
    subprocess.run(["ip", "link", "set", "snx-tun", "up"], check=True)
    worker.protect(dict(debug=True, connectivity_test=True, hosts={}, gateway_address="192.0.2.1"),
                   ["192.0.2.4"], ["snx-tun"])
    (worker.root / "ka_peer").write_text("192.0.2.1")
    worker.allow_keepalive("snx-tun", True)
    before = worker.firewall_counts()
    assert DEBUG_COUNTERS <= before.keys(), "Missing nftables counters"
    # Two local errors. Only one quotes the selected TCP port.
    for port in (22, 23):
        assert tun.write(example(port)) == 56
    expected = dict(rx56=2, rx56_icmp=2, rx56_icmp_drop=2, icmp56_3_13=2,
                    icmp_admin_prohibited=2, rx56_icmp_quotes_target=1)
    for _ in range(20):
        counts = worker.diagnostic_delta(before, worker.firewall_counts()).get("packets", {})
        if all(counts.get(k) == v for k, v in expected.items()):
            break
        time.sleep(.05)
    else:
        raise SystemExit(f"Unexpected synthetic counters: {counts}")
    print("OK: two 56-byte ICMP 3/13 drops, one quoted TCP/22 target.")
CHECK

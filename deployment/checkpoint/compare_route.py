"""Compare a standalone Linux route with an Atlas Test VPN result, without sending packets."""
import argparse
from ipaddress import IPv4Address, IPv4Interface
import json
import subprocess


def ip(*args):
    return json.loads(subprocess.check_output(
        ["ip", "-j", "-4", *args], text=True, timeout=4, stderr=subprocess.DEVNULL
    ))[0]


def local_route(target):
    route = ip("route", "get", str(target), "ipproto", "tcp", "dport", "22")
    dev = route["dev"]
    source = IPv4Address(route["prefsrc"])
    link = ip("addr", "show", "dev", dev)
    prefix = next(a["prefixlen"] for a in link["addr_info"] if a["local"] == str(source))
    return {
        "interface": dev,
        "source": IPv4Interface(f"{source}/{prefix}"),
        "gateway": IPv4Address(route["gateway"]) if route.get("gateway") else None,
        "mtu": link["mtu"],
    }


def compare(local, atlas):
    rows = []
    for key in ("interface", "source", "gateway", "mtu"):
        a, b = local[key], atlas[key]
        status = "same" if a == b else "different"
        if key == "source" and a != b and a.network == b.network:
            status = "different address, same prefix"
        rows.append((key, str(a if a is not None else "direct"),
                     str(b if b is not None else "direct"), status))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=IPv4Address)
    parser.add_argument("--atlas-source", type=IPv4Interface, required=True, metavar="IP/PREFIX")
    parser.add_argument("--atlas-interface", choices=["snx-tun", "snx-xfrm"], required=True)
    parser.add_argument("--atlas-mtu", type=int, required=True)
    parser.add_argument("--atlas-gateway", type=IPv4Address, help="Omit for a direct route")
    args = parser.parse_args()
    try:
        local = local_route(args.target)
    except (OSError, ValueError, KeyError, TypeError, IndexError, StopIteration, subprocess.SubprocessError):
        parser.error("Cannot read the local IPv4 route or interface. Check iproute2 and VPN state.")
    atlas = dict(source=args.atlas_source, interface=args.atlas_interface,
                 mtu=args.atlas_mtu, gateway=args.atlas_gateway)
    print(f"TCP/22 route for {args.target}")
    for row in [("Field", "Standalone", "Atlas", "Comparison"), *compare(local, atlas)]:
        print("{:<12} {:<20} {:<20} {}".format(*row))


if __name__ == "__main__":
    main()

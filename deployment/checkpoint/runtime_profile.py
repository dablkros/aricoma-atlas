"""Read the saved customer profile without accepting runtime template options."""
from contextlib import closing
import ipaddress
import json
from pathlib import Path
import socket
import sqlite3

REGISTRY = Path('/opt/aricoma-atlas/.runtime/vpn/connections.sqlite3')


def public_ipv4(value):
    address = ipaddress.IPv4Address(value)
    if not address.is_global or address.is_multicast:
        raise ValueError('gateway_or_auth_destination_not_public')
    return str(address)


def addresses(host):
    resolved = {item[4][0] for item in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)}
    return min(public_ipv4(ip) for ip in resolved)


def gateway_address(name, override):
    return addresses(name) if override is None else public_ipv4(override)


def load_profile(request):
    if request.discover:
        return {'gateway': request.gateway, 'port': request.port, 'hosts': {},
                'gateway_address': gateway_address(request.gateway, request.gateway_ipv4),
                'targets': [], 'discovery': True}
    with closing(sqlite3.connect(f'file:{REGISTRY}?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute('SELECT * FROM vpn_connections WHERE connection_id = ?', (request.profile,)).fetchone()
    if row is None or any((row['tenant_id'] != request.tenant,
                           row['gateway_host'] != request.gateway,
                           (row['gateway_port'] or 443) != request.port,
                           row['driver'] != 'checkpoint-snx',
                           row['administrative_status'] != 'enabled')):
        raise ValueError('profile_not_authorized')
    tunnel, transport, ike = row["tunnel_type"], row["transport_type"], row["ike_version"]
    if not ((row["protocol"] == "ipsec" and tunnel == "ipsec"
             and transport in ("udp", "auto", "kernel", "tcpt") and ike in ("auto", "1", "2"))
            or (row["protocol"] == "ssl-vpn" and tunnel == "ssl" and transport is None and ike is None)):
        raise ValueError("invalid_tunnel_options")
    from request import host
    login = row['checkpoint_login']
    import re
    if not isinstance(login, str) or not re.fullmatch(r'vpn_[a-zA-Z0-9_-]{1,120}', login):
        raise ValueError('profile_requires_method_selection')
    domains = json.loads(row['checkpoint_auth_hosts'])
    if not isinstance(domains, list) or len(domains) > 64:
        raise ValueError('invalid_auth_domains')
    browser = row['checkpoint_browser']
    if browser not in ('isolated', 'ssh'):
        raise ValueError('invalid_browser')
    hosts = {request.gateway: gateway_address(request.gateway, row['checkpoint_gateway_ipv4'])}
    for domain in domains:
        name = host(domain)
        if browser == 'isolated' and name not in hosts:
            hosts[name] = addresses(name)
    prefixes = [ipaddress.ip_network(value) for value in json.loads(row['allowed_prefixes_json'])]
    if prefixes and any(not any(ipaddress.ip_address(target) in prefix for prefix in prefixes) for target in request.targets):
        raise ValueError('target_outside_profile')
    return {'gateway': request.gateway, 'port': request.port, 'login': login,
            'tunnel_type': tunnel, 'transport_type': transport, 'ike_version': ike,
            'browser': browser, 'destinations': list(dict.fromkeys([request.gateway, *domains])),
            'gateway_address': hosts[request.gateway], 'hosts': hosts,
            'targets': list(request.targets), 'discovery': False}

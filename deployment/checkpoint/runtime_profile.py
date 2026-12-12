"""Read the saved customer profile without accepting runtime template options."""
from contextlib import closing
import ipaddress
import json
from pathlib import Path
import socket
import sqlite3

REGISTRY = Path('/opt/aricoma-atlas/.runtime/vpn/connections.sqlite3')


def addresses(host):
    resolved = {item[4][0] for item in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)}
    if not resolved or any(not ipaddress.IPv4Address(ip).is_global or ipaddress.IPv4Address(ip).is_multicast for ip in resolved):
        raise ValueError('gateway_or_auth_destination_not_public')
    return sorted(resolved)[0]


def load_profile(request):
    if request.discover:
        return {'gateway': request.gateway, 'port': request.port, 'hosts': {},
                'gateway_address': addresses(request.gateway), 'targets': [], 'discovery': True}
    with closing(sqlite3.connect(f'file:{REGISTRY}?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute('SELECT * FROM vpn_connections WHERE connection_id = ?', (request.profile,)).fetchone()
    if row is None or any((row['tenant_id'] != request.tenant,
                           row['gateway_host'] != request.gateway,
                           (row['gateway_port'] or 443) != request.port,
                           row['driver'] != 'checkpoint-snx',
                           row['administrative_status'] != 'enabled')):
        raise ValueError('profile_not_authorized')
    from request import host
    login = row['checkpoint_login']
    import re
    if not isinstance(login, str) or not re.fullmatch(r'vpn_[a-zA-Z0-9_-]{1,120}', login):
        raise ValueError('profile_requires_method_selection')
    domains = json.loads(row['checkpoint_auth_hosts'])
    if not isinstance(domains, list) or len(domains) > 64:
        raise ValueError('invalid_auth_domains')
    hosts = {host(domain): addresses(host(domain)) for domain in {request.gateway, *domains}}
    prefixes = [ipaddress.ip_network(value) for value in json.loads(row['allowed_prefixes_json'])]
    if prefixes and any(not any(ipaddress.ip_address(target) in prefix for prefix in prefixes) for target in request.targets):
        raise ValueError('target_outside_profile')
    return {'gateway': request.gateway, 'port': request.port, 'login': login,
            'gateway_address': hosts[request.gateway], 'hosts': hosts,
            'targets': list(request.targets), 'discovery': False}

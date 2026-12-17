"""Strict host API validation. No caller-supplied Docker parameters."""
from dataclasses import dataclass
import ipaddress
import re


def host(value):
    if not isinstance(value, str) or len(value) > 253 or not re.fullmatch(
        r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}', value
    ):
        raise ValueError('invalid_gateway')
    return value


@dataclass(frozen=True)
class Request:
    profile: str
    tenant: int
    admin: str
    gateway: str
    port: int
    discover: bool
    targets: tuple[str, ...]
    testing: bool
    job: str
    gateway_ipv4: str | None = None
    stability_test: bool = False
    debug: bool = False
    cli: bool = False

    @classmethod
    def parse(cls, raw):
        required = {'profile', 'tenant', 'admin', 'gateway', 'port'}
        if not isinstance(raw, dict) or not required <= raw.keys() or raw.keys() - required - {'discover', 'targets', 'test_target', 'job', 'gateway_ipv4', 'stability_test', 'debug', 'cli'}:
            raise ValueError('invalid_request_fields')
        if not isinstance(raw['profile'], str) or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', raw['profile']) or len(raw['profile']) > 100:
            raise ValueError('invalid_profile')
        if type(raw['tenant']) is not int or raw['tenant'] <= 0:
            raise ValueError('invalid_tenant')
        if not isinstance(raw['admin'], str) or not re.fullmatch(r'[a-zA-Z0-9_.@-]{1,64}', raw['admin']):
            raise ValueError('invalid_admin')
        if type(raw['port']) is not int or not 1 <= raw['port'] <= 65535:
            raise ValueError('invalid_port')
        discovery = raw.get('discover', False)
        if type(discovery) is not bool:
            raise ValueError('invalid_operation')
        if 'gateway_ipv4' in raw and (not discovery or not isinstance(raw['gateway_ipv4'], str)):
            raise ValueError('invalid_gateway_override')
        testing = 'test_target' in raw
        stability = raw.get('stability_test', False)
        if type(stability) is not bool or ('stability_test' in raw and not testing):
            raise ValueError('invalid_stability_test')
        debug = raw.get("debug", False)
        if type(debug) is not bool or ("debug" in raw and (not testing or stability)):
            raise ValueError("invalid_debug")
        cli = raw.get("cli", False)
        if type(cli) is not bool or ("cli" in raw and not debug):
            raise ValueError("invalid_cli")
        if sum((discovery, testing, 'targets' in raw)) != 1:
            raise ValueError('ambiguous_operation')
        targets = [raw['test_target']] if testing else raw.get('targets', [])
        if not isinstance(targets, list) or len(targets) > 128 or (not discovery and not targets):
            raise ValueError('invalid_targets')
        normalized = []
        for value in targets:
            if not isinstance(value, str):
                raise ValueError('invalid_target')
            address = ipaddress.IPv4Address(value)
            if address.is_loopback or address.is_link_local or address.is_multicast or address.is_unspecified:
                raise ValueError('invalid_target')
            normalized.append(str(address))
        if not discovery and 'job' not in raw:
            raise ValueError('missing_job')
        job = raw.get('job', 'discovery')
        if not isinstance(job, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}', job):
            raise ValueError('invalid_job')
        return cls(raw['profile'], raw['tenant'], raw['admin'], host(raw['gateway']),
                   raw['port'], discovery, tuple(normalized), testing, job, raw.get('gateway_ipv4'), stability, debug, cli)

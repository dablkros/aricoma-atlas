"""Server-owned Docker templates for disposable Check Point sessions.

This module is installed root-owned alongside the host Runtime Manager.
Only this module talks to the Docker Engine. No Docker options come from RPC.
"""
from dataclasses import dataclass
from pathlib import Path
import re
import stat

MANAGED = 'org.aricoma.atlas.checkpoint'
COMPONENT = 'atlas.component'
SESSION = 'atlas.session_id'
ROOT = Path('/run/atlas-checkpoint')
HOST_KEYS = Path('/etc/atlas-checkpoint-known-hosts')


def tenant_keys(tenant):
    # Only the broker's registry-checked tenant may select a trust file.
    # The worker has write access to /lease, so never use its policy file for this.
    if type(tenant) is not int or tenant <= 0:
        raise ValueError('invalid_tenant')
    path = HOST_KEYS / str(tenant)
    for entry, expected in ((HOST_KEYS, stat.S_ISDIR), (path, stat.S_ISREG)):
        try:
            meta = entry.lstat()
        except FileNotFoundError:
            return None
        if not expected(meta.st_mode) or meta.st_uid != 0 or meta.st_mode & 0o022:
            raise ValueError('unsafe_tenant_host_keys')
    return path


ROLES = ('browser', 'collector', 'worker')
IMAGES = {role: f'atlas-checkpoint-{role}:6.7.2' for role in ROLES}


@dataclass(frozen=True)
class Limits:
    cpus: float = 2
    memory: str = '1g'
    pids: int = 256


def tun_preflight():
    import os
    import stat
    try:
        device = os.stat("/dev/net/tun", follow_symlinks=False)
        if not stat.S_ISCHR(device.st_mode) or device.st_rdev != os.makedev(10, 200):
            raise ValueError("tun_unavailable")
    except OSError as exc:
        raise ValueError("tun_unavailable") from exc


class Runtime:
    def __init__(self, client=None, root=ROOT, limits=Limits()):
        if client is None:
            import docker
            client = docker.DockerClient(base_url='unix:///var/run/docker.sock', timeout=35)
        import os
        if limits == Limits():
            limits = Limits(float(os.environ.get('ATLAS_RUNTIME_CPUS', '2')),
                            os.environ.get('ATLAS_RUNTIME_MEMORY', '1g'),
                            int(os.environ.get('ATLAS_RUNTIME_PIDS', '256')))
        if not (0.25 <= limits.cpus <= 16 and 64 <= limits.pids <= 2048
                and re.fullmatch(r'[1-9][0-9]{0,4}[mg]', limits.memory)):
            raise ValueError('invalid_resource_limits')
        self.client, self.root, self.limits = client, Path(root), limits

    @staticmethod
    def key(value):
        if not isinstance(value, str) or not re.fullmatch('[a-f0-9]{32}', value):
            raise ValueError('invalid_session')
        return value

    def labels(self, key, role):
        return {MANAGED: key, SESSION: key, COMPONENT: role}

    def owned(self, resource, key, role):
        labels = resource.attrs.get('Labels') or resource.attrs.get('Config', {}).get('Labels') or {}
        return all(labels.get(k) == v for k, v in self.labels(key, role).items())

    def launch(self, role, key, *, tenant=None):
        self.key(key)
        if role not in ROLES:
            raise ValueError('invalid_role')
        folder = self.root / key
        mount = folder if role == 'worker' else folder / role
        if folder.is_symlink() or mount.is_symlink() or not mount.is_dir():
            raise ValueError('invalid_session_directory')
        # Lookup first. Jobs never pull an image from a registry.
        image = self.client.images.get(IMAGES[role])
        name = f'atlas-{role}-{key}'
        network_name = f'atlas-vpn-{key}'
        import json
        policy = json.loads((folder / 'policy').read_text())
        needs_tun = (role == 'worker' and not policy.get('discovery') and
                     (policy.get('tunnel_type') == 'ssl' or policy.get('transport_type') in ('udp', 'tcpt', 'auto')))
        if needs_tun:
            tun_preflight()
        if role == 'worker':
            network = self.client.networks.create(
                network_name, driver='bridge', check_duplicate=True,
                enable_ipv6=False, labels=self.labels(key, 'network'),
                options={'com.docker.network.bridge.enable_icc': 'false'},
            )
            network_mode = network.id
        else:
            worker = self.client.containers.get(f'atlas-worker-{key}')
            worker.reload()
            if not self.owned(worker, key, 'worker') or worker.status != 'running':
                raise ValueError('session_worker_unavailable')
            network_mode = f'container:{worker.id}'
        from docker.types import LogConfig, Ulimit
        kwargs = dict(
            name=name, detach=True, network_mode=network_mode,
            labels=self.labels(key, role), read_only=True, init=True,
            cap_drop=['ALL'], security_opt=['no-new-privileges:true'],
            pids_limit=self.limits.pids, nano_cpus=int(self.limits.cpus * 1_000_000_000),
            mem_limit=self.limits.memory, memswap_limit=self.limits.memory,
            ulimits=[Ulimit(name='core', soft=0, hard=0)],
            log_config=LogConfig(type='none'),
            tmpfs={'/tmp': 'rw,nosuid,nodev,size=256m,mode=1777'},
            volumes={str(mount): {'bind': '/lease', 'mode': 'rw'}},
            user={'worker': '0:0', 'browser': '12001:12001', 'collector': '12002:12002'}[role],
        )
        kwargs['labels'].update({'atlas.job_id': str(policy.get('job', 'discovery')), 'atlas.tenant_id': str(policy.get('tenant', ''))})
        if role == 'worker':
            if needs_tun:
                kwargs['devices'] = ['/dev/net/tun:/dev/net/tun:rw']
            # New XFRM links inherit these per-namespace defaults. /proc/sys stays read-only.
            kwargs.update(cap_add=['NET_ADMIN'], sysctls={
                'net.ipv4.ip_forward': '0',
                'net.ipv4.conf.default.rp_filter': '2',
                'net.ipv4.conf.default.promote_secondaries': '1',
                'net.ipv4.conf.default.disable_policy': '0',
            }, extra_hosts={policy['gateway']: policy['gateway_address']})
            kwargs['tmpfs']['/run'] = 'rw,nosuid,nodev,size=16m'
        if role == 'collector':
            keys = tenant_keys(tenant)
            if keys is not None:
                kwargs['volumes'][str(keys)] = {'bind': '/run/atlas/ssh/known_hosts', 'mode': 'ro'}
        if role == 'browser':
            # Docker SDK expects the JSON content here, not a CLI file path.
            profile = Path(__file__).with_name('browser-seccomp.json').read_text()
            kwargs['security_opt'].append('seccomp=' + profile)
            kwargs['shm_size'] = '256m'
        try:
            container = self.client.containers.create(image.id, **kwargs)
            container.start()
            return container.id
        except BaseException:
            if role == 'worker':
                # A partially created container may still hold the network.
                self.destroy(key)
            raise

    def alive(self, key, role="worker"):
        self.key(key)
        from docker.errors import NotFound
        if role not in ROLES:
            raise ValueError('invalid_role')
        try:
            container = self.client.containers.get(f'atlas-{role}-{key}')
        except NotFound:
            return False
        return self.owned(container, key, role) and container.status == 'running'

    def remove_role(self, key, role):
        self.key(key)
        if role not in ROLES:
            raise ValueError('invalid_role')
        for container in self.client.containers.list(all=True, filters={'label': f'{MANAGED}={key}'}):
            if self.owned(container, key, role):
                container.stop(timeout=5)
                container.remove(force=True)

    def destroy(self, key):
        self.key(key)
        # Do not release the session if cleanup fails. Reconciliation retries it.
        for role in ROLES:
            self.remove_role(key, role)
        for network in self.client.networks.list(filters={'label': f'{MANAGED}={key}'}):
            if self.owned(network, key, 'network'):
                network.remove()

    def reconcile(self):
        keys = set()
        for resource in (*self.client.containers.list(all=True, filters={'label': MANAGED}),
                         *self.client.networks.list(filters={'label': MANAGED})):
            labels = resource.attrs.get('Labels') or resource.attrs.get('Config', {}).get('Labels') or {}
            key = labels.get(SESSION, '')
            if re.fullmatch('[a-f0-9]{32}', key) and labels.get(MANAGED) == key:
                keys.add(key)
        for key in keys:
            self.destroy(key)

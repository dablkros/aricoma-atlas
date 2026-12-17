import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / 'deployment/checkpoint'


def module(name):
    spec = importlib.util.spec_from_file_location('checkpoint_' + name, DIRECTORY / (name + '.py'))
    value = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = value
    spec.loader.exec_module(value)
    return value


class RuntimeManagerTests(unittest.TestCase):
    def test_debug_is_only_for_one_interactive_target(self):
        parse = module("request").Request.parse
        base = dict(profile="example", tenant=1, admin="admin", gateway="vpn.example.org",
                    port=443, job="test", debug=True)
        test = dict(base, test_target="192.0.2.1")
        self.assertTrue(parse(test).debug)
        self.assertTrue(parse(dict(test, cli=True)).cli)
        for invalid in (dict(test, cli=1), dict(test, debug=False, cli=True), dict(test, debug=1), dict(test, stability_test=True),
                        dict(base, discover=True), dict(base, targets=["192.0.2.1"])):
            with self.assertRaises(ValueError):
                parse(invalid)

    def test_existing_registry_migrates_atomically(self):
        import sqlite3
        from atlas.vpn.store import SQLiteVPNConnectionStore
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteVPNConnectionStore(Path(directory) / "registry.db")
            with store.database() as db:
                db.execute("ALTER TABLE vpn_connections DROP COLUMN checkpoint_login")
                db.execute("ALTER TABLE vpn_connections DROP COLUMN checkpoint_auth_hosts")
                for col in ("transport_type", "tunnel_type", "ike_version"):
                    db.execute(f"ALTER TABLE vpn_connections DROP COLUMN {col}")
                db.execute("ALTER TABLE vpn_connections DROP COLUMN checkpoint_browser")
                db.execute("ALTER TABLE vpn_connections DROP COLUMN checkpoint_gateway_ipv4")
                db.execute("DELETE FROM vpn_registry_migrations WHERE version>=2")
                db.execute("CREATE TRIGGER refuse BEFORE INSERT ON vpn_registry_migrations "
                           "BEGIN SELECT RAISE(ABORT, 'fixture'); END")
            with sqlite3.connect(store.path) as db:
                with self.assertRaises(sqlite3.IntegrityError), db:
                    store._migrate(db)
                names = {row[1] for row in db.execute("PRAGMA table_info(vpn_connections)")}
                self.assertNotIn("checkpoint_login", names)
                db.execute("DROP TRIGGER refuse")
            db.close()
            with store.database() as db:
                self.assertEqual(db.execute("SELECT max(version) FROM vpn_registry_migrations").fetchone()[0], 5)

    def test_api_rejects_docker_fields_and_ambiguous_operations(self):
        Request = module('request').Request
        raw = dict(profile='example', tenant=1, admin='admin', gateway='vpn.example.org', port=443, discover=True)
        self.assertTrue(Request.parse(raw).discover)
        for extra in ({'image': 'evil'}, {'command': 'sh'}, {'mounts': ['/']},
                      {'cap_add': ['SYS_ADMIN']}, {'network': 'host'}, {'targets': ['10.0.0.1']}):
            with self.assertRaises(ValueError):
                Request.parse(dict(raw, **extra))
        for field, value in [('tenant', True), ('port', True), ('profile', '../escape'),
                             ('gateway', '127.0.0.1'), ('discover', 'true')]:
            with self.assertRaises(ValueError):
                Request.parse(dict(raw, **{field: value}))

    def test_sdk_uses_fixed_templates_and_private_namespace(self):
        runtime = module('runtime')
        key = 'a' * 32
        client = Mock()
        client.images.get.return_value.id = 'sha256:fixture'
        worker = client.containers.get.return_value
        worker.id = 'b' * 64
        worker.status = 'running'
        worker.attrs = {'Config': {'Labels': {runtime.MANAGED: key, runtime.SESSION: key, runtime.COMPONENT: 'worker'}}}
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / key
            (folder / 'browser').mkdir(parents=True)
            (folder / 'collector').mkdir()
            (folder / 'policy').write_text(json.dumps({'gateway': 'vpn.example.org', 'gateway_address': '8.8.8.8'}))
            manager = runtime.Runtime(client, Path(directory))
            for role in ('worker', 'browser', 'collector'):
                with patch.object(runtime, 'tenant_keys', return_value=Path('/etc/atlas-checkpoint-known-hosts/7')) as keys:
                    manager.launch(role, key, tenant=7)
                if role == 'collector':
                    keys.assert_called_once_with(7)
                else:
                    keys.assert_not_called()
                args = client.containers.create.call_args
                self.assertEqual(args.args, ('sha256:fixture',))
                options = args.kwargs
                if role == 'collector':
                    self.assertEqual(options['volumes']['/etc/atlas-checkpoint-known-hosts/7'],
                                     {'bind': '/run/atlas/ssh/known_hosts', 'mode': 'ro'})
                self.assertNotIn('ports', options)
                self.assertNotIn('privileged', options)
                self.assertEqual(options['cap_drop'], ['ALL'])
                security = options['security_opt']
                self.assertEqual(security[0], 'no-new-privileges:true')
                if role == 'browser':
                    self.assertEqual(options['user'], '12001:12001')
                    self.assertTrue(security[1].startswith('seccomp='))
                    profile = json.loads(security[1].removeprefix('seccomp='))
                    self.assertEqual(profile['defaultAction'], 'SCMP_ACT_ERRNO')
                    rules = [r for r in profile['syscalls'] if not r.get('includes', {}).get('caps')
                             and r['action'] == 'SCMP_ACT_ALLOW']
                    for syscall in ('mount', 'setns', 'bpf'):
                        self.assertFalse(any(syscall in r['names'] for r in rules))
                    unshare = [r['args'] for r in rules if 'unshare' in r['names']]
                    self.assertEqual(unshare, [[dict(index=0, value=0x10000000, op='SCMP_CMP_EQ')]])
                    clones = [r['args'][0] for r in rules if 'clone' in r['names']]
                    self.assertTrue(all(arg['op'] == 'SCMP_CMP_MASKED_EQ' for arg in clones))
                    self.assertIn(0x70000000, [arg.get('valueTwo') for arg in clones])
                else:
                    self.assertEqual(len(security), 1)
                if role == 'worker':
                    self.assertTrue(options['read_only'])
                    self.assertEqual(options['cap_add'], ['NET_ADMIN'])
                    self.assertEqual(options['sysctls'], {
                        'net.ipv4.ip_forward': '0',
                        'net.ipv4.conf.default.rp_filter': '2',
                        'net.ipv4.conf.default.promote_secondaries': '1',
                        'net.ipv4.conf.default.disable_policy': '0',
                    })
                else:
                    self.assertNotIn('sysctls', options)
                    self.assertNotIn('cap_add', options)
                    self.assertNotIn('devices', options)
                    self.assertEqual(options['network_mode'], 'container:' + worker.id)
                    self.assertNotIn('docker.sock', str(options))
            self.assertEqual(client.containers.create.return_value.start.call_count, 3)
            client.containers.run.assert_not_called()
            worker.attrs['Config']['Labels'][runtime.SESSION] = 'c' * 32
            with self.assertRaises(ValueError):
                manager.launch('collector', key)

    def test_collector_keys_reject_cross_tenant_paths_and_unsafe_files(self):
        import stat
        runtime = module("runtime")
        directory = Mock(st_mode=stat.S_IFDIR | 0o700, st_uid=0)
        regular = Mock(st_mode=stat.S_IFREG | 0o644, st_uid=0)
        with patch.object(Path, "lstat", side_effect=[directory, regular]):
            self.assertEqual(runtime.tenant_keys(7), runtime.HOST_KEYS / "7")
        with patch.object(Path, "lstat", side_effect=[directory, FileNotFoundError()]):
            self.assertIsNone(runtime.tenant_keys(9))
        for value in (None, True, "../7", -1):
            with self.assertRaises(ValueError):
                runtime.tenant_keys(value)
        for mode, uid in ((stat.S_IFLNK, 0), (stat.S_IFREG | 0o666, 0), (stat.S_IFREG | 0o644, 12002)):
            with patch.object(Path, "lstat", side_effect=[directory, Mock(st_mode=mode, st_uid=uid)]):
                with self.assertRaises(ValueError):
                    runtime.tenant_keys(7)

    def test_tun_rejects_regular_file_and_missing_device(self):
        runtime = module("runtime")
        with patch("os.stat", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(ValueError, "tun_unavailable"):
                runtime.tun_preflight()
        with patch("os.stat", return_value=Mock(st_mode=0o100600)):
            with self.assertRaisesRegex(ValueError, "tun_unavailable"):
                runtime.tun_preflight()

    def test_tun_preflight_and_mapping(self):
        runtime = module("runtime")
        key = "a" * 32
        client = Mock()
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / key
            folder.mkdir()
            policy = dict(gateway="vpn.example.org", gateway_address="8.8.8.8", transport_type="udp")
            (folder / "policy").write_text(json.dumps(policy))
            manager = runtime.Runtime(client, Path(directory))
            with patch.object(runtime, "tun_preflight", side_effect=ValueError("tun_unavailable")):
                with self.assertRaisesRegex(ValueError, "tun_unavailable"):
                    manager.launch("worker", key)
            client.networks.create.assert_not_called()
            for tunnel, mode, needed in (("ipsec", "udp", True), ("ipsec", "auto", True),
                                         ("ipsec", "tcpt", True), ("ssl", None, True), ("ipsec", "kernel", False)):
                (folder / "policy").write_text(json.dumps(dict(policy, tunnel_type=tunnel, transport_type=mode)))
                with patch.object(runtime, "tun_preflight") as preflight:
                    manager.launch("worker", key)
                    self.assertEqual(preflight.called, needed)
                opts = client.containers.create.call_args.kwargs
                self.assertEqual(opts.get("devices", []), ["/dev/net/tun:/dev/net/tun:rw"] if needed else [])
                self.assertEqual(opts["cap_add"], ["NET_ADMIN"])
                self.assertEqual(opts["network_mode"], client.networks.create.return_value.id)
                self.assertNotIn("privileged", opts)

    def test_missing_image_cannot_trigger_pull(self):
        from docker.errors import ImageNotFound
        runtime = module('runtime')
        client = Mock()
        client.images.get.side_effect = ImageNotFound('missing')
        with tempfile.TemporaryDirectory() as directory:
            key = 'b' * 32
            (Path(directory) / key).mkdir()
            with self.assertRaises(ImageNotFound):
                runtime.Runtime(client, directory).launch('worker', key)
        client.images.pull.assert_not_called()
        client.networks.create.assert_not_called()
        client.containers.run.assert_not_called()

    def test_cleanup_order_and_ownership(self):
        runtime = module('runtime')
        client = Mock()
        key = 'a' * 32
        manager = runtime.Runtime(client)
        roles = []
        for role in ('worker', 'collector', 'browser'):
            container = Mock()
            container.attrs = {'Config': {'Labels': manager.labels(key, role)}}
            container.stop.side_effect = lambda *, timeout, role=role: roles.append(role)
            roles.append(container)
        containers = roles[:]
        roles.clear()
        unrelated = Mock(attrs={'Config': {'Labels': {}}})
        client.containers.list.return_value = [*containers, unrelated]
        network = Mock(attrs={'Labels': manager.labels(key, 'network')})
        client.networks.list.return_value = [network]
        manager.destroy(key)
        self.assertEqual(roles, ['browser', 'collector', 'worker'])
        unrelated.remove.assert_not_called()
        network.remove.assert_called_once()

    def test_profile_is_bound_to_tenant_and_saved_method(self):
        import sqlite3
        from types import SimpleNamespace
        request_module = module('request')
        profile = module('runtime_profile')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'registry.sqlite3'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE vpn_connections (connection_id, tenant_id, gateway_host, gateway_port, driver, administrative_status, checkpoint_login, checkpoint_auth_hosts, allowed_prefixes_json, checkpoint_gateway_ipv4, checkpoint_browser, protocol, tunnel_type, transport_type, ike_version)')
                db.execute('INSERT INTO vpn_connections VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                           ('example', 1, 'vpn.example.org', 443, 'checkpoint-snx', 'enabled',
                            'vpn_saml', '["login.example.org"]', '["10.20.0.0/16"]', None, 'isolated', 'ipsec', 'ipsec', 'udp', 'auto'))
            raw = dict(profile='example', tenant=1, admin='admin', gateway='vpn.example.org',
                       port=443, targets=['10.20.1.1'], job='job-1')
            with patch.object(profile, 'REGISTRY', path), patch.object(profile, 'addresses', return_value='8.8.8.8'), patch.dict(sys.modules, {'request': request_module}):
                saved = profile.load_profile(request_module.Request.parse(raw))
                self.assertEqual(saved['login'], 'vpn_saml')
                self.assertEqual(saved['transport_type'], 'udp')
                self.assertEqual(set(saved['hosts']), {'vpn.example.org', 'login.example.org'})
                with sqlite3.connect(path) as db:
                    db.execute("UPDATE vpn_connections SET checkpoint_browser = 'ssh'")
                db.close()
                with patch.object(profile, 'addresses', return_value='8.8.8.8') as dns:
                    local = profile.load_profile(request_module.Request.parse(raw))
                    self.assertEqual(local['browser'], 'ssh')
                    self.assertEqual(local['destinations'], ['vpn.example.org', 'login.example.org'])
                    dns.assert_called_once_with('vpn.example.org')
                for changed in ({'tenant': 2}, {'gateway': 'other.example.org'}, {'targets': ['10.30.0.1']}):
                    with self.assertRaises(ValueError):
                        profile.load_profile(request_module.Request.parse(dict(raw, **changed)))

    def test_manual_gateway_discovery_and_saved_leases(self):
        from atlas.vpn.models import VPNConnectionCreate
        from atlas.vpn.store import SQLiteVPNConnectionStore
        profile = module('runtime_profile')
        request = module('request')
        raw = dict(profile='example', tenant=1, admin='admin', gateway='vpn.example.org', port=443)
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {'request': request}), \
                patch.object(profile, 'addresses', return_value='1.1.1.1') as dns, \
                patch.object(profile, 'REGISTRY', Path(directory) / 'registry.sqlite3'):
            for ip in ('10.0.0.1', '127.0.0.1', '224.0.0.1', '::1', 'invalid', '169.254.169.254'):
                with self.assertRaises(ValueError):
                    profile.load_profile(request.Request.parse(dict(raw, discover=True, gateway_ipv4=ip)))
            discovery = profile.load_profile(request.Request.parse(dict(raw, discover=True, gateway_ipv4='8.8.8.8')))
            self.assertEqual(discovery['gateway_address'], '8.8.8.8')
            dns.assert_not_called()
            SQLiteVPNConnectionStore(profile.REGISTRY).create(VPNConnectionCreate(
                connection_id='example', name='Example', tenant_id=1, vendor='checkpoint',
                protocol='ipsec', driver='checkpoint-snx', gateway_host=raw['gateway'],
                checkpoint_gateway_ipv4='8.8.8.8', auth_method='interactive_saml',
                checkpoint_login='vpn_saml', checkpoint_auth_hosts=[raw['gateway'], 'login.example.org'],
                administrative_status='enabled', management_vrf_id=1, allowed_prefixes=[],
                secret_ref='vpn/connections/example'), 'example')
            for operation in (dict(test_target='10.1.1.1'), dict(targets=['10.1.1.1'])):
                frame = dict(raw, job='job', **operation)
                with self.assertRaises(ValueError):
                    request.Request.parse(dict(frame, gateway_ipv4='1.1.1.1'))
                saved = profile.load_profile(request.Request.parse(frame))
                self.assertEqual(saved['gateway'], raw['gateway'])
                self.assertEqual(saved['gateway_address'], '8.8.8.8')
                self.assertEqual(saved['hosts'], {raw['gateway']: '8.8.8.8', 'login.example.org': '1.1.1.1'})
                dns.assert_called_once_with('login.example.org')
                dns.reset_mock()

    def test_discovery_does_not_require_a_saved_profile(self):
        profile = module('runtime_profile')
        request = module('request').Request.parse(dict(profile='new', tenant=1, admin='admin',
                                                     gateway='vpn.example.org', port=443, discover=True))
        with patch.object(profile, 'addresses', return_value='8.8.8.8'):
            result = profile.load_profile(request)
        self.assertTrue(result['discovery'])
        self.assertEqual(result['targets'], [])

    def test_discovery_socket_reports_stage_without_exception_details(self):
        import io
        import socket
        from contextlib import redirect_stderr
        from docker.errors import ImageNotFound
        broker = module('broker')
        request = dict(profile='example', tenant=1, admin='admin', gateway='vpn.example.org',
                       port=443, discover=True)
        for expected, failure in [('dns_failed', socket.gaierror('private-token')),
                                  ('gateway_denied', ValueError('private-token')),
                                  ('image_missing', ImageNotFound('private-token')),
                                  ('launch_failed', RuntimeError('private-token')),
                                  ('filter_failed', None), ('success', None)]:
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as directory:
                def launch(role, key, folder, network, uid):
                    if failure:
                        raise failure
                    (folder / 'done').touch()
                    if expected == 'success':
                        (folder / 'methods').write_text('{"methods":["vpn_demo"]}')
                        (folder / 'filtered').touch()
                    else:
                        (folder / 'filter_failed').touch()
                        (folder / 'failed').touch()
                    return 'a' * 64

                client, server = socket.socketpair()
                log = io.StringIO()
                with client, server, redirect_stderr(log), patch.object(broker, 'ROOT', Path(directory)), \
                        patch.object(broker, 'load_profile', return_value={'hosts': {}},
                                     side_effect=failure if expected in ('dns_failed', 'gateway_denied') else None), \
                        patch.object(broker, 'launch', launch), patch.object(broker.os, 'chown'), \
                        patch.object(broker, 'cleanup'), patch.object(broker.time, 'sleep'):
                    client.settimeout(1)
                    client.sendall((json.dumps(request) + '\n').encode())
                    broker.lease(server)
                    result = json.loads(client.recv(1024))
                    self.assertNotIn('private-token', log.getvalue())
                    self.assertEqual(result, {'methods': ['vpn_demo']} if expected == 'success'
                                     else {'error': expected})
                    self.assertFalse(list(Path(directory).iterdir()))

    def test_gateway_dns_rejects_mixed_public_and_private_answers(self):
        profile = module('runtime_profile')
        with patch.object(profile.socket, 'getaddrinfo', return_value=[
            (None, None, None, None, ('8.8.8.8', 443)),
            (None, None, None, None, ('127.0.0.1', 443)),
        ]):
            with self.assertRaises(ValueError):
                profile.addresses('vpn.example.org')

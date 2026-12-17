import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from atlas.api.errors import register_error_handlers
from atlas.auth import Principal
from atlas.vpn import interactive as auth


class BrowserTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(auth.router)
        register_error_handlers(app)
        app.state.auth = SimpleNamespace(authenticate=lambda token:
            (Principal(username="admin", role="admin"), "csrf") if token in ("one", "two") else None)
        self.client = TestClient(app)
        self.client.cookies.set("atlas_admin_session", "one")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        connection = SimpleNamespace(name="test", tenant_slug="tenant")
        import hashlib
        self.grant = auth.Grant("run", ("admin", hashlib.sha256(b"one").digest()),
                                connection, Path(temp.name))
        auth.active["run"] = self.grant
        self.addCleanup(auth.active.pop, "run")
        self.path = "/prophylaxis/runs/run/authentication"
        self.origin = "https://atlas.example.org"
        self.env = patch.dict(os.environ, ATLAS_CHECKPOINT_ORIGIN=self.origin)
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_discovery_errors_are_distinct_and_sanitized(self):
        import json
        from unittest.mock import MagicMock
        self.client.app.state.dependencies = SimpleNamespace(vpn=MagicMock())
        self.client.cookies.set("atlas_csrf", "csrf")
        headers = {"Origin": self.origin, "X-CSRF-Token": "csrf"}
        path = "/prophylaxis/runs/checkpoint/discover?profile=test&gateway=vpn.example.org&tenant=1"
        with patch.object(auth, "socket") as sockets:
            self.assertEqual(self.client.post(path + "&gateway_ipv4=127.0.0.1", headers=headers).status_code, 422)
            sockets.socket.assert_not_called()
            control = sockets.socket.return_value.__enter__.return_value
            control.makefile.return_value.readline.return_value = b'{"methods":["vpn_demo"]}'
            self.assertEqual(self.client.post(path + "&gateway_ipv4=8.8.8.8", headers=headers).status_code, 200)
            self.assertEqual(json.loads(control.sendall.call_args.args[0])["gateway_ipv4"], "8.8.8.8")
        for payload, code in [
            ({"methods": []}, "no_saml"),
            ({"error": "dns_failed"}, "dns_failed"),
            ({"error": "filter_failed"}, "filter_failed"),
            ({"error": "private-token"}, "runtime_unavailable"),
            ({"methods": ["private-token"]}, "runtime_unavailable"),
            ({"methods": ["vpn_first", "vpn_second"]}, None),
        ]:
            with self.subTest(code=code), patch.object(auth, "socket") as sockets:
                control = sockets.socket.return_value.__enter__.return_value
                control.makefile.return_value.readline.return_value = json.dumps(payload).encode()
                response = self.client.post(path, headers=headers)
                self.assertNotIn("private-token", response.text)
                if code:
                    self.assertEqual(response.json()["error"]["code"], "checkpoint_" + code)
                else:
                    self.assertEqual(response.json(), payload)

    def test_startup_error_is_reported_before_authentication(self):
        grant = self.grant
        grant.testing = True
        (grant.folder / "browser").mkdir()
        (grant.folder / "failed").touch()
        for marker, reason in auth._STARTUP_FAILURES.items():
            with self.subTest(marker=marker):
                path = grant.folder / marker
                path.touch()
                with self.assertRaises(auth.VPNProphylaxisError) as error:
                    auth._wait_ready(grant)
                self.assertEqual(error.exception.code, reason)
                self.assertIn(reason, auth._TEST_FAILURES)
                path.unlink()

    def test_local_link_is_bound_to_session_origin_and_single_use(self):
        import socket
        import time
        with tempfile.TemporaryDirectory(dir="/tmp") as directory, socket.socket(socket.AF_UNIX) as server:
            self.grant.folder = Path(directory)
            self.grant.connection.checkpoint_browser = "ssh"
            self.grant.connection.gateway_host = "vpn.example.org"
            self.grant.connection.checkpoint_auth_hosts = ["login.example.org"]
            (self.grant.folder / "deadline").write_text(str(int(time.time()) + 100))
            server.bind(str(self.grant.folder / "local-url"))
            server.listen(1)
            url = "https://login.example.org/start"
            self.client.cookies.set("atlas_csrf", "csrf")
            self.client.headers.update({"Origin": self.origin, "X-CSRF-Token": "csrf"})
            path = self.path + "/local"
            self.assertEqual(self.client.get(self.path).json()["state"], "SSH_LINK")
            self.denied(self.origin)
            for headers in ({"Origin": "https://other.example.org"}, {"X-CSRF-Token": "other"}):
                self.assertEqual(self.client.post(path, headers=headers).status_code, 403)
            self.client.cookies.set("atlas_admin_session", "two")
            self.assertEqual(self.client.post(path).status_code, 403)
            self.client.cookies.set("atlas_admin_session", "one")
            import threading
            def deliver():
                with server.accept()[0] as peer:
                    peer.sendall(url.encode() + b"\n")
            server.settimeout(4)
            delivery = threading.Thread(target=deliver, daemon=True)
            delivery.start()
            response = self.client.post(path)
            delivery.join(4)
            self.assertEqual(response.json(), {"url": url})
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(self.client.post(path).status_code, 409)
            self.assertNotIn(url, self.client.get(self.path).text)

    def test_owner(self):
        self.assertEqual(self.client.get(self.path).json()["customer"], "tenant")
        self.client.cookies.set("atlas_admin_session", "two")
        self.assertEqual(self.client.get(self.path).status_code, 403)
        self.client.cookies.clear()
        self.assertEqual(self.client.get(self.path).status_code, 403)

    def test_csrf(self):
        self.assertEqual(self.client.delete(self.path).status_code, 403)
        self.client.cookies.set("atlas_csrf", "csrf")
        self.client.delete(self.path, headers={"X-CSRF-Token": "csrf"})
        self.assertEqual(self.grant.state(), "CANCELLED")

    def denied(self, origin):
        with self.assertRaises(WebSocketDisconnect) as error:
            with self.client.websocket_connect(self.path + "/view", headers={"origin": origin}):
                self.fail("unexpected viewer")
        self.assertEqual(error.exception.code, 1008)

    def test_viewer(self):
        deadline = self.grant.folder / "deadline"
        deadline.write_text("4102444800")
        self.denied("https://other.example.org")
        self.grant.attached = True
        self.denied(self.origin)
        self.grant.attached = False
        deadline.write_text("1")
        self.assertEqual(self.grant.state(), "AUTH_TIMEOUT")
        self.denied(self.origin)


class Lifecycle(unittest.TestCase):
    def test_scoped_collection_and_cleanup(self):
        for protocol in ("ipsec", "ssl-vpn"):
            with self.subTest(protocol=protocol):
                self.exercise_collection(protocol)

    def exercise_collection(self, protocol):
        import json
        import socket
        import threading
        import shutil
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp, patch.object(auth, "ROOT", Path(tmp)), \
                patch.dict(os.environ, ATLAS_CHECKPOINT_ORIGIN="https://atlas.example.org"):
            with socket.socket(socket.AF_UNIX) as control:
                control.bind(tmp + "/control")
                control.listen()
                key = "a" * 32
                folder = Path(tmp) / key
                requests = []

                def broker():
                    with control.accept()[0] as peer, socket.socket(socket.AF_UNIX) as endpoint:
                        requests.append(json.loads(peer.makefile("rb").readline()))
                        (folder / "collector").mkdir(parents=True)
                        (folder / "authenticated").touch()
                        (folder / "validated").touch()
                        endpoint.bind(str(folder / "collector/http"))
                        peer.sendall((key + "\n").encode())
                        peer.recv(1)
                        shutil.rmtree(folder)

                worker = threading.Thread(target=broker, daemon=True)
                worker.start()
                profile = SimpleNamespace(tenant_id=1, connection_id="approved",
                    gateway_host="vpn.example.org", gateway_port=443,
                    administrative_status="enabled", vendor="checkpoint",
                    protocol=protocol, auth_method="interactive_saml")
                token = auth.owner.set(("job", ("admin", b"test")))
                try:
                    with auth.session(profile, ("192.0.2.1",)) as collector:
                        self.assertEqual(collector.grant.state(), "COLLECTING")
                        with self.assertRaises(auth.VPNProphylaxisError):
                            collector._request("POST", "/execute", json={"host":"192.0.2.2"})
                finally:
                    auth.owner.reset(token)
                worker.join(2)
                self.assertEqual(requests[0]["tenant"], 1)
                self.assertFalse(folder.exists())
                self.assertNotIn("job", auth.active)

    def test_collection_profile_forwarded(self):
        collector = auth.LocalCollector(SimpleNamespace(state=lambda: "COLLECTING", folder=Path("/tmp")),
                                        ("192.0.2.1",))
        with patch.object(auth, "post", side_effect=RuntimeError) as send:
            with self.assertRaises(RuntimeError):
                collector.execute(host="192.0.2.1", port=22, check_id="identity",
                                  profile=SimpleNamespace(slug="test", transport="ssh"),
                                  credentials={}, collection_profile="example")
        self.assertEqual(send.call_args.args[1]["collection_profile"], "example")

    def test_xfrm_route_and_policy_gate(self):
        import json
        import runpy
        import sys
        from atlas.vpn import checkpoint
        with patch.dict(sys.modules, checkpoint=checkpoint):
            ready = runpy.run_path("deployment/checkpoint/worker.py")["ready"]
        from unittest.mock import Mock
        link = json.dumps([dict(ifname="snx-xfrm", flags=["UP"], linkinfo={"info_kind":"xfrm","info_data":{"if_id":"0x2"}},
                              addr_info=[{"family":"inet","scope":"global"}])])
        states = "src a dst b\n proto esp if_id 0x2\nsrc b dst a\n proto esp if_id 0x2"
        policy = "src a dst b\n dir out if_id 0x2\nsrc b dst a\n dir in if_id 0x2"
        for direction, dev, ok in [(policy, "snx-xfrm", True), (policy, "eth0", False),
                                    (policy.split("src b")[0], "snx-xfrm", False)]:
            ready.__globals__["ip"] = Mock(side_effect=[link, states, direction,
                                                        json.dumps([dict(dev=dev)])])
            self.assertEqual(ready(["192.0.2.1"], "snx-xfrm"), ok)


class InteractiveConnectivityTests(unittest.TestCase):
    """Use the real API, registry and broker protocol. No Docker or external connections."""

    def setUp(self):
        from atlas.api.routes.vpn import router
        from atlas.vpn.models import VPNConnectionCreate
        from atlas.vpn.service import VPNRegistryService
        from atlas.vpn.store import SQLiteVPNConnectionStore
        from atlas.vpn.worker_client import VPNConnectivityTestService
        from test_vpn_registry import FakeNetBox, FakeOpenBao
        from unittest.mock import Mock

        temp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.origin = "https://atlas.example.org"
        self.enterContext(patch.dict(os.environ, ATLAS_CHECKPOINT_ORIGIN=self.origin))
        self.enterContext(patch.object(auth, "ROOT", self.root))
        self.netbox = FakeNetBox()
        registry = VPNRegistryService(
            SQLiteVPNConnectionStore(self.root / "profiles.db"), self.netbox, FakeOpenBao())
        registry.create(VPNConnectionCreate(
            connection_id="example", name="Example", tenant_id=1, vendor="checkpoint",
            protocol="ipsec", driver="checkpoint-snx", auth_method="interactive_saml",
            secret_ref="vpn/connections/example", gateway_host="vpn.example.org",
            management_vrf_id=30, allowed_prefixes=[], administrative_status="enabled"))
        assignment = dict(tenant_id=1, connection_id="example", target_type="site", target_ids=[20])
        registry.apply_assignment(expected_plan=registry.plan_assignment(**assignment), **assignment)
        app = FastAPI()
        app.include_router(router)
        app.include_router(auth.router)
        register_error_handlers(app)
        self.static_worker = Mock()
        app.state.dependencies = SimpleNamespace(
            vpn=registry, vpn_test=VPNConnectivityTestService(registry, self.static_worker))
        app.state.auth = SimpleNamespace(authenticate=lambda token:
            (Principal(username="admin", role="admin"), "csrf") if token in ("one", "two") else None)
        self.client = TestClient(app)
        self.client.cookies.set("atlas_admin_session", "one")
        self.client.cookies.set("atlas_csrf", "csrf")
        self.client.headers.update({"Origin": self.origin, "X-CSRF-Token": "csrf"})
        self.start = "/v1/vpn/connections/example/test"
        self.body = {"device_id": 101, "target_port": 22}

    def test_cli_tunnel_switch_registry_and_runtime(self):
        import sys
        from scripts import vpn_debug
        from deployment.checkpoint import request, runtime_profile
        from atlas.vpn.checkpoint import Profile

        cli = TestClient(self.client.app, headers={"Authorization":"Bearer one","X-Atlas-CLI":"1"})
        def call(path, method="GET", body=None):
            response = cli.request(method, "/v1/vpn/" + path, json=body)
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        path = "connections/example"
        original = call(path, "PATCH", dict(checkpoint_browser="ssh", checkpoint_login="vpn_saml",
                        checkpoint_auth_hosts=["id.example.org"], checkpoint_gateway_ipv4="8.8.8.8",
                        transport_type="tcpt", ike_version="1"))
        with patch("builtins.input", return_value="no"):
            vpn_debug.set_tunnel(call, "example", "ssl")
        self.assertEqual(call(path), original)
        with patch("builtins.input", return_value="APPLY"):
            vpn_debug.set_tunnel(call, "example", "ssl")
        saved = call(path)
        fields = ("protocol", "tunnel_type", "transport_type", "ike_version")
        self.assertEqual(tuple(saved[f] for f in fields), ("ssl-vpn", "ssl", None, None))
        for field in original.keys() - set(fields) - {"updated_at"}:
            self.assertEqual(saved[field], original[field], field)
        self.assertEqual(self.client.app.state.dependencies.vpn.assignment_options(1)["sites"][0]["connection_id"], "example")
        with patch.dict(sys.modules, request=request), patch.object(runtime_profile, "REGISTRY", self.root / "profiles.db"):
            for operation in (dict(test_target="192.0.2.4", debug=True), dict(targets=["192.0.2.4"])):
                frame = request.Request.parse(dict(profile="example", tenant=1, admin="admin",
                    gateway="vpn.example.org", port=443, job="test", **operation))
                policy = runtime_profile.load_profile(frame)
                profile = Profile(policy["gateway"], tuple(policy["destinations"]), policy["port"],
                                  policy["tunnel_type"], policy["transport_type"], policy["ike_version"])
                self.assertEqual(profile.interfaces(), {"ssl":"snx-tun"})
                self.assertEqual(profile.command(policy["login"])[-2:], ["--tunnel-type", "ssl"])
        with patch("builtins.input", side_effect=AssertionError):
            vpn_debug.set_tunnel(call, "example", "ssl")
        with patch("builtins.input", return_value="APPLY"):
            vpn_debug.set_tunnel(call, "example", "ipsec", "tcpt", "1")
        restored = call(path)
        self.assertEqual([restored[f] for f in fields], [original[f] for f in fields])

    def test_cli_tunnel_rejects_other_drivers_and_invalid_options(self):
        from scripts import vpn_debug
        from unittest.mock import Mock
        call = Mock(return_value=dict(vendor="fortinet", driver="forticlient", auth_method="password"))
        for args in [("ssl", "udp"), ("ipsec",), ("ipsec", "other", "auto"), ("ssl",)]:
            with self.assertRaises(RuntimeError):
                vpn_debug.set_tunnel(call, "example", *args)
        call.assert_called_once_with("connections/example")

    def test_cli_only_import_and_site_assignment(self):
        self.exercise_import([""], ("ssl-vpn", "ssl", None, None))

    def test_cli_explicit_ipsec_import(self):
        self.exercise_import(["ipsec", "", ""], ("ipsec", "ipsec", "udp", "auto"))

    def exercise_import(self, tunnel_answers, expected):
        from scripts import vpn_debug
        from atlas.vpn.import_service import VPNProfileImportService
        deps = self.client.app.state.dependencies
        deps.vpn_import = VPNProfileImportService(deps.vpn, None)
        cli = TestClient(self.client.app, headers={"Authorization":"Bearer one","X-Atlas-CLI":"1"})
        def call(path, method="GET", body=None):
            response = cli.request(method, "/v1/vpn/" + path, json=body)
            self.assertLess(response.status_code, 300, response.text)
            return response.json()
        endpoint = "/v1/vpn/checkpoint/cli-discover?tenant=1&gateway=vpn.example.org&profile=demo"
        answers = ["1", "30", "demo", "vpn.example.org", "8.8.8.8", "", "vpn_demo",
                   "y", "sso.example.org", *tunnel_answers, "CREATE", "y", "20", "ASSIGN"]
        with patch.dict(os.environ, ATLAS_CHECKPOINT_ORIGIN="", ATLAS_CHECKPOINT_CLI="0"):
            self.assertEqual(cli.post(endpoint).status_code, 503)
        with (patch.dict(os.environ, ATLAS_CHECKPOINT_ORIGIN="", ATLAS_CHECKPOINT_CLI="1"),
              patch.object(auth, "socket") as sockets, patch("builtins.input", side_effect=answers)):
            self.assertEqual(self.client.post(endpoint).status_code, 403)
            control = sockets.socket.return_value.__enter__.return_value
            control.makefile.return_value.readline.return_value = b'{"methods":["vpn_demo"]}'
            vpn_debug.import_checkpoint(call)
            record = deps.vpn.get("demo")
            self.assertEqual(record.checkpoint_login, "vpn_demo")
            self.assertEqual(record.checkpoint_gateway_ipv4, "8.8.8.8")
            self.assertIn("sso.example.org", record.checkpoint_auth_hosts)
            self.assertEqual(record.checkpoint_browser, "ssh")
            self.assertEqual((record.protocol, record.tunnel_type, record.transport_type, record.ike_version), expected)
            self.assertEqual(deps.vpn.assignment_options(1)["sites"][0]["connection_id"], "demo")

    def test_debug_grant_is_scoped_to_cli_session_and_netbox_device(self):
        from scripts import vpn_debug
        cli = TestClient(self.client.app, headers={"Authorization":"Bearer one", "X-Atlas-CLI":"1"})
        path = "/v1/vpn/connections/example/debug"
        body = {"device_id":101}
        self.assertEqual(self.client.post(path, json=body).status_code, 403)
        self.assertEqual(cli.post(path, json=body).status_code, 422)
        self.client.patch("/v1/vpn/connections/example", json={"checkpoint_browser":"ssh"})
        self.assertEqual(cli.post(path, json={"device_id":102}).status_code, 403)
        self.assertEqual(cli.post(path, json=dict(body, target="192.0.2.1")).status_code, 422)
        def get(suffix):
            return cli.get("/v1/vpn/" + suffix).json()
        with patch("builtins.input", return_value="101"):
            self.assertEqual(vpn_debug.select_device(get, "example"), 101)
        with patch.object(auth, "_run_test"):
            response = cli.post(path, json=body)
            self.assertEqual(response.status_code, 202, response.text)
        run = response.json()["run"]
        self.addCleanup(auth.active.pop, run, None)
        grant = auth.active[run]
        url = "/v1/vpn/debug/" + run
        self.assertEqual(cli.get(url, headers={"Authorization":"Bearer two"}).status_code, 403)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(cli.post(url + "/probe/nc").status_code, 409)
        self.assertEqual(cli.post(url + "/cli-link").status_code, 403)
        grant.folder = self.root
        claim = "/v1/vpn/debug/claim"
        headers = {"x-forwarded-proto":"https"}
        with patch.object(auth, "claim_local_link", return_value={"ok":True}) as link:
            self.assertEqual(self.client.post(claim, headers=headers, json={"ticket":"0"*64}).status_code, 403)
            self.assertEqual(self.client.post(claim, headers=headers, json={"ticket":grant.debug_ticket}).status_code, 200)
            link.assert_called_once_with(grant)
        (self.root / "debug_ready").touch()
        (self.root / "diagnostics").write_text('{"keepalive":"confirmed","attempts":[]}')
        self.assertEqual(cli.get(url).json()["state"], "DEBUG_READY")
        self.assertEqual(cli.post(url + "/probe/shell").status_code, 409)
        self.assertEqual(cli.post(url + "/probe/nc").status_code, 200)
        self.assertEqual(grant.debug_command, b"n")
        self.assertEqual(cli.post(url + "/probe/tcp").status_code, 409)
        (self.root / "diagnostics").write_text('{"keepalive":"confirmed","attempts":["connected"]}')
        self.assertEqual(cli.post(url + "/probe/ssh", headers={"Authorization":"Bearer two"}).status_code, 403)
        response = cli.post(url + "/probe/ssh")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        ticket = response.json()["ticket"]
        import hashlib
        self.assertEqual(grant.debug_command, b"s" + hashlib.sha256(ticket.encode()).hexdigest().encode())
        (self.root / "diagnostics").write_text('{"keepalive":"confirmed","attempts":["connected","ssh_authenticated"]}')
        self.assertNotIn(ticket, cli.get(url).text)
        self.assertEqual(cli.post(url + "/probe/ssh").status_code, 409)
        self.assertEqual(cli.delete(url).status_code, 200)
        self.assertTrue(grant.cancelled.is_set())
        self.static_worker.test.assert_not_called()

    def test_denied_before_lease(self):
        with patch.object(auth, "_run_test") as run:
            for changes, status in [({"device_id": 102}, 403), ({"target_port": 443}, 422)]:
                self.assertEqual(self.client.post(self.start, json={**self.body, **changes}).status_code, status)
            for headers in [{"origin": "https://wrong.example.org"}, {"X-CSRF-Token": "wrong"}]:
                self.assertEqual(self.client.post(self.start, json=self.body, headers=headers).status_code, 403)
            with patch.dict(os.environ, ATLAS_CHECKPOINT_ORIGIN=""):
                self.assertEqual(self.client.post(self.start, json=self.body).status_code, 503)
            self.netbox.objects["/api/dcim/sites/"][0]["custom_fields"].clear()
            self.assertEqual(self.client.post(self.start, json=self.body).status_code, 409)
            run.assert_not_called()
            self.static_worker.test.assert_not_called()

    def test_debug_cli_broker_and_cleanup(self):
        self.exercise("debug")

    def test_manual_ssh_with_existing_https_origin(self):
        with patch.dict(os.environ, ATLAS_CHECKPOINT_CLI="1", ATLAS_CHECKPOINT_ORIGIN=self.origin):
            self.exercise("manual")

    def test_missing_ssh_account_does_not_report_cleanup_failure(self):
        from scripts import vpn_debug
        from unittest.mock import Mock
        call = Mock(return_value=dict(state="FINISHED", reason="checkpoint_ssh_unconfigured",
                                      cleaned=False, message="SSH unavailable"))
        with patch("builtins.print") as output:
            self.assertEqual(vpn_debug.interact(call, "debug/test"), 1)
        self.assertIn("No worker started", str(output.call_args_list))
        self.assertNotIn("Cleanup confirmed", str(output.call_args_list))

    def test_cli_only_manual_ssh_callback_and_cleanup(self):
        with patch.dict(os.environ, ATLAS_CHECKPOINT_ORIGIN="", ATLAS_CHECKPOINT_CLI="1"):
            self.exercise("manual")

    def exercise(self, outcome):
        import json
        import runpy
        import socket
        import threading
        import time
        from unittest.mock import Mock

        manual = outcome == "manual"
        debug = manual or outcome == "debug"
        local = outcome == "ssh" or debug
        if outcome == "ssh":
            self.body["stability_test"] = True
        if local:
            changed = self.client.patch("/v1/vpn/connections/example", json={"checkpoint_browser": "ssh"})
            self.assertEqual(changed.status_code, 200, changed.text)
            self.assertEqual(changed.json()["checkpoint_browser"], "ssh")
        lease = runpy.run_path("deployment/checkpoint/broker.py")["lease"]
        if manual:
            lease.__globals__["__file__"] = str(self.root / "broker.py")
            (self.root / "cli-only").touch()
        policy = self.root / "policy.json"
        policy.write_text(json.dumps({"enabled": True, "profiles": {"example": {
            "approved": True, "tenant": 1, "admin": "admin", "gateway": "vpn.example.org",
            "targets": ["192.168.1.10", "192.168.1.11"]}}}))
        control = self.enterContext(socket.socket(socket.AF_UNIX))
        control.bind(str(self.root / "control"))
        control.listen()
        control.settimeout(4)
        roles = []
        folders = []
        errors = []

        def launch(role, key, folder, network, uid):
            roles.append(role)
            if role == "worker":
                folders.append(folder)
                if local:
                    self.assertEqual((self.root / "ssh").resolve(), (folder / "ssh").resolve())
                    with socket.socket(socket.AF_UNIX) as control_socket:
                        control_socket.bind(str(folder / "ssh/control"))
                policy_data = json.loads((folder / "policy").read_text())
                self.assertEqual(policy_data["targets"], ["192.168.1.10"])
                self.assertEqual(policy_data["stability_test"], outcome == "ssh")
                if debug:
                    self.assertTrue(policy_data["debug"])
                    if manual:
                        link = self.enterContext(socket.socket(socket.AF_UNIX))
                        link.bind(str(folder / "local-url"))
                        link.listen()
                        link.settimeout(4)
                        def deliver():
                            with link.accept()[0] as peer:
                                peer.sendall(b"https://vpn.example.org/login?session=synthetic\n")
                        threading.Thread(target=deliver, daemon=True).start()
                        (folder / "filtered").touch()
                        return "a" * 64
                    (folder / "authenticated").touch()
                    (folder / "address").write_text("192.0.2.5")
                    (folder / "debug_ready").touch()
                    (folder / "diagnostics").write_text('{"keepalive":"confirmed","attempts":[]}')
                (folder / "filtered").touch()
            elif role == "browser":
                self.assertEqual(network, "container:" + "a" * 64)
                # The browser must be available before the OTP countdown starts.
                (folder / "ready").touch()
            else:
                self.fail("A connectivity test must never launch the collector")
            return "a" * 64

        def broker():
            try:
                with control.accept()[0] as peer:
                    lease(peer)
            except Exception as exc:
                errors.append(exc)

        cleanup = Mock()
        if outcome == "cleanup":
            cleanup.side_effect = RuntimeError("simulated cleanup failure")
        lease.__globals__.update(ROOT=self.root, POLICY_FILE=policy, launch=launch,
                                 ssh_accounts=lambda operator: {"ssh_uid": 1000, "backend_uid": 1001},
                                 load_profile=lambda request: dict(gateway=request.gateway, hosts={},
                                     browser="ssh" if local else "isolated", targets=list(request.targets)),
                                 runtime=lambda: Mock(),
                                 os=SimpleNamespace(chown=Mock()), docker=Mock(), cleanup=cleanup)
        if debug and not manual:
            lease.__globals__["ssh_accounts"] = lambda operator: {"workstation":"atlasws-paired"}
        thread = threading.Thread(target=broker, daemon=True)
        thread.start()
        if debug:
            import io
            from scripts import vpn_debug
            cli = TestClient(self.client.app, headers={"Authorization":"Bearer one","X-Atlas-CLI":"1"})
            def call(path, method="GET", body=None):
                res = cli.request(method, "/v1/vpn/" + path, json=body)
                self.assertLess(res.status_code, 300, res.text)
                data = res.json()
                if "run" in data:
                    self.addCleanup(auth.active.pop, data["run"], None)
                if data.get("direct"):
                    self.assertNotIn("signin", data)
                    self.assertEqual(cli.post("/v1/vpn/" + path + "/cli-link",
                                               headers={"Authorization":"Bearer two"}).status_code, 403)
                if path.endswith("/cli-link"):
                    self.assertTrue(manual)
                    self.assertEqual(data["url"], "https://vpn.example.org/login?session=synthetic")
                    self.assertEqual(res.headers["cache-control"], "no-store")
                    self.assertEqual(cli.post("/v1/vpn/" + path).status_code, 409)
                    folder = folders[0]
                    (folder / "authenticated").touch()
                    (folder / "address").write_text("192.0.2.5")
                    (folder / "debug_ready").touch()
                    (folder / "diagnostics").write_text('{"keepalive":"confirmed","attempts":[]}')
                if path.endswith("/probe/nc"):
                    folder = folders[0]
                    self.assertTrue((folder / "debug_ready").exists())
                    for _ in range(100):
                        if (folder / "debug_nc").is_file():
                            break
                        time.sleep(.02)
                    self.assertTrue((folder / "debug_nc").is_file())
                    (folder / "diagnostics").write_text('{"keepalive":"confirmed","attempts":["nc_failed"]}')
                if method == "DELETE":
                    (folders[0] / "done").touch()
                return data
            def check_marker(_call, _path, reply):
                import hashlib
                marker = folders[0] / "debug_ssh"
                for _ in range(100):
                    if marker.is_file():
                        break
                    time.sleep(.02)
                self.assertEqual(marker.read_text(), hashlib.sha256(reply["ticket"].encode()).hexdigest())
                self.assertEqual(reply["lease"], folders[0].name)
            console = SimpleNamespace(select=lambda *_: ([1], [], []))
            terminal = io.StringIO("nc\nssh\nquit\n")
            terminal.isatty = lambda: True
            with (
                patch.object(vpn_debug, "select", console),
                patch.object(vpn_debug, "ssh_check", side_effect=check_marker) as login,
                patch("sys.stdin", terminal),
            ):
                self.assertEqual(vpn_debug.run(call, "example", 101), 0)
                login.assert_called_once()
            thread.join(3)
            self.assertFalse(errors)
            self.assertFalse(folders[0].exists())
            self.assertEqual(roles, ["worker"])
            cleanup.assert_called_once()
            return
        response = self.client.post(self.start, json=self.body)
        self.assertEqual(response.status_code, 202, response.text)
        operation = response.json()["operation_id"]
        self.addCleanup(auth.active.pop, operation, None)
        path = "/prophylaxis/runs/" + operation + "/authentication"

        def wait_for(phase):
            end = time.monotonic() + 8
            while time.monotonic() < end:
                status = self.client.get(path).json()
                if status.get("state") == phase:
                    return status
                time.sleep(.05)
            self.fail((phase, status, errors))

        wait_for("SSH_REQUIRED" if local else "AUTH_REQUIRED")
        self.assertEqual(self.client.post(self.start, json=self.body).status_code, 409)
        self.client.cookies.set("atlas_admin_session", "two")
        self.assertEqual(self.client.get(path).status_code, 403)
        self.assertEqual(self.client.delete(path).status_code, 403)
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(path + "/view"):
                self.fail("another session must not attach")
        self.client.cookies.set("atlas_admin_session", "one")
        folder = folders[0]
        if outcome == "passed":
            self.assertEqual(self.client.post(path + "/ready").status_code, 409)
            with socket.socket(socket.AF_UNIX) as view:
                view.bind(str(folder / "browser/view"))
                view.listen()
                view.settimeout(3)
                with self.client.websocket_connect(path + "/view", subprotocols=["binary"]) as ws:
                    with view.accept()[0] as upstream:
                        self.assertFalse((folder / "operator-ready").exists())
                        self.assertEqual(self.client.post(path + "/ready").status_code, 200)
                        for _ in range(100):
                            if (folder / "operator-ready").exists():
                                break
                            time.sleep(.01)
                        self.assertTrue((folder / "operator-ready").exists())
                        (folder / "deadline").write_text(str(int(time.time() + 120)))
                        upstream.settimeout(3)
                        upstream.sendall(b"synthetic viewport")
                        self.assertEqual(ws.receive_bytes(), b"synthetic viewport")
                        ws.send_bytes(b"synthetic input")
                        self.assertEqual(upstream.recv(128), b"synthetic input")
                        self.assertEqual(self.client.get(path).json()["state"], "AUTHENTICATING")
                        with self.assertRaises(WebSocketDisconnect):
                            with self.client.websocket_connect(path + "/view"):
                                self.fail("duplicate viewer")
                        (folder / "authenticated").touch()
                        with self.assertRaises(WebSocketDisconnect):
                            ws.receive_bytes()
        if outcome == "domain":
            (folder / "destination_denied").write_text("id.example.org")
            (folder / "failed").touch()
        elif outcome == "cancel":
            self.assertEqual(self.client.delete(path).status_code, 200)
        elif outcome == "timeout":
            (folder / "deadline").write_text("1")
        else:
            (folder / "authenticated").touch()
            (folder / "transport").write_text("udp")
            (folder / "address").write_text("192.0.2.15")
            if local:
                (folder / "monitoring").touch()
                self.assertEqual(wait_for("STABILITY_CHECK")["tunnel_interface"], "snx-tun")
            if outcome == "target":
                (folder / "diagnostics").write_text(
                    '{"keepalive":"confirmed","attempts":["timeout","timeout","refused"],"rx_bytes":12,"tx_bytes":34}'
                )
                (folder / "target_refused").touch()
                (folder / "failed").touch()
            else:
                (folder / "validated").touch()
        end = time.monotonic() + 4
        while not (folder / "stop").exists() and time.monotonic() < end:
            time.sleep(.02)
        (folder / "done").touch()
        result = wait_for("FINISHED")["result"]
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(roles, ["worker"] if local else ["worker", "browser"])
        self.assertFalse((self.root / "ssh").is_symlink())
        self.assertEqual(folder.exists(), outcome == "cleanup")
        self.assertEqual(result["disconnected"], outcome != "cleanup")
        self.assertEqual(result["status"], "passed" if outcome in ("passed", "ssh") else "failed")
        self.assertEqual(len(errors), int(outcome == "cleanup"))
        cleanup.assert_called_once()
        self.static_worker.test.assert_not_called()
        return result

    def test_test_only_and_confirmed_disconnect(self):
        result = self.exercise("passed")
        self.assertTrue(result["tunnel_established"])
        self.assertTrue(result["target_reachable"])
        self.assertEqual(result["target_ip"], "192.168.1.10")
        self.assertEqual(result["assigned_address"], "192.0.2.15")
        self.assertEqual(result["transport_type"], "udp")
        self.assertEqual(result["tunnel_interface"], "snx-tun")

    def test_ssh_lease_skips_chromium_and_revokes_socket_alias(self):
        result = self.exercise("ssh")
        self.assertTrue(result["disconnected"])

    def test_domain_reaches_test_result_after_cleanup(self):
        result = self.exercise("domain")
        self.assertEqual(result["reason_code"], "checkpoint_destination_denied")
        self.assertEqual(result["message"], "Unapproved sign-in domain: id.example.org")

    def test_missing_cleanup_ack_never_passes(self):
        self.assertEqual(self.exercise("cleanup")["failure_stage"], "cleanup")

    def test_target_failure_after_tunnel(self):
        with self.assertLogs(auth.audit, level="INFO") as logs:
            result = self.exercise("target")
        self.assertIn("reason=checkpoint_target_refused", " ".join(logs.output))
        self.assertEqual(result["diagnostics"]["attempts"], ["timeout", "timeout", "refused"])
        self.assertEqual(result["diagnostics"]["rx_bytes"], 12)
        self.assertEqual(result["reason_code"], "checkpoint_target_refused")
        self.assertTrue(result["tunnel_established"])
        self.assertFalse(result["target_reachable"])
        self.assertEqual(result["failure_stage"], "target")

    def test_cancel_disconnects(self):
        self.assertEqual(self.exercise("cancel")["reason_code"], "checkpoint_cancelled")

    def test_expired_prompt_disconnects(self):
        self.assertEqual(self.exercise("timeout")["reason_code"], "checkpoint_auth_timeout")


class WorkerProbeTests(unittest.IsolatedAsyncioTestCase):
    def test_tun_selection_route_and_firewall(self):
        import json
        import runpy
        import sys
        from unittest.mock import Mock
        from atlas.vpn import checkpoint
        with patch.dict(sys.modules, checkpoint=checkpoint):
            module = runpy.run_path("deployment/checkpoint/worker.py")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            env = module["ready"].__globals__
            env.update(root=root, subprocess=Mock())
            profile = checkpoint.Profile("vpn.example.org", ("id.example.org",), transport_type="auto")
            ssl = checkpoint.Profile("vpn.example.org", ("id.example.org",), tunnel_type="ssl")
            self.assertEqual(module["selection"](ssl), ("ssl", "snx-tun"))
            for mode in ("udp", "tcpt", "kernel"):
                (root / "esp_transport").write_text(mode)
                self.assertEqual(module["selection"](profile), (mode, "snx-xfrm" if mode == "kernel" else "snx-tun"))
            with self.assertRaises(ValueError):
                module["selection"](checkpoint.Profile("vpn.example.org", ("id.example.org",)))
            link = dict(ifname="snx-tun", flags=["UP"], linkinfo={"info_kind": "tun", "info_data": {"type": "tun"}},
                        addr_info=[{"family": "inet", "scope": "global", "local": "192.0.2.2"}])
            for route in ("snx-tun", "eth0"):
                env["ip"] = Mock(side_effect=[json.dumps([link]), json.dumps([dict(dev=route)])])
                self.assertEqual(module["ready"](["192.0.2.10"], "snx-tun"), route == "snx-tun")
            link["flags"] = []
            env["ip"] = Mock(return_value=json.dumps([link]))
            self.assertFalse(module["ready"](["192.0.2.10"], "snx-tun"))
            module["protect"]({"gateway_address":"192.0.2.1","hosts":{}}, ["192.0.2.10"], ["snx-tun"])
            nft = env["subprocess"].run.call_args.kwargs["input"]
            rules = [line for line in nft.splitlines() if "skuid 12002" in line]
            self.assertEqual(rules, ['meta skuid 12002 oifname "snx-tun" ip daddr 192.0.2.10 tcp dport 22 accept'])
            (root / "ka_peer").write_text("192.0.2.1")
            module["allow_keepalive"]("snx-tun")
            rule = env["subprocess"].run.call_args.kwargs["input"]
            self.assertIn('skuid 0 oifname "snx-tun" ip daddr 192.0.2.1 udp dport 18234', rule)
            self.assertTrue(rule.startswith("insert rule inet atlas output "))
            module["protect"]({"gateway_address":"192.0.2.1","hosts":{}, "connectivity_test":True},
                              ["192.0.2.10"], ["snx-tun"])
            nft = env["subprocess"].run.call_args.kwargs["input"]
            self.assertIn('tcp dport 22 counter accept comment "tcp_out"', nft)
            self.assertIn('tcp sport 22 counter comment "tcp_in"', nft)
            self.assertNotIn('tcp sport 22 counter accept', nft)
            self.assertEqual(nft.count("counter drop"), 3)
            self.assertEqual(nft.count("policy drop"), 3)

    async def test_ssl_worker_requires_tun_route_and_probe_before_collection(self):
        import json
        import runpy
        import sys
        from contextlib import asynccontextmanager
        from unittest.mock import AsyncMock, Mock
        from atlas.vpn import checkpoint
        with patch.dict(sys.modules, checkpoint=checkpoint):
            run = runpy.run_path("deployment/checkpoint/worker.py")["run"]
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            policy = dict(gateway="vpn.example.org", hosts={}, targets=["192.0.2.4"],
                          discovery=False, login="vpn_demo", tunnel_type="ssl")
            (folder / "policy").write_text(json.dumps(policy))
            (folder / "browser").mkdir()
            (folder / "browser/ready").touch()
            (folder / "operator-ready").touch()
            (folder / "metadata").write_text('{"os_name":"Linux"}')
            paths = {"/etc/atlas/snx-linux.json": folder / "metadata", "/run/snx": folder / "run",
                     "/sys/class/net/snx-tun": folder / "synthetic-interface"}

            @asynccontextmanager
            async def process(args):
                self.assertEqual(args[:5], ["snx-rs", "-m", "standalone", "-s", policy["gateway"]])
                self.assertEqual(args[-3:], ["--tunnel-type", "ssl", "--no-dns=true"])
                for flag in ("--transport-type", "--ike-version", "--no-keepalive", "--ignore-server-cert"):
                    self.assertNotIn(flag, args)
                yield SimpleNamespace(returncode=None)

            async def sign_in(*args):
                for name in ("otp_received", "session_ready", "tunnel_created", "synthetic-interface"):
                    (folder / name).touch()

            async def probe(target, address, interface):
                self.assertFalse((folder / "validated").exists())
                self.assertEqual((target, address, interface), ("192.0.2.4", "192.0.2.5", "snx-tun"))

            def unexpected(*args):
                self.fail("SSL must not invoke IPsec checks")

            env = run.__globals__
            env.update(root=folder, Path=lambda *parts: paths[str(Path(*parts))],
                       process=process, protect=Mock(), tun_available=lambda: True,
                       discover=AsyncMock(return_value=["vpn_demo"]), prepare_sign_in=sign_in,
                       ready=Mock(return_value=True), office_address=lambda _: "192.0.2.5",
                       probe_target=AsyncMock(side_effect=probe), monitor=AsyncMock(),
                       allow_keepalive=unexpected, xfrm_ready=unexpected)
            await run()
            env["ready"].assert_called_with(policy["targets"], "snx-tun")
            env["probe_target"].assert_awaited_once()
            env["monitor"].assert_awaited_once()
            self.assertTrue((folder / "validated").exists())
            self.assertEqual((folder / "transport").read_text(), "ssl")
            self.assertEqual((folder / "address").read_text(), "192.0.2.5")

    async def test_stability_monitor_stops_on_route_loss_or_client_exit(self):
        import runpy
        import sys
        from unittest.mock import AsyncMock, Mock
        from atlas.vpn import checkpoint
        with patch.dict(sys.modules, checkpoint=checkpoint):
            monitor = runpy.run_path("deployment/checkpoint/worker.py")["monitor"]
        with tempfile.TemporaryDirectory() as directory:
            child = SimpleNamespace(returncode=None)
            env = monitor.__globals__
            env.update(root=Path(directory), ready=Mock(return_value=True), office_address=lambda dev: "192.0.2.2",
                       time=SimpleNamespace(monotonic=Mock(side_effect=[0, 0, 599, 600])),
                       asyncio=SimpleNamespace(sleep=AsyncMock()))
            args = (child, ["192.0.2.1"], "snx-tun", "192.0.2.2")
            await monitor(*args, duration=600)
            self.assertEqual(env["asyncio"].sleep.await_count, 2)
            env["ready"].return_value = False
            with self.assertRaisesRegex(ValueError, "tunnel_lost"):
                await monitor(*args)
            child.returncode = 1
            env["ready"].return_value = True
            with self.assertRaisesRegex(ValueError, "tunnel_lost"):
                await monitor(*args)

    def test_worker_progress_precedes_ssh_connection(self):
        import runpy
        import sys
        from atlas.vpn import checkpoint
        with patch.dict(sys.modules, checkpoint=checkpoint):
            failure = runpy.run_path("deployment/checkpoint/worker.py")["authentication_failure"]
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            self.assertIsNone(failure(folder, False))
            self.assertEqual(failure(folder, True), "ssh_no_callback")
            (folder / "callback_connected").touch()
            self.assertEqual(failure(folder, True), "ssh_after_callback")
            for marker, reason in [
                ("otp_received", "ike_exchange_failed"),
                ("ike_rejected", "ike_denied"),
                ("ike_accepted", "office_mode_failed"),
                ("session_ready", "ipsec_setup_failed"),
                ("xfrm_start", "xfrm_link_failed"),
                ("xfrm_link", "xfrm_policy_failed"),
                ("sysctl_mismatch", "xfrm_sysctl_failed"),
            ]:
                (folder / marker).touch()
                for local in (True, False):
                    self.assertEqual(failure(folder, local), reason)
                    if marker in ("otp_received", "session_ready"):
                        ssl_reason = failure(folder, local, "ssl")
                        self.assertEqual(ssl_reason, "ssl_auth_failed" if marker == "otp_received" else "ssl_setup_failed")
                        self.assertIn(auth._STARTUP_FAILURES[ssl_reason], auth._TEST_FAILURES)
                self.assertIn(auth._STARTUP_FAILURES[reason], auth._TEST_FAILURES)
                if marker == "ike_rejected":
                    (folder / marker).unlink()


    async def test_sign_in_failure_markers_do_not_contain_urls(self):
        import runpy
        import sys
        from unittest.mock import AsyncMock
        from atlas.vpn import checkpoint
        with patch.dict(sys.modules, checkpoint=checkpoint):
            prepare = runpy.run_path("deployment/checkpoint/worker.py")["prepare_sign_in"]
        profile = checkpoint.Profile("vpn.example.org", ("id.example.org",))
        for line, marker in [(b"", "challenge_missing"),
                             (b"https://other.example.org/private?token=secret", "destination_denied"),
                             (b"https://user:secret@other.example.org/", "destination_invalid"),
                             (b"https://192.0.2.1/login", "destination_ip"),
                             (b"http://other.example.org/login", "destination_scheme"),
                             (b"https://other.example.org:8443/login", "destination_port")]:
            with tempfile.TemporaryDirectory() as directory:
                prepare.__globals__["root"] = Path(directory)
                child = AsyncMock()
                child.stdout.readline.return_value = line
                with self.assertRaises(checkpoint.CheckpointError):
                    await prepare(child, profile)
                self.assertEqual(list(Path(directory).iterdir()), [Path(directory) / marker])
                expected = "other.example.org" if marker == "destination_denied" else None
                self.assertEqual((Path(directory) / marker).read_bytes(), (expected or "").encode())
                self.assertEqual(auth._denied_host(Path(directory)), expected)

    async def test_invalid_worker_diagnostics_are_hidden(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "destination_denied"
            for value in (b"example.org/path", b"secret@example.org", b"example.org?token",
                          b"example.org\n", b"\xff", b"x." * 130 + b"org"):
                marker.write_bytes(value)
                self.assertIsNone(auth._denied_host(marker.parent))
            marker.unlink()
            marker.symlink_to("missing")
            self.assertIsNone(auth._denied_host(marker.parent))


    async def test_probe_binds_office_ip_and_xfrm_before_connecting(self):
        import asyncio
        import runpy
        import sys
        from unittest.mock import AsyncMock, Mock
        from atlas.vpn import checkpoint
        with patch.dict(sys.modules, checkpoint=checkpoint):
            module = runpy.run_path("deployment/checkpoint/worker.py")
        probe = module["probe_target"]
        endpoint = Mock()
        fake_socket = Mock(SO_BINDTODEVICE=25)
        fake_socket.socket.return_value.__enter__ = Mock(return_value=endpoint)
        fake_socket.socket.return_value.__exit__ = Mock(return_value=False)
        probe.__globals__["socket"] = fake_socket
        with patch.object(asyncio.get_running_loop(), "sock_connect", new_callable=AsyncMock) as connect:
            await probe("192.0.2.4", "192.0.2.5", "snx-xfrm")
            endpoint.setsockopt.assert_called_once_with(fake_socket.SOL_SOCKET, 25, b"snx-xfrm\0")
            endpoint.bind.assert_called_once_with(("192.0.2.5", 0))
            connect.assert_awaited_once_with(endpoint, ("192.0.2.4", 22))
            await probe("192.0.2.4", "192.0.2.5", "snx-tun")
            endpoint.setsockopt.assert_called_with(fake_socket.SOL_SOCKET, 25, b"snx-tun\0")
            endpoint.setsockopt.side_effect = OSError("no XFRM device")
            with self.assertRaises(OSError):
                await probe("192.0.2.4", "192.0.2.5", "snx-xfrm")
            self.assertEqual(connect.await_count, 2)


class CheckpointDiagnosticTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        import runpy
        import sys
        from unittest.mock import AsyncMock, Mock
        from atlas.vpn import checkpoint
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        with patch.dict(sys.modules, checkpoint=checkpoint):
            self.run_test = runpy.run_path("deployment/checkpoint/worker.py")["test_connectivity"]
        self.probe = AsyncMock()
        self.sleep = AsyncMock()
        self.child = SimpleNamespace(returncode=None)
        self.args = (self.child, ["192.0.2.4"], "snx-tun", "192.0.2.5")
        self.run_test.__globals__.update(
            root=self.folder, asyncio=SimpleNamespace(sleep=self.sleep), probe_target=self.probe,
            ready=Mock(return_value=True), office_address=Mock(return_value=self.args[-1]),
            counters=Mock(side_effect=[(10, 20)] + [(16, 29)] * 24),
            ip=Mock(side_effect=FileNotFoundError),
        )

    async def test_debug_waits_for_explicit_commands(self):
        import asyncio
        from unittest.mock import AsyncMock
        env = self.run_test.__globals__
        env["asyncio"].timeout = asyncio.timeout
        env["netcat_check"] = AsyncMock(return_value="nc_failed")
        (self.folder / "ka_reply").touch()
        actions = iter(["tcp", "nc", None])
        def advance(_):
            self.assertTrue((self.folder / "debug_ready").exists())
            method = next(actions)
            if not method:
                raise asyncio.CancelledError
            (self.folder / ("debug_" + method)).touch()
        self.sleep.side_effect = advance
        with self.assertRaises(asyncio.CancelledError):
            await self.run_test(*self.args, True, False, debug=True)
        env["netcat_check"].assert_awaited_once_with("192.0.2.4")
        diag = auth._diagnostics(self.folder)
        self.assertEqual(diag.attempts, ["connected", "nc_failed"])
        self.assertEqual([x.method for x in diag.measurements], ["tcp","nc"])

    async def test_debug_expires_without_a_device_check(self):
        from unittest.mock import Mock
        env = self.run_test.__globals__
        env["time"] = SimpleNamespace(monotonic=Mock(side_effect=[0, 601]))
        with self.assertRaisesRegex(ValueError, "debug_expired"):
            await self.run_test(*self.args, False, False, debug=True)
        self.assertTrue((self.folder / "debug_expired").exists())
        self.probe.assert_not_awaited()

    async def test_nc_uses_fixed_arguments(self):
        import asyncio
        from unittest.mock import AsyncMock
        env = self.run_test.__globals__
        env["asyncio"] = asyncio
        with patch.object(asyncio, "create_subprocess_exec", new_callable=AsyncMock) as spawn:
            spawn.return_value = SimpleNamespace(wait=AsyncMock(return_value=0), returncode=0)
            self.assertEqual(await env["netcat_check"]("192.0.2.4"), "connected")
            self.assertEqual(spawn.call_args.args,
                             ("/usr/bin/nc.openbsd","-n","-z","-v","-w","6","192.0.2.4","22"))

    async def test_numeric_snapshots_and_last_keepalive_survive_cleanup(self):
        from unittest.mock import Mock
        env = self.run_test.__globals__
        env["ip"] = Mock(side_effect=[
            '[{"dev":"snx-tun","gateway":"192.0.2.1"}]',
            '[{"mtu":1350,"addr_info":[{"local":"192.0.2.5","prefixlen":23}]}]',
        ])
        env["counters"] = Mock(side_effect=[(0,0), (12,24), (12,24), (20,42), (20,42)])
        env["firewall_counts"] = Mock(side_effect=[{"tcp_out":0}] * 3 + [{"tcp_out":2}] * 2)
        (self.folder / "ka_reply").write_text("2 34567")
        await self.run_test(*self.args, True, False)
        data = auth._diagnostics(self.folder)
        self.assertEqual((data.keepalive_replies, data.last_rtt_us), (2, 34567))
        self.assertEqual(str(data.route.source), "192.0.2.5")
        self.assertEqual(data.route.mtu, 1350)
        self.assertEqual(data.route.prefix, 23)
        sample = data.measurements[0]
        self.assertEqual((sample.rx_before, sample.rx_after, sample.tx_bytes, sample.tcp_out), (12, 20, 18, 2))
        self.assertIsNone(sample.input_drop)

    def test_debug_rules_are_observation_only(self):
        import re
        from atlas.vpn.checkpoint import DEBUG_COUNTERS
        env = self.run_test.__globals__
        config = dict(gateway_address="192.0.2.1", hosts={}, connectivity_test=True)
        with patch("subprocess.run") as run:
            def rules(debug):
                env["protect"](dict(config, debug=debug), self.args[1], ["snx-tun", "snx-xfrm"])
                return run.call_args.kwargs["input"]
            basic, debug = rules(False), rules(True)
            self.assertNotIn("rx56", basic)
            self.assertEqual([x for x in debug.splitlines() if x in basic.splitlines()], basic.splitlines())
            self.assertLess(debug.index('"rx56_icmp"'), debug.index("ct state"))
            self.assertLess(debug.index("ct state"), debug.index('"rx56_icmp_drop"'))
            self.assertLess(debug.index('"rx56_icmp_drop"'), debug.index('"input_drop"'))
            self.assertIn('@th,192,32 == 0xc0000204 @th,240,16 == 22', debug)
            for line in debug.splitlines():
                if line not in basic.splitlines():
                    self.assertNotRegex(line, r"\b(accept|drop|reject|log|queue)\b")
            (self.folder / "ka_peer").write_text("192.0.2.1")
            env["allow_keepalive"]("snx-tun", True)
            ka = run.call_args.kwargs["input"]
            self.assertEqual(ka.count("accept"), 1)
            self.assertIn('oifname "snx-tun" ip daddr 192.0.2.1 udp dport 18234 counter accept', ka)
            self.assertTrue(DEBUG_COUNTERS <= set(re.findall(r'comment "([^"]+)"', debug + ka)))

    async def test_debug_icmp_measurement_and_cli(self):
        from unittest.mock import Mock
        from scripts.vpn_debug import describe_packets
        env = self.run_test.__globals__
        initial = dict(rx56=0, rx56_icmp=0, icmp56_3_13=0, rx56_icmp_drop=0,
                       rx56_icmp_quotes_target=0, tcp_syn_out=2, icmp56_3_4=0)
        final = dict(initial, rx56=1, rx56_icmp=1, icmp56_3_13=1, rx56_icmp_drop=1,
                     rx56_icmp_quotes_target=1, tcp_syn_out=8)
        env["firewall_counts"] = Mock(side_effect=[initial.copy() for _ in range(3)] + [final.copy(), final])
        env["counters"] = Mock(side_effect=[(40,40)] * 3 + [(96,400), None])
        await self.run_test(*self.args, False, False)
        data = auth._diagnostics(self.folder)
        self.assertTrue(data.traffic_last_known)
        self.assertEqual((data.rx_bytes, data.tx_bytes), (56, 360))
        sample = data.measurements[0]
        self.assertEqual(sample.packets["tcp_syn_out"], 6)
        self.assertNotIn("icmp56_3_4", sample.packets)
        self.assertEqual(sample.packets["rx56_icmp_quotes_target"], 1)
        with patch("builtins.print") as output:
            describe_packets(sample.model_dump())
        self.assertIn("type 3, code 13 (communication administratively prohibited)", str(output.call_args_list))

    def test_six_detailed_samples_remain_bounded_and_validated(self):
        import json
        from atlas.vpn.checkpoint import DEBUG_COUNTERS
        path = self.folder / "diagnostics"
        packets = dict.fromkeys(DEBUG_COUNTERS, 2**64 - 1)
        data = dict(keepalive="confirmed", attempts=["timeout"] * 6,
                    measurements=[dict(packets=packets)] * 6, packets=packets)
        path.write_text(json.dumps(data))
        self.assertGreater(path.stat().st_size, 4096)
        self.assertEqual(len(auth._diagnostics(self.folder).measurements), 6)
        for invalid in ({"private": 1}, {"rx56": -1}, {"rx56": True}, {"rx56": 2**64}):
            path.write_text(json.dumps(dict(data, packets=invalid)))
            self.assertIsNone(auth._diagnostics(self.folder))
        path.write_text(json.dumps(data) + " " * 32768)
        self.assertIsNone(auth._diagnostics(self.folder))

    def test_only_fixed_nft_counters_are_recorded(self):
        from unittest.mock import patch
        import json
        env = self.run_test.__globals__
        rules = [{"rule": {"comment": name, "expr": [{"counter":{"packets": count}}, {"drop":None}]}}
                 for name, count in (("output_drop", 5), ("tcp_in", 0), ("private", 15), ("tcp_in", 1))]
        with patch("subprocess.check_output", return_value=json.dumps({"nftables":rules})):
            self.assertEqual(env["firewall_counts"](), {"output_drop":5, "tcp_in":1})
        with patch("subprocess.check_output", side_effect=FileNotFoundError):
            self.assertEqual(env["firewall_counts"](), {})
        self.assertEqual(env["delta"]({"tx_bytes":9}, {"tx_bytes":2}), {})

    async def test_reply_required_and_transient_errors_retried(self):
        import errno
        def respond(delay):
            if delay == .5:
                self.probe.assert_not_awaited()
                (self.folder / "ka_reply").touch()
        self.sleep.side_effect = respond
        self.probe.side_effect = [TimeoutError(), OSError(errno.ENETUNREACH, "network"), None]
        await self.run_test(*self.args, True, False)
        data = auth._diagnostics(self.folder)
        self.assertEqual(data.attempts, ["timeout", "unreachable", "connected"])
        self.assertEqual((data.rx_bytes, data.tx_bytes), (6, 9))
        self.assertEqual(data.keepalive, "confirmed")
        self.assertEqual(self.sleep.await_count, 3)

    async def test_no_reply_skips_target(self):
        from unittest.mock import Mock
        self.run_test.__globals__["time"] = SimpleNamespace(monotonic=Mock(side_effect=[0, 41]))
        with self.assertRaisesRegex(ValueError, "keepalive_failed"):
            await self.run_test(*self.args, True, False)
        self.probe.assert_not_awaited()
        self.assertEqual(auth._diagnostics(self.folder).keepalive, "missing")
        self.assertEqual(auth._diagnostics(self.folder).keepalive_replies, 0)
        self.assertTrue((self.folder / "keepalive_failed").exists())

    async def test_ssl_stability_without_ipsec_markers(self):
        from unittest.mock import AsyncMock
        monitor = AsyncMock()
        self.run_test.__globals__["monitor"] = monitor
        await self.run_test(*self.args, False, True)
        monitor.assert_awaited_once_with(*self.args, duration=600)
        data = auth._diagnostics(self.folder)
        self.assertEqual(data.keepalive, "not_applicable")
        self.assertEqual(data.attempts, ["connected", "connected"])
        self.assertFalse((self.folder / "waiting_keepalive").exists())

    async def test_ssl_no_keepalive_and_bounded_refusal(self):
        self.probe.side_effect = ConnectionRefusedError()
        with self.assertRaises(ConnectionRefusedError):
            await self.run_test(*self.args, False, False)
        data = auth._diagnostics(self.folder)
        self.assertEqual(data.keepalive, "not_applicable")
        self.assertEqual(data.attempts, ["refused"] * 3)
        self.assertTrue((self.folder / "target_refused").exists())

    async def test_no_retry_after_route_loss(self):
        self.run_test.__globals__["ready"].side_effect = [True, False]
        self.probe.side_effect = TimeoutError()
        with self.assertRaisesRegex(ValueError, "tunnel_lost"):
            await self.run_test(*self.args, False, False)
        self.assertEqual(self.probe.await_count, 1)
        self.assertFalse((self.folder / "target_timeout").exists())

    async def test_stability_records_both_checks(self):
        from unittest.mock import AsyncMock
        (self.folder / "ka_reply").touch()
        self.run_test.__globals__["monitor"] = AsyncMock()
        await self.run_test(*self.args, True, True)
        self.assertEqual(auth._diagnostics(self.folder).attempts, ["connected", "connected"])

    def test_offline_linux_comparison_uses_selected_source(self):
        from ipaddress import IPv4Address, IPv4Interface
        from deployment.checkpoint import compare_route
        routes = [{"dev":"snx-tun", "prefsrc":"192.0.2.3"},
                  {"mtu":1400, "addr_info":[{"local":"192.0.2.3","prefixlen":23}]}]
        with patch.object(compare_route, "ip", side_effect=routes) as ip:
            local = compare_route.local_route(IPv4Address("198.51.100.10"))
        self.assertEqual(ip.call_count, 2)
        atlas = dict(local, source=IPv4Interface("192.0.3.4/23"), mtu=1350)
        rows = compare_route.compare(local, atlas)
        self.assertEqual([row[-1] for row in rows], ["same", "different address, same prefix", "same", "different"])

    def test_worker_cannot_supply_arbitrary_log_text(self):
        path = self.folder / "diagnostics"
        for text in ('{"keepalive":"confirmed","attempts":["secret"]}',
                     '{"keepalive":"missing","attempts":[],"extra":"secret"}', " " * 514):
            path.write_text(text)
            self.assertIsNone(auth._diagnostics(self.folder))
        path.unlink()
        path.symlink_to("missing")
        self.assertIsNone(auth._diagnostics(self.folder))

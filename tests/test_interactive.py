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
                    protocol="ipsec", auth_method="interactive_saml")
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

    def test_namespace_restrictions(self):
        import runpy
        from unittest.mock import Mock
        launcher = runpy.run_path("deployment/checkpoint/broker.py")["launch"]
        docker = Mock()
        launcher.__globals__["docker"] = docker
        launcher("browser", "key", "/run/example", "container:worker", "12001:12001")
        args = docker.call_args.args
        self.assertIn("container:worker", args)
        self.assertIn("--cap-drop=ALL", args)
        self.assertIn("12001:12001", args)
        for option in ("--privileged", "--cap-add=NET_ADMIN", "--publish", "-p", "host"):
            self.assertNotIn(option, args)
        self.assertNotIn("docker.sock", " ".join(args))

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
        link = json.dumps([dict(linkinfo={"info_kind":"xfrm","info_data":{"if_id":"0x2"}},
                              addr_info=[{"family":"inet","scope":"global"}])])
        states = "src a dst b\n proto esp if_id 0x2\nsrc b dst a\n proto esp if_id 0x2"
        policy = "src a dst b\n dir out if_id 0x2\nsrc b dst a\n dir in if_id 0x2"
        for direction, dev, ok in [(policy, "snx-xfrm", True), (policy, "eth0", False),
                                    (policy.split("src b")[0], "snx-xfrm", False)]:
            ready.__globals__["ip"] = Mock(side_effect=[link, states, direction,
                                                        json.dumps([dict(dev=dev)])])
            self.assertEqual(ready(["192.0.2.1"]), ok)

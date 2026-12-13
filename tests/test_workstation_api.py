"""Offline pairing through the real routes, with a simulated host manager."""
import hashlib
import hmac
from io import BytesIO
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient

from atlas.api.errors import register_error_handlers
from atlas.api.middleware import install_request_middleware
from atlas.api.routes import workstations as ws
from atlas.auth import Principal

KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIH188Bc4yH9xR3PqGuZiMqZit/fkpMXS7FZZlDP6EoHS"
BASE = "/api/workstations"
ORIGIN = "https://atlas.example.org"
BODY = dict(name="Lab Mac", host="ssh.example.org", port=2222)


class Pairing(unittest.TestCase):
    def setUp(self):
        ws.pending.clear()
        self.addCleanup(ws.pending.clear)
        app = FastAPI()
        install_request_middleware(app)
        register_error_handlers(app)
        app.include_router(ws.router, prefix="/api")
        app.state.auth = SimpleNamespace(authenticate=lambda t: (
            Principal(username="admin", role="admin"), "token") if t in ("a", "b") else None)
        self.client = TestClient(app, base_url=ORIGIN)
        self.client.cookies.set("atlas_admin_session", "a")
        self.client.cookies.set("atlas_csrf", "token")
        self.client.headers.update({"Origin": ORIGIN, "X-CSRF-Token": "token"})
        env = patch.dict(os.environ, ATLAS_CHECKPOINT_ORIGIN=ORIGIN)
        env.start()
        self.addCleanup(env.stop)
        host = patch.object(ws, "manager", return_value={"ready": True, "account": None, "host_key": KEY})
        self.manager = host.start()
        self.addCleanup(host.stop)

    def enroll(self):
        response = self.client.post(BASE + "/begin", json=BODY)
        self.assertEqual(response.status_code, 200, response.text)
        code = response.json()["code"]
        bundle = self.client.get(BASE + "/installer")
        self.assertEqual(bundle.headers["cache-control"], "no-store")
        with ZipFile(BytesIO(bundle.content)) as archive:
            for file in ("mac.py", "bridge.py", "setup.py"):
                compile(archive.read(file), file, "exec")
            manifest = archive.read("enrollment.json")
            self.assertNotIn(code.encode(), manifest)
            info = json.loads(manifest)
            self.assertEqual(info["host"], BODY["host"])
        proof = hmac.new(code.encode(), (info["nonce"] + "\n" + KEY).encode(), hashlib.sha256).hexdigest()
        return dict(proof=proof, key=KEY)

    def test_confirm_consumes_code_and_never_takes_operator_from_request(self):
        claim = self.enroll()
        review = self.client.post(BASE + "/claim", json=claim)
        self.assertEqual(review.status_code, 200)
        fingerprint = review.json()["fingerprint"]
        self.assertEqual(fingerprint, "SHA256:gmm3o7qXZFVPCOYT6wJ2/zrnQ9kQDuAyx0yR31khxWU")
        self.assertEqual(self.client.post(BASE + "/claim", json=claim).status_code, 409)
        self.assertEqual(self.client.post(BASE + "/approve", json={"fingerprint": "wrong"}).status_code, 409)
        for expected in [200, 409]:
            self.assertEqual(self.client.post(BASE + "/approve", json={"fingerprint": fingerprint}).status_code, expected)
        self.manager.assert_called_with("approve", "admin", expected=None, key=KEY, host_key=KEY, **BODY)

    def test_csrf_origin_automation_and_session(self):
        claim = self.enroll()
        self.client.cookies.set("atlas_admin_session", "b")
        self.assertEqual(self.client.post(BASE + "/claim", json=claim).status_code, 409)
        self.assertEqual(self.client.get(BASE + "/installer").status_code, 409)
        for headers in ({"Origin": "https://other.example.org"}, {"X-CSRF-Token": "bad"},
                        {"Authorization": "Bearer a"}):
            self.assertEqual(self.client.post(BASE + "/begin", json=BODY, headers=headers).status_code, 403)

    def test_expiry_tamper_and_invalid_endpoint(self):
        claim = self.enroll()
        self.assertEqual(self.client.post(BASE + "/claim", json=dict(claim, proof="0"*64)).status_code, 409)
        next(iter(ws.pending.values()))["expires"] = 0
        self.assertEqual(self.client.post(BASE + "/claim", json=claim).status_code, 409)
        for change in (dict(host="192.0.2.1"), dict(port=0), dict(admin="other")):
            self.assertEqual(self.client.post(BASE + "/begin", json=dict(BODY, **change)).status_code, 422)

    def test_revoke_cancels_pending_enrollment(self):
        claim = self.enroll()
        user = "atlasws-" + "a" * 16
        self.assertEqual(self.client.post(BASE + "/revoke", json={"account": user}).status_code, 200)
        self.manager.assert_called_with("revoke", "admin", expected=user)
        self.assertEqual(self.client.post(BASE + "/claim", json=claim).status_code, 409)

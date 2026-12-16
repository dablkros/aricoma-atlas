import unittest
from unittest.mock import Mock, patch

import requests

from scripts import deploy_netbox as deploy


def response(status, detail=None):
    reply = Mock(status_code=status, text="sensitive payload")
    reply.json.return_value = {"detail": detail}
    return reply


class NetBoxTokenDeploymentTests(unittest.TestCase):
    def setUp(self):
        self.bao = Mock()
        self.get = self.mock(deploy.requests, "get")
        self.post = self.mock(deploy.requests, "post")
        self.sleep = self.mock(deploy.time, "sleep")
        self.mock(deploy, "openbao_read_optional").return_value = {"token": "old"}
        self.mock(deploy, "get_netbox_url").return_value = "http://localhost:8000"

    def mock(self, module, name):
        item = patch.object(module, name)
        self.addCleanup(item.stop)
        return item.start()

    def provision(self):
        state = {"superuser_name": "admin", "superuser_password": "dummy"}
        return deploy.provision_api_token({}, state, self.bao, "session")

    def test_database_recovery_reuses_saved_token(self):
        self.get.side_effect = [response(500), requests.Timeout(), response(200)]
        self.assertEqual(self.provision(), "old")
        self.assertEqual(self.sleep.call_count, 2)
        self.post.assert_not_called()
        self.bao.kv_write.assert_not_called()

    def test_outage_stops_without_rotation(self):
        self.get.return_value = response(500)
        with self.assertRaisesRegex(RuntimeError, "HTTP 500"):
            self.provision()
        self.assertEqual(self.get.call_count, 5)
        self.post.assert_not_called()
        self.bao.kv_write.assert_not_called()

    def test_access_denial_does_not_replace_credentials(self):
        for status, detail in [(403, "Token disabled"), (403, "Permission denied"), (302, None)]:
            with self.subTest(status=status, detail=detail):
                self.get.return_value = response(status, detail)
                with self.assertRaises(RuntimeError):
                    self.provision()
        self.post.assert_not_called()
        self.bao.kv_write.assert_not_called()

    def test_expired_token_provisioned_once_and_verified(self):
        self.get.side_effect = [response(403, "Token expired"), response(503), response(200)]
        self.post.return_value = response(201)
        self.post.return_value.json.return_value = {"version": 2, "key": "key", "token": "value"}
        self.assertEqual(self.provision(), "nbt_key.value")
        self.post.assert_called_once()
        self.bao.kv_write.assert_called_once_with("session", "netbox/api", {"token": "nbt_key.value"})

    def test_failed_creation_is_not_replayed_or_logged(self):
        self.get.return_value = response(401, "Invalid v2 token")
        self.post.return_value = response(500)
        with self.assertRaisesRegex(RuntimeError, "HTTP 500") as error:
            self.provision()
        self.assertNotIn("sensitive payload", str(error.exception))
        self.post.assert_called_once()
        self.bao.kv_write.assert_not_called()

    def test_worker_leaves_running_dependencies_alone(self):
        compose = self.mock(deploy, "compose")
        deploy.start_netbox_worker("runtime")
        compose.assert_called_once_with("runtime", ["up", "-d", "--no-deps", "netbox-worker"])

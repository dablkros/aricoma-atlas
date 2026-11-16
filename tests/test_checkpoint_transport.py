import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "automation" / "library" / "atlas_gaia_clish.py"
)


def load_transport_module():
    ansible = types.ModuleType("ansible")
    module_utils = types.ModuleType("ansible.module_utils")
    basic = types.ModuleType("ansible.module_utils.basic")
    basic.AnsibleModule = object
    spec = importlib.util.spec_from_file_location(
        "atlas_gaia_clish_transport_test", MODULE_PATH,
    )
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {
        "ansible": ansible,
        "ansible.module_utils": module_utils,
        "ansible.module_utils.basic": basic,
    }):
        spec.loader.exec_module(module)
    return module


class ModuleExit(SystemExit):
    pass


class FakeAnsibleModule:
    def __init__(self, params):
        self.params = params
        self.result = None

    def exit_json(self, **payload):
        self.result = payload
        raise ModuleExit()

    def fail_json(self, **payload):
        self.result = payload
        raise AssertionError(payload)


class FakeChannel:
    def __init__(self):
        self.chunks = [b"ZI1DLNMHOP01> "]
        self.sent = []

    def recv_ready(self):
        return bool(self.chunks)

    def recv(self, _size):
        return self.chunks.pop(0)

    def send(self, value):
        self.sent.append(value)
        command = value.strip()
        if command:
            self.chunks.append(
                f"{command}\r\nfixture for {command}\r\nZI1DLNMHOP01> ".encode()
            )


class FakeClient:
    def __init__(self):
        self.channel = FakeChannel()
        self.invoke_count = 0
        self.closed = False

    def invoke_shell(self, **_kwargs):
        self.invoke_count += 1
        return self.channel

    def close(self):
        self.closed = True


class CheckPointTransportTests(unittest.TestCase):
    def test_two_clish_commands_share_one_ssh_shell_and_client_is_closed(self):
        transport = load_transport_module()
        fake_module = FakeAnsibleModule({
            "host": "192.0.2.7", "port": 22,
            "username": "fixture", "password": "fixture",
            "commands": [
                {"id": "hostname", "command": "show hostname", "shell": "gaia_clish"},
                {"id": "version", "command": "show version all", "shell": "gaia_clish"},
            ],
            "expert_password": None, "connect_timeout": 5,
            "command_timeout": 5, "host_key_checking": True,
            "known_hosts_path": "/fixture/known_hosts",
        })
        client = FakeClient()
        transport.AnsibleModule = lambda **_kwargs: fake_module
        transport._connect = lambda _params: client

        with self.assertRaises(ModuleExit):
            transport.main()

        self.assertEqual(1, client.invoke_count)
        self.assertEqual(
            ["show hostname\n", "show version all\n"], client.channel.sent,
        )
        self.assertEqual(2, len(fake_module.result["commands"]))
        self.assertTrue(client.closed)

    def test_arbitrary_commands_and_unverified_shell_are_rejected(self):
        transport = load_transport_module()
        with self.assertRaisesRegex(ValueError, "allow-listed"):
            transport._command_spec("rm -rf /", 30)
        spec = transport._command_spec({
            "command": "show version all", "shell": "gaia_gclish",
            "timeout_seconds": 30,
        }, 30)
        self.assertEqual("gaia_gclish", spec["shell"])

    def test_unverified_gclish_is_reported_without_sending_a_command(self):
        transport = load_transport_module()
        fake_module = FakeAnsibleModule({
            "host": "192.0.2.7", "port": 22,
            "username": "fixture", "password": "fixture",
            "commands": [{
                "id": "version", "command": "show version all",
                "shell": "gaia_gclish", "scope": "security_group",
            }],
            "expert_password": None, "connect_timeout": 5,
            "command_timeout": 5, "host_key_checking": True,
            "known_hosts_path": "/fixture/known_hosts",
        })
        client = FakeClient()
        transport.AnsibleModule = lambda **_kwargs: fake_module
        transport._connect = lambda _params: client

        with self.assertRaises(ModuleExit):
            transport.main()

        self.assertEqual([], client.channel.sent)
        self.assertTrue(fake_module.result["commands"][0]["failed"])
        self.assertIn("not supported", fake_module.result["commands"][0]["message"])
        self.assertTrue(client.closed)


if __name__ == "__main__":
    unittest.main()

import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

from atlas.prophylaxis.checkpoint_raw import checkpoint_raw_commands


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


class ModuleFailure(SystemExit):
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
        raise ModuleFailure(payload)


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
    def collect(self, profile, prompt, *, after_gclish=None, expert_password=None):
        transport = load_transport_module()
        specs = checkpoint_raw_commands(profile, "full_collection")
        module = FakeAnsibleModule(dict(commands=specs, command_timeout=5,
                                        expert_password=expert_password))
        client = FakeClient()
        channel = client.channel
        channel.chunks = [prompt.encode()]

        def send(value):
            nonlocal prompt
            channel.sent.append(value.strip())
            if value == "gclish\n":
                prompt = after_gclish
            if value == "expert\n":
                channel.chunks.append(b"Enter expert password:")
                return
            if expert_password and value.strip() == expert_password:
                prompt = "[Expert@sms:0]#"
                channel.chunks.append(prompt.encode())
                return
            channel.chunks.append(f"{value}sample\r\n{prompt}".encode())

        channel.send = send
        transport.AnsibleModule = lambda **kwargs: module
        transport._connect = lambda params: client
        with self.assertRaises(ModuleExit):
            transport.main()
        self.assertTrue(client.closed)
        return channel.sent, module.result["commands"]

    def test_local_member_scope_and_prompt_are_required_together(self):
        profile = "checkpoint-security-group-member"
        prompt = "[Local SGM] lab-fw-ch01-01:0>"
        sent, records = self.collect(profile, prompt)
        self.assertEqual(20, len(sent))
        self.assertTrue(all(r["scope"] == "security_group_member" for r in records))
        self.assertTrue(all(cmd.startswith("show ") for cmd in sent))
        self.assertIn("show asset power-supply", sent)
        self.assertIn("show smo image auto-clone state", sent)
        for wrong in ("lab>", "[Global] lab-ch01-01:0>", "[Expert@lab:0]#"):
            with self.assertRaisesRegex(ModuleFailure, "Local SGM"):
                self.collect(profile, wrong)
        for other in ("checkpoint-security-group", "checkpoint-orchestrator", "checkpoint-sms"):
            with self.assertRaisesRegex(ModuleFailure, "Local SGM"):
                self.collect(other, prompt)

    def test_gaia_secrets_removed_before_ansible_result(self):
        transport = load_transport_module()
        config = ("show configuration\nset grub2-password-hash HASHVALUE\n"
                  "set user lab password-hash HASHVALUE\nset expert-password-hash HASHVALUE\n"
                  "add backup-scheduled lab scp ip 192.0.2.1 password PASSVALUE\n"
                  "set password-controls password-hash SHA512\nlab>")
        clean = transport._clean_output(config, "show configuration", "lab>")
        self.assertEqual(4, clean.count("<redacted>"))
        self.assertNotIn("HASHVALUE", clean)
        self.assertNotIn("PASSVALUE", clean)
        self.assertIn("password-hash SHA512", clean)

    def test_global_shell_direct_and_from_expert(self):
        for prompt in ("[Global] gw-ch01-01>", "[Expert@gw-ch01-01:0]#"):
            sent, records = self.collect("checkpoint-security-group", prompt,
                                         after_gclish="[Global] gw-ch01-01>")
            self.assertEqual(int(prompt.endswith("#")), sent.count("gclish"))
            self.assertIn("show asset power-supply", sent)
            self.assertIn("show smo image auto-clone state", sent)
            self.assertEqual(21, len(records))
            self.assertTrue(all(r["stdout"] == "sample" for r in records))

    def test_group_never_uses_local_clish_even_for_asg_stat(self):
        for prompt in ("gw>", "[Expert@gw:0]#"):
            sent, records = self.collect("checkpoint-security-group", prompt, after_gclish="gw>")
            self.assertEqual(["gclish"] if prompt.endswith("#") else [], sent)
            self.assertTrue(all(r["failed"] for r in records))

    def test_sms_direct_expert_keeps_canonical_names(self):
        sent, records = self.collect("checkpoint-sms", "[Expert@sms:0]#")
        self.assertEqual(27, len(records))
        for r in records:
            command = r["command"]
            self.assertIn(f'clish -c "{command}"' if r["shell"] == "gaia_clish" else command, sent)
            self.assertEqual("sample", r["stdout"])
        self.assertIn('clish -c "netstat -ni"', sent)
        self.assertIn('clish -c "cpinfo -y all"', sent)
        self.assertIn("ls -lah /var/log/hcp/last/ | grep hcp_report", sent)
        self.assertIn("hcp --show-last-full", sent)

    def test_sms_clish_then_expert(self):
        sent, records = self.collect("checkpoint-sms", "sms>", expert_password="fixture-secret")
        self.assertLess(sent.index("cpinfo -y all"), sent.index("expert"))
        self.assertLess(sent.index("expert"), sent.index("df -h"))
        self.assertNotIn("fixture-secret", str(records))
        sent, records = self.collect("checkpoint-sms", "sms>")
        self.assertNotIn("expert", sent)
        self.assertTrue(all(r["failed"] == (r["shell"] == "expert") for r in records))

    def test_orchestrator_once_only(self):
        sent, records = self.collect("checkpoint-orchestrator", "mho>")
        self.assertEqual(20, len(set(sent)))
        self.assertEqual(len(sent), len(records))
        self.assertEqual(1, sent.count("show smo image auto-clone state"))
        self.assertIn("show virtual-system all", sent)
        self.assertIn("show asset power-supply", sent)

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

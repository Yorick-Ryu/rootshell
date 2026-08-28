import base64
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).parents[1] / "scripts" / "rootshell_codex_notify.py"
SPEC = importlib.util.spec_from_file_location("rootshell_codex_notify_installer", SCRIPT)
HOOK = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(HOOK)


def encoded_config(**overrides):
    value = {
        "gatewayUrl": "https://push.rootshell.com/",
        "token": f"rsp_{'A' * 43}",
        **overrides,
    }
    return base64.b64encode(json.dumps(value).encode()).decode()


class InstallerTests(unittest.TestCase):
    def test_configuration_is_validated_and_normalized(self):
        self.assertEqual(HOOK.install_configuration(encoded_config()), {
            "gatewayUrl": "https://push.rootshell.com",
            "token": f"rsp_{'A' * 43}",
        })
        with self.assertRaises(HOOK.InstallError):
            HOOK.install_configuration(encoded_config(gatewayUrl="http://push.example.com"))
        with self.assertRaises(HOOK.InstallError):
            HOOK.install_configuration(encoded_config(
                gatewayUrl="https://user:password@push.example.com"
            ))
        with self.assertRaises(HOOK.InstallError):
            HOOK.install_configuration(encoded_config(token="wrong"))

    def test_hook_install_is_idempotent_and_preserves_other_hooks(self):
        with tempfile.TemporaryDirectory() as directory:
            hooks_path = Path(directory) / "hooks.json"
            hooks_path.write_text(json.dumps({
                "description": "keep me",
                "hooks": {
                    "PreToolUse": [{
                        "matcher": "Bash",
                        "hooks": [{"type": "command", "command": "check.sh"}],
                    }],
                    "Stop": [{
                        "hooks": [{"type": "command", "command": "other.sh"}],
                    }],
                },
            }))
            command = "/usr/bin/python3 /tmp/rootshell_codex_notify.py"
            with patch.object(HOOK, "HOOKS_PATH", hooks_path):
                HOOK.install_hook_definition(command)
                HOOK.install_hook_definition(command)

            value = json.loads(hooks_path.read_text())
            self.assertEqual(value["description"], "keep me")
            self.assertEqual(
                value["hooks"]["PreToolUse"][0]["hooks"][0]["command"],
                "check.sh",
            )
            handlers = [
                handler
                for group in value["hooks"]["Stop"]
                for handler in group.get("hooks", [])
            ]
            rootshell_handlers = [
                handler for handler in handlers
                if "rootshell_codex_notify.py" in handler.get("command", "")
            ]
            self.assertEqual(len(rootshell_handlers), 1)
            self.assertTrue(rootshell_handlers[0]["async"])
            self.assertIn("other.sh", [handler.get("command") for handler in handlers])

    def test_find_hook_matches_exact_source_and_command(self):
        class RPC:
            def request(self, method, params):
                self.method = method
                self.params = params
                return {"data": [{
                    "cwd": params["cwds"][0],
                    "hooks": [{
                        "sourcePath": str(hooks_path),
                        "eventName": "stop",
                        "command": command,
                        "currentHash": "sha256:abc",
                        "key": "hook-key",
                    }],
                }]}

        with tempfile.TemporaryDirectory() as directory:
            hooks_path = Path(directory) / "hooks.json"
            hooks_path.write_text("{}")
            command = "/usr/bin/python3 /tmp/rootshell_codex_notify.py"
            rpc = RPC()
            with patch.object(HOOK, "HOOKS_PATH", hooks_path):
                found = HOOK.find_installed_hook(rpc, command)
            self.assertEqual(found["key"], "hook-key")
            self.assertEqual(rpc.method, "hooks/list")


if __name__ == "__main__":
    unittest.main()

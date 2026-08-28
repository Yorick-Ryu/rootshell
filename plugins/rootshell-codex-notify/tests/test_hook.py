import importlib.util
import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).parents[1] / "scripts" / "rootshell_codex_notify.py"
SPEC = importlib.util.spec_from_file_location("rootshell_codex_notify", SCRIPT)
HOOK = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(HOOK)


class Response:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _size):
        return b""


class HookTests(unittest.TestCase):
    def test_completion_request_uses_current_cli_stop_message(self):
        captured = {}

        def open_request(request, timeout):
            captured["request"] = request
            captured["timeout"] = timeout
            return Response()

        payload = {
            "hook_event_name": "Stop",
            "turn_id": "turn-123",
            "session_id": "session-456",
            "cwd": "/work/rootshell",
            "last_assistant_message": "Finished the change. token=secret-value",
        }
        with patch.object(HOOK.urllib.request, "urlopen", side_effect=open_request):
            HOOK.send(payload, {
                "gatewayUrl": "https://push.example.com",
                "token": f"rsp_{'A' * 43}",
            })

        body = json.loads(captured["request"].data)
        self.assertEqual(body, {
            "eventId": "turn-123",
            "sessionId": "session-456",
            "projectName": "rootshell",
            "summary": "Finished the change. token=[redacted]",
        })
        self.assertLessEqual(captured["timeout"], 12)

    def test_missing_configuration_is_a_noop(self):
        with patch.object(HOOK.urllib.request, "urlopen") as open_request:
            HOOK.send({"turn_id": "turn-123"}, {})
        open_request.assert_not_called()

    def test_main_is_fail_open_for_invalid_input(self):
        with patch.object(HOOK.sys, "stdin", io.StringIO("not-json")):
            self.assertEqual(HOOK.hook_main(), 0)


if __name__ == "__main__":
    unittest.main()

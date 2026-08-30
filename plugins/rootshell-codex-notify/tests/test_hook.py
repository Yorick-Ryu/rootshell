import importlib.util
import io
import json
import sqlite3
import tempfile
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
    def test_completion_request_matches_previous_notification_style(self):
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
        tmux_identity = HOOK.subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=(
                "LC_ROOTSHELL_TERMINAL_ID="
                "12345678-1234-4abc-8def-1234567890ab\n"
            ),
        )
        with patch.dict(HOOK.os.environ, {"TMUX_PANE": "%0"}, clear=True):
            with patch.object(HOOK.subprocess, "run", return_value=tmux_identity):
                with patch.object(HOOK, "conversation_title", return_value="通知样式调整"):
                    with patch.object(HOOK.urllib.request, "urlopen", side_effect=open_request):
                        HOOK.send(payload, {
                            "gatewayUrl": "https://push.example.com",
                            "token": f"rsp_{'A' * 43}",
                        })

        body = json.loads(captured["request"].data)
        self.assertEqual(body, {
            "eventId": "turn-123",
            "sessionId": "session-456",
            "title": "通知样式调整",
            "summary": "Finished the change. token=[redacted]",
            "tmuxPaneId": "%0",
            "terminalId": "12345678-1234-4abc-8def-1234567890ab",
        })
        self.assertLessEqual(captured["timeout"], 12)

    def test_invalid_terminal_id_is_not_sent(self):
        captured = {}

        def open_request(request, timeout):
            captured["request"] = request
            return Response()

        with patch.dict(
            HOOK.os.environ,
            {"LC_ROOTSHELL_TERMINAL_ID": "not-a-uuid"},
            clear=True,
        ):
            with patch.object(HOOK.urllib.request, "urlopen", side_effect=open_request):
                HOOK.send(
                    {"turn_id": "turn-123", "last_assistant_message": "Done"},
                    {
                        "gatewayUrl": "https://push.example.com",
                        "token": f"rsp_{'A' * 43}",
                    },
                )

        self.assertNotIn("terminalId", json.loads(captured["request"].data))

    def test_plain_terminal_sends_terminal_id(self):
        captured = {}

        def open_request(request, timeout):
            captured["request"] = request
            return Response()

        with patch.dict(
            HOOK.os.environ,
            {"LC_ROOTSHELL_TERMINAL_ID": "12345678-1234-4abc-8def-1234567890ab"},
            clear=True,
        ):
            with patch.object(HOOK.urllib.request, "urlopen", side_effect=open_request):
                HOOK.send(
                    {"turn_id": "turn-123", "last_assistant_message": "Done"},
                    {
                        "gatewayUrl": "https://push.example.com",
                        "token": f"rsp_{'A' * 43}",
                    },
                )

        body = json.loads(captured["request"].data)
        self.assertEqual(
            body["terminalId"],
            "12345678-1234-4abc-8def-1234567890ab",
        )
        self.assertNotIn("tmuxPaneId", body)

    def test_tmux_session_provides_terminal_id(self):
        result = HOOK.subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=(
                "LC_ROOTSHELL_TERMINAL_ID="
                "12345678-1234-4abc-8def-1234567890ab\n"
            ),
        )
        with patch.dict(HOOK.os.environ, {"TMUX_PANE": "%7"}, clear=True):
            with patch.object(HOOK.subprocess, "run", return_value=result) as run:
                self.assertEqual(
                    HOOK.rootshell_terminal_id("%7"),
                    "12345678-1234-4abc-8def-1234567890ab",
                )

        run.assert_called_once_with(
            [
                "tmux",
                "show-environment",
                "-t",
                "%7",
                "LC_ROOTSHELL_TERMINAL_ID",
            ],
            stdout=HOOK.subprocess.PIPE,
            stderr=HOOK.subprocess.DEVNULL,
            text=True,
            timeout=HOOK.TMUX_ENV_TIMEOUT_SECONDS,
            check=False,
        )

    def test_tmux_session_query_failure_is_fail_open(self):
        with patch.dict(HOOK.os.environ, {"TMUX_PANE": "%7"}, clear=True):
            with patch.object(
                HOOK.subprocess,
                "run",
                side_effect=HOOK.subprocess.TimeoutExpired("tmux", 1),
            ):
                self.assertEqual(HOOK.rootshell_terminal_id("%7"), "")

    def test_tmux_uses_session_identity_not_inherited_identity(self):
        captured = {}

        def open_request(request, timeout):
            captured["request"] = request
            return Response()

        missing = HOOK.subprocess.CompletedProcess(args=[], returncode=1, stdout="")
        with patch.dict(
            HOOK.os.environ,
            {
                "TMUX_PANE": "%7",
                "LC_ROOTSHELL_TERMINAL_ID": "12345678-1234-4abc-8def-1234567890ab",
            },
            clear=True,
        ):
            with patch.object(HOOK.subprocess, "run", return_value=missing):
                with patch.object(HOOK.urllib.request, "urlopen", side_effect=open_request):
                    HOOK.send(
                        {"turn_id": "turn-123", "last_assistant_message": "Done"},
                        {
                            "gatewayUrl": "https://push.example.com",
                            "token": f"rsp_{'A' * 43}",
                        },
                    )

        body = json.loads(captured["request"].data)
        self.assertEqual(body["tmuxPaneId"], "%7")
        self.assertNotIn("terminalId", body)

    def test_invalid_tmux_pane_is_not_sent(self):
        captured = {}

        def open_request(request, timeout):
            captured["request"] = request
            return Response()

        with patch.dict(HOOK.os.environ, {"TMUX_PANE": "session:0.0"}):
            with patch.object(HOOK.urllib.request, "urlopen", side_effect=open_request):
                HOOK.send(
                    {"turn_id": "turn-123", "last_assistant_message": "Done"},
                    {
                        "gatewayUrl": "https://push.example.com",
                        "token": f"rsp_{'A' * 43}",
                    },
                )

        self.assertNotIn("tmuxPaneId", json.loads(captured["request"].data))

    def test_notification_text_strips_markdown_and_limits_message(self):
        payload = {
            "last_assistant_message": (
                "## 已完成\n\n- 更新了 [Rootshell](https://example.com)。\n"
                "```sh\necho secret\n```\n" + "后续说明" * 80
            )
        }
        with patch.object(HOOK, "conversation_title", return_value="对话标题"):
            title, message = HOOK.notification_text(payload)
        self.assertEqual(title, "对话标题")
        self.assertNotIn("http", message)
        self.assertNotIn("echo secret", message)
        self.assertLessEqual(len(message), 200)
        self.assertEqual(message, "已完成 更新了 Rootshell。")

    def test_conversation_title_reads_codex_state(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "state_5.sqlite"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, name TEXT)")
                connection.execute(
                    "INSERT INTO threads (id, name) VALUES (?, ?)",
                    ("session-456", "**我的对话**"),
                )
            with patch.object(HOOK, "STATE_DB", database):
                self.assertEqual(
                    HOOK.conversation_title({"session_id": "session-456"}),
                    "我的对话",
                )

    def test_missing_configuration_is_a_noop(self):
        with patch.object(HOOK.urllib.request, "urlopen") as open_request:
            HOOK.send({"turn_id": "turn-123"}, {})
        open_request.assert_not_called()

    def test_main_is_fail_open_for_invalid_input(self):
        with patch.object(HOOK.sys, "stdin", io.StringIO("not-json")):
            self.assertEqual(HOOK.hook_main(), 0)


if __name__ == "__main__":
    unittest.main()

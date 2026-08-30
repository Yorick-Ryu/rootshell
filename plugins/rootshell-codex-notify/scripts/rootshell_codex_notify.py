#!/usr/bin/env python3
"""Install and run the Rootshell Codex completion notification hook."""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import selectors
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any


CODEX_HOME = Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser()
INSTALL_DIR = CODEX_HOME / "rootshell-notify"
CONFIG_PATH = Path(
    os.environ.get(
        "ROOTSHELL_CODEX_NOTIFY_CONFIG",
        str(INSTALL_DIR / "config.json"),
    )
).expanduser()
HOOK_SCRIPT_PATH = INSTALL_DIR / "rootshell_codex_notify.py"
HOOKS_PATH = CODEX_HOME / "hooks.json"
CODEX_CONFIG_PATH = CODEX_HOME / "config.toml"
DEFAULT_TIMEOUT_SECONDS = 8
MAX_TITLE_CHARS = 72
MAX_MESSAGE_CHARS = 200
RPC_TIMEOUT_SECONDS = 15
TMUX_ENV_TIMEOUT_SECONDS = 1
STATE_DB = CODEX_HOME / "state_5.sqlite"
TOKEN_PATTERN = re.compile(r"rsp_[A-Za-z0-9_-]{43}")
SECRET_PATTERNS = (
    re.compile(r"([A-Za-z0-9_]*api[_-]?key[A-Za-z0-9_]*=)[^\s&]+", re.IGNORECASE),
    re.compile(r"([A-Za-z0-9_]*token[A-Za-z0-9_]*=)[^\s&]+", re.IGNORECASE),
    re.compile(r"([A-Za-z0-9_]*password[A-Za-z0-9_]*=)[^\s&]+", re.IGNORECASE),
    re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE),
)


class InstallError(RuntimeError):
    """An actionable setup failure."""


class CodexAppServer:
    """Small JSONL client for the local Codex app-server."""

    def __init__(self, codex: str):
        env = os.environ.copy()
        env["CODEX_HOME"] = str(CODEX_HOME)
        try:
            self.process = subprocess.Popen(
                [codex, "app-server", "--stdio"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=env,
            )
        except OSError as error:
            raise InstallError(f"could not start Codex app-server: {error}") from error
        if self.process.stdin is None or self.process.stdout is None:
            raise InstallError("could not open Codex app-server pipes")
        self._selector = selectors.DefaultSelector()
        self._selector.register(self.process.stdout, selectors.EVENT_READ)
        self._buffer = b""
        self._next_id = 1
        try:
            self.request("initialize", {
                "clientInfo": {
                    "name": "rootshell-codex-notify-installer",
                    "version": "0.1",
                }
            })
        except Exception:
            self.close()
            raise

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        request_id = self._next_id
        self._next_id += 1
        request = json.dumps({
            "id": request_id,
            "method": method,
            "params": params,
        }, separators=(",", ":")).encode("utf-8") + b"\n"
        assert self.process.stdin is not None
        try:
            self.process.stdin.write(request)
            self.process.stdin.flush()
        except (BrokenPipeError, OSError) as error:
            raise InstallError("Codex app-server stopped during setup") from error

        deadline = time.monotonic() + RPC_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            line = self._next_line(deadline)
            if line is None:
                continue
            try:
                response = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(response, dict) or response.get("id") != request_id:
                continue
            if "error" in response:
                raise InstallError(
                    f"Codex {method} failed: {json.dumps(response['error'], ensure_ascii=False)}"
                )
            result = response.get("result")
            if not isinstance(result, dict):
                raise InstallError(f"Codex {method} returned an invalid response")
            return result
        raise InstallError(f"Codex {method} timed out")

    def _next_line(self, deadline: float) -> bytes | None:
        while b"\n" not in self._buffer:
            timeout = max(0.0, deadline - time.monotonic())
            if not self._selector.select(timeout):
                return None
            assert self.process.stdout is not None
            chunk = os.read(self.process.stdout.fileno(), 65536)
            if not chunk:
                raise InstallError("Codex app-server exited during setup")
            self._buffer += chunk
        line, self._buffer = self._buffer.split(b"\n", 1)
        return line

    def close(self) -> None:
        try:
            if self.process.stdin is not None:
                self.process.stdin.close()
            self.process.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)
        finally:
            self._selector.close()

    def __enter__(self) -> "CodexAppServer":
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


def load_config() -> dict[str, Any]:
    try:
        with CONFIG_PATH.open(encoding="utf-8") as handle:
            value = json.load(handle)
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def redact(value: str) -> str:
    for pattern in SECRET_PATTERNS:
        if pattern.pattern.startswith("Bearer"):
            value = pattern.sub("Bearer [redacted]", value)
        else:
            value = pattern.sub(r"\1[redacted]", value)
    return value


def shorten(value: str, limit: int) -> str:
    value = value.strip()
    if len(value) <= limit:
        return value
    return f"{value[: limit - 1].rstrip()}…"


def plain_text(markdown: str) -> str:
    """Reduce a final Markdown answer to notification-friendly plain text."""
    value = re.sub(r"```.*?```", "", markdown, flags=re.DOTALL)
    value = re.sub(r"!\[[^]]*\]\([^)]*\)", "", value)
    value = re.sub(r"\[([^]]+)]\([^)]*\)", r"\1", value)
    value = re.sub(r"https?://\S+", "", value)
    value = re.sub(r"(?m)^\s*(?:#{1,6}|[-*+]>?|\d+[.)])\s*", "", value)
    value = re.sub(r"[`*_~]", "", value)
    return re.sub(r"\s+", " ", value).strip()


def summarize(markdown: str) -> str:
    """Build the same short extractive summary as the previous push hook."""
    value = plain_text(redact(markdown))
    if not value:
        return "任务已完成，请回到 Codex 查看结果。"

    sentences = re.split(r"(?<=[。！？!?；;])\s*", value)
    selected: list[str] = []
    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        candidate = "".join(selected) + sentence
        if selected and len(candidate) > MAX_MESSAGE_CHARS:
            break
        selected.append(sentence)
        if len(candidate) >= MAX_MESSAGE_CHARS:
            break
    return shorten("".join(selected) or value, MAX_MESSAGE_CHARS)


def conversation_title(payload: dict[str, Any]) -> str:
    """Read the user-visible conversation name from Codex's local state."""
    session_id = text(payload.get("session_id"))
    if not session_id:
        return ""
    try:
        with sqlite3.connect(
            f"{STATE_DB.resolve().as_uri()}?mode=ro", uri=True, timeout=1
        ) as connection:
            row = connection.execute(
                "SELECT name FROM threads WHERE id = ?", (session_id,)
            ).fetchone()
    except (OSError, sqlite3.Error):
        return ""
    if not row or not isinstance(row[0], str):
        return ""
    return plain_text(redact(row[0]))


def notification_text(payload: dict[str, Any]) -> tuple[str, str]:
    message = summarize(text(payload.get("last_assistant_message")))
    headline = message.split("。", 1)[0].strip()
    title = shorten(
        conversation_title(payload) or headline or "任务完成",
        MAX_TITLE_CHARS,
    )
    return title, message


def rootshell_tmux_pane_id() -> str:
    """Return tmux's pane identifier (for example, %0), when available."""
    candidate = text(os.environ.get("TMUX_PANE"))
    return candidate if re.fullmatch(r"%[0-9]+", candidate) else ""


TERMINAL_ID_VARIABLE = "LC_ROOTSHELL_TERMINAL_ID"


def tmux_session_terminal_id(pane_id: str) -> str:
    """Read Rootshell's terminal ID from the pane's tmux session."""
    try:
        result = subprocess.run(
            [
                "tmux",
                "show-environment",
                "-t",
                pane_id,
                TERMINAL_ID_VARIABLE,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=TMUX_ENV_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if result.returncode != 0:
        return ""
    prefix = f"{TERMINAL_ID_VARIABLE}="
    value = text(result.stdout)
    return value[len(prefix):] if value.startswith(prefix) else ""


def rootshell_terminal_id(tmux_pane_id: str = "") -> str:
    """Return the Rootshell TerminalView UUID for this remote terminal."""
    if tmux_pane_id:
        candidate = tmux_session_terminal_id(tmux_pane_id)
    else:
        candidate = text(os.environ.get(TERMINAL_ID_VARIABLE))
    try:
        return str(uuid.UUID(candidate))
    except ValueError:
        return ""


def send(payload: dict[str, Any], config: dict[str, Any]) -> None:
    gateway_url = text(
        os.environ.get("ROOTSHELL_PUSH_GATEWAY_URL")
        or config.get("gatewayUrl")
    ).rstrip("/")
    token = text(
        os.environ.get("ROOTSHELL_CODEX_NOTIFY_TOKEN")
        or config.get("token")
    )
    if not gateway_url or not token:
        return

    turn_id = text(payload.get("turn_id"))
    if not turn_id:
        return

    title, summary = notification_text(payload)
    body: dict[str, Any] = {
        "eventId": turn_id,
        "sessionId": text(payload.get("session_id")),
        "title": title,
        "summary": summary,
    }
    tmux_pane_id = rootshell_tmux_pane_id()
    if tmux_pane_id:
        body["tmuxPaneId"] = tmux_pane_id
    terminal_id = rootshell_terminal_id(tmux_pane_id)
    if terminal_id:
        body["terminalId"] = terminal_id
    request = urllib.request.Request(
        f"{gateway_url}/v1/notifications/codex-complete",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "authorization": f"Bearer {token}",
            "content-type": "application/json",
            "user-agent": "RootshellCodexNotify/0.1",
        },
        method="POST",
    )
    timeout = int(config.get("timeoutSeconds", DEFAULT_TIMEOUT_SECONDS))
    with urllib.request.urlopen(request, timeout=max(1, min(timeout, 12))) as response:
        response.read(1)


def atomic_write(path: Path, data: bytes, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temporary_path = handle.name
            handle.write(data)
            handle.flush()
            os.fchmod(handle.fileno(), mode)
        os.replace(temporary_path, path)
        temporary_path = None
        path.chmod(mode)
    finally:
        if temporary_path is not None:
            try:
                os.unlink(temporary_path)
            except OSError:
                pass


def install_configuration(encoded: str) -> dict[str, Any]:
    try:
        padding = "=" * (-len(encoded) % 4)
        raw = base64.b64decode(encoded + padding, altchars=b"-_", validate=True)
        value = json.loads(raw)
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InstallError("the Rootshell setup configuration is invalid") from error
    if not isinstance(value, dict):
        raise InstallError("the Rootshell setup configuration must be a JSON object")

    gateway_url = text(value.get("gatewayUrl")).rstrip("/")
    token = text(value.get("token"))
    parsed_gateway = urllib.parse.urlsplit(gateway_url)
    if (
        parsed_gateway.scheme != "https"
        or not parsed_gateway.hostname
        or parsed_gateway.username is not None
        or parsed_gateway.password is not None
        or parsed_gateway.query
        or parsed_gateway.fragment
    ):
        raise InstallError("the Rootshell push gateway must use HTTPS")
    if TOKEN_PATTERN.fullmatch(token) is None:
        raise InstallError("the Rootshell device send token is invalid")
    return {"gatewayUrl": gateway_url, "token": token}


def hook_command(python: str) -> str:
    return f"{shlex.quote(python)} {shlex.quote(str(HOOK_SCRIPT_PATH))}"


def install_hook_definition(command: str) -> None:
    if HOOKS_PATH.exists():
        try:
            root = json.loads(HOOKS_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise InstallError(f"could not read {HOOKS_PATH}: {error}") from error
        if not isinstance(root, dict):
            raise InstallError(f"{HOOKS_PATH} must contain a JSON object")
    else:
        root = {}

    hooks = root.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise InstallError(f"{HOOKS_PATH}: hooks must be a JSON object")
    stop_groups = hooks.setdefault("Stop", [])
    if not isinstance(stop_groups, list):
        raise InstallError(f"{HOOKS_PATH}: hooks.Stop must be an array")

    retained_groups: list[Any] = []
    for group in stop_groups:
        if not isinstance(group, dict):
            retained_groups.append(group)
            continue
        handlers = group.get("hooks")
        if not isinstance(handlers, list):
            retained_groups.append(group)
            continue
        retained_handlers = [
            handler for handler in handlers
            if not (
                isinstance(handler, dict)
                and "rootshell_codex_notify.py" in text(handler.get("command"))
            )
        ]
        if retained_handlers:
            retained_group = dict(group)
            retained_group["hooks"] = retained_handlers
            retained_groups.append(retained_group)

    retained_groups.append({
        "hooks": [{
            "type": "command",
            "command": command,
            "async": True,
            "timeout": 15,
            "statusMessage": "Notifying Rootshell",
        }]
    })
    hooks["Stop"] = retained_groups
    mode = HOOKS_PATH.stat().st_mode & 0o777 if HOOKS_PATH.exists() else 0o600
    atomic_write(
        HOOKS_PATH,
        (json.dumps(root, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        mode,
    )


def find_installed_hook(rpc: CodexAppServer, command: str) -> dict[str, Any]:
    result = rpc.request("hooks/list", {"cwds": [str(Path.cwd())]})
    entries = result.get("data")
    if not isinstance(entries, list):
        raise InstallError("Codex hooks/list did not return hook data")
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        installed_hooks = entry.get("hooks")
        if not isinstance(installed_hooks, list):
            continue
        for hook in installed_hooks:
            if not isinstance(hook, dict):
                continue
            try:
                source_path = Path(text(hook.get("sourcePath"))).resolve()
            except (OSError, RuntimeError):
                continue
            if (
                source_path == HOOKS_PATH.resolve()
                and text(hook.get("eventName")) == "stop"
                and text(hook.get("command")) == command
            ):
                return hook
    raise InstallError("Codex did not discover the installed Rootshell Stop hook")


def trust_installed_hook(codex: str, command: str) -> str:
    with CodexAppServer(codex) as rpc:
        hook = find_installed_hook(rpc, command)
        key = text(hook.get("key"))
        current_hash = text(hook.get("currentHash"))
        if not key or not current_hash.startswith("sha256:"):
            raise InstallError("Codex returned incomplete hook trust metadata")
        key_path = f"hooks.state.{json.dumps(key, ensure_ascii=False)}.trusted_hash"
        rpc.request("config/value/write", {
            "keyPath": key_path,
            "value": current_hash,
            "mergeStrategy": "upsert",
            "filePath": str(CODEX_CONFIG_PATH),
        })

    with CodexAppServer(codex) as rpc:
        verified = find_installed_hook(rpc, command)
    if verified.get("async") is not True:
        raise InstallError("the installed Rootshell hook is not asynchronous")
    if text(verified.get("trustStatus")) != "trusted":
        raise InstallError(
            "Codex did not persist hook trust; open /hooks and trust Rootshell Codex Notify"
        )
    return current_hash


def copy_hook_script() -> None:
    try:
        source = Path(__file__).resolve()
    except (OSError, RuntimeError):
        source = Path()
    if not source.is_file():
        raise InstallError(
            "download this script to a file before running it with --install-config-base64"
        )
    if source != HOOK_SCRIPT_PATH.resolve():
        try:
            data = source.read_bytes()
        except OSError as error:
            raise InstallError(f"could not read installer script: {error}") from error
        atomic_write(HOOK_SCRIPT_PATH, data, 0o700)
    else:
        HOOK_SCRIPT_PATH.chmod(0o700)


def install(encoded_config: str, send_test: bool) -> int:
    config = install_configuration(encoded_config)
    codex = shutil.which("codex")
    python = shutil.which("python3")
    if codex is None:
        raise InstallError("Codex CLI is not installed or is not on PATH")
    if python is None:
        raise InstallError("python3 is required for Rootshell notifications")

    INSTALL_DIR.mkdir(parents=True, exist_ok=True)
    INSTALL_DIR.chmod(0o700)
    copy_hook_script()
    atomic_write(
        CONFIG_PATH,
        (json.dumps(config, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"),
        0o600,
    )
    command = hook_command(python)
    install_hook_definition(command)
    current_hash = trust_installed_hook(codex, command)

    print("Rootshell Codex completion notifications installed.")
    print(f"Hook: asynchronous Stop ({current_hash})")
    print("Trust: verified")
    if send_test:
        test_payload = {
            "turn_id": f"install-{uuid.uuid4()}",
            "session_id": "rootshell-setup",
            "cwd": str(Path.cwd()),
            "last_assistant_message": "Codex completion notifications are ready.",
        }
        try:
            send(test_payload, config)
            print("Test notification: sent")
        except Exception as error:
            print(f"Test notification: failed ({error})", file=sys.stderr)
    return 0


def hook_main() -> int:
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            return 0
    except (json.JSONDecodeError, OSError):
        return 0

    if text(payload.get("hook_event_name")) != "Stop":
        return 0
    if payload.get("stop_hook_active") is True:
        return 0

    try:
        send(payload, load_config())
    except (
        OSError,
        TimeoutError,
        ValueError,
        urllib.error.HTTPError,
        urllib.error.URLError,
    ):
        # Notification delivery must never change or delay the Codex result.
        pass
    return 0


def main() -> int:
    if not sys.argv[1:]:
        return hook_main()

    parser = argparse.ArgumentParser(
        description="Install the Rootshell Codex notification hook."
    )
    parser.add_argument(
        "--install-config-base64",
        metavar="CONFIG",
        help="device-scoped configuration copied from Rootshell",
    )
    parser.add_argument(
        "--send-test",
        action="store_true",
        help="send a test notification after installation",
    )
    args = parser.parse_args()
    if not args.install_config_base64:
        parser.error("--install-config-base64 is required")
    try:
        return install(args.install_config_base64, args.send_test)
    except InstallError as error:
        print(f"Rootshell notification setup failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

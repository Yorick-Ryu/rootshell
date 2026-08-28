#!/usr/bin/env python3
"""Fail-open Codex Stop hook for Rootshell completion notifications."""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


CONFIG_PATH = Path(
    os.environ.get(
        "ROOTSHELL_CODEX_NOTIFY_CONFIG",
        "~/.codex/rootshell-notify/config.json",
    )
).expanduser()
DEFAULT_TIMEOUT_SECONDS = 8
SUMMARY_LIMIT = 4000
SECRET_PATTERNS = (
    re.compile(r"([A-Za-z0-9_]*api[_-]?key[A-Za-z0-9_]*=)[^\s&]+", re.IGNORECASE),
    re.compile(r"([A-Za-z0-9_]*token[A-Za-z0-9_]*=)[^\s&]+", re.IGNORECASE),
    re.compile(r"([A-Za-z0-9_]*password[A-Za-z0-9_]*=)[^\s&]+", re.IGNORECASE),
    re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE),
)


def load_config() -> dict[str, Any]:
    try:
        with CONFIG_PATH.open(encoding="utf-8") as handle:
            value = json.load(handle)
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def project_name(payload: dict[str, Any]) -> str:
    cwd = text(payload.get("cwd"))
    if not cwd:
        return "Codex"
    return Path(cwd).name or "Codex"


def completion_summary(payload: dict[str, Any]) -> str:
    """Use the completion text exposed by the current Codex CLI Stop hook."""
    value = text(payload.get("last_assistant_message"))
    for pattern in SECRET_PATTERNS:
        if pattern.pattern.startswith("Bearer"):
            value = pattern.sub("Bearer [redacted]", value)
        else:
            value = pattern.sub(r"\1[redacted]", value)
    if len(value) > SUMMARY_LIMIT:
        value = value[: SUMMARY_LIMIT - 1] + "…"
    return value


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

    body: dict[str, Any] = {
        "eventId": turn_id,
        "sessionId": text(payload.get("session_id")),
        "projectName": project_name(payload),
        "summary": completion_summary(payload),
    }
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


def main() -> int:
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


if __name__ == "__main__":
    raise SystemExit(main())

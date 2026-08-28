# Rootshell Codex Notify

This plugin runs one asynchronous, fail-open Codex `Stop` hook. It sends a
completion event to the Rootshell push gateway and never approves tools,
continues a turn, or waits for a mobile response.

The Rootshell app creates the configuration command shown in **Settings →
Terminal → Coding Agents → Remote Codex Notifications**. The command writes
the device-scoped send token to:

```text
~/.codex/rootshell-notify/config.json
```

The token can only address the Rootshell installation that created it. The
hook uses the current Codex CLI Stop event's `last_assistant_message` as the
notification body, redacts common credential forms, and limits it to 4,000
characters. It never sends the prompt, terminal output, or commands.

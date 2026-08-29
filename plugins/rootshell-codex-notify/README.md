# Rootshell Codex Notify

This plugin runs one asynchronous, fail-open Codex `Stop` hook. It sends a
completion event directly to the Rootshell app through the Rootshell push
gateway and APNs. It never approves tools, continues a turn, or waits for a
mobile response.

## One-command setup

Enable **Settings → Terminal → Coding Agents → Remote Codex Notifications**
in Rootshell, then copy and run the setup command shown by the app on the host
where Codex runs. It is a short, single-use command in this form:

```sh
curl -fsSL https://rootshell.tofly.app/i/EXAMPLE_CODE | sh
```

The command:

1. redeems a ten-minute installation code and creates a separate send token
   for that computer, without exposing the iPhone's device token;
2. downloads this script over HTTPS;
3. installs an asynchronous user-level Codex `Stop` hook without replacing
   unrelated hooks;
4. asks the local Codex app-server for that hook's exact current hash and
   persists trust through Codex's configuration API;
5. writes the computer-scoped send token to the protected file below; and
6. sends a test notification to the Rootshell app.

```text
~/.codex/rootshell-notify/config.json
```

The installer is idempotent. Running the command again updates and re-trusts
the Rootshell hook while preserving other entries in `~/.codex/hooks.json`.
It requires `curl`, `python3`, and a Codex CLI version with lifecycle hooks and
the app-server configuration API.

The token can only address the Rootshell installation that created it. The
hook uses the current Codex CLI Stop event's `last_assistant_message` as the
notification body, redacts common credential forms, and limits it to 4,000
characters. It never sends the prompt, terminal output, or commands.

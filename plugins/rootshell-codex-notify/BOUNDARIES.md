# Notification routing boundaries

## Verified

- Plain Rootshell SSH forwards `LC_ROOTSHELL_PANE`; non-tmux taps navigate correctly.
- Existing tmux panes may have `TMUX_PANE` but no Rootshell variables.
- Pane IDs such as `%0` repeat across tmux servers and cannot identify a gateway alone.

## Limits

- Rootshell can publish a gateway UUID only while its tmux CC connection is active.
- A tmux session stores one value per environment name; another Rootshell client may overwrite it.
- Notifications without a gateway UUID open Rootshell but do not navigate.

## Possible follow-ups

- Namespace remote mappings by Rootshell installation/device.
- Send a stable server/session identity instead of an app-local gateway UUID.
- Add an explicit pairing handshake for tmux sessions opened outside Rootshell.

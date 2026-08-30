# Notification routing boundaries

## Verified

- Plain Rootshell SSH forwards `LC_ROOTSHELL_TERMINAL_ID`; non-tmux taps navigate correctly.
- Existing tmux panes may have `TMUX_PANE` but no Rootshell variables.
- Rootshell writes `LC_ROOTSHELL_TERMINAL_ID` into the attached tmux session.
- Pane IDs such as `%0` repeat across tmux servers and are not unique alone.

## Limits

- Rootshell can publish the terminal ID only while its tmux CC connection is active.
- A tmux session stores one value per environment name; another Rootshell client may overwrite it.
- Notifications without a terminal ID open Rootshell but do not navigate.

## Possible follow-ups

- Namespace remote mappings by Rootshell installation/device.
- Send a stable server/session identity instead of an app-local terminal ID.
- Add an explicit pairing handshake for tmux sessions opened outside Rootshell.

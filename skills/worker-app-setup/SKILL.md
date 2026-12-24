---
name: worker-app-setup
description: Install, update or check the DevJock Worker App - the desktop app that shows your DevJock workers in one window, each with its own Claude Code session, and lights up or speaks when a worker needs you. Use when the user says "install the worker app", "set up the DevJock app", "update the worker app" or asks whether it is installed. Alpha - Mac, Windows and Linux.
---

# worker-app-setup

The script is `${CLAUDE_PLUGIN_ROOT}/skills/worker-app-setup/scripts/install.py` (call it `S` below; run it with
`python3`). It needs no DevJock sign-in to install. The app itself uses the sign-in this plugin already keeps: if
the app says it is not signed in, have the user say "Initialize DevJock" once.

## What it is (tell the user in two sentences before installing)

- One window: your DevJock workers down the left, and on the right a terminal with that worker's Claude Code
  session on this computer, or its cloud chat.
- A worker that needs you lights its card, and can speak or ring.

## Install or update

1. Run `python3 S check`. It says which installer fits this computer, or that there is none. If there is none,
   tell the user that and stop: do not look for an installer anywhere else.
2. Tell the user what will happen, then run `python3 S install`:
   - **Mac:** the app is copied to Applications. A copy already there goes to the Trash first. If the app is
     open, the script asks for it to be quit; the user quits it and you run the install again.
   - **Windows:** the installer's own window opens; the user follows it.
   - **Linux:** the app is one file, placed in `~/.local/share/devjock-worker-app/`. The script prints its path;
     the user starts it by running that file.
3. Relay the script's last lines to the user as they are.

The script downloads from a release of this plugin's own repository and installs only when the download matches
the checksum published with that release. If it says the checksum does not match, nothing was installed: say so
and stop. Never work around it, and never download the app from anywhere else.

## Alpha: what to tell the user

- The app is not yet signed with an Apple or Microsoft certificate. Windows shows an "unknown publisher" warning
  when the installer starts; the user chooses "More info", then "Run anyway".
- Dictation by microphone works on Mac only.

## Check or remove

- `python3 S status` says whether the app is installed and where.
- To remove it: on Mac, quit the app and move it from Applications to the Trash. On Windows, use "Add or remove
  programs". On Linux, delete the file the status command names. Do not delete anything yourself without the
  user asking for it.

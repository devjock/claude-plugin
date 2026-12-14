---
name: notifier-setup
description: Set up, check or remove the DevJock local partner listener - the small always-on program that hands work from DevJock cloud heads (TO-LOCAL hand-offs) to this user's Claude Code sessions and answers with FROM-LOCAL blogs. Use for "set up the notifier", "install the local listener", "is the listener running", "route @handle to this session", or "uninstall the listener". macOS only (launchd).
---

# notifier-setup

The listener script is `${CLAUDE_PLUGIN_ROOT}/skills/notifier-setup/scripts/listener.py` (call it `L` below; run it
with `python3`). It needs the user's DevJock sign-in: if any command says "not signed in", have them say
"Initialize DevJock" once, then retry.

## How it works (tell the user in two or three sentences when setting up)

- A cloud head posts a blog on the user's **hand-off task** whose first line is `TO-LOCAL: <ask>` (for the user's
  default local session) or `TO-LOCAL @<handle>: <ask>` (for the session registered under that handle).
- The launchd agent `ai.devjock.local-listener` polls that task (every 30 s), and the plugin's hooks in the target
  Claude Code session pick the hand-off up and wake the session. A hand-off is handed to a session at most once, a
  `FROM-LOCAL: Got it ...` blog is posted, and when the session runs `L done <key> --result "..."` a
  `FROM-LOCAL: <result>` blog follows. Nothing has to be re-armed.
- A hand-off for a session that is not running waits until that session starts (or its next prompt). After 10
  minutes, one `FROM-LOCAL: Not delivered yet` notice is posted. Only with `--start-missing terminal` does the
  listener open a window, and then at most one per session every 10 minutes.
- **Security: a hand-off's text drives a local session.** Only TO-LOCAL posts written by an allowed sender are
  accepted (`allowed_senders`, DevJock user ids; setup adds the signed-in user by default). Posts by anyone else are
  marked `ignored` and never reach a session. Add another sender only if you trust them to run work on this computer.

**Who counts as a sender.** The check is on the blog post's author user id. A post written by a DevJock cloud
agent acting for you carries your user id (verified 2026-12-13: blog 399361, written by agent blueprint a637, has
created_by.userid of the task owner). So the boundary is you **and every DevJock agent that runs as you**, including
one that was prompt-injected by an email or web page it processed. Only the author is checked, not a later editor.
Do not point the listener at a Claude Code session running with bypass permissions.

- **Shared task:** if other users listen on the same hand-off task, set it up with `--shared`; then only
  `TO-LOCAL @<one of your handles>:` is accepted, so two computers never run the same ask. A private task (the default)
  also accepts `TO-LOCAL:` with no handle.
- Nothing on this computer talks to Slack, WhatsApp or AWS. Everything goes through DevJock.

## Set up

1. Ask the user, in one message, for:
   - **hand-off task**: the DevJock task their cloud heads post hand-offs on (for example `51-150`);
   - **default session**: the Claude Code session name that gets `TO-LOCAL:` with no handle. Suggest the
     current session's name if it has one (the user can `/rename` a session);
   - optionally, **handles**: `handle=session-name` pairs for other sessions, and their own handle(s), which also
     mean the default session.
2. Run `python3 L setup --task <task> --default-session "<name>" [--session handle=name ...] [--handle me ...] [--shared] [--allow-sender <user id> ...]`.
3. Run `python3 L install`. It copies the listener to `~/.devjock/listener/bin` (so plugin updates do not break
   it) and loads the launchd agent.
4. Run `python3 L status` and report: the task, the sessions, `launchd_loaded`, and the last pass.
5. Optional check: `python3 L send "reply pong with the done command"` posts a test hand-off to the default
   session. On a `--shared` task a hand-off with no handle is ignored, so add `--to <one of your handles>`. Only do this if the user agrees: on a shared hand-off task, other people read it too.

## FYI hand-offs

A hand-off whose text starts with `FYI:` (`TO-LOCAL @handle: FYI: ...`) is told to the session once and nothing is
posted back: no "Got it", no result, no "not delivered" notice. Use it for things the session should pass on to the
person. A sender that relays its own FROM-LOCAL answers must use FYI, or the answers echo back as new hand-offs.

## More than one hand-off task

`python3 L setup --also-task <task>=<session-name>` adds another task to watch. A `TO-LOCAL:` with no handle on that
task goes to the session named there, and the FROM-LOCAL answers are posted on that same task. A task added later
is not replayed: only hand-offs posted after it was added are delivered. Run `python3 L install` after changing it.

## Requirements

macOS (launchd), Python 3, and a Claude Code version whose hooks support `asyncRewake` (the wake). If a wake is
lost, the hand-off is not: the UserPromptSubmit hook re-offers a delivered, unfinished hand-off in full once on the next
prompt, then as a one-line reminder on each prompt for up to 24 hours, until the session runs `done` or `dismiss`. Hooks never call the network; the daemon posts the
acks, results and notices.

## Check

`python3 L status` (config, whether the agent is loaded, last pass, counts by state), `python3 L pending`
(open hand-offs), `python3 L dismiss <key>` (close one without a result), and the log at `~/.devjock/listener/listener.log`.

## Remove

`python3 L uninstall` stops and removes the launchd agent and keeps the config and history. `--purge` also deletes
`~/.devjock/listener`. The hooks do nothing without a config, so a purged listener costs nothing.

## When a hand-off wakes your session

Do what it asks. Then report it with the exact `done` command printed in the hand-off. That posts the FROM-LOCAL
result. Do not post a FROM-LOCAL blog yourself, and do not edit `~/.devjock/listener/state.json`.

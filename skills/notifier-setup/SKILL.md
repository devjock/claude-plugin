---
name: notifier-setup
description: Set up, check or remove the DevJock local partner listener - the small always-on program that hands work from DevJock cloud agents (chats flagged action_required) to this user's Claude Code sessions and posts the answer back into the chat. Use for "set up the notifier", "install the local listener", "is the listener running", "route @handle to this session", or "uninstall the listener". macOS only (launchd).
---

# notifier-setup

The listener script is `${CLAUDE_PLUGIN_ROOT}/skills/notifier-setup/scripts/listener.py` (call it `L` below; run it
with `python3`). It needs the user's DevJock sign-in: if any command says "not signed in", have them say
"Initialize DevJock" once, then retry.

## How it works (tell the user in two or three sentences when setting up)

- **The hand-off is a flagged chat.** A DevJock cloud agent that needs something from this computer, or from the
  user, writes its ask as its message and flags its own chat as waiting on the user
  (`update_agent_session_metadata`, `action_required` = the user's id). No special text and no blog post.
- The launchd agent `ai.devjock.local-listener` reads the user's flagged chats (every 30 s). Each one goes to the
  Claude Code session of the chat's task: the hand-off task's default session, a task added with `--also-task`, or
  the `--flag-default-session` (the user's EA) for every other task. The plugin's hooks wake that session with the
  agent's whole flagging turn (every agent message since the message that started it) and a link to the chat.
- The session does the work, or tells the user and gets their answer, then runs `L done <key> --result "..."`.
  The answer is posted **into that chat** as the user. That clears the flag and gives the cloud agent its turn, so
  the chat never stays open and unanswered. The session answers only with `done`, never through another chat.
  `L dismiss <key>` stops the reminders and leaves the chat flagged for the person; `L dismiss <key> --close-flag`
  also clears the flag, for a chat that needs nobody.
- A flag set again later is a new hand-off. A flag cleared in DevJock (checked on the chat itself, not only by its
  absence from the flagged list) withdraws an undelivered hand-off and closes a delivered one: `done` then refuses
  it and nothing is posted.
- `L tell [--session name] "text"` puts a message in front of a local session from this computer. Nothing is
  posted anywhere and no answer is expected.
- **Security: a flagged chat's last message drives a local session.** Any agent with access to a workspace the user
  belongs to can flag a chat for them, including an agent that was prompt-injected by an email or web page it read.
  Only chats on the tasks you configured, or all tasks if you set `--flag-default-session`, are delivered. Do not
  point the listener at a Claude Code session running with bypass permissions.
- **Retired:** hand-offs as blog posts starting `TO-LOCAL:` (plugin 1.9.0). Off by default; `setup --blog-handoffs on`
  turns the old path on for a transition only.
- Nothing on this computer talks to Slack, WhatsApp or AWS. Everything goes through DevJock.

## Set up

1. Ask the user, in one message, for:
   - **hand-off task**: the DevJock task whose cloud agent sessions hand work to this computer (for example `51-150`);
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

## More than one computer

Each listener keeps a small claim file, `~/.claude/devjock-listener/hosts/<computer>.json`, listing the tasks its
live sessions own. `~/.claude` is synced between the user's Macs (Syncthing), so every listener sees the others'.
A listener leaves alone a flag whose task a live session on another computer owns: the fallback session
(`--flag-default-session`) never takes it, and if both computers run a session for the task, the newer one gets it.
Nothing is sent to DevJock for this. The file is written when the owned tasks change and re-stamped every 10
minutes while it owns any (a local file; nothing at all while idle). A file older than 30 minutes no longer counts,
so a computer that went away does not hold its tasks. With another computer listening, a new flag waits 90 s before
it goes to the fallback, so a session that just started there can claim it first.

A flag passed over because no session owned its task is offered again as soon as a session for that task starts
(or the computer that owned it lets go), if the chat is still flagged.

## Check

`python3 L check` (on demand, from inside a session; exit code 0 when all is well) answers two questions: is the
listener running on this computer, and can this session receive a message from its cloud head? It checks the
launchd agent and the daemon's last pass, that flags on this session's task are routed to this session, and then
makes one real round trip: it flags the head chat of the session's task (or `--chat <id>`) for the user, waits for
the daemon to pick the flag up from DevJock and for this session's waiter to take it, then clears the flag. Nothing
is posted in the chat and the probe is never shown to the model. It does not probe a chat that is already flagged or
in the middle of a turn, and it refuses the round trip when the session's hooks are older than 1.11.0 (they cannot
tell a probe from a hand-off): update the plugin and start a new session first. A probe carries a fixed text, never
the chat's message, and is in a state no hook version hands to a model. `--no-probe` does the local checks only and
touches nothing in DevJock. Nothing runs on a
timer; a session that is working reports when it is done, through its normal answer.

`python3 L status` (config, whether the agent is loaded, last pass, counts by state), `python3 L pending`
(open hand-offs), `python3 L dismiss <key>` (close one without a result), and the log at `~/.devjock/listener/listener.log`.

## Remove

`python3 L uninstall` stops and removes the launchd agent and keeps the config and history. `--purge` also deletes
`~/.devjock/listener`. The hooks do nothing without a config, so a purged listener costs nothing.

## When a hand-off wakes your session

Do what it asks. Then report it with the exact `done` command printed in the hand-off. That posts the FROM-LOCAL
result. Do not post a FROM-LOCAL blog yourself, and do not edit `~/.devjock/listener/state.json`.

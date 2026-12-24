# DevJock for Claude

Connect Claude to your DevJock workspace — your tasks, memories, assistants and skills — through a secure DevJock sign-in. Nothing to install on your computer: no terminal, no Node.js, no Python.

When you say "Initialize DevJock", Claude loads your DevJock system prompts, your own personal prompts (the ones you created with personal scope, as preamble or postscript; only you receive them) and the list of DevJock cloud skills and agents. In the **Code** tab (and in Claude Code) a small bundled script fetches them in one go before Claude reads anything. In the Cowork and Chat tabs, which have no shell, Claude fetches them one by one through the connector.

## What you need

- A DevJock account (the login you already use at devjock.ai).
- The Claude Desktop app, or Claude Code.

## Install in Claude Desktop

Use the **Code** tab. It loads the whole plugin, including its DevJock connector, and runs the loader for you. Cowork also loads the plugin but has no shell, so loading is slower; Chat loads the skill but not the connector (see "Using the Chat tab" below).

1. Open Claude Desktop and switch to the **Code** tab.
2. Open **Customize → Plugins → Add → Add marketplace**.
3. Enter `devjock/claude-plugin` and add it.
4. Install the **DevJock** plugin from that marketplace.
5. The first time Claude uses DevJock, a browser window opens asking you to sign in to DevJock. Sign in and approve. Move through the screens promptly — if you take too long, Claude stops waiting and you will need to try again.
6. Ask Claude: **"Initialize DevJock."** Claude loads DevJock's operating context and asks what you want to work on.

After that first time, on macOS and Windows, DevJock initializes itself whenever you start a new session in the Code tab or in Claude Code. If your sign-in has expired, Claude asks you to say "Initialize DevJock" again. On Linux, use the DevJock connector instead.

## Install in Claude Code

```
/plugin marketplace add devjock/claude-plugin
/plugin install devjock@devjock
```

Restart Claude Code, then type `/mcp`, choose **devjock**, and pick **Authenticate** to sign in. Then ask Claude to "initialize DevJock".

## Tying a session to a task

Name a Claude Code session after the DevJock task it works on, and DevJock loads that task's working context along with the system prompts:

```
/rename devjock_48-12234_fix-login-redirect
```

The pattern is `devjock_{task_id}_{name}`: `devjock`, the task id, and one short lowercase name (letters, digits, hyphens and dots, such as a worker's handle), separated by underscores. Sessions still named in the older long form, `devjock_{task_id}_{YYYY-MM-DD}_{agent-type}_{task-name}`, keep working and load the same task. After renaming, say "Initialize DevJock" once. From then on, every time the conversation is compacted, Claude gets back links to the task, its latest handoff post, its agent sessions, memories and files, and the other Claude Code sessions running on your computer. Each session keeps its own copy and loads only its own task; the list of other sessions shows just their names and how to message them.

## Checklists

Ask Claude to "make me a checklist" or "check off item 4" and the **checklist-manager** skill keeps an ordered, checkable list as a DevJock memory. Python edits the list, never the model, so item text cannot be rewritten by accident. Works in Claude Code and the Code tab on macOS and Windows.

## The DevJock Worker App (alpha)

A desktop app that shows your DevJock workers in one window, each with its own Claude Code session, and lights up
or speaks when a worker needs you. Say "install the worker app" (the **worker-app-setup** skill). It downloads the
installer for your computer from this repository's releases, checks it against the published checksum and installs
it. Mac, Windows and Linux.

## Local partner listener (cloud hand-offs to Claude Code)

DevJock cloud agents can hand work to your Claude Code sessions. Say "set up the notifier" (the **notifier-setup**
skill) and Claude asks for your hand-off task and the session that should get hand-offs, then installs a small
background listener (macOS, a launchd agent). A cloud agent flags its chat as waiting on you (action required); the
listener wakes the right session with the chat's last message; the session's answer is posted into that chat, which
clears the flag. No specially formatted blog posts. "Uninstall the notifier" removes it.

A flagged chat's last message drives a local Claude Code session, and any agent with access to one of your
workspaces can flag a chat for you, including one prompt-injected by an email or web page it read. Do not point the
listener at a session running with bypass permissions. The listener's hooks ship to every plugin user but do nothing
(exit at once, no files, no network) until you set the listener up, and nothing at all on Windows.

With the listener on more than one Mac, each one leaves alone the tasks whose session runs on another Mac (they
share a small claim file through the synced `~/.claude` folder), and `listener.py check` confirms on demand that the
listener is running and that this session receives its cloud head's messages.

## Using the Chat tab

The Chat tab loads the plugin's "Initialize DevJock" skill, but not the plugin's own connector. Add DevJock as a **connector** once and the skill works there too:

1. In Claude Desktop or at claude.ai, open **Customize → Connectors**.
2. Click **+**, then **Add custom connector**.
3. Enter `https://tasks-mcp.devjock.com/mcp/`, name it **DevJock**, save, and sign in with your DevJock account.

**On a company Team or Enterprise plan,** only your organization's **Owner** can add a custom connector. They do it once at claude.ai under **Organization settings → Connectors** (**Add** → **Custom** → **Web**, same address). After that, everyone in the organization can switch it on for themselves under **Customize → Connectors**.

## Troubleshooting

- **Claude says DevJock isn't connected.** Sign in again: in Claude Code type `/mcp` → **devjock** → **Authenticate**; in Claude Desktop reopen the DevJock connector and sign in.
- **Workforce tools (`manage_task`, `chat_with_worker`, `@workers`) are missing.** The plugin also connects the DevJock Workforce MCP (`https://workforce-mcp.devjock.com/mcp/`). Type `/mcp` → **workforce** → **Authenticate** and sign in with the same DevJock account. If you added a `workforce` server by hand earlier, remove it (`claude mcp remove workforce -s user`) so you do not run two copies.
- **The browser says "can't connect" partway through sign-in.** You took a little too long on the approval screens. Try again and move a bit faster.
- **"Initialize DevJock" says DevJock isn't connected in the Chat tab.** Chat doesn't use the plugin's connector. Add the DevJock connector (steps above), or switch to Cowork.

Questions: support@tradeloopcorp.com

## Testing against proto (DevJock staff)

Set `DEVJOCK_ENV=proto` to point the initialize skill at the proto stack, which runs the latest server code. Proto signs in through its own account system and stores its token separately, so your production sign-in is untouched.

```
DEVJOCK_ENV=proto python3 skills/lib/authorize_devjock_api.py
DEVJOCK_ENV=proto python3 skills/initialize-devjock/inject-system-prompts.py
```

The first command signs you in to proto in the browser. The second writes the system prompts your proto account receives to `skills/initialize-devjock/injected-context.md`. In Claude Code, start the session with `DEVJOCK_ENV=proto claude` to run the skill against proto.

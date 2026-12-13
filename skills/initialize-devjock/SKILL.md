---
name: initialize-devjock
description: Start a DevJock session: load your system prompts and agent registry. Use when the user says "initialize DevJock" or starts talking about their DevJock workspace.
---

<!--
  - The shell line below (the one that starts with an exclamation mark) runs BEFORE the model
    reads this file. Claude Code executes it, replaces the line with its output, then hands the
    file to the model. The model cannot skip it. Do not put an exclamation mark followed by a
    backtick anywhere in this comment: the preprocessor would treat it as a command.
  - It signs in as you, fetches your DevJock system prompts, your own personal prompts
    (preamble and postscript), the registry and the session instructions, writes them to
    one local file, and prints that file's path.
  - It prints the path, not the content: Claude Code truncates command output over a few KB.
  - DevJock decides which prompts your account gets. Everything the model does next is written
    in DevJock (prompt 776), not here.
  - In the Cowork and Chat tabs there is no shell; the line shows as text and the last bullet applies. Use the Code tab.
-->

!`python3 "${CLAUDE_PLUGIN_ROOT}/skills/initialize-devjock/inject-system-prompts.py" --session-id "${CLAUDE_SESSION_ID}" --data-dir "${CLAUDE_PLUGIN_DATA}"`

- File path above → Read it to its last line (page by offset) and follow the session instructions at its end.
- Authentication failure above → run `/devjock:reauthenticate`, then run this skill again.
- "not macOS or Windows" above → follow the connector path that message describes; do not run reauthenticate.
- No shell → `read_single_prompt(prompt_id=776)` via the DevJock connector and follow it. If the connector is missing or asks you to sign in, say: "DevJock isn't connected yet. Open the DevJock connector and sign in with your DevJock account, then ask me again."

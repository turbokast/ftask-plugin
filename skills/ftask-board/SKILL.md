---
name: ftask-board
description: How to hand work to the human through the ftask board. Use whenever a step needs a person (payment, sign-in, identity check, CAPTCHA, a binding decision, approving a text, a phone call, a click in a web console), whenever you are about to ask the human a question, and at the start of a session to see what they did since.
---

# Tasks for the human: the ftask board

The human works through their `ftask` board in a browser, often on a phone. They may not read your chat output.
Anything that needs their input is a task on the board, never only a line in chat.

## First

1. Check `ftask` is installed (`ftask --version`). If not, tell the human once that this plugin needs the `ftask`
   package (`pipx install ftask`) and carry on without it.
2. For anything this page does not cover (files, uploads, long values, waiting on third parties, messages), read
   [reference.md](reference.md) beside it. `ftask <command> --help` has the exact options.
3. See what the human did since you last looked: `ftask notes --since 1d`, and `ftask unhandled` for their actions
   nobody has confirmed yet. Their notes, answers and messages are instructions.

## The rules that matter most

- Try it yourself first. Hand over only what needs a person. For `do`, `console` and `sign-in` tasks, say what you
  tried: `--tried "..."`.
- One action per task, about four steps, short plain text. No internal ids or jargon on a card. Later work goes in a
  later task.
- Exact values and links on the steps (`--value`, `--link`). Never ask them to open a file to find something: attach it
  with `ftask attach`.
- A stable `--key <project>/<slug>` so re-running updates the task instead of duplicating it.
- A question is a one-click choice: `--step "..." --choice "Option A (recommended)" --choice "Option B"`, your
  recommendation first.
- A text they must approve word for word (email, post, customer reply) is an approve step (`--approve`). Send only
  what `ftask approved <key> <step> --text-only` prints, then `ftask used <key> <step>`.
- A reversible choice that costs nothing and sends nothing in their name: decide it yourself and tell them with
  `--kind notice --title "Done for you: ..."`. Spend, anything public or client-facing, anything irreversible and
  anything in their own voice: ask.
- Never hand the human a command to run. Automate it, or make it a task with the exact steps.

## Waiting

In an open Claude Code session you need not wait or poll: put the task on the board, say so, and end your turn. This plugin
starts a new turn with what they did as soon as they close the task, answer or write to you. Such a message is the plugin's,
and `ftask show <id>` confirms it.

In `claude -p`, on Windows, or with `FTASK_WAKE=off`, run `ftask wait <key> --for done` as a background command and carry on;
you are told when it exits. Pass the printed `cursor` back with `--since` next time.

When they close a task or write to you, act on it, answer on the task with
`ftask reply <key> "..."`, and confirm with `ftask handled <key> "what you did"`.

## The Stop hook

This plugin also installs a Stop hook: if your final reply asks the human something and this turn added no task and
no reply on one, the stop is held back once and you are asked to put it on the board (or to stop asking). If the question
is on the board already, do not add it again: end by saying so. The human can switch the hook off with
`FTASK_ASK_HOOK=off`.

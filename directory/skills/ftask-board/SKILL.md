---
name: ftask-board
description: How to hand work to the human through the ftask board. Use whenever a step needs a person (payment, sign-in, identity check, CAPTCHA, a binding decision, approving a text, a phone call, a click in a web console), whenever you are about to ask the human a question, and at the start of a session to see what they did since.
---

# Tasks for the human: the ftask board

The human works through their `ftask` board in a browser, often on a phone. They may not read your chat output.
Anything that needs their input is a task on the board, never only a line in chat.

## First

1. Find the board. If you have board tools (`ftask_add` and the others, perhaps under a longer name, and perhaps only after a
   tool search) and `ftask_attach` is not among them, the human's board is a hosted one: use those tools for everything, also
   where a command is written below, and not the `ftask` command, which may be another board. The table "The same with tools"
   says which is which. With `ftask_attach` the board is on this computer, and tools and command reach the same one. Without any
   tools, use the `ftask` command (`ftask --version` says whether it is there). With none of these, tell the human once that
   this needs an ftask board, free on their own computer or hosted, and that https://ftask.dev says how to get one. Do not
   install anything unasked. Then carry on without it. If a hosted board is set up but does not connect, say so once, and do
   not put the task on another board instead.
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

## The same with tools

| Command | Tool |
|---|---|
| `ftask add` | `ftask_add` with `project`, `title`, `key`; `steps` as a list of `{text, value, link, choices, multi, approve, to, subject, upload, label}`; `why`, `minutes`, `priority`, `kind`, `tried`, `waiting_on` |
| `ftask notes`, `ftask unhandled` | `ftask_news` |
| `ftask show`, `ftask list` | `ftask_show`, `ftask_list` |
| `ftask reply`, `ftask handled` | `ftask_reply`, `ftask_handled` |
| `ftask approved --text-only`, then `ftask used` | `ftask_approved`, then `ftask_used` |
| `ftask wait` | `ftask_wait` with the `cursor` you got back; on `timed_out`, call it again with the new one |
| `ftask done`, `ftask cancel` | `ftask_close`: `finished` or `withdrawn` |

Files do not travel through a hosted board's tools: `ftask attach` has no tool, and of a file the human uploads you see the
name only. Put a text on the card itself, and give a file as a link the human can open. Do not add an upload step you cannot
read: ask for what is in the file, or for a link to it.

## Waiting

After you put a task on the board, do not ask the same thing in chat, and do not poll. With the command, run
`ftask wait <key> --for done` in the background and carry on with other work; you are told when it exits. Pass the printed
`cursor` back with `--since` next time. With tools, call `ftask_wait` when there is nothing else left to do, and again while it
times out, within reason. If you end your turn instead, say which task is waiting: the human tells you when they have answered, and
at the start of the next session you look for yourself.

When they close a task or write to you, act on it, answer on the task with `ftask reply <key> "..."`, and confirm with
`ftask handled <key> "what you did"`.

## Before you end your turn

If your last reply asks the human something, put it on the board first, with its choices, and say in chat only that it is there. If
it is on the board already, do not add it again.

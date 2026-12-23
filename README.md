# ftask plugin for Claude Code

Skills and a Stop hook that make Claude Code hand anything that needs a person to your
[ftask](https://ftask.pages.dev) board, as short one-click tasks, instead of burying questions in chat.

Needs the `ftask` package (`pipx install ftask`) and a board (`ftask serve`).

## Install

```
/plugin marketplace add turbokast/ftask-plugin
/plugin install ftask@ftask
```

## What you get

| Piece | What it does |
|---|---|
| `ftask-board` skill | When and how to put a task on your board: try first, exact values, one action per task, one-click choices with a recommendation, approve steps for texts, files, `ftask wait` instead of polling. The full rules are in `reference.md` beside it. |
| `ftask-queue` skill | The agent's own follow-ups as a queue (`ftask agent next / defer / promote / drop`): a promise becomes a dated task, one task at a time, a chore cannot be put off forever. |
| `ftask-handoff` skill | End of session: a hand-off note on every task worked, finished-but-not-live work gets a go-live task, promises become dated tasks, claims released. |
| Stop hook | If Claude's final reply asks you something and that turn put nothing on the board, the stop is held back once and Claude is asked to make it a task (or stop asking). Never blocks twice in a row; does nothing if `ftask` is not installed. |

Switch the hook off with `FTASK_ASK_HOOK=off` in the environment.

## Three ways to use it

Start `ftask serve`, then say to Claude Code:

1. "Get the site ready to launch. Ask me on my ftask board which day it should go live." You get a one-tap question.
2. "Draft the reply to Sam and put it on my board for approval. Send only what I approve." You approve, edit or refuse the exact text.
3. "The domain needs renewing and only I can pay. Put the steps on my board, wait, then carry on." You get the link and the values to copy; Claude carries on when you press Mark done.

## What runs, and what it can see

The hook is one local Python script (`hooks/ask_via_board.py`, standard library only). It sends nothing anywhere and never opens
your conversation file. Claude Code hands it these moments, with the text that belongs to them; it looks at that text and
does not keep it:

| When | What it is handed | What it does |
|---|---|---|
| A turn starts (you send a prompt, or a background job reports back) | the prompt | Notes that a new turn began. |
| Claude has run an `ftask` command, or the board's add or reply tool | the command | If it was `add` or `reply`, notes that this turn used the board. Now and then Claude Code also passes a command it cannot read. |
| Claude stops | the final reply | Looks for a question or a request near the end, and holds it back once if the turn did not use the board. It goes by wording, so it can misjudge. |
| The session ends | nothing it uses | Deletes its note. |

The note is a single 0 or 1 per session in the plugin's own data folder. One left behind is deleted at your next prompt after a
week. With the hook switched off, or without `ftask`, it notes nothing. The skills tell Claude to run the `ftask` command, which
keeps your tasks on your computer until you delete them. Uninstalling the plugin everywhere removes its data folder, unless you
choose to keep it.

If something looks wrong: check that `ftask --version` answers in your terminal and that `ftask serve` is running. Problems and
questions: https://github.com/turbokast/ftask-plugin/issues or support@turbokast.com.

## Tests

```
python3 -m unittest discover -s tests
```

MIT licence.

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
| `ftask-board` skill | When and how to put a task on your board: try first, exact values, one action per task, one-click choices with a recommendation, approve steps for texts, files, `ftask wait` instead of polling. Reads `ftask snippet` for the full rules of your installed version. |
| `ftask-queue` skill | The agent's own follow-ups as a queue (`ftask agent next / defer / promote / drop`): a promise becomes a dated task, one task at a time, a chore cannot be put off forever. |
| `ftask-handoff` skill | End of session: a hand-off note on every task worked, finished-but-not-live work gets a go-live task, promises become dated tasks, claims released. |
| Stop hook | If Claude's final reply asks you something and that turn put nothing on the board, the stop is held back once and Claude is asked to make it a task (or stop asking). Never blocks twice in a row; does nothing if `ftask` is not installed. |

Switch the hook off with `FTASK_ASK_HOOK=off` in the environment.

## Tests

```
python3 -m unittest discover -s tests
```

MIT licence.

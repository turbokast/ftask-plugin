# ftask for Claude

Your agents ask you things all day: a decision, a sign-in, a payment, a yes before an email goes out. These skills teach Claude to put
each one on your [ftask](https://ftask.dev) board as a short task you can answer with one tap, instead of burying it in chat.

## What you need

A board: the free, open source ftask on your own computer, or a hosted one. Both are at [ftask.dev](https://ftask.dev), with how to set
them up. A hosted board shows you on its Account page how to connect Claude to it.

## What is in it

| Skill | What it teaches |
|---|---|
| `ftask-board` | When and how to put a task on your board: try first, exact values, one action per task, one-click choices with a recommendation, texts you approve word for word. The full rules are in `reference.md` beside it. |
| `ftask-queue` | The agent's own follow-ups as a queue: a promise becomes a dated task, one task at a time, and a chore cannot be put off forever. |
| `ftask-handoff` | The end of a session: a note on every task worked, promises become dated tasks, and work that is finished but not live gets a task asking you for the go-live. |

It is written instructions and nothing else: no programs, no hooks, no connection of its own, and it stores nothing.

## The full plugin

The [full ftask plugin](https://github.com/turbokast/ftask-plugin) on GitHub has the same skills, and also wakes a stopped session when
you answer on the board. Install one of the two, not both.

## Try it

Say to Claude: "Ask me on my ftask board which day suits me for a haircut."

Questions: [ftask.dev](https://ftask.dev). Made by TurboKast Ltd. MIT licence.

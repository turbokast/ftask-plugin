---
name: ftask-queue
description: How an agent takes, works, defers, promotes and drops its own follow-up tasks with `ftask agent`. Use when you promise to do something later, when a scheduled or unattended run starts, and whenever you create or work a task in the agents' project.
---

# Your own follow-ups: the agent queue

Your own later work lives on the same board, in the agents' project (setting `agent_project`, default `Agents`), as a
queue with lanes, sizes and claims. The human does not see it on their To do list.

## A promise becomes a dated task

When you say you will do something later, make it a task straight away, in the agents' project, with a date, a lane
and a size, and a why that says what exactly is left. A promise only in chat is forgotten when the session ends.

- Lanes are yours to name (for example `inbox`, `chores`, `builds`, `repo:<name>`). A `repo:<name>` lane is worked
  only by that repository's own session.
- Sizes: `chore` (default, under an hour), `build` (a project, advanced one step per run), `watch` (waiting for a reply
  or a page change), `recurring`.

## On a hosted board without the `ftask` command

The board's tools (see the ftask-board skill) have no lanes, sizes or claims. Keep the promise all the same:

- `ftask_add` with `project` "Agents", a stable `key`, a `why` that says what exactly is left, and `waiting_on`
  "date YYYY-MM-DD (agent does this)". The human does not see it on their To do list.
- At the start of a session, `ftask_list` with `project` "Agents": do what is due today or earlier and fits this work. Nothing
  claims it for you, so if another session may be at it, leave it.
- Finished: `ftask_close` with `finished` and what you checked. Put off: `ftask_add` with the same key and a later date, and the
  reason in `why`. No longer needed: `ftask_close` with `withdrawn` and why.

The rest of this page is for the command.

## Take, do, finish

1. `ftask agent next --lane <lane> --by <you>` claims the most urgent due task in that lane for 90 minutes so no other
   session starts it (`--sizes build` for builds). Exit 1 means nothing is due.
2. Read all of it: `ftask show <id>` (why, steps, notes, history).
3. Do the work. Anything that needs the human goes on their board as its own task (see the ftask-board skill).
4. Finish with what you checked, not what you meant to do: `ftask note <id> "what was done, with evidence"`, then
   `ftask done <id>`. A build needs `ftask done <id> --evidence "tests, a real use, a fresh-eyes review"`.
5. One task at a time: `next` refuses while you hold a claim. Finish it, defer it with a reason, or
   `ftask agent release <id>`.

## Putting it off

`ftask agent defer <id> --until YYYY-MM-DD --reason "..."` only when something outside you is still missing (a reply,
a date, the human). Running out of time is not a reason: release it and it stays due.

A chore put off 3 times cannot be put off again. Then, in this order: do it now if it fits in an hour; promote it if it
is really a project (`ftask agent promote <id>`); drop it if it no longer matters (`ftask agent drop <id> --reason
"..."`).

## Checks

`ftask agent queue` shows each lane (due, claimed, parked, put off 3+ times). `ftask agent stats --since 7d` shows what
each agent did; many defers and tasks the human cancelled are the bad signs.

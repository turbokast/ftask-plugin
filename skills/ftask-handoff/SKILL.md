---
name: ftask-handoff
description: Finish a job and end the session cleanly with ftask - hand-off notes on every task worked, the board brought up to date, claims released. Use when a job is done or parked, before switching to unrelated work, when the context has been compacted more than once, or after two failed attempts at the same fix.
---

# End of session: the task is the memory

The next session knows only what is written on the board. Before you stop, do the seven things below. On a hosted board without
the `ftask` command use the board's tools (table in the ftask-board skill) and leave out the claims; there is no tool for notes, so the
hand-off goes in the `why` of a follow-up task in the "Agents" project (see the ftask-queue skill), and `ftask_reply` is only for what
the human should read.

1. **Every task you worked gets a note** (`ftask note <id> "..."`): what is done (with evidence: commit, test count,
   link), what is not, and the exact next step. Write it for a stranger: file paths, branch names, commands.
2. **Close what is finished.** `ftask done <id>` (builds with `--evidence`). A task that waits on something outside you:
   `ftask agent defer <id> --until DATE --reason "waiting for ..."`.
3. **Finished but not live.** If you deliberately left work unpublished (a preview, an unmerged branch, a draft), make
   sure there is an open task for the human asking for the go-live, with the preview link and a one-click choice.
4. **Promises.** Anything you told the human you would do becomes a dated task in the agents' project (see the
   ftask-queue skill), with what has really been done so far. Never describe work as running when nobody is doing it.
5. **Human actions.** `ftask unhandled`: confirm each one you acted on with `ftask handled <key> "what you did"`.
6. **Claims.** `ftask agent release <id>` anything you claimed but did not finish.
7. **Say it in one line per task** in your last reply: what was done and what is next. Ask nothing in chat: questions
   go on the board.

# ftask plugin for Claude Code and Codex

Skills and a Stop hook that make Claude Code hand anything that needs a person to your
[ftask](https://ftask.dev) board, as short one-click tasks, instead of burying questions in chat.

Needs a board: the free one on your own computer (`pipx install ftask`, then `ftask serve`), or a hosted one, with nothing more to
install than this plugin. The hooks need Python 3.9 or newer: `python3` on macOS and Linux, where computers with developer tools have it; on
Windows the one from python.org. Claude Code fetches plugins with Git, so on Windows install [Git for Windows](https://git-scm.com/downloads/win) first.

## Install

```
/plugin marketplace add turbokast/ftask-plugin
/plugin install ftask@ftask
```

For Codex, see [Codex](#codex) below.

With the free ftask on this computer that is all: leave the two options empty. (`/mcp` then lists a `board` server with a config
issue. That is the hosted connection you do not use.)

**With a hosted board**, the plugin needs the board's address (it ends in `/mcp`) and an agent key. Your board makes the key:

1. On your board open Account, connect an agent, and choose Claude Code.
2. Run the command it gives you in a terminal, with your address and key in it. It installs the plugin too:

   ```
   claude plugin install ftask --marketplace turbokast/ftask-plugin --config board_url=ADDRESS --config board_key=KEY
   ```

   Is the plugin there already? Then run `/plugin configure ftask@ftask` in Claude Code instead and paste the two.
3. Restart Claude Code. `/mcp` now shows `board` as connected. Say: "Ask me something on my ftask board."

Claude Code asks before it uses a new tool. To let it use the board freely, add `mcp__plugin_ftask_board` to the allowed tools
(`/permissions`).

Connected Claude Code to that board earlier with `claude mcp add`? Take the old connection away: `claude mcp remove --scope user ftask`.

## What you get

| Piece | What it does |
|---|---|
| `ftask-board` skill | When and how to put a task on your board: try first, exact values, one action per task, one-click choices with a recommendation, approve steps for texts, files, `ftask wait` instead of polling. The full rules are in `reference.md` beside it. |
| `ftask-queue` skill | The agent's own follow-ups as a queue (`ftask agent next / defer / promote / drop`): a promise becomes a dated task, one task at a time, a chore cannot be put off forever. |
| `ftask-handoff` skill | End of session: a hand-off note on every task worked, finished-but-not-live work gets a go-live task, promises become dated tasks, claims released. |
| Stop hook | If Claude's final reply asks you something and that turn put nothing on the board, the stop is held back once and Claude is asked to make it a task (or stop asking). Never blocks twice in a row; does nothing without a board. |
| Question box | Claude Code's own question box waits in the terminal, where you do not see it once you have walked away. Have you not typed for 5 minutes, or did you just answer on the board? Then the question goes to your board instead. While you are at the keyboard the box opens as always. |
| Wake-up | Claude has stopped, and you answer on the board, from your phone for instance: the session carries on by itself. In any terminal. |

Switch them off with `FTASK_ASK_HOOK=off` (Stop hook and question box) and `FTASK_WAKE=off` (wake-up) in the environment.

### At the keyboard, or away

Claude Code can ask you something in a box in the terminal, with choices to pick from. The plugin decides where such a question goes
by when you last typed a prompt or answered a box in that session:

- Less than 5 minutes ago: the box opens, as always.
- Longer ago: the box is turned away and Claude puts the question on your board. So too when it was your answer on the board that
  woke Claude: then you are at the board, not at the keyboard. A second try before anything went to the board does open the box, so that
  nothing gets stuck when the board cannot be reached.
- You typed, and walked away at once? Then the box opens and stays open, unless you let Claude Code close it: in `/config`, set
  "Question auto-continue timeout" to 5 minutes (it is off unless you set it). When a box closes that way, the plugin has Claude put
  what you left open on your board. Claude Code does not count down while the terminal says its window is in front, and never in a background
  session, with Remote Control or in screen reader mode: switch to another window when you go.
- In plan mode the box always opens: planning is something you do together.

Another number of minutes: `FTASK_BOX_MINUTES=15` in the environment. `0` sends every question to the board, `off` leaves the box alone.
Reading along for a long time without typing counts as away. A prompt that `/loop` or a schedule sends looks like typing to the plugin:
for work that runs overnight that way, set `0`. A box for permission to use a tool is not a question and stays in the
terminal: allow the board (`/permissions`: `Bash(ftask *)`, or `mcp__plugin_ftask_board` with a hosted one), or Claude's request to put
the question there waits for you too. Tried with Claude Code 2.1.358 on Linux. On Windows its
automated tests pass, but it has not been tried in a real session there; not tried on macOS.

### When it wakes up

- At once when you press Mark done, cancel the task or write a message. After an answer, a note or a file it waits until you have
  done nothing more on that task for 8 seconds, so that three answers are one turn and not three. Ticking a step wakes nobody.
- Only for the tasks this session put on the board or replied on. Two sessions side by side each get their own.
- If you have set ftask to notify agents only when you close a task (`notify-on` is `close`), it keeps to that.
- Closed the session? Open it again (`claude --resume`, `claude --continue`) and it carries on with your answer. Or start a new one
  in the same folder: it tells you what was answered, but does not act on it unasked. `/clear` counts as closing.
- Once you have closed a task and Claude has been told, that task wakes it no more, also if you reopen it. The 20 newest open tasks
  of a session count.
- The computer has to be on, and awake. Each time it wakes is a turn, and counts towards your Claude usage.
- Needs ftask 0.3 on macOS or Linux, 0.5 on Windows. Not in `claude -p`: there Claude waits by asking the board. An idle session waits for up to two weeks.
- On Windows with Git Bash, the folder Claude was working in when it put the task there cannot be deleted or renamed while the
  session waits. Close the session first.
- Tried with Claude Code 2.1.357 on Linux and on Windows Server 2025, which shares its base with Windows 11.

## Codex

Codex puts a question on your board and stops. You answer hours later from your phone, and Codex carries on by
itself. It works with a board on another computer, such as a hosted one, and with a local one.

1. Connect Codex to your board as an MCP server first. A hosted board shows you the lines to paste; for a local one:
   `codex mcp add ftask -- ftask mcp`.
2. Then, in a terminal:

```
codex plugin marketplace add turbokast/ftask-plugin
codex plugin marketplace upgrade ftask
codex plugin add ftask@ftask
```

3. Start Codex again. It asks you to review six hooks: they are all `hooks/codex_wake.py`, described here. Until you trust them
   nothing wakes up. After an update of the plugin it asks again. If it
   says "plugin contents changed; hook approval required", start Codex once more and approve them again.

What to expect:

- Mark done, cancelling and a message wake it at once. After an answer, a note or a file it waits until you have done nothing
  more for 8 seconds, so that three answers are one turn. Ticking a step wakes nobody.
- Only the session that put the task on the board, or replied on it, wakes up, and only for the tasks it handled with the board's
  tools. It does not follow tasks added with the `ftask` command. It follows its 12 newest, and stops following one that is closed
  and handled.
- Closed the window? Codex itself keeps the session for another minute, and an answer in that minute is still acted on. After that nothing
  runs. When you resume the session, it hears what you did right after its first turn.
- The computer has to be on, and awake. Each time it wakes is a turn, and counts towards your Codex usage. A session waits for up
  to 7 days after its last turn.
- Tried with Codex 0.174.0 on Linux, also with its background server at 0.180.0. Not tried on macOS. Needs `python3`. The wake-up for Codex does not run on Windows.
- The Stop hook that holds back questions is for Claude Code only. The skills come along, and use the board's tools or the `ftask` command.

What runs: when Codex's turn ends and the session has tasks on the board, one small Python process stays in the background. It asks
Codex for the board's address and key (`codex mcp get`), asks the board, and nobody else, for news, and passes what you did or
wrote on with `codex queue`. During a turn it sleeps. It ends when the session ends (within
two minutes), when Codex is gone, or when the board refuses the
key. When Codex restarts its own background server, as it does for an update, it carries on.
It never opens your conversation file. In the plugin's data folder it keeps, per session: the session's id and folder, the name of
the MCP server, and the ids, keys, titles and how far it had read of the tasks it follows. Never the board's key, or what you wrote.
A session's notes are deleted 30 days after it last used them. Switch it off with `FTASK_WAKE=off` in the environment Codex starts in.

## Three ways to use it

With your board open, say to Claude Code:

1. "Get the site ready to launch. Ask me on my ftask board which day it should go live." You get a one-tap question.
2. "Draft the reply to Sam and put it on my board for approval. Send only what I approve." You approve, edit or refuse the exact text.
3. "The domain needs renewing and only I can pay. Put the steps on my board, wait, then carry on." You get the link and the values to copy; Claude carries on when you press Mark done, even hours later.

## What runs in Claude Code, and what it can see

The hooks are local Python scripts (`hooks/ask_via_board.py` and `hooks/wake.py`, with `hooks/hosted.py` and `hooks/windows.py`; standard library only).
The small `.ps1` files beside them only find Python and start those: each is written so that both sh and PowerShell can read it. They
never open your conversation file, and with the free ftask they send nothing anywhere. With a hosted board, `wake.py` asks that board,
and nobody else, what is new. Claude Code hands them these moments, with the text that belongs to each; they look at it and
do not keep it:

| When | What it is handed | What it does |
|---|---|---|
| A turn starts (you send a prompt, or a background job reports back) | the prompt | Notes that a new turn began, and the time if it was you. |
| Claude has run an `ftask` command, or the board's add or reply tool | the command | If it was `add` or `reply`, notes that this turn used the board, and which task it was, and `wake.py` stays running in the background with one `ftask mcp` process, and on a Windows without Git Bash one PowerShell (with a hosted board: a small request every 3 seconds, after half an hour every 10) to hand Claude what you do on it. Now and then Claude Code also passes a command it cannot read. |
| Claude wants to open its question box | the questions | Compares the time you last typed with the clock, and turns the box away if that is too long ago. |
| The question box closed | the questions and your answers | Notes the time. If nobody answered, tells Claude to use the board. |
| Claude stops | the final reply | Looks for a question or a request near the end, and holds it back once if the turn did not use the board. It goes by wording, so it can misjudge. The background wait goes on while the session has open tasks on the board. |
| A session starts or is resumed | the folder | Looks whether you acted on tasks of a closed session, as described above. |
| The session ends | nothing they use | Deletes the note and ends the wait, within about two seconds (up to about 10 if a hosted board is not answering just then). If Claude Code is killed the wait ends too. |

What is kept, in the plugin's own data folder: per session one digit (this turn used the board, or did not, or had a box turned away) and the time you last typed or answered (0 when you
seem to be away), deleted when the session ends, or at your next prompt after a week if it was left
behind; and for a session with open tasks their ids, how far each was read (a number), Claude Code's process number, and hashes of
the session's id and of the folder's path, deleted when the tasks are closed or after a month. None of your words. With both hooks
switched off, or without a board, nothing is noted. The skills tell Claude to use your board. The `ftask` command keeps your tasks
on your computer until you delete them. Uninstalling the plugin everywhere removes its data folder, unless you
choose to keep it.

### With a hosted board

- What Claude puts on a task goes to the board at the address you filled in, and so does the agent key, over https. `wake.py` sends that
  board the ids of this session's tasks and how far each was read. Nothing of your conversation is sent by the plugin itself.
- Claude Code keeps the key in its credential store, not in `settings.json`. The hooks get it from Claude Code each time and do not store
  it. The key can add and read tasks; it cannot answer or approve for you. Cancel it on your board's Account page.
- Files cannot be handed over in either direction this way yet: Claude puts texts on the card and uses links.
- Boards hosted by TurboKast: [Privacy](https://ftask-friends.pages.dev/privacy).

If something looks wrong with a hosted board: `/mcp` says whether `board` is connected. "Config issue" means the address is missing,
a refused key was cancelled or not pasted whole. The address must start with `https://`. If the tools work but Claude never wakes up,
see that `python3` (Windows: `python` or `py`) runs in your terminal and can open https addresses (Python from python.org on a Mac needs its "Install
Certificates" step once). On a Windows without Git Bash the hooks are PowerShell scripts: a company policy that allows signed scripts only stops them.
With the free ftask: check that `ftask --version` answers in your terminal and that `ftask serve` is running. Problems and
questions: https://github.com/turbokast/ftask-plugin/issues or support@turbokast.com.

## Tests

```
python3 -m unittest discover -s tests
```

On Windows: `py -3 -m unittest discover -s tests`.

MIT licence.

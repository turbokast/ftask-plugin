#!/usr/bin/env python3
"""Claude Code hooks from the ftask plugin: a question for the human goes on their ftask board, not only in chat.

Many people do not read an agent's whole output. When the end of the final reply asks the human for something (a
question, "let me know", "please confirm", "run this") and this turn neither added a task nor replied on one, the stop
is blocked once with instructions: put it on the board, or rewrite the reply so it asks nothing. It never blocks twice
in a row (stop_hook_active) and never fails the session.

Claude Code's own question box (AskUserQuestion) waits in the terminal, where nobody who walked away sees it. Somebody who
typed in the last few minutes gets the box as always. Otherwise it is turned away once, with the same instructions. A box that
Claude Code closed because nobody answered (its setting askUserQuestionTimeout) goes to the board too.

How it knows, without ever opening the conversation file: one small file per session, holding a digit and a time.
  UserPromptSubmit                         writes 0: a new turn, nothing on the board yet; and the time, if a person typed it
  PreToolUse (AskUserQuestion)             writes 2 when it turns the box away: the next one opens, so that nobody gets stuck
  PostToolUse (AskUserQuestion)            writes the time: somebody answered; or 0 as the time: nobody did
  PostToolUse (ftask add, ftask reply)     writes 1
  Stop                                     reads it, and the final reply that Claude Code hands to Stop hooks
  SessionEnd                               deletes it
With no such file (the plugin was installed in the middle of a turn, or the folder cannot be written) the stop goes through.
Nothing else is stored, and this script sends nothing anywhere.

FTASK_BOX_MINUTES in the environment: how old the last typing may be for the box to open. 5 when not set; 0 is never, off is always.
Off switch for everything here: FTASK_ASK_HOOK=off. It also does nothing without a board: no `ftask`
command, and no hosted board in the plugin's options (hosted.py).
"""
import hashlib
import json
import os
import re
import shutil
import sys
import time

import hosted

ASKS = re.compile(
    r"(\?[\s*_)]*(?:\([^()\n]{1,40}\)[\s*_]*)?$|\?\s+(?:please\s+)?(?:reply|answer|choose|pick)\b|"
    r"\blet me know\b|\btell me\b|\bwould you like\b|\bdo you want\b|\bshall i\b|\bshould i\b|\bwant me to\b|"
    r"\byour call\b|\bwhich (?:one )?(?:do )?you (?:want|prefer)\b|\bif you(?:'d| would) like(?:,? i\b| me\b)|\bplease (?:run|type|press|"
    r"confirm|approve|check|reply|answer|decide|choose)\b|\byou(?:'ll| will) need to\b|(?:^|[.:;]\s+|\bthen )(?:run|type) `)",
    re.I | re.M)
BOARD = re.compile(r"\bftask(?:(?i:\.exe)[\"']?)?(?:\s+--db(?:\s+|=)\S+)?(?:\s|[\\`]\r?\n)+(?:add|reply)\b")
BOARD_TOOL = re.compile(r"(?:^|_)ftask_(?:add|reply)$")            # the same through the MCP server, `ftask mcp`

NOT_TYPED = ("<task-notification", "<cross-session-message")       # how such a prompt begins
BOX = "AskUserQuestion"                                            # Claude Code's own question box


def tail_text(msg, chars=900):
    msg = re.sub(r"```.*?```", " ", msg or "", flags=re.S)          # code is not a question
    msg = re.sub(r"^\s*>.*$", " ", msg, flags=re.M)                  # quoted text is not a question
    msg = re.sub(r'"[^"\n]{1,200}"|\u201c[^\u201d\n]{1,200}\u201d', " ", msg)   # nor are quoted words
    return msg.strip()[-chars:]


def turn_file(h):
    """Where this session's digit and time are kept, in the plugin's own data folder; None if there is no such folder."""
    base, sid = os.environ.get("CLAUDE_PLUGIN_DATA"), h.get("session_id")
    if not base or not sid:
        return None
    return os.path.join(base, "turns", hashlib.sha256(str(sid).encode()).hexdigest()[:32])


def read_turn(h):
    """(digit, when the human last typed or answered here in seconds, 0 for "not here"), or None when it is not known."""
    try:
        with open(turn_file(h), encoding="ascii") as f:
            digit, when = f.read(40).split()
        return digit, int(when)
    except (OSError, TypeError, ValueError):
        return None


def write_turn(h, digit, when):
    path = turn_file(h)
    if path:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path, "w", encoding="ascii") as f:
            f.write(f"{digit} {int(when)}")


def new_turn(h, keep_days=7):
    said, before = str(h.get("prompt") or "").lstrip(), read_turn(h)
    when = time.time()
    if said.startswith(NOT_TYPED):                                    # a report or another session: nobody typed this here
        if "acted on their ftask board" in said:                      # wake.py: the human is at the board, not here
            when = 0
        elif before:
            when = before[1]
    write_turn(h, "0", when)
    path = turn_file(h)
    if path:                                                          # sessions that never said goodbye
        for e in os.scandir(os.path.dirname(path)):
            if e.stat().st_mtime < time.time() - keep_days * 86400:
                os.unlink(e.path)


def end_session(h):
    path = turn_file(h)
    if path and os.path.exists(path):
        os.unlink(path)


def used_board(h):
    """Is this finished tool call `ftask add` or `ftask reply`, as a command or through the MCP server?"""
    said = h.get("tool_input") or {}
    if BOARD_TOOL.search(str(h.get("tool_name") or "")):
        return str(said.get("project") or "").strip().lower() != "agents"      # the agent's own follow-ups: not a question to the human
    return bool(BOARD.search(str(said.get("command") or "")))


def nothing_on_board(h):
    """True only when this turn is known to have put nothing on the board."""
    now = read_turn(h)
    return bool(now) and now[0] != "1"


def active():
    return (os.environ.get("FTASK_ASK_HOOK", "").strip().lower() not in ("off", "0", "false", "no")) and bool(
        hosted.configured() or shutil.which("ftask"))


COMMAND = ("it on the board now as a one-click task (`ftask add` with --key, --kind decide and a --step with --choice "
           "options, your recommendation first; or `ftask reply <key>` on the task it is about)")
HOSTED = ("it on the board now as a one-click task (the board's ftask_add tool, with a key, kind decide and a step with "
          "choices, your recommendation first; or its ftask_reply tool on the task it is about; if the board's tools are not "
          "there, look for them with your tool search, and if they do not answer, say that the board could not be reached)")


def decide(h):
    """The hook's answer for one Stop event: None to let the stop through, else the block payload."""
    if h.get("hook_event_name") != "Stop" or h.get("stop_hook_active"):
        return None
    text = tail_text(h.get("last_assistant_message"))
    m = ASKS.search(text)
    if not m or not nothing_on_board(h):
        return None
    snippet = text[max(0, m.start() - 80): m.end() + 20].replace("\n", " ").strip()
    return {"decision": "block", "reason": (
        "Anything that needs the human's input belongs on their ftask board, not only in chat (they may not read this "
        f"output). Your reply seems to ask them something (\"...{snippet}...\") and this turn added no task. Either put "
        + (HOSTED if hosted.configured() else COMMAND) + ", then end with one line "
        "saying it is on the board; or, if it is on the board already, do not add it again, only say so; or, if no input is "
        "needed, end with a reply that asks nothing. Do not ask the human "
        "to run a command you could run yourself.")}


def box_minutes():
    """How many minutes after the human last typed the question box may still open; None: always."""
    said = os.environ.get("FTASK_BOX_MINUTES", "").strip().lower()
    if said in ("off", "false", "no"):
        return None
    try:
        return max(0.0, float(said))
    except ValueError:
        return 5.0


EACH = ", one step for each question. Then do what does not depend on the answer, and end your turn saying that it is on the board"


def box_opens(h):
    """The hook's answer when Claude wants to open its question box: None to let it, else the refusal."""
    minutes, now = box_minutes(), read_turn(h)
    if minutes is None or not now or now[0] == "2" or h.get("permission_mode") == "plan":     # planning is done together
        return None
    if minutes and time.time() - now[1] < minutes * 60:
        return None
    write_turn(h, "2", now[1])
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": (
        ("The human wants questions" if not minutes else "The human has not typed here for a while and may be away, where a box in "
         "the terminal waits unseen. This question belongs") + " on their ftask board instead. Put " + (HOSTED if hosted.configured() else COMMAND)
        + EACH + ". Only if the board cannot be reached, ask with this tool again: the box will open.")}}


def box_closed(h):
    """After the box: somebody answered, or Claude Code closed it because nobody did."""
    now, got = read_turn(h), h.get("tool_response")
    if not isinstance(got, dict) or not got.get("afkTimeoutMs"):
        if now:
            write_turn(h, now[0], time.time())
        return None
    if box_minutes() is None or h.get("permission_mode") == "plan":
        return None
    if now:
        write_turn(h, "0", 0)
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": (
        "The question box closed by itself before everything was answered, so the human is probably away. What is still open and still "
        "matters belongs on their ftask board: put " + (HOSTED if hosted.configured() else COMMAND) + EACH + ".")}}


def main():
    h = json.load(sys.stdin)
    event, out = h.get("hook_event_name"), None
    if event == "SessionEnd":
        end_session(h)
    elif not active():
        return
    elif event == "UserPromptSubmit":
        new_turn(h)
    elif event == "PostToolUse":
        if h.get("tool_name") == BOX:
            out = box_closed(h)
        elif used_board(h):
            write_turn(h, "1", (read_turn(h) or ("", time.time()))[1])
    elif event == "PreToolUse":
        if h.get("tool_name") == BOX:
            out = box_opens(h)
    else:
        out = decide(h)
    if out:
        print(json.dumps(out))


if __name__ == "__main__":
    try:
        if os.name == "nt":                                           # elsewhere it is UTF-8 already
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        main()
    except Exception:  # noqa: BLE001  a hook must never break the session
        pass

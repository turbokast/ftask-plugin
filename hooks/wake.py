#!/usr/bin/env python3
"""Claude Code hooks from the ftask plugin: a session that has stopped wakes up when its human acts on the ftask board.

  PostToolUse (ftask add, ftask reply)   remembers which tasks this session put on the board, or wrote on, and waits:
  UserPromptSubmit, Stop,                `wait` runs in the background (asyncRewake). When the human closes one of those
  SessionStart(resume)                   tasks, answers, or writes to the agent, it prints what they did and exits with 2, and
                                         Claude Code hands that to Claude, in a new turn if need be. Ticks alone wake nobody
  SessionStart(startup, clear)           tells a new session what the human did on the tasks of closed sessions in this folder
  SessionEnd                             marks the session as closed, which ends the wait

One wait per session: a newer one replaces it. It starts at so many moments because a turn can end without a Stop (Esc, a
usage limit), and each time it wakes Claude it is used up. It ends by itself when the session does, however that ends, by looking at
CLAUDE_PID: Claude Code does not stop its background hooks when it is killed. It never runs in `claude -p`, which would not
finish while a hook waits.

Kept, in the plugin's own data folder, one small folder per session: the ids of those tasks, how far each was read (a
number), the session's process number, and hashes of the session id and of the folder's path. No text. It talks to the
board only: through the `ftask` command on this computer, or, when the plugin's options name a hosted board, over https
to that address (hosted.py). To the hosted board go the ids and those numbers, never anything of the conversation.

Off switch: FTASK_WAKE=off in the environment. It also does nothing without a board (no `ftask` command and no hosted one).
What Windows does differently is in windows.py.
"""
import hashlib
import json
import os
import queue
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager

import hosted

if os.name == "nt":
    import windows
else:
    import fcntl
    windows = None

SETTLE = 8.0            # seconds of quiet after an answer or a note: the next answer, or Done, usually follows at once
SETTLE_MAX = 60.0
START_BUDGET = 4.0      # seconds a new session may spend on the tasks of closed ones
LOOK = 2.0              # seconds between looks at whether the session is still there
RETRY = 15.0            # seconds between looks at the board while it cannot hold a wait
MAX_TASKS = 20          # waited on at once, the newest first
KEEP_DAYS = 30
KNOWN = 60.0            # an answer older than this when the agent replies on a task it had not touched is no news to it
HOLD = 1800             # seconds one ftask_wait is held before it is asked again
ASK_EVERY, ASK_LATER, LATER = 3.0, 10.0, 1800.0     # seconds between requests to a hosted board: at first, and after half an hour
HUMAN = "founder"       # what ftask calls the person in its events
APPROVED = {"as_written": "APPROVED as written", "changed": "APPROVED with their changes, not your original text"}
NOW, SOON = ("done", "cancelled", "message"), ("answer", "note", "upload")

ID = r"[a-z0-9]{6}"
SAID = re.compile(rf"^(?:(?:created|updated|unchanged) ({ID})\b|({ID}) reply sent)", re.M)      # what `ftask` prints
SAID_JSON = re.compile(rf'"id":\s*"({ID})"')
KEY = re.compile(r"""--key(?:\s+|=)(?:"([^"$`\\]+)"|'([^']+)'|([^\s"'$`\\;|&)]+))""")
REPLY_TO = re.compile(r"""\bftask(?:(?i:\.exe)["']?)?\s+reply\s+["']?([A-Za-z0-9][\w./-]*)""")
BOARD = re.compile(r"\bftask(?:(?i:\.exe)[\"']?)?(?:\s|[\\`]\r?\n)+(?:add|reply)\b")              # not --db: the wait reads the session's own board
BOARD_TOOL = re.compile(r"(?:^|_)ftask_(?:add|reply)$")


# ---- the board, through the `ftask` command or on its hosted address

HIDDEN = {"creationflags": windows.NO_WINDOW} if windows else {}


def program():
    """The `ftask` command, or None."""
    return windows.program("ftask") if windows else shutil.which("ftask")


def ftask(*args):
    exe = program()
    if not exe:                                                       # never the bare name: Windows looks in the working folder first
        return -1, ""
    try:
        r = subprocess.run([exe, *args], stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                           timeout=30, **HIDDEN)
        return r.returncode, r.stdout
    except (OSError, subprocess.SubprocessError, ValueError):
        return -1, ""


def look(ref, since=None):
    """(what the human did on this task after event `since`, the task, the newest event's number).
    None if the board did not answer, False if it has no such task."""
    try:
        if hosted.configured():
            d = hosted.call("wait", ref=ref, kind="any", since=since, timeout=0)
        else:
            args = ["wait", ref, "--for", "any", "--timeout", "0", "--json"]
            code, out = ftask(*args, *([] if since is None else ["--since", str(since)]))
            if code == 3:
                return False
            d = json.loads(out)
        return d["events"], d["task"], int(d["cursor"])
    except hosted.NotFound:
        return False
    except (hosted.Away, ValueError, KeyError, TypeError):
        return None


def confirmed(events, task_id):
    """Has an agent already said `ftask handled` about all of this? (It can say so of a close or a message.)"""
    if not all(e["kind"] in NOW for e in events):
        return False
    try:
        if hosted.configured():
            return task_id not in [r["id"] for r in hosted.call("unhandled")]
        code, out = ftask("unhandled", "--json")
        return code == 0 and task_id not in re.findall(rf'"id":\s*"({ID})"', json.dumps(json.loads(out)))
    except (hosted.Away, hosted.NotFound, ValueError, KeyError, TypeError):
        return False


def news(ref, since):
    """Like look(), with only what is worth a turn."""
    got = look(ref, since)
    if not got:
        return got
    events, task, cursor = got
    last = {}
    for e in events:                                                  # of several answers to one step only the last counts
        if e["kind"] == "answer":
            last[(e.get("detail") or {}).get("step")] = e["seq"]
    keep = []
    for e in events:
        d = e.get("detail") or {}
        if e.get("actor") != HUMAN:                                   # e.g. the agent's own `ftask done`
            continue
        if e["kind"] == "answer" and (last[d.get("step")] != e["seq"] or not (d.get("chosen") or d.get("other"))):
            continue
        if e["kind"] == "note" and not d.get("note"):
            continue
        if e["kind"] in NOW + SOON:
            keep.append(e)
    return ([] if keep and confirmed(keep, task["id"]) else keep), task, cursor


class Held:
    """One `ftask mcp` child that holds an ftask_wait per task, so that hours of waiting cost next to nothing."""

    def __init__(self, refs):
        self.since, self.asked, self.n, self.buf = dict(refs), {}, 0, b""
        exe, self.p = program(), None
        if not exe:
            return
        try:
            self.p = subprocess.Popen([exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, **HIDDEN)
        except OSError:
            return
        self.came = queue.Queue()                                     # a thread reads: Windows cannot select() on a pipe
        threading.Thread(target=self._read, args=(self.p.stdout,), daemon=True).start()
        self._send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "ftask-plugin"}})
        for ref in refs:
            self._ask(ref)

    def _read(self, out):
        with out:
            data = b"-"
            while data:
                try:
                    data = os.read(out.fileno(), 1 << 16)
                except OSError:
                    data = b""
                self.came.put(data)

    def _send(self, method, params):
        self.n += 1
        try:
            self.p.stdin.write((json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n").encode())
            self.p.stdin.flush()
        except (OSError, ValueError):
            self.close()

    def _ask(self, ref):
        if self.p:
            self._send("tools/call", {"name": "ftask_wait", "arguments": {
                "task": ref, "for": "any", "since": self.since[ref], "timeout_seconds": HOLD}})
            self.asked[self.n] = ref

    def moved(self, seconds):
        """Wait at most `seconds`; the tasks something happened on. None: it cannot hold a wait, look for yourself."""
        if not self.p:
            return None
        try:
            data = self.came.get(timeout=seconds)
        except queue.Empty:
            return set()
        if not data:
            self.close()
            return None
        *lines, self.buf = (self.buf + data).split(b"\n")
        out = set()
        for line in lines:
            try:
                m = json.loads(line)
                ref = self.asked.pop(m.get("id"), None)
                if ref is None:
                    continue
                if m["result"].get("isError"):
                    raise ValueError
                got = json.loads(m["result"]["content"][0]["text"])
                self.since[ref] = got["cursor"]
                if not got["timed_out"]:
                    out.add(ref)
                self._ask(ref)
            except (ValueError, KeyError, TypeError, IndexError):
                self.close()
                return None
        return out

    def close(self):
        p, self.p = self.p, None
        if p:
            try:
                p.stdin.close()                                       # that ends it
            except OSError:
                pass
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()


class Asked:
    """The same for a hosted board: one small request now and then, for everything new on the board, whatever the number of tasks."""

    def __init__(self, refs):
        self.since, self.at, self.began = dict(refs), min(refs.values()), time.monotonic()
        self.next = self.began

    def moved(self, seconds):
        pause = self.next - time.monotonic()
        if pause > 0:
            time.sleep(min(pause, seconds))
            return set()
        try:
            new = hosted.call("events", after_seq=self.at, limit=1000)
            out = {e["task_id"] for e in new if e["seq"] > self.since.get(e["task_id"], e["seq"])}
            self.at = max([self.at] + [e["seq"] for e in new])
        except (hosted.Away, hosted.NotFound, KeyError, TypeError):
            return None
        if len(new) < 1000:
            now = time.monotonic()
            self.next = now + (ASK_EVERY if now - self.began < LATER else ASK_LATER)
        return out

    def close(self):
        pass


# ---- what a session remembers

def digest(text):
    return hashlib.sha256(str(text).encode()).hexdigest()[:32]


def alive(pid):
    try:
        if windows:
            return int(pid) > 1 and windows.started(int(pid)) is not None
        os.kill(int(pid), 0)
        return int(pid) > 1
    except PermissionError:
        return True
    except (OSError, ValueError, TypeError, OverflowError):
        return False


def busy(do):
    """Do this with a file that another hook may have open at this moment."""
    return windows.patiently(do) if windows else do()


def read(path):
    def get():
        with open(path, encoding="ascii") as f:
            return f.read().strip()
    try:
        return busy(get)
    except (OSError, ValueError):
        return ""


def write(path, text):
    tmp = f"{path}.{secrets.token_hex(4)}.tmp"
    with open(tmp, "w", encoding="ascii") as f:
        f.write(str(text))
    busy(lambda: os.replace(tmp, path))


def drop(path):
    try:
        busy(lambda: os.unlink(path))
    except OSError:
        pass


def folder():
    d = os.environ.get("CLAUDE_PROJECT_DIR", "")                      # not `cwd`, which follows Claude's own `cd`
    return digest(os.path.normcase(os.path.abspath(d)) if windows and d else d)


def born(pid):
    """When that process started: a number in use again after a restart is not the same session."""
    try:
        if windows:
            return digest(windows.started(int(pid)) or "")
        r = subprocess.run(["ps", "-o", "lstart=", "-p", str(int(pid))], capture_output=True, text=True, timeout=5,
                           env={**os.environ, "LC_ALL": "C", "TZ": "UTC"})
        return digest(" ".join(r.stdout.split())) if r.returncode == 0 else ""
    except (OSError, ValueError, TypeError, OverflowError, subprocess.SubprocessError):
        return ""


class Session:
    """A folder: `pid` while the session is open, `folder`, `wait` (which wait is the current one), `task-<id>` with how far
    that task was read."""

    def __init__(self, path):
        self.path = path

    def at(self, name):
        return os.path.join(self.path, name)

    def open(self):
        os.makedirs(self.path, mode=0o700, exist_ok=True)
        pid = os.environ.get("CLAUDE_PID", "")
        write(self.at("pid"), f"{pid} {born(pid)}")
        write(self.at("folder"), folder())

    def is_open(self, sure=False):
        pid, _, start = read(self.at("pid")).partition(" ")
        return alive(pid) and (not sure or born(pid) == start)

    def tasks(self):
        """{task id: read up to}, the newest first"""
        try:
            found = [(e.stat().st_mtime, e.name) for e in os.scandir(self.path) if re.fullmatch(rf"task-{ID}", e.name)]
        except OSError:
            return {}
        out = {}
        for _, name in sorted(found, reverse=True):
            n = read(self.at(name))
            if n.isdigit():
                out[name[5:]] = int(n)
        return out

    @contextmanager
    def locked(self):
        with open(self.at("lock"), "a") as f:
            if not windows:
                fcntl.flock(f, fcntl.LOCK_EX)
                yield
                return
            windows.lock(f)
            try:
                yield
            finally:
                windows.unlock(f)

    def take(self):
        """What is new on this session's tasks, marked as read: [(events, task)]. Call it locked."""
        got = {}
        for ref, since in self.tasks().items():
            got[ref] = news(ref, since)
            if got[ref] is None and hosted.configured():              # no answer: the others can wait too
                break
        out = []                                                      # nothing is marked before all is read: this can be cut off
        for ref, found in got.items():
            if found is False:
                drop(self.at("task-" + ref))
            elif found:
                events, task, cursor = found
                if task["status"] in ("done", "cancelled"):
                    drop(self.at("task-" + ref))
                elif events:
                    write(self.at("task-" + ref), cursor)
                if events:
                    out.append((events, task))
        return out


def base():
    d = os.environ.get("CLAUDE_PLUGIN_DATA")
    return os.path.join(d, "sessions") if d else None


def session(h):
    return Session(os.path.join(base(), digest(h["session_id"]))) if base() and h.get("session_id") else None


# ---- the hooks

def refs_in(h):
    """The tasks a finished `ftask add` or `ftask reply` was about, from what it printed, else from the command itself."""
    out = h.get("tool_response")
    if BOARD_TOOL.search(str(h.get("tool_name") or "")):
        text = json.dumps(out).replace("\\", "")
        return SAID_JSON.findall(text)[:1]
    cmd = str((h.get("tool_input") or {}).get("command") or "")
    if not BOARD.search(cmd):
        return []
    text = str(out.get("stdout") or "") if isinstance(out, dict) else str(out or "")
    found = [a or b for a, b in SAID.findall(text)]
    return found or [next(filter(None, k)) for k in KEY.findall(cmd)] + REPLY_TO.findall(cmd)


def replied(h):
    """Did it only write on a task, not add one?"""
    name, cmd = str(h.get("tool_name") or ""), str((h.get("tool_input") or {}).get("command") or "")
    return name.endswith("ftask_reply") or not name.endswith("ftask_add") and all("reply" in b for b in BOARD.findall(cmd))


def for_later(t):
    """A task in which the agent keeps its own promise (skills/ftask-queue): there is nobody to wait for."""
    return str(t.get("project") or "").strip().lower() == "agents" or "(agent does this)" in str(t.get("waiting_on") or "").lower()


def remember(h):
    s = session(h)
    for ref in dict.fromkeys(refs_in(h)) if s else ():
        got = look(ref)
        if hosted.configured() and re.fullmatch(ID, ref) and got is None:      # no answer just now: the wait asks again
            s.open()
            if not os.path.exists(s.at("task-" + ref)):
                write(s.at("task-" + ref), 0)
            continue
        if got and for_later(got[1]):
            continue
        if not got or got[1]["status"] in ("done", "cancelled"):      # not on this board, or a notice: nothing to wait for
            continue
        events = look(got[1]["id"], 0) or hosted.configured() and ([], got[1], 0)                                 # everything the human ever did on it
        s.open()
        path = s.at("task-" + got[1]["id"])
        if not os.path.exists(path) and events:
            old = []
            if replied(h):                                            # it had found this task, so it knew what was there
                before = time.time() - float(h.get("duration_ms") or 0) / 1000 - KNOWN
                before = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(before))
                old = [e["seq"] for e in events[0] if str(e["at"]) < before]
            write(path, max(old, default=0))


def tell(found, closed=False):
    away = bool(hosted.configured())
    lines = ["The human you work for acted on their ftask board, on a task put there by "
             + ("an earlier session in this folder, which is closed now:" if closed else "you in this session:")]
    for events, t in found:
        lines.append(f"\nTask {t['id']}" + (f" ({t['key']})" if t["key"] else "") + f": {short(t['title'], 200)}")
        for e in events:
            d = e.get("detail") or {}
            if e["kind"] == "answer":
                said = "; ".join(x for x in [*map(str, d.get("chosen") or []), str(d.get("other") or "")] if x)
                if away and (d.get("approval") or {}).get("decision") in APPROVED:
                    said = (APPROVED[d["approval"]["decision"]]
                            + f". Read it with the board's ftask_approved tool: task {t['id']}, step {d.get('step')}")
                lines.append(f"- step {d.get('step')}, \"{short(d.get('question'), 200)}\": {short(said)}")
            elif e["kind"] == "message":
                lines.append(f"- wrote to you: {short(d.get('text'))}")
            elif e["kind"] == "note":
                lines.append(f"- note: {short(d.get('note'))}")
            elif e["kind"] == "upload":
                lines.append(f"- gave you a file: {short(d.get('path') or d.get('name'), 300)}"
                             + (" (it is on the hosted board; the board's tools show its name only)" if away else ""))
            else:
                lines.append("- marked it " + e["kind"])
        lines.append(f"The whole task: the board's ftask_show tool, task {t['id']}" if away else f"The whole task: `ftask show {t['id']}`")
    text = "\n".join(lines)
    if len(text) > 6000:
        text = text[:6000] + "\n(cut: read the rest with " + ("ftask_show)" if away else "ftask show)")
    then = ("Say so in a line of your next reply. Act on it only if that is what they want from this session."
            if closed else "Carry on with the work it was about.")
    if away:
        return (text + f"\n\nThis comes from the ftask plugin, and the board's ftask_show tool confirms it. {then} Send an approved text "
                "only as ftask_approved returns it. When you have acted on a closed task or a message, say so with ftask_handled. "
                "If you had already dealt with this, there is nothing more to do.")
    return (text + f"\n\nThis comes from the ftask plugin, and `ftask show` confirms it. {then} Send an approved text only as "
            "`ftask approved` prints it. When you have acted on a closed task or a message, say so with "
            "`ftask handled <id> \"what you did\"`. If you had already dealt with this, there is nothing more to do.")


def short(text, n=1500):
    text = str(text or "").strip()
    return text if len(text) <= n else text[:n] + " (cut)"


def wait(s):
    """As wait_once, and a fault (a full disk, say) does not leave the session without a wait."""
    while True:
        try:
            return wait_once(s)
        except hosted.Refused:                                        # a cancelled key, say: asking on is no use
            return None
        except Exception:  # noqa: BLE001
            time.sleep(RETRY)
            if not s.is_open():
                return None


def wait_once(s):
    """Until the human acts: the text for Claude. None when the session has gone or a newer wait took over."""
    token = secrets.token_hex(8)
    with s.locked():
        write(s.at("wait"), token)

    def mine():
        return s.is_open(sure=bool(windows)) and read(s.at("wait")) == token      # sure: Windows soon gives a number away again

    held, due, first = None, {}, {}
    tasks = dict(list(s.tasks().items())[:MAX_TASKS])
    try:
        moved = set(tasks)                                            # whatever happened before this wait began
        checked = {}
        while mine():
            for ref in moved & set(tasks):
                if not mine():
                    return None
                got = news(ref, tasks[ref])
                if got is None:                                       # the board did not answer: look again later
                    due.setdefault(ref, time.monotonic() + RETRY)
                    continue
                if got is False:
                    drop(s.at("task-" + ref))
                    tasks.pop(ref)
                    continue
                if not got[0] and got[1]["status"] in ("done", "cancelled"):      # closed, and an agent has dealt with it
                    drop(s.at("task-" + ref))
                    tasks.pop(ref)
                    continue
                checked[ref] = got[2]
                now = time.monotonic()
                if any(e["kind"] in NOW for e in got[0]):
                    due[ref] = now
                elif got[0]:
                    due[ref] = min(now + SETTLE, first.setdefault(ref, now) + SETTLE_MAX)
                else:
                    due.pop(ref, None)
            if due and min(due.values()) <= time.monotonic():
                with s.locked():
                    if not mine():
                        return None
                    found = s.take()
                if found:
                    return tell(found)
                due, first = {}, {}                                   # dealt with meanwhile, or the board did not answer
                tasks = dict(list(s.tasks().items())[:MAX_TASKS])
                moved = set(tasks)
                continue
            if not tasks:
                return None
            if held is None:
                held = (Asked if hosted.configured() else Held)({r: checked.get(r, tasks[r]) for r in tasks})
            pause = min([LOOK] + [max(0.05, d - time.monotonic()) for d in due.values()])
            moved = held.moved(pause)
            if moved is None:                                         # an ftask without `mcp`, or it stopped
                end = time.monotonic() + RETRY
                while time.monotonic() < end and mine():
                    time.sleep(LOOK)
                moved, held = set(tasks), None
        return None
    finally:
        if held:
            held.close()


def tidy():
    """Forget sessions nobody came back to."""
    for e in os.scandir(base()):
        s = Session(e.path)
        times = [f.stat().st_mtime for f in os.scandir(e.path)]
        if not s.is_open(sure=True) and max(times, default=0) < time.time() - KEEP_DAYS * 86400:
            shutil.rmtree(e.path, ignore_errors=True)


def only_me(me):
    """A Claude Code process has one session at a time. After /clear, or /resume in the same window, the one before is closed, also
    when its SessionEnd hook was cut off: Claude Code gives those a second and a half, which a slow start can use up."""
    pid = os.environ.get("CLAUDE_PID", "")
    now = f"{pid} {born(pid)}"
    for e in os.scandir(base()) if os.path.isdir(base()) else ():
        if e.path != me.path and read(os.path.join(e.path, "pid")) == now:
            drop(os.path.join(e.path, "pid"))


def from_closed(me):
    """What the human did on the tasks of closed sessions in this folder. Only shown for now: a session that is opened and
    left again must not keep the answer from the one it was for. See take_over()."""
    out, shown, end = [], [], time.monotonic() + START_BUDGET
    if not os.path.isdir(base()):
        return []
    tidy()
    for e in sorted(os.scandir(base()), key=lambda e: e.stat().st_mtime, reverse=True):
        s = Session(e.path)
        if e.path == me.path or read(s.at("folder")) != folder() or s.is_open(sure=True):
            continue
        for ref, since in s.tasks().items():
            if time.monotonic() > end:
                break
            got = news(ref, since)
            if got and got[0]:
                out.append(got[:2])
                shown.append(f"{e.name} {ref} {got[2]}")
    if shown:
        me.open()
        write(me.at("shown"), "\n".join(shown))
    return out


def take_over(me):
    """This session has had a turn with what from_closed() showed it: those tasks are its own from now on."""
    for line in read(me.at("shown")).split("\n"):
        name, _, rest = line.partition(" ")
        ref, _, cursor = rest.partition(" ")
        s = Session(os.path.join(base(), name))
        if cursor.isdigit() and ref in s.tasks() and not s.is_open(sure=True):
            write(me.at("task-" + ref), cursor)
            drop(s.at("task-" + ref))
            if not s.tasks():
                shutil.rmtree(s.path, ignore_errors=True)
    drop(me.at("shown"))


def active():
    return (os.environ.get("FTASK_WAKE", "").strip().lower() not in ("off", "0", "false", "no")
            and alive(os.environ.get("CLAUDE_PID")) and os.environ.get("CLAUDE_CODE_SESSION_ATTENDED") != "0"
            and not os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk") and bool(hosted.configured() or program()))


def main(waiting):
    h = json.load(sys.stdin)
    event, s = h.get("hook_event_name"), session(h)
    if event == "SessionEnd":
        if s and read(s.at("pid")).partition(" ")[0] == os.environ.get("CLAUDE_PID"):     # else it is still open elsewhere
            drop(s.at("pid"))
            if not s.tasks():
                shutil.rmtree(s.path, ignore_errors=True)
        return 0
    if not s or not active():
        return 0
    if event == "SessionStart":
        only_me(s)
    if not waiting:
        hosted.TIMEOUT = START_BUDGET / 2                                  # the session waits for this one
        found = from_closed(s)
        if found:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": tell(found, closed=True)}}))
        return 0
    if event == "PostToolUse":
        if not refs_in(h):
            return 0
        remember(h)
    elif event == "Stop" and os.path.exists(s.at("shown")):
        take_over(s)
    if s.tasks():
        s.open()
        text = wait(s)
        if text:
            print(text, file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    code = 0
    try:
        for stream in (sys.stdin, sys.stderr) if windows else ():      # elsewhere it is UTF-8 already
            stream.reconfigure(encoding="utf-8", errors="replace")
        code = main(sys.argv[1:] == ["wait"])
    except Exception:  # noqa: BLE001  a hook must never break the session
        pass
    sys.exit(code)

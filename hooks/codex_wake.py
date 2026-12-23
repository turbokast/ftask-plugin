#!/usr/bin/env python3
"""Wakes an idle Codex session when the human acts on a task which that session put on the ftask board.

Codex runs this file as a hook (codex.json). It remembers the session's own tasks, and when a turn ends it starts one small
waiter in the background: this same file, `wait SESSION`. The waiter asks the board through the MCP server that Codex itself is
set up with, and hands the news to the session with `codex queue`, which starts a new turn once the session is idle.
While a turn runs the waiter only sleeps, and the turn's end replaces it. It ends when the session closes, when Codex is gone for
good (its shared server restarts by itself now and then), when the board refuses the key, or after WAIT_DAYS. The cursors are kept,
so nothing is missed in between.

Never opens the conversation file, and never writes the board's key anywhere. Switch it off with FTASK_WAKE=off.
"""
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    import fcntl
except ImportError:                  # Windows: Codex runs the hook, and it does nothing
    fcntl = None

HOLD = 25                 # seconds in one request; a hosted board holds no longer
QUIET = float(os.environ.get("FTASK_WAKE_QUIET", 8))     # an answer is often followed by another, or by Done: wait this long for more
QUIET_MAX = 90            # but not longer than this in all
WAIT_DAYS = 7
MAX_REFUSALS = 5          # of `codex queue`, one after the other; the news stays for the next turn's waiter
RESTART = 60              # seconds in which Codex's shared server may come back
TURN = float(os.environ.get("FTASK_WAKE_TURN", 1800))     # a turn that broke off never says that it ended: after this long, listen again
LEAVE = float(os.environ.get("FTASK_WAKE_LEAVE", 60))                 # and in which the old one is gone
NOTICE = 30               # and in which its own "session ended" may still come; a real one comes a minute after a window closes
MAX_TASKS = 12            # the newest of the session's tasks; more would make each one slower to hear
KEEP_DAYS = 30            # what a session that never said goodbye left behind
AT_ONCE = ("done", "cancelled", "message")
NEWS = AT_ONCE + ("answer", "note", "upload", "reopened")        # a tick alone wakes nobody
TOOL = re.compile(r"mcp__(.+)__ftask_(add|reply|wait|show|handled|close)$")
LOOPBACK = ("localhost", "127.0.0.1", "::1")


class Refused(Exception):
    """The board will not talk to us however often we ask."""


class NoTask(Exception):
    """The board does not have that task."""


class NotTaken(Exception):
    """`codex queue` did not take the message."""


# ---- what is remembered about a session ----

def folder():
    base = os.environ.get("PLUGIN_DATA") or os.environ.get("CLAUDE_PLUGIN_DATA")
    return os.path.join(base, "wake") if base else None


class Session:
    """One session's notes, held locked while open. {"server", "cwd", "gen", "tasks": {id: {"key", "title", "cursor"}}}"""

    def __init__(self, sid):
        self.base = os.path.join(folder(), re.sub(r"[^A-Za-z0-9-]", "_", str(sid))[:80])

    def __enter__(self):
        os.makedirs(os.path.dirname(self.base), mode=0o700, exist_ok=True)
        self.lock = open(self.base + ".lock", "w")
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        try:
            with open(self.base + ".json", encoding="utf-8") as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault("gen", 0)
        self.data.setdefault("tasks", {})
        return self

    def __exit__(self, *exc):
        self.lock.close()

    def save(self):
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.base))         # 0600
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.data, f)
        os.replace(tmp, self.base + ".json")


def sweep():
    for e in list(os.scandir(folder())):
        if e.name.endswith(".json") and e.stat().st_mtime < time.time() - KEEP_DAYS * 86400:
            for path in (e.path, e.path[:-5] + ".lock"):
                if os.path.exists(path):
                    os.unlink(path)


# ---- the hook ----

def result_of(h):
    """What the board's tool returned, or {}."""
    r = h.get("tool_response")
    try:
        if r.get("isError"):
            return {}
        out = json.loads(r["content"][0]["text"])
        return out if isinstance(out, dict) else {}
    except (AttributeError, KeyError, IndexError, TypeError, ValueError):
        return {}


def note_tool(s, server, tool, args, out):
    """Follow the tasks this session put on the board, and what of them it has already seen in this turn. When in doubt a cursor
    stays where it is: hearing something twice is better than never."""
    tasks, cursor = s.data["tasks"], out.get("cursor")
    if tool == "wait":
        ref, prefix, since = args.get("task"), args.get("key_prefix"), args.get("since")
        if not isinstance(cursor, int) or not isinstance(since, int) or args.get("for", "any") != "any":
            return                    # it may have passed over something it did not show
        for tid, t in tasks.items():
            if (ref in (tid, t["key"]) or (prefix and (t["key"] or "").startswith(prefix))) and since <= (t["cursor"] or 0) < cursor:
                t["cursor"] = cursor
        return
    tid = out.get("id")
    if not tid:
        return
    if tool == "add" and args.get("kind") != "notice" and out.get("status") in ("open", "waiting") or tool == "reply":
        s.data["server"] = server
        t = tasks.pop(tid, None) or {"cursor": cursor}
        t.pop("over", None)
        tasks[tid] = dict(t, key=out.get("key"), title=out.get("title"))
        for extra in list(tasks)[:-MAX_TASKS]:
            del tasks[extra]
    elif tool == "show" and tid in tasks and isinstance(cursor, int):
        tasks[tid]["cursor"] = max(tasks[tid]["cursor"] or 0, cursor)
    elif tool == "close":
        tasks.pop(tid, None)
    elif tool == "handled" and tid in tasks and out.get("status") in ("done", "cancelled"):
        tasks[tid]["over"] = True     # followed until one more look finds nothing new


def find_cursors(s):
    """A reply does not say where the board stood, so ask at once: the human may answer before the turn ends."""
    unknown = [(tid, t) for tid, t in s.data["tasks"].items() if t["cursor"] is None]
    if unknown:
        b = board(s.data["server"], s.data["cwd"], quick=True)
        try:
            for tid, t in unknown:
                t["cursor"] = b.call("ftask_show", {"task": tid})["cursor"]
        finally:
            b.close()


def codex_pid():
    """The Codex process that runs this hook: the terminal's own, or the server it shares. None if it cannot be told."""
    pid = os.getppid()
    for _ in range(5):
        try:
            r = subprocess.run(["ps", "-o", "ppid=,comm=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout.split(None, 1)
        except OSError:               # no ps here: the end of the session still ends the waiter
            return None
        if len(r) < 2:
            return None
        if "codex" in os.path.basename(r[1].strip()).lower():
            return pid
        pid = int(r[0])
        if pid <= 1:
            return None
    return None


def started(pid):
    """When that process began, so that another one with its old number is not taken for it. "" when it is gone."""
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
            r = f.read().rsplit(")", 1)[1].split()
        return "" if r[0] in "ZX" else r[19]
    except FileNotFoundError:
        if os.path.exists("/proc/self/stat"):
            return ""
    r = subprocess.run(["ps", "-o", "lstart=,stat=", "-p", str(pid)], capture_output=True, text=True, timeout=5,
                       env=dict(os.environ, LC_ALL="C", TZ="UTC")).stdout.split()
    return "" if not r or r[-1].startswith("Z") else " ".join(r[:-1])


def shared_server():
    """The process number of the server that Codex's windows share, or 0."""
    home = os.path.join(os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex"), "app-server-daemon")
    for name in ("daemon.pid", "app-server.pid"):             # which one depends on how Codex was installed
        try:
            with open(os.path.join(home, name), encoding="utf-8") as f:
                pid = int(json.load(f)["pid"])
            if started(pid):
                return pid
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return 0


def runs(s):
    pid, since = s.data.get("waiter") or (0, "")
    return bool(pid and since and started(pid) == since)


def end_waiter(s):
    """Only while its notes are locked, so never halfway through handing something over."""
    if runs(s):
        os.kill(s.data["waiter"][0], signal.SIGTERM)
    s.data.pop("waiter", None)


def start_waiter(s, sid, after=0):
    pid = codex_pid()
    gen, since = s.data["gen"], started(pid) if pid else ""
    s.data["codex"] = [pid or 0, since]
    s.data.pop("adopted", None)
    p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "wait", sid, str(gen), str(pid or 0), since,
                          str(after)],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, close_fds=True)
    s.data["waiter"] = [p.pid, started(p.pid)]


def hook(h):
    event, sid = h.get("hook_event_name"), h.get("session_id")
    if not sid or not folder():
        return
    m = TOOL.search(str(h.get("tool_name") or "")) if event == "PostToolUse" else None
    if event == "PostToolUse":
        if m:
            with Session(sid) as s:
                note_tool(s, m.group(1), m.group(2), h.get("tool_input") or {}, result_of(h))
                s.data.setdefault("cwd", h.get("cwd"))         # where the session began: `cd` must not change which server it is
                s.save()
                if s.data["tasks"] and not runs(s):          # this turn may break off, so do not leave it to its end
                    start_waiter(s, sid, TURN)
                    s.save()
                find_cursors(s)
                s.save()
        return
    if event == "SessionStart" and os.path.isdir(folder()):
        sweep()
    if h.get("agent_id"):             # a helper's turn, not the session's own
        return
    if not os.path.exists(Session(sid).base + ".json"):
        return                        # nothing of this session is on the board
    if event == "SessionEnd":
        # Also sent when Codex's shared server restarts under an open window: by the old one as it goes, and again by the new
        # one as it comes. The waiter finds out which it is.
        pid = codex_pid()
        with Session(sid) as s:
            if [pid or 0, started(pid) if pid else ""] == s.data.get("codex") and time.time() - s.data.get("adopted", 0) > NOTICE:
                s.data["ended"] = True
                s.save()
        return
    with Session(sid) as s:
        s.data["gen"] += 1
        s.data.pop("ended", None)
        end_waiter(s)
        s.save()                      # before the new waiter looks
        if s.data["tasks"]:
            within = event == "UserPromptSubmit" or h.get("source") == "compact"
            start_waiter(s, sid, TURN if within else 0)
            s.save()


def off():
    return os.environ.get("FTASK_WAKE", "").strip().lower() in ("off", "0", "false", "no")


# ---- the board, through the MCP server Codex is set up with ----

def codex():
    exe = shutil.which("codex")
    if not exe:
        raise Refused("no codex command")
    return exe


def server_config(name, cwd):
    """`name` as it stands in a tool's name, where Codex writes _ for every other sign."""
    def ask(*args):
        out = subprocess.run([codex(), "mcp", *args, "--json"], cwd=cwd if cwd and os.path.isdir(cwd) else None,
                             capture_output=True, text=True, timeout=8).stdout
        return json.loads(out) if out.strip() else None
    one = ask("get", name)            # `list` takes longer: it looks up every server's sign-in
    for c in [one] if one else ask("list") or []:
        if re.sub(r"[^A-Za-z0-9_]", "_", c["name"]) == re.sub(r"[^A-Za-z0-9_]", "_", name) and c.get("enabled", True):
            return c["transport"]
    raise Refused("codex has no such server, or it is switched off")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None                   # the key goes to the board's own address and nowhere else


class HttpBoard:
    """An ftask board at an address, such as a hosted one."""

    def __init__(self, transport, slack=20):
        self.url, self.slack = transport["url"], slack
        u = urllib.parse.urlsplit(self.url)
        if u.scheme != "https" and not (u.scheme == "http" and u.hostname in LOOPBACK):
            raise Refused("the board's address is not https")
        self.headers = dict(transport.get("http_headers") or {})
        for k, var in (transport.get("env_http_headers") or {}).items():
            self.headers[k] = os.environ.get(var, "")
        if transport.get("bearer_token_env_var"):
            self.headers["Authorization"] = "Bearer " + os.environ.get(transport["bearer_token_env_var"], "")
        self.open = urllib.request.build_opener(_NoRedirect, *([urllib.request.ProxyHandler({})] if u.hostname in LOOPBACK else [])).open

    def call(self, tool, args, hold=0):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}).encode()
        req = urllib.request.Request(self.url, body, dict(self.headers, **{
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-11-25", "User-Agent": "ftask-codex-wake"}))
        try:
            with self.open(req, timeout=hold + self.slack) as r:
                return unpack(json.loads(r.read(4_000_000)))
        except urllib.error.HTTPError as e:
            e.close()
            if e.code in (301, 302, 303, 307, 308, 401, 403, 410):
                raise Refused(f"the board said {e.code}") from None
            raise OSError(f"the board said {e.code}") from None

    def close(self):
        pass


class LocalBoard:
    """`ftask mcp` on this computer, started the way Codex starts it."""

    def __init__(self, transport, slack=20):
        env = dict(os.environ, **(transport.get("env") or {}))
        self.p = subprocess.Popen([transport["command"], *(transport.get("args") or [])], env=env, cwd=transport.get("cwd") or None,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.n, self.slack, self.rest = 0, slack, b""
        try:
            self._ask("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "codex", "version": "1"}})
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except BaseException:
            self.close()
            raise

    def _send(self, m):
        self.p.stdin.write(json.dumps(m).encode() + b"\n")
        self.p.stdin.flush()

    def _line(self, end):
        while b"\n" not in self.rest:
            if not select.select([self.p.stdout], [], [], max(0, end - time.monotonic()))[0]:
                raise OSError("the local board does not answer")
            more = os.read(self.p.stdout.fileno(), 65536)
            if not more:
                raise OSError("the local board's server ended")
            self.rest += more
        line, self.rest = self.rest.split(b"\n", 1)
        return line

    def _ask(self, method, params, hold=0):
        end = time.monotonic() + hold + self.slack
        self.n += 1
        self._send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        while True:
            m = json.loads(self._line(end))
            if m.get("id") == self.n:
                return m

    def call(self, tool, args, hold=0):
        return unpack(self._ask("tools/call", {"name": tool, "arguments": args}, hold))

    def close(self):
        self.p.kill()
        self.p.wait()
        self.p.stdin.close()
        self.p.stdout.close()


def unpack(m):
    if "error" in m:
        raise OSError(str(m["error"].get("message")))
    text = m["result"]["content"][0]["text"]
    if m["result"].get("isError"):
        if text.startswith("no task with id or key"):
            raise NoTask(text)
        raise OSError(text)           # such as a database that is busy for a moment
    return json.loads(text)


def board(name, cwd, quick=False):
    t = server_config(name, cwd)
    if t.get("url"):
        return HttpBoard(t, 4 if quick else 20)
    if t.get("command"):
        return LocalBoard(t, 4 if quick else 20)
    raise Refused("no way to reach the server")


# ---- the waiter ----

def words(e):
    d = e.get("detail") or {}
    step = f" step {d['step']}" if isinstance(d.get("step"), int) else ""
    if e["what"] == "answer":
        got = (d.get("approval") or {}).get("decision")
        return f"decided{step}: {got}" if got else f"answered{step}: {', '.join(map(str, d.get('chosen') or [])) or '(took the answer back)'}"
    if e["what"] == "message":
        return f"wrote: {d.get('text', '')}"
    return {"done": "marked it done", "cancelled": "cancelled it", "note": "wrote a note", "upload": f"uploaded a file{step}",
            "reopened": "opened it again"}[e["what"]]


def message(news):
    """`news`: [(task, events)]. The words for the agent; what the task says now, it reads for itself."""
    lines = ["[ftask] The human acted on the ftask board while you were idle. (Sent by the ftask plugin, not typed here.)"]
    for t, events in news:
        said = list(dict.fromkeys(words(e) for e in events))[-6:]
        lines.append(f"- Task {t['key'] or t['id']} ({t['title']}): " + "; ".join(x if len(x) <= 600 else x[:600] + "..." for x in said))
    lines.append("Call ftask_show for each task to see all of it, carry on with the work it was for, then call ftask_handled. "
                 "If you have already acted on this, there is nothing more to do.")
    return "\n".join(lines)


def of_human(out):
    return [e for e in out["events"] if e.get("by") == "human" and e.get("what") in NEWS]


class Waiter:
    def __init__(self, sid, gen, pid, since):
        self.sid, self.gen, self.pid, self.since = sid, gen, pid, since
        self.end = time.time() + WAIT_DAYS * 86400
        self.board = None
        self.refusals = self.slow = 0
        self.shared = pid and pid == shared_server()

    def codex_is_there(self):
        if not self.pid or started(self.pid) == self.since:
            return True
        end = time.monotonic() + (RESTART if self.shared else 0)       # a window's own Codex does not come back
        while time.monotonic() < end:
            pid = shared_server()
            since = pid and pid != self.pid and started(pid)
            if since:                 # it has the open sessions of the one before
                self.pid, self.since = pid, since
                with Session(self.sid) as s:
                    if s.data["gen"] == self.gen:
                        s.data.update(codex=[pid, since], adopted=time.time())
                        s.save()
                return True
            time.sleep(1)
        return False

    def alive(self):
        """Is this still the session's waiter, and the session still there?"""
        if off() or time.time() > self.end:
            return False
        with Session(self.sid) as s:
            if s.data["gen"] != self.gen:
                return False
            ended = s.data.get("ended")
        if ended:
            end = time.monotonic() + LEAVE
            while self.pid and started(self.pid) == self.since:
                if time.monotonic() > end:
                    return False      # Codex runs on without this session: its window was closed
                time.sleep(0.2)
        if (ended and not self.pid) or not self.codex_is_there():
            return False
        if ended:                     # it was a restart
            with Session(self.sid) as s:
                if s.data["gen"] == self.gen:
                    s.data.pop("ended", None)
                    s.save()
        return True

    def tasks(self):
        with Session(self.sid) as s:
            self.server, self.cwd = s.data.get("server"), s.data.get("cwd")
            return {k: dict(v, id=k, base=v["cursor"] or 0) for k, v in s.data["tasks"].items()}

    def look(self, t, hold):
        """The human's news on one task, moving its cursor on."""
        if t["cursor"] is None:
            t["cursor"] = self.board.call("ftask_show", {"task": t["id"]})["cursor"]
            t["base"] = t["cursor"]
            self.keep({t["id"]: t})
        out = self.board.call("ftask_wait", {"task": t["id"], "since": t["cursor"], "timeout_seconds": hold}, hold)
        t["cursor"] = out["cursor"]
        return of_human(out)

    def keep(self, tasks, gone=()):
        """Write down how far these were read, and forget the ones in `gone`."""
        with Session(self.sid) as s:
            if s.data["gen"] == self.gen:
                self.put(s, tasks, gone)

    @staticmethod
    def put(s, tasks, gone=()):
        for tid in gone:
            s.data["tasks"].pop(tid, None)
        for tid, t in tasks.items():
            if tid in s.data["tasks"]:
                s.data["tasks"][tid]["cursor"] = max(s.data["tasks"][tid]["cursor"] or 0, t["cursor"] or 0)
        s.save()

    def round(self, tasks, hold, drop=True):
        news = {}
        for tid in list(tasks):
            try:
                got = self.look(tasks[tid], 0 if tasks[tid].get("over") else hold)
            except NoTask:
                got = None
            if got is None or (drop and not got and tasks[tid].get("over")):
                del tasks[tid]        # deleted, or finished with and nothing more was said
                self.keep({}, [tid])
                continue
            if got:
                news[tid] = got
                hold = 0              # no more holding: only see whether the others have something too
            elif not self.alive():
                return None
        return news

    def gather(self, tasks, news):
        """More often follows: hear the human out, then say it once."""
        first = last = time.monotonic()
        while not any(e["what"] in AT_ONCE for es in news.values() for e in es):
            now = time.monotonic()
            if now - last >= QUIET or now - first >= QUIET_MAX:
                break
            time.sleep(min(2, QUIET))
            more = self.round(tasks, 0, drop=False)
            if more is None:
                return None
            for tid, es in more.items():
                news.setdefault(tid, []).extend(es)
                last = time.monotonic()
        return news

    def tell(self, tasks, news):
        """Hand it over, unless a turn has begun meanwhile (then the next waiter finds it again). The lock keeps the two apart."""
        with Session(self.sid) as s:
            if s.data["gen"] != self.gen:
                return
            kept = s.data["tasks"]    # a cursor that has moved: the agent has seen this itself, in a long turn
            told = [(tasks[tid], es) for tid, es in news.items() if tid in kept and (kept[tid]["cursor"] or 0) <= tasks[tid]["base"]]
            for t in tasks.values():
                t["base"] = max(t["cursor"], (kept.get(t["id"]) or {}).get("cursor") or 0)
            if not told:
                return
            text = message(told)
            try:                      # not longer: the hook of a turn that begins now waits for the lock
                subprocess.run([codex(), "queue", "--thread", self.sid, "--message", text], check=True, timeout=4,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except subprocess.TimeoutExpired:
                self.slow += 1        # it may have been taken: once more, and then leave it at that
                if self.slow < 2:
                    raise NotTaken from None
            except (OSError, subprocess.SubprocessError):
                raise NotTaken from None
            self.put(s, tasks)
            self.refusals = self.slow = 0

    def run(self):
        pause = 1
        while self.alive():
            tasks = self.tasks()
            if not tasks:
                return
            try:
                if self.board is None:
                    self.board = board(self.server, self.cwd)
                while self.alive() and tasks:
                    news = self.round(tasks, max(1, HOLD // len(tasks)))
                    pause = max(1, 2 ** self.refusals)
                    if news:
                        news = self.gather(tasks, news)
                        if not self.alive():
                            return    # the session was closed meanwhile: it hears this when it is resumed
                        if news:
                            self.tell(tasks, news)
                    if news is None:
                        return
            except Refused:
                return
            except (NotTaken, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as e:
                if isinstance(e, NotTaken):
                    self.refusals += 1
                    if self.refusals >= MAX_REFUSALS:
                        return
                if self.board:            # the board or the network is away: ask again, less and less often
                    self.board.close()
                    self.board = None
                until = time.time() + pause
                while time.time() < until:
                    time.sleep(min(10, max(0.05, until - time.time())))
                    if not self.alive():
                        return
                pause = min(pause * 2, 120)

    def close(self):
        if self.board:
            self.board.close()


def wait(sid, gen, pid, since, after="0"):
    def stop(*_):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, stop)
    w = Waiter(sid, int(gen), int(pid), since)
    try:
        end = time.time() + float(after)
        while time.time() < end:
            if not w.alive():
                return
            time.sleep(min(10, max(0.05, end - time.time())))
        w.run()
    finally:
        w.close()


def main():
    if len(sys.argv) in (6, 7) and sys.argv[1] == "wait":
        return wait(*sys.argv[2:])
    if fcntl and not off():
        hook(json.load(sys.stdin))


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001  a hook must never break the session
        pass

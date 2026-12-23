"""A hosted ftask board, for the hooks: where it is, and asking it. Used only when the plugin's two options are filled in.

Claude Code hands both to the hooks in the environment; the key comes from its credential store. The key goes only to the
address set beside it, over https (plain http only to this computer), and redirects are refused.
"""
import json
import os
import re
from urllib.parse import urlsplit

LOOPBACK = ("127.0.0.1", "localhost", "::1")
KEY = re.compile(r"ftk_[0-9a-f]{12}_[A-Za-z0-9_-]{43}")
TIMEOUT = 10.0          # seconds for one request; the board answers these at once
ANSWER_MAX = 64 * 1024 * 1024
CTRL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f]")                      # what steers a terminal; no real board sends it


class Away(Exception):
    """No answer, or not now: ask again later."""


class NotFound(Exception):
    """The board has no such task."""


class Refused(Exception):
    """The board says that it does not take this key, or takes nothing any more: asking again is no use."""


def configured():
    """(address without /mcp, key), or None: then the board is the one of the `ftask` command, if any."""
    url = os.environ.get("CLAUDE_PLUGIN_OPTION_BOARD_URL", "").strip()
    key = os.environ.get("CLAUDE_PLUGIN_OPTION_BOARD_KEY", "").strip()
    try:
        u = urlsplit(url)
        host, _ = u.hostname, u.port
    except ValueError:
        return None
    if not KEY.fullmatch(key) or not host or u.path != "/mcp" or u.query or u.fragment or "@" in u.netloc or not url.isascii():
        return None
    if u.scheme != "https" and not (u.scheme == "http" and host in LOOPBACK):
        return None
    return url[:-len("/mcp")], key


def clean(x):
    if isinstance(x, str):
        return CTRL.sub("", x)
    if isinstance(x, list):
        return [clean(v) for v in x]
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    return x


def call(name, **args):
    """One request to the board, as the `ftask` command would make it (POST /api/agent)."""
    import http.client
    import urllib.error
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    url, key = configured()
    handlers = [NoRedirect()] + ([urllib.request.ProxyHandler({})] if urlsplit(url).hostname in LOOPBACK else [])
    body = json.dumps({"call": name, "args": {k: v for k, v in args.items() if v is not None}}).encode()
    req = urllib.request.Request(url + "/api/agent", data=body, headers={
        "Authorization": "Bearer " + key, "Content-Type": "application/json", "User-Agent": "ftask-plugin"})
    try:
        with urllib.request.build_opener(*handlers).open(req, timeout=TIMEOUT) as r:
            return clean(json.loads(r.read(ANSWER_MAX))["result"])
    except urllib.error.HTTPError as e:
        with e:
            if e.code == 429 or e.code >= 500:
                raise Away from None
            try:
                code = json.loads(e.read(1 << 16)).get("code")
            except (OSError, http.client.HTTPException, ValueError, AttributeError):
                code = None
        if e.code == 404 and code == "NotFound":
            raise NotFound from None
        # only the board's own word ends it: a proxy says 404 and the like while a board is being replaced
        raise (Refused if (e.code, code) in ((401, "agent-key"), (403, "closed")) else Away) from None
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
        raise Away from None

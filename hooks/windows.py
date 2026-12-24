"""What wake.py needs on Windows, where the calls it makes elsewhere are missing or mean something else. Standard library only."""
import ctypes
import msvcrt
import os
import time
from ctypes import wintypes as w

NO_WINDOW = 0x08000000                                                 # CREATE_NO_WINDOW
RUNNING, DENIED = 259, 5


def started(pid):
    """When that process started, as text; '' if it is there but will not say, None if there is none.
    Never os.kill(pid, 0) here: on Windows signal 0 is Ctrl+C."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes, k.OpenProcess.restype = [w.DWORD, w.BOOL, w.DWORD], w.HANDLE
    k.CloseHandle.argtypes = [w.HANDLE]
    k.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    k.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
    h = k.OpenProcess(0x1000, False, pid)                              # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return "" if ctypes.get_last_error() == DENIED else None
    try:
        code, made, a, b, c = w.DWORD(), w.FILETIME(), w.FILETIME(), w.FILETIME(), w.FILETIME()
        if k.GetExitCodeProcess(h, ctypes.byref(code)) and code.value != RUNNING:
            return None
        ok = k.GetProcessTimes(h, *map(ctypes.byref, (made, a, b, c)))
        return str((made.dwHighDateTime << 32) | made.dwLowDateTime) if ok else ""
    finally:
        k.CloseHandle(h)


def lock(f):
    """Wait until this process alone has the open file; Windows lets go of it when the file is closed or the process ends."""
    while True:
        f.seek(0)
        try:
            return msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except PermissionError:                                        # somebody else has it
            time.sleep(0.05)


def unlock(f):
    f.seek(0)
    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def patiently(do, seconds=2.0):
    """Windows refuses to open, replace or delete a file while somebody else is busy with it, if only for a moment."""
    end = time.monotonic() + seconds
    while True:
        try:
            return do()
        except PermissionError:
            if time.monotonic() >= end:
                raise
            time.sleep(0.02)


def program(name):
    """The full path of name.exe on PATH. Not the folder Claude works in, where Windows and shutil.which look first, and no batch
    file, which would run parts of its arguments as commands."""
    for d in os.environ.get("PATH", "").split(os.pathsep):
        d = d.strip('"')
        if os.path.isabs(d) and os.path.isfile(os.path.join(d, name + ".exe")):
            return os.path.join(d, name + ".exe")
    return None

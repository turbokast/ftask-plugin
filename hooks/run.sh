# Runs the hook named in "$@" with Python, in place of this shell. Used by ask.ps1, wake.ps1 and wait.ps1.
hook="${CLAUDE_PLUGIN_ROOT}/hooks/$1"
shift
case "${OSTYPE:-}" in                       # set by bash itself, which is what Git Bash is; `uname` may not be on PATH
msys*|cygwin*)
  cd ~ || :                             # Windows keeps a folder from being deleted while a program works in it
  # Windows: python.org installs python.exe and py.exe, no python3. A python in WindowsApps can be a stand-in that only names the
  # Store, so it comes last and has to prove itself.
  for p in python3 python py; do
    at=$(command -v "$p") || continue
    case "$at" in */WindowsApps/*) continue ;; esac
    if [ "$p" = py ]; then exec "$at" -3 "$hook" "$@"; else exec "$at" "$hook" "$@"; fi
  done
  for p in python3 python py; do
    if "$p" -c "" </dev/null >/dev/null 2>&1; then exec "$p" "$hook" "$@"; fi
  done
  exit 0 ;;
esac
exec python3 "$hook" "$@"

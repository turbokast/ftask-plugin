echo `# <#` >/dev/null
# One file for two shells, because Claude Code hands hooks to sh or, on a Windows without Git Bash, to PowerShell.
# sh (macOS, Linux, Git Bash) runs this part and stops at "exit"; PowerShell takes it for a comment.
set -- ask_via_board.py
. "${CLAUDE_PLUGIN_ROOT}/hooks/run.sh"
exit
#> > $null
. "${env:CLAUDE_PLUGIN_ROOT}/hooks/run.ps1" ask_via_board.py
exit $LASTEXITCODE

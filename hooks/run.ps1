# Runs the hook named in the arguments with Python. Used by ask.ps1, wake.ps1 and wait.ps1, on a Windows without Git Bash.
$hook = "${env:CLAUDE_PLUGIN_ROOT}/hooks/" + $args[0]
$more = @($args | Select-Object -Skip 1)
Set-Location -LiteralPath $HOME          # Windows keeps a folder from being deleted while a program works in it
[Environment]::CurrentDirectory = $HOME
$python = $null
$first = @()
# python.org installs python.exe and py.exe, no python3. A python in WindowsApps can be a stand-in that only names the Store, so it
# comes last and has to prove itself.
$all = foreach ($name in 'python3', 'python', 'py') { Get-Command "$name.exe" -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1 }
foreach ($one in $all) {
  if ($one.Source -notlike '*\WindowsApps\*') {
    $python = $one.Source
    if ($one.Name -eq 'py.exe') { $first = @('-3') }
    break
  }
}
if (-not $python) {
  foreach ($one in $all) {
    $null | & $one.Source -c 'pass' > $null 2> $null
    if ($LASTEXITCODE -eq 0) { $python = $one.Source; break }
  }
}
$global:LASTEXITCODE = 0
if ($python) { & $python @first $hook @more }

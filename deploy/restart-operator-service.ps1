# Restart the Binder Jet Console operator scheduled task so it serves the code in this checkout.
#
# Use this after `git pull` (or any update) on Windows. Restarting the task alone is not enough:
# an operator process can outlive its task run (it then no longer belongs to the task), keep port
# 8020, and keep serving the OLD code, while every new task run exits at once because the port is
# taken. This script stops every operator process for the port first, starts the task, then checks
# that the operator answering on the port is the version in this checkout.
#
# Refuses to restart while a print, park macro, homing, recording or the heater is active, because
# restarting drops the printer connection. -Force restarts anyway.
#
#   .\restart-operator-service.ps1            # port 8020
#   .\restart-operator-service.ps1 -Port 8020 -Force
param(
  [int]$Port = 8020,
  [switch]$Force
)
$ErrorActionPreference = "Stop"
$TaskName = "Binder Jet Console operator"
$Base = "http://127.0.0.1:$Port"

if (-not (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue)) {
  throw "Scheduled task '$TaskName' is not installed. Run deploy\install-operator-service.ps1 first."
}

# Version of the code in this checkout (the single source is backend __version__).
$InitPy = Join-Path $PSScriptRoot "..\backend\vention_printer_interface\__init__.py"
$Expected = $null
if (Test-Path $InitPy) {
  $m = Select-String -Path $InitPy -Pattern '^__version__\s*=\s*"([^"]+)"' | Select-Object -First 1
  if ($m) { $Expected = $m.Matches[0].Groups[1].Value }
}

# 1. Is the running operator busy? Restarting disconnects the printer.
$status = $null
try { $status = Invoke-RestMethod "$Base/api/status" -TimeoutSec 5 } catch { }
if ($status) {
  $busy = @()
  if ($status.print.state -in @("running", "paused")) { $busy += "print is $($status.print.state) (layer $($status.print.layer) of $($status.print.n_layers))" }
  if ($status.print.macro)                              { $busy += "park macro '$($status.print.macro)' is running" }
  if ($status.recording.active)                         { $busy += "a run is being recorded" }
  if ($status.controller.homing)                        { $busy += "axes are homing" }
  if ($status.controller.heater.on)                     { $busy += "the heater is on" }
  if ($busy.Count -gt 0 -and -not $Force) {
    throw ("Not restarting: " + ($busy -join "; ") + ". Finish or stop it first, or re-run with -Force.")
  }
  if ($status.controller.state -ne "disconnected") {
    $armed = if ($status.controller.armed) { ", armed" } else { "" }
    Write-Warning "The operator is $($status.controller.state) to the printer$armed. After the restart, reconnect and arm from the UI."
  }
}

# 2. Stop the task, then every operator process for this port (whole process trees: uv -> venv
#    python -> python), plus whatever else still listens on the port.
Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue

$portPattern = "--port\s+$Port(\s|$)"
$targets = @(Get-CimInstance Win32_Process | Where-Object {
  $_.CommandLine -and
  $_.CommandLine -match 'vention_printer_interface\.api\.server|vpi-serve' -and
  ($_.CommandLine -match $portPattern -or ($Port -eq 8020 -and $_.CommandLine -notmatch '--port\s'))
} | ForEach-Object { $_.ProcessId })
$targets += @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
  ForEach-Object { $_.OwningProcess })
$targets = $targets | Where-Object { $_ -and $_ -ne $PID } | Sort-Object -Unique

foreach ($id in $targets) {
  # A tree kill of a parent may already have ended this one. Run taskkill via cmd so its "not
  # found" message is not turned into a terminating PowerShell error under ErrorAction Stop.
  if (Get-Process -Id $id -ErrorAction SilentlyContinue) {
    cmd.exe /c "taskkill /PID $id /T /F >nul 2>&1"
  }
}
if ($targets) { Write-Host "Stopped operator process(es): $($targets -join ', ')" }

$deadline = (Get-Date).AddSeconds(15)
while (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
  if ((Get-Date) -gt $deadline) {
    $holder = (Get-NetTCPConnection -LocalPort $Port -State Listen | Select-Object -First 1).OwningProcess
    $cmd = (Get-CimInstance Win32_Process -Filter "ProcessId=$holder").CommandLine
    throw "Port $Port is still held by process $holder ($cmd). Stop it, then re-run this script."
  }
  Start-Sleep -Milliseconds 500
}

# 3. Start the task and wait for the operator to answer.
Start-ScheduledTask -TaskName $TaskName
$health = $null
$deadline = (Get-Date).AddSeconds(90)   # first start after an update may run `uv sync`
while (-not $health -and (Get-Date) -lt $deadline) {
  Start-Sleep -Seconds 2
  try { $health = Invoke-RestMethod "$Base/api/health" -TimeoutSec 3 } catch { }
}
if (-not $health) {
  $info = Get-ScheduledTaskInfo -TaskName $TaskName
  throw "The operator did not answer on $Base within 90 s (task last result: $($info.LastTaskResult)). Run it by hand to see the error: cd backend; uv run python -m vention_printer_interface.api.server --port $Port"
}

Write-Host "Operator restarted: $Base  version $($health.version)  build $($health.build)"
if ($Expected -and $health.version -ne $Expected) {
  Write-Warning "This checkout is $Expected but the operator reports $($health.version). Is the task pointed at a different checkout?"
}
exit 0   # don't leak taskkill's exit code (128 when a tree kill already ended a process)

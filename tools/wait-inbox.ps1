# Waits for a coordinator task in agents\inbox (protocol — docs/04-formats.md, "AUTO mode").
# Output: "TASK <path>" (code 0), "STOP <path>" (code 2) or "EMPTY" (code 1) if nothing arrived in time.
param([int]$Minutes = 20, [int]$Every = 30)

$inbox = if ($env:PRORAB_INBOX) { $env:PRORAB_INBOX } else { Join-Path $PSScriptRoot '..\agents\inbox' }
$deadline = (Get-Date).AddMinutes($Minutes)
while ($true) {
    $stop = Get-ChildItem -Path $inbox -Filter 'STOP*.md' -File -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($stop) { "STOP $($stop.FullName)"; exit 2 }
    $task = Get-ChildItem -Path $inbox -Filter 'AUTO-*.md' -File -ErrorAction SilentlyContinue | Sort-Object Name | Select-Object -First 1
    if ($task) { "TASK $($task.FullName)"; exit 0 }
    if ((Get-Date) -ge $deadline) { 'EMPTY'; exit 1 }
    Start-Sleep -Seconds $Every
}

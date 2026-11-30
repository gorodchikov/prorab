#Requires -Version 5.1
<#
tests-lock.ps1 — a test lock with a heartbeat (Prorab): one lock folder for all sessions and agents on the machine.

HOW TO USE
  Wrap the whole run: the lock is taken before the command and released after it —
  on error and on Ctrl+C too. The exit code is the command's. Everything after "--" is the command.

    PowerShell:  powershell -NoProfile -ExecutionPolicy Bypass -File "<workspace>\tools\tests-lock.ps1" -Who "cc fix/foo" -- python tests\suite.py
                 (a bare "& ...\tests-lock.ps1" works only if the execution policy allows scripts; a clean Windows is Restricted)
    Git Bash:    powershell -NoProfile -ExecutionPolicy Bypass -File "<workspace>/tools/tests-lock.ps1" -Who "cc fix/foo" -- python tests/suite.py
    Several suites under one lock:  PowerShell -- cmd /c "python a.py && python b.py";  Git Bash -- cmd //c "…"   (two slashes!)

  Busy — waits (checks the lock every -CheckSec, 3 s by default) and once a minute writes to stderr who holds it. Don't start your own tests meanwhile.
  An abandoned lock (owner.txt unchanged for 10 min) is removed automatically, with a line in <LockDir>\stale.log.
  An old-style lock (taken by hand, without a beat= line) counts as abandoned only after 3 h, as before.
  Don't remove a wrapper's lock by hand: the wrapper removes only its own (by the token in owner.txt).

  Slots (only if suites are isolated: each run has its own TEMP/APPDATA, ports — 0): -Slots 3 — up to three runs at once. Slot 1 is the usual
  <Lock>.lock, slots 2..N — <Lock>-2.lock, <Lock>-3.lock; any free one is taken, higher ones first —
  tests.lock stays free for calls without -Slots. -Slots 1 (default) — exactly as before, a single tests.lock.
  -Slots above 1 — only for branches where suite isolation already exists.
  -Slots 1 excludes only other -Slots 1 calls (the shared tests.lock); -Slots 3 runs in tests-2/3
  go in parallel with it — by design: isolated suites don't share resources with non-isolated ones.

  Job Object (in -File mode: the script path right after -File): the command and all its descendants run in a Windows
  job. When the command ends, leftover descendants are terminated before the lock is released; if the wrapper is killed
  (taskkill /F, a tool timeout), the job closes and Windows terminates the command. With "&" there is
  no job: the PowerShell process is shared with the caller. Shared daemons are terminated too if the command
  started them (VBCSCompiler, MSBuild nodes, Gradle) — irrelevant for ordinary suites. python from WindowsApps
  (the Python Manager alias) escapes the job — the wrapper puts the real interpreter's folder first
  in the command's PATH; py and python3 are not covered this way — run suites via python.

  Parameters (full name, before "--"):
    -Who "<agent> <branch>"  required             -Lock tests                 (default tests; one lock for everyone)
    -Slots 1                 runs at once (1..9)
    -StaleMin 10             abandoned after, min -LegacyStaleMin 180         for an old-style lock
    -BeatSec 60              owner.txt refresh    -PollSec 60                 period of the "busy" message
    -CheckSec 3              how often a waiter checks the lock, s (0.5 or more; before, -PollSec set this too: on a slow network share raise it, -CheckSec 60 is the old behaviour)
    -MaxMin 0                time limit of a run, min (0.02 to 35000); 0 (also 0.0) — none; -File mode only
    -LockDir <folder>        default $env:PRORAB_LOCKDIR or <script folder>\..\agents\locks
  Codes: the command's code; 2 — bad parameters or lock folder; 127 — command not found; 130 — Ctrl+C;
         124 — the time limit (-MaxMin) was exceeded, the command was stopped (it wins over the command's own code, 127 too; GNU timeout returns the same code: tell them apart by the message in stderr);
         75 — the lock was taken away mid-run (the command finished, but the run may have overlapped — re-run).
         Note: with a bare "powershell -Command ..." PowerShell itself turns any non-zero exit code of the script into 1 — use -File.
         Output to the pipe is UTF-8: in cmd don't pass it through more (garbled letters on screen), read it in the console directly or open the file as UTF-8.

HOW IT WORKS
  - The lock is a <Lock>.lock directory created via CreateDirectoryW: atomic, also over SMB (New-Item has a check-then-create race).
  - owner.txt: line 1 "who branch time" (as before), then who/host/pid/token/started/cmd and beat (UTC) — every BeatSec.
  - Abandonment is decided by the waiter by ITS OWN clock: owner.txt content unchanged for StaleMin minutes. Network-share file times
    and VM clock drift don't matter. If the beat in the file is older than the threshold, 2*BeatSec+15 s without changes is enough
    (the waiter came to a long-abandoned lock). Wrong clocks can only delay removal, never remove a live lock.
  - An abandoned lock is removed under a helper <Lock>.lock.reap with a second owner.txt check — two waiters won't remove each other's fresh lock.
  - A killed process (taskkill /F, a closed window) doesn't release the lock — the next waiter removes it by the threshold.
    The command of a killed wrapper (-File mode) is terminated by the Job Object with KILL_ON_JOB_CLOSE.
  - Slots are the same locks, one directory per slot; an abandoned slot is removed by the same rules.
  - -MaxMin: when the limit runs out a watchdog stops the command (terminates the job's processes), exit code 124. Without a limit a hung run
    holds the lock for everyone: the beat goes on while the wrapper is alive. Needs the Job Object, so -File mode only.
    Only the job's processes are stopped: one that left the job (breakaway, the WindowsApps python alias) keeps the wrapper waiting and the lock held.
#>

$ErrorActionPreference = 'Stop'

# --- messages: to stderr; to a pipe/file — UTF-8 (Git Bash, agents), to the console — via Write-Host
if ([Console]::IsErrorRedirected) {
    $script:Out = New-Object IO.StreamWriter([Console]::OpenStandardError(), (New-Object Text.UTF8Encoding $false))
    $script:Out.AutoFlush = $true
} else {
    $script:Out = $null
}
function Say([string]$msg) {
    $line = "[tests-lock $(Get-Date -Format HH:mm:ss)] $msg"
    if ($script:Out) { $script:Out.WriteLine($line) } else { Write-Host $line }
}

# --- argument parsing (by hand, so that the command's "-L", "-m" etc. aren't eaten by PowerShell's parser)
$defLockDir = if ($env:PRORAB_LOCKDIR) { $env:PRORAB_LOCKDIR } else { [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\agents\locks')) }
$opt = @{ Lock = 'tests'; Who = ''; LockDir = $defLockDir; Slots = '1'
          StaleMin = '10'; LegacyStaleMin = '180'; BeatSec = '60'; PollSec = '60'; CheckSec = '3'; MaxMin = '0' }
$names = @('Lock', 'Who', 'LockDir', 'Slots', 'StaleMin', 'LegacyStaleMin', 'BeatSec', 'PollSec', 'CheckSec', 'MaxMin')
$cmd = @()
$i = 0
while ($i -lt $args.Count) {
    $a = [string]$args[$i]
    if ($a -eq '--') {
        if ($i + 1 -lt $args.Count) { $cmd = @($args[($i + 1)..($args.Count - 1)]) }
        break
    }
    if ($a -match '^-(\w+)$') {
        $key = $names | Where-Object { $_ -eq $Matches[1] }
        if (-not $key) { Say "unknown parameter $a (the command goes after --)"; exit 2 }
        if ($i + 1 -ge $args.Count) { Say "no value for $a"; exit 2 }
        $opt[$key] = [string]$args[$i + 1]
        $i += 2
        continue
    }
    $cmd = @($args[$i..($args.Count - 1)])
    break
}
function ToNum([string]$s, [string]$name) {
    $v = 0.0
    if (-not [double]::TryParse($s.Replace(',', '.'), [Globalization.NumberStyles]::Float,
            [Globalization.CultureInfo]::InvariantCulture, [ref]$v) -or [double]::IsNaN($v) -or [double]::IsInfinity($v) -or $v -le 0) {
        Say "-$name must be a positive finite number, not '$s'"; exit 2
    }
    return $v
}
$Who = $opt.Who.Trim()
$StaleMin = ToNum $opt.StaleMin 'StaleMin'
$LegacyStaleMin = ToNum $opt.LegacyStaleMin 'LegacyStaleMin'
$BeatSec = ToNum $opt.BeatSec 'BeatSec'
$PollSec = ToNum $opt.PollSec 'PollSec'
$CheckSec = ToNum $opt.CheckSec 'CheckSec'
if ($CheckSec -lt 0.5) { Say "-CheckSec must be at least 0.5, not '$($opt.CheckSec)'"; exit 2 }
# -MaxMin: 0 (also 0.0, 00) — no limit; otherwise a number from 0.02 (about a second: less stops the command before it has done anything) to 35000 min (the watchdog waits in int32 milliseconds)
$mm = 0.0
if (-not [double]::TryParse($opt.MaxMin.Trim().Replace(',', '.'), [Globalization.NumberStyles]::Float,
        [Globalization.CultureInfo]::InvariantCulture, [ref]$mm) -or [double]::IsNaN($mm) -or $mm -lt 0 -or ($mm -gt 0 -and $mm -lt 0.02) -or $mm -gt 35000) {
    Say "-MaxMin must be 0 (no limit) or a number from 0.02 to 35000, not '$($opt.MaxMin)'"; exit 2
}
$MaxMin = $mm
if (-not $Who) { Say '-Who "<agent> <branch>" is required'; exit 2 }
if ($cmd.Count -eq 0) { Say 'no command (after --)'; exit 2 }
# Git Bash (MSYS) turns /c into the path C:/ — cmd without /c starts empty and exits with code 0:
# a false green run (seen in practice). Caught before the lock.
if ($cmd.Count -ge 2 -and [IO.Path]::GetFileNameWithoutExtension([string]$cmd[0]) -ieq 'cmd' -and [string]$cmd[1] -match '^[A-Za-z]:[\\/]?$') {
    Say "command 'cmd $($cmd[1])…' — looks like Git Bash turned /c into a path; in Git Bash write cmd //c `"…`" (or MSYS_NO_PATHCONV=1)"; exit 2
}
if ($opt.Lock -notmatch '^[A-Za-z0-9._-]+$') { Say "bad lock name '$($opt.Lock)'"; exit 2 }
if ($opt.Slots -notmatch '^[1-9]$') { Say "-Slots must be an integer from 1 to 9, not '$($opt.Slots)'"; exit 2 }
$Slots = [int]$opt.Slots
# -Slots >1 — only for isolated suites. A project can add its own check here
# (e.g. that the test environment has an isolation function) and refuse with code 2.
if (-not (Test-Path -LiteralPath $opt.LockDir -PathType Container)) {
    # don't create it: on another machine that would mean a local lock instead of the shared one
    Say "lock folder unavailable: $($opt.LockDir)"; exit 2
}

# -File mode: the process was started only for this script (then — Job Object and exit 130 after Ctrl+C).
# Strictly: the script path right after -File/-f, without -NoExit — otherwise it's an interactive session, leave it alone.
$selfPath = [IO.Path]::GetFullPath($PSCommandPath)
$FileMode = $false
$cl = @([Environment]::GetCommandLineArgs())
if (-not ($cl | Where-Object { $_ -match '^[-/]NoExit$' })) {
    for ($k = 1; $k -lt $cl.Count; $k++) {
        if ($cl[$k - 1] -match '^[-/](File|f)$') {
            try { if ([IO.Path]::GetFullPath($cl[$k]) -eq $selfPath) { $FileMode = $true } } catch { }
            break
        }
    }
}

# -MaxMin needs the Job Object, which exists only in -File mode: otherwise refuse before taking the lock
if ($MaxMin -gt 0 -and -not $FileMode) {
    Say '-MaxMin works only in -File mode (powershell -File <script> ...): without it there is no job to stop the command'; exit 2
}

# slots: 1 — <Lock>.lock (as before), k — <Lock>-k.lock; tried from the highest
$SlotNames = @(for ($k = $Slots; $k -ge 1; $k--) { if ($k -eq 1) { $opt.Lock + '.lock' } else { "$($opt.Lock)-$k.lock" } })
$StaleLog = Join-Path $opt.LockDir 'stale.log'
$Utf8 = New-Object Text.UTF8Encoding $false
$IsoFmt = "yyyy-MM-dd'T'HH:mm:ss.fff'Z'"

if (-not ('TestsLockNative.Kernel32' -as [type])) {
    Add-Type -Namespace TestsLockNative -Name Kernel32 -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("kernel32.dll", CharSet = System.Runtime.InteropServices.CharSet.Unicode, SetLastError = true)]
private static extern bool CreateDirectoryW(string lpPathName, System.IntPtr lpSecurityAttributes);
// 0 — created; 183/80 — already exists; otherwise — a Win32 error code
public static int MkDir(string path) {
    if (CreateDirectoryW(path, System.IntPtr.Zero)) return 0;
    return System.Runtime.InteropServices.Marshal.GetLastWin32Error();
}
'@
}
if (-not ('TestsLockNative.Job' -as [type])) {
    Add-Type -Namespace TestsLockNative -Name Job -MemberDefinition @'
[StructLayout(LayoutKind.Sequential)] private struct Basic {
    public long PerProcessUserTimeLimit; public long PerJobUserTimeLimit; public uint LimitFlags;
    public UIntPtr MinimumWorkingSetSize; public UIntPtr MaximumWorkingSetSize; public uint ActiveProcessLimit;
    public UIntPtr Affinity; public uint PriorityClass; public uint SchedulingClass; }
[StructLayout(LayoutKind.Sequential)] private struct IoCounters { public ulong R, W, O, RB, WB, OB; }
[StructLayout(LayoutKind.Sequential)] private struct Extended {
    public Basic BasicLimit; public IoCounters Io; public UIntPtr ProcessMemoryLimit; public UIntPtr JobMemoryLimit;
    public UIntPtr PeakProcessMemoryUsed; public UIntPtr PeakJobMemoryUsed; }
[DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
private static extern IntPtr CreateJobObjectW(IntPtr sa, string name);
[DllImport("kernel32.dll", SetLastError = true)]
private static extern bool SetInformationJobObject(IntPtr job, int infoClass, ref Extended info, uint len);
[DllImport("kernel32.dll", SetLastError = true)]
private static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
[DllImport("kernel32.dll")] private static extern IntPtr GetCurrentProcess();
[DllImport("kernel32.dll")] private static extern bool CloseHandle(IntPtr h);
[DllImport("kernel32.dll", SetLastError = true)]
private static extern bool QueryInformationJobObject(IntPtr job, int infoClass, IntPtr info, int len, IntPtr retLen);
[DllImport("kernel32.dll", SetLastError = true)] private static extern IntPtr OpenProcess(uint access, bool inherit, int pid);
[DllImport("kernel32.dll", SetLastError = true)] private static extern bool TerminateProcess(IntPtr h, uint code);
[DllImport("kernel32.dll")] private static extern uint WaitForSingleObject(IntPtr h, uint ms);
// the handle is not closed: it closes with the wrapper process — then KILL_ON_JOB_CLOSE
private static IntPtr held = IntPtr.Zero;
// 0 — the wrapper process (and everything it starts next) is in a job with KILL_ON_JOB_CLOSE; otherwise a Win32 code
public static int KillOnClose() {
    if (held != IntPtr.Zero) return 0;
    IntPtr j = CreateJobObjectW(IntPtr.Zero, null);
    if (j == IntPtr.Zero) return Marshal.GetLastWin32Error();
    Extended e = new Extended();
    e.BasicLimit.LimitFlags = 0x2000;   // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    int err = 0;
    if (!SetInformationJobObject(j, 9, ref e, (uint)Marshal.SizeOf(typeof(Extended)))) err = Marshal.GetLastWin32Error();
    else if (!AssignProcessToJobObject(j, GetCurrentProcess())) err = Marshal.GetLastWin32Error();
    if (err != 0) { CloseHandle(j); return err; }
    held = j;
    return 0;
}
// The command ended: terminate the job's remaining processes (except the wrapper itself) and wait for them —
// before releasing the lock, so the next run doesn't find someone else's descendants. Returns how many were terminated.
public static int KillOthers(int self) {
    if (held == IntPtr.Zero) return 0;
    int cap = 1024, size = 8 + cap * IntPtr.Size;
    IntPtr buf = Marshal.AllocHGlobal(size);
    int n = 0;
    try {
        if (!QueryInformationJobObject(held, 3, buf, size, IntPtr.Zero)) return 0;   // JobObjectBasicProcessIdList
        int count = Marshal.ReadInt32(buf, 4);
        for (int i = 0; i < count && i < cap; i++) {
            int pid = (int)Marshal.ReadIntPtr(buf, 8 + i * IntPtr.Size);
            if (pid == self) continue;
            IntPtr h = OpenProcess(0x0001 | 0x00100000, false, pid);   // TERMINATE | SYNCHRONIZE
            if (h == IntPtr.Zero) continue;
            if (TerminateProcess(h, 1)) { WaitForSingleObject(h, 5000); n++; }
            CloseHandle(h);
        }
    } finally { Marshal.FreeHGlobal(buf); }
    return n;
}
'@
}
function New-Dir([string]$path) {
    $e = [TestsLockNative.Kernel32]::MkDir($path)
    if ($e -eq 0) { return 'ok' }
    if ($e -eq 183 -or $e -eq 80) { return 'busy' }
    return "Win32 error $e"
}

# $null — no lock; '' — could not be read (retry later); otherwise the content of owner.txt
$NoOwner = '<no owner.txt>'
function Read-Owner([string]$lockPath) {
    $ownerPath = Join-Path $lockPath 'owner.txt'
    if (-not [IO.Directory]::Exists($lockPath)) { return $null }
    try {
        $fs = [IO.File]::Open($ownerPath, 'Open', 'Read', 'ReadWrite, Delete')
        try { return (New-Object IO.StreamReader($fs, $Utf8)).ReadToEnd() } finally { $fs.Dispose() }
    } catch {
        if (-not [IO.Directory]::Exists($lockPath)) { return $null }
        if (-not [IO.File]::Exists($ownerPath)) { return $NoOwner }
        return ''
    }
}
function Get-Field([string]$text, [string]$name) {
    if ($text -match "(?m)^$name=(.*?)\s*$") { return $Matches[1] }
    return $null
}
function First-Line([string]$text) { return ($text -split "`r?`n")[0] }
function Fmt([double]$min) { return $min.ToString('0.0', [Globalization.CultureInfo]::InvariantCulture) }

function Write-StaleLog([string]$text) {
    $line = "{0} {1} pid {2} ({3}): {4}" -f [DateTime]::UtcNow.ToString($IsoFmt), $env:COMPUTERNAME, $PID, $Who, $text
    try { [IO.File]::AppendAllText($StaleLog, $line + "`r`n", $Utf8) } catch { Say "could not write stale.log: $($_.Exception.Message)" }
}

# Remove the abandoned lock $lockPath if owner.txt is still exactly $expected. true — removed.
function Remove-Stale([string]$lockPath, [string]$expected, [string]$why) {
    $name = Split-Path -Leaf $lockPath
    $reapPath = $lockPath + '.reap'
    $r = New-Dir $reapPath
    if ($r -ne 'ok') {
        if ($r -eq 'busy') {
            # the helper lock lives for milliseconds; older than 5 min — left over from a killed process
            try {
                $age = ([DateTime]::UtcNow - [IO.Directory]::GetLastWriteTimeUtc($reapPath)).TotalMinutes
                if ($age -ge 5) { Remove-Item -LiteralPath $reapPath -Recurse -Force; Write-StaleLog "removed abandoned $name.reap" }
            } catch { }
        }
        return $false
    }
    try {
        if ((Read-Owner $lockPath) -cne $expected) { return $false }
        Remove-Item -LiteralPath $lockPath -Recurse -Force
        Write-StaleLog "removed abandoned $name — owner: '$(First-Line $expected)'; $why"
        Say "removed abandoned lock $name ($(First-Line $expected); $why)"
        return $true
    } catch {
        if (-not $script:removeSayAt.ContainsKey($name) -or $sw.Elapsed.TotalSeconds - $script:removeSayAt[$name] -ge $PollSec) {
            $script:removeSayAt[$name] = $sw.Elapsed.TotalSeconds
            Say "could not remove abandoned lock $($name): $($_.Exception.Message)"
        }
        return $false
    } finally {
        Remove-Item -LiteralPath $reapPath -Recurse -Force -ErrorAction SilentlyContinue
    }
}

# --- 1. take the lock (any free slot; all busy — wait and watch for an abandoned one)
$sw = [Diagnostics.Stopwatch]::StartNew()
$seen = @{}; $seenAt = @{}
$script:removeSayAt = @{}      # when the failure to remove an abandoned lock was last reported (once per PollSec, not at every check)
$confirmSec = 2 * $BeatSec + 15
$LockName = $null
$lastSay = -1e9
$pollStep = [Math]::Max(0.5, [Math]::Min([Math]::Min($PollSec, $CheckSec), 3600))      # the lock is checked often (a freed one is taken in seconds); the message goes once per PollSec
while (-not $LockName) {
    $busy = @(); $retry = $false; $lines = @()
    foreach ($n in $SlotNames) {
        $p = Join-Path $opt.LockDir $n
        $r = New-Dir $p
        if ($r -eq 'ok') { $LockName = $n; break }
        if ($r -ne 'busy') { $lines += "$($n): cannot create ($r)"; continue }
        $busy += $n
    }
    if ($LockName) { break }
    foreach ($n in $busy) {
        $p = Join-Path $opt.LockDir $n
        $content = Read-Owner $p
        if ($null -eq $content) { $retry = $true; break }   # freed between attempts
        if ($content -eq '') { $lines += "$($n): owner.txt could not be read"; continue }
        $now = $sw.Elapsed.TotalSeconds
        if ($content -cne $seen[$n]) { $seen[$n] = $content; $seenAt[$n] = $now }
        $unchanged = ($now - $seenAt[$n]) / 60
        $beat = Get-Field $content 'beat'
        $age = $null
        if ($beat) {
            $threshold = $StaleMin
            try {
                $t = [DateTime]::ParseExact($beat, $IsoFmt, [Globalization.CultureInfo]::InvariantCulture,
                    [Globalization.DateTimeStyles]'AssumeUniversal, AdjustToUniversal')
                $age = ([DateTime]::UtcNow - $t).TotalMinutes
            } catch { }
            $state = "beat $(if ($null -ne $age) { Fmt $age } else { '?' }) min ago"
        } else {
            # old-style lock: age by the write time of owner.txt (or the directory), threshold — 3 h
            $threshold = $LegacyStaleMin
            $op = Join-Path $p 'owner.txt'
            try {
                if ([IO.File]::Exists($op)) { $t = [IO.File]::GetLastWriteTimeUtc($op) }
                else { $t = [IO.Directory]::GetLastWriteTimeUtc($p) }
                $age = ([DateTime]::UtcNow - $t).TotalMinutes
            } catch { }
            $state = "old-style, taken $(if ($null -ne $age) { Fmt $age } else { '?' }) min ago"
        }
        $confirm = [Math]::Min($threshold, $confirmSec / 60)
        $stale = ($unchanged -ge $threshold) -or ($null -ne $age -and $age -ge $threshold -and $unchanged -ge $confirm)
        if ($stale) {
            $why = "unchanged for $(Fmt $unchanged) min, $state, threshold $(Fmt $threshold) min"
            if (Remove-Stale $p $content $why) { $retry = $true; break }
        }
        $where = ''
        if (Get-Field $content 'host') { $where = " [$(Get-Field $content 'host') pid $(Get-Field $content 'pid')]" }
        $slot = if ($Slots -gt 1) { "$($n): " } else { '' }
        $lines += "$slot$(First-Line $content)$where; $state, unchanged for $(Fmt $unchanged) min"
    }
    if ($retry) { Start-Sleep -Milliseconds 500; continue }
    $all = if ($Slots -gt 1) { " (all slots, $Slots)" } else { '' }
    $what = if ($busy.Count) { "busy$all" } else { 'cannot take the lock' }
    if ($sw.Elapsed.TotalSeconds - $lastSay -ge $PollSec) {
        $lastSay = $sw.Elapsed.TotalSeconds
        Say "$($what): $($lines -join ' | ') — waiting (message every $PollSec s, the lock is checked every $(Fmt $pollStep) s)"
    }
    Start-Sleep -Milliseconds ([int]($pollStep * 1000))
}
$LockPath = Join-Path $opt.LockDir $LockName
$OwnerPath = Join-Path $LockPath 'owner.txt'

# --- 2. owner.txt and the heartbeat
$token = [guid]::NewGuid().ToString('N')
$start = Get-Date
$cmdText = ($cmd | ForEach-Object { $s = [string]$_; if ($s -match '\s') { '"' + $s + '"' } else { $s } }) -join ' '
$head = "{0} {1:yyyy-MM-dd HH:mm:ss}`r`nwho={0}`r`nhost={2}`r`npid={3}`r`ntoken={4}`r`nstarted={5}`r`ncmd={6}`r`n" -f `
    $Who, $start, $env:COMPUTERNAME, $PID, $token, $start.ToUniversalTime().ToString($IsoFmt), $cmdText
try {
    [IO.File]::WriteAllText($OwnerPath, $head + "beat=$($start.ToUniversalTime().ToString($IsoFmt))`r`nbeats=0`r`n", $Utf8)
} catch {
    Say "could not write owner.txt: $($_.Exception.Message)"
    Remove-Item -LiteralPath $LockPath -Recurse -Force -ErrorAction SilentlyContinue
    exit 2
}
Say "lock $LockName taken ($Who) — running: $cmdText"

$beatScript = {
    param($ownerPath, $token, $head, $beatSec, $stopEvt, $state, $isoFmt)
    $enc = New-Object Text.UTF8Encoding $false
    $n = 0
    while (-not $stopEvt.WaitOne([TimeSpan]::FromSeconds($beatSec))) {
        $n++
        try {
            $cur = [IO.File]::ReadAllText($ownerPath)
            if ($cur -notmatch ('(?m)^token=' + [regex]::Escape($token) + '\s*$')) { $state.Lost = 'a foreign token in owner.txt'; break }
            [IO.File]::WriteAllText($ownerPath, $head + "beat=$([DateTime]::UtcNow.ToString($isoFmt))`r`nbeats=$n`r`n", $enc)
            $state.Beats = $n
        } catch [IO.FileNotFoundException], [IO.DirectoryNotFoundException] {
            $state.Lost = 'lock directory removed'; break
        } catch {
            $state.Err = $_.Exception.Message   # transient error (SMB) — retry on the next step
        }
    }
}
$stopEvt = New-Object Threading.ManualResetEvent $false
$beatState = [hashtable]::Synchronized(@{ Lost = $null; Beats = 0; Err = $null; TimedOut = $false })
$ps = [powershell]::Create()
[void]$ps.AddScript($beatScript.ToString()).AddArgument($OwnerPath).AddArgument($token).AddArgument($head).
    AddArgument($BeatSec).AddArgument($stopEvt).AddArgument($beatState).AddArgument($IsoFmt)
$beatHandle = $ps.BeginInvoke()

# --- 3. the command; the lock is released in finally (error, Ctrl+C)
if ($FileMode) {
    # the wrapper is in a job with KILL_ON_JOB_CLOSE: the command and its descendants inherit the job and end with the wrapper
    $je = [TestsLockNative.Job]::KillOnClose()
    if ($je -ne 0) { Say "Job Object not enabled (Win32 error $je) — a killed wrapper will leave the command running" }
    # python from WindowsApps is the Python Manager package alias: Windows puts the packaged process into its own job,
    # and ours won't terminate it. The real interpreter's folder goes first in PATH (for the command only:
    # the -File process is ours), so both "python x.py" and "cmd /c python ..." bypass the alias.
    if ($je -eq 0 -and $cmdText -match 'python') {
        $eap = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
        try {
            $py = Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($py -and $py.Source -match '\\WindowsApps\\') {
                $real = ($null | & $py.Source -c 'import sys; print(sys.executable)' 2>$null | Select-Object -First 1)
                if ($real -and (Test-Path -LiteralPath $real) -and $real -notmatch '\\WindowsApps\\') {
                    $env:PATH = (Split-Path -Parent $real) + ';' + $env:PATH
                    Say "python is a WindowsApps alias; using $real for the Job Object"
                } else {
                    Say "python is a WindowsApps alias and the real interpreter was not found — the Job Object won't cover python"
                }
            }
        } catch {
            Say "python check failed ($($_.Exception.Message)) — the Job Object may not cover python"
        } finally { $ErrorActionPreference = $eap }
    }
}
# time-limit watchdog: when -MaxMin runs out it terminates the job's processes (except the wrapper); the command returns, the code below becomes 124
$wd = $null
$wdHandle = $null
if ($MaxMin -gt 0) {
    if ($FileMode -and $je -eq 0) {
        $wdScript = {
            param($stopEvt, $sec, $state, $self)
            if (-not $stopEvt.WaitOne([TimeSpan]::FromSeconds($sec))) {
                $state.TimedOut = $true
                try { [void][TestsLockNative.Job]::KillOthers($self) } catch { }
            }
        }
        $wd = [powershell]::Create()
        [void]$wd.AddScript($wdScript.ToString()).AddArgument($stopEvt).AddArgument([double]($MaxMin * 60)).AddArgument($beatState).AddArgument($PID)
        $wdHandle = $wd.BeginInvoke()
        Say "time limit: $(Fmt $MaxMin) min"
    } else {
        Say "-MaxMin is not enforced: the Job Object is not enabled"
    }
}
$code = 1
$finished = $false
try {
    $exe = $cmd[0]
    $rest = @()
    if ($cmd.Count -gt 1) { $rest = @($cmd[1..($cmd.Count - 1)]) }
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = 0
    & $exe @rest
    $ok = $?
    $code = $global:LASTEXITCODE
    if ($null -eq $code) { $code = 0 }
    if (-not $ok -and $code -eq 0) { $code = 1 }
    $finished = $true
} catch [Management.Automation.CommandNotFoundException] {
    Say "command not found: $exe"
    $code = 127
    $finished = $true
} catch {
    Say "launch error: $($_.Exception.Message)"
    $code = 1
    $finished = $true
} finally {
    if (-not $finished) {
        # Ctrl+C: PowerShell stops the script after finally, the exit below won't run
        $code = 130
        $global:LASTEXITCODE = 130
        Say 'interrupted (Ctrl+C)'
    }
    [void]$stopEvt.Set()
    [void]$beatHandle.AsyncWaitHandle.WaitOne(15000)
    $ps.Dispose()
    if ($wd) { [void]$wdHandle.AsyncWaitHandle.WaitOne(5000); $wd.Dispose() }
    if ($FileMode) {
        # the command's descendants (servers on ports, files in TEMP) — terminate before releasing the lock, not after the wrapper exits
        try {
            $kn = [TestsLockNative.Job]::KillOthers($PID)
            if ($kn -gt 0) { Say "terminated the command's remaining processes: $kn" }
        } catch { }
    }
    # the final code is decided here, once: the "released" line below and the exit at the end both use it (75 — the lock was lost — is added after, if the code is 0)
    if ($finished -and $beatState.TimedOut) { $code = 124 }
    $cur = Read-Owner $LockPath
    if ($cur -and $cur -match ('(?m)^token=' + [regex]::Escape($token) + '\s*$')) {
        $removed = $false
        for ($k = 0; $k -lt 10 -and -not $removed; $k++) {
            try { Remove-Item -LiteralPath $LockPath -Recurse -Force -ErrorAction Stop; $removed = $true }
            catch { Start-Sleep -Milliseconds 300 }
        }
        if ($removed) { Say "lock $LockName released, code $code" }
        else { Say "did NOT release lock $LockPath — it will be removed automatically after $StaleMin min" }
    } else {
        Say "lock $LockName is no longer ours — leaving it"
        if (-not $beatState.Lost) { $beatState.Lost = 'the lock changed owner' }
    }
    if (-not $finished) {
        # after Ctrl+C powershell -File would return 0; the process exists only for this script — exit with 130
        if ($FileMode) { [Environment]::Exit(130) }
    }
}
# the time limit ran out before the command ended (the code 124 is already set above, before the lock was released; a race within milliseconds if they coincide is acceptable)
if ($beatState.TimedOut) {
    Say "time limit $(Fmt $MaxMin) min exceeded — the command was stopped; run in parts or raise -MaxMin"
}
if ($beatState.Lost) {
    Say "WARNING: the lock was taken away mid-run ($($beatState.Lost)) — the run may have overlapped with another, re-run"
    if ($code -eq 0) { $code = 75 }
}
exit $code

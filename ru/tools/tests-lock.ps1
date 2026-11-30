#Requires -Version 5.1
<#
tests-lock.ps1 — замок на тесты с отметкой жизни (Prorab): одна папка замков на все сессии и агентов машины.

КАК ПОЛЬЗОВАТЬСЯ
  Прогон оборачивается целиком: замок берётся перед командой и снимается после неё —
  и при ошибке, и при Ctrl+C. Код возврата — как у команды. Всё после "--" — команда.

    PowerShell:  powershell -NoProfile -ExecutionPolicy Bypass -File "<рабочая папка>\tools\tests-lock.ps1" -Who "cc fix/foo" -- python tests\suite.py
                 (голый "& ...\tests-lock.ps1" работает, только если политика выполнения разрешает сценарии; на чистой Windows она Restricted)
    Git Bash:    powershell -NoProfile -ExecutionPolicy Bypass -File "<рабочая папка>/tools/tests-lock.ps1" -Who "cc fix/foo" -- python tests/suite.py
    Несколько сьютов под одним замком:  PowerShell -- cmd /c "python a.py && python b.py";  Git Bash -- cmd //c "…"   (два слеша!)

  Занято — ждёт (проверяет замок каждые -CheckSec, по умолчанию 3 с) и раз в минуту пишет в stderr, кем занято. Свои тесты в это время не запускать.
  Брошенный замок (owner.txt не менялся 10 мин) снимает сам, строка — в <LockDir>\stale.log.
  Замок старого вида (взят вручную, без строки beat=) брошен только через 3 ч, как раньше.
  Вручную замок, взятый обёрткой, не снимать: обёртка снимает только свой (по token в owner.txt).

  Слоты (только если сьюты изолированы: у прогона свой TEMP/APPDATA, порты — 0): -Slots 3 — до трёх прогонов одновременно. Слот 1 — прежний
  <Lock>.lock, слоты 2..N — <Lock>-2.lock, <Lock>-3.lock; берётся любой свободный, сначала старшие —
  tests.lock остаётся вызовам без -Slots. -Slots 1 (по умолчанию) — ровно как раньше, один tests.lock.
  -Slots больше 1 — только для веток, где изоляция сьютов уже есть.
  -Slots 1 исключает только другие вызовы -Slots 1 (общий tests.lock); прогоны -Slots 3 в tests-2/3
  идут параллельно с ним — так и задумано: изолированные сьюты не делят ресурсов с неизолированными.

  Job Object (в режиме -File: путь скрипта сразу после -File): команда и все её потомки — в задании
  Windows. Команда закончилась — оставшиеся потомки завершаются до снятия замка; обёртку убили
  (taskkill /F, тайм-аут инструмента) — задание закрывается, Windows завершает команду. Через "&"
  задания нет: процесс PowerShell общий с вызывающим. Завершаются и общие демоны, если их запустила
  команда (VBCSCompiler, узлы MSBuild, Gradle) — для обычных сьютов не актуально. python из WindowsApps
  (псевдоним Python Manager) из задания выходит — обёртка ставит каталог настоящего интерпретатора первым
  в PATH команды; py и python3 так не накрываются — запускать сьюты через python.

  Параметры (имя полностью, до "--"):
    -Who "<агент> <ветка>"   обязательно          -Lock tests                 (по умолчанию tests; один замок на всех)
    -Slots 1                 сколько прогонов сразу (1..9)
    -StaleMin 10             порог брошенного, мин -LegacyStaleMin 180         для замка старого вида
    -BeatSec 60              обновление owner.txt  -PollSec 60                 период сообщения «занято»
    -CheckSec 3              как часто ожидающий проверяет замок, с (0.5 и больше; раньше это задавал -PollSec: на медленной сетевой папке увеличьте, -CheckSec 60 — прежнее поведение)
    -MaxMin 0                лимит времени прогона, мин (от 0.02 до 35000); 0 (и 0.0) — без лимита; только в режиме -File
    -LockDir <папка>         по умолчанию $env:PRORAB_LOCKDIR или <папка скрипта>\..\agents\locks
  Коды: код команды; 2 — ошибка параметров или папки замков; 127 — команда не найдена; 130 — Ctrl+C;
        124 — лимит времени (-MaxMin) исчерпан, команда остановлена (он главнее кода самой команды, в том числе 127; тот же код у GNU timeout: различайте по сообщению в stderr);
        75 — замок отняли посреди прогона (команда прошла, но прогон мог пересечься — перепрогнать).
        Заметка: при голом "powershell -Command ..." сам PowerShell превращает любой ненулевой код выхода скрипта в 1 — запускайте с -File.
        Вывод в канал — UTF-8: в cmd не пропускайте его через more (на экране выйдут кракозябры), смотрите в консоли напрямую или откройте файл как UTF-8.

КАК УСТРОЕНО
  - Замок — каталог <Lock>.lock через CreateDirectoryW: атомарно и по SMB (у New-Item есть гонка «проверил — создал»).
  - owner.txt: 1-я строка «кто ветка время» (как раньше), дальше who/host/pid/token/started/cmd и beat (UTC) — раз в BeatSec.
  - Брошенность решает ждущий по СВОИМ часам: содержимое owner.txt не менялось StaleMin минут. Время файлов на NAS
    и разница часов ВМ не важны. Если beat в файле старше порога, хватает 2*BeatSec+15 с без изменений
    (ждущий пришёл к давно брошенному замку). Неверные часы могут только задержать снятие, но не снять живой замок.
  - Брошенный снимается под вспомогательным <Lock>.lock.reap с повторной сверкой owner.txt — два ждущих не снимут свежий замок друг друга.
  - Убитый процесс (taskkill /F, закрытое окно) замок не снимает — его снимет следующий ждущий по порогу.
    Команду убитой обёртки (режим -File) завершает Job Object с KILL_ON_JOB_CLOSE.
  - Слоты — те же замки, по одному каталогу на слот; брошенный слот снимается по тем же правилам.
  - -MaxMin: по истечении лимита сторож останавливает команду (завершает процессы задания), код 124. Без лимита зависший прогон
    держит замок для всех: пока жива обёртка, отметка жизни продолжается. Нужен Job Object, поэтому только в режиме -File.
    Останавливаются только процессы задания: вышедший из него (breakaway, псевдоним python из WindowsApps) оставит обёртку ждать, а замок — занятым.
#>

$ErrorActionPreference = 'Stop'

# --- вывод сообщений: в stderr; в трубу/файл — UTF-8 (Git Bash, агенты), в консоль — через Write-Host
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

# --- разбор аргументов (вручную: чтобы "-L", "-m" и т. п. команды не съел разбор PowerShell)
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
        if (-not $key) { Say "неизвестный параметр $a (команда — после --)"; exit 2 }
        if ($i + 1 -ge $args.Count) { Say "нет значения у $a"; exit 2 }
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
        Say "-$name должно быть положительным конечным числом, а не '$s'"; exit 2
    }
    return $v
}
$Who = $opt.Who.Trim()
$StaleMin = ToNum $opt.StaleMin 'StaleMin'
$LegacyStaleMin = ToNum $opt.LegacyStaleMin 'LegacyStaleMin'
$BeatSec = ToNum $opt.BeatSec 'BeatSec'
$PollSec = ToNum $opt.PollSec 'PollSec'
$CheckSec = ToNum $opt.CheckSec 'CheckSec'
if ($CheckSec -lt 0.5) { Say "-CheckSec должно быть не меньше 0.5, а не '$($opt.CheckSec)'"; exit 2 }
# -MaxMin: 0 (и 0.0, 00) — без лимита; иначе число от 0.02 (около секунды: меньше — команда остановится, ничего не успев) до 35000 мин (сторож ждёт в int32-миллисекундах)
$mm = 0.0
if (-not [double]::TryParse($opt.MaxMin.Trim().Replace(',', '.'), [Globalization.NumberStyles]::Float,
        [Globalization.CultureInfo]::InvariantCulture, [ref]$mm) -or [double]::IsNaN($mm) -or $mm -lt 0 -or ($mm -gt 0 -and $mm -lt 0.02) -or $mm -gt 35000) {
    Say "-MaxMin должно быть 0 (без лимита) или числом от 0.02 до 35000, а не '$($opt.MaxMin)'"; exit 2
}
$MaxMin = $mm
if (-not $Who) { Say 'нужен -Who "<агент> <ветка>"'; exit 2 }
if ($cmd.Count -eq 0) { Say 'нет команды (после --)'; exit 2 }
# Git Bash (MSYS) превращает /c в путь C:/ — cmd без /c стартует пустым и выходит с кодом 0:
# ложно-зелёный прогон (встречался на практике). Ловим до замка.
if ($cmd.Count -ge 2 -and [IO.Path]::GetFileNameWithoutExtension([string]$cmd[0]) -ieq 'cmd' -and [string]$cmd[1] -match '^[A-Za-z]:[\\/]?$') {
    Say "команда «cmd $($cmd[1])…» — похоже, Git Bash превратил /c в путь; в Git Bash пишите cmd //c `"…`" (или MSYS_NO_PATHCONV=1)"; exit 2
}
if ($opt.Lock -notmatch '^[A-Za-z0-9._-]+$') { Say "плохое имя замка '$($opt.Lock)'"; exit 2 }
if ($opt.Slots -notmatch '^[1-9]$') { Say "-Slots — целое от 1 до 9, а не '$($opt.Slots)'"; exit 2 }
$Slots = [int]$opt.Slots
# -Slots >1 — только для изолированных сьютов. Проект может добавить сюда свою проверку
# (например, наличие функции изоляции в тестовом окружении) и отказывать с кодом 2.
if (-not (Test-Path -LiteralPath $opt.LockDir -PathType Container)) {
    # не создаём: на другой машине это значило бы локальный замок вместо общего
    Say "папка замков недоступна: $($opt.LockDir)"; exit 2
}

# режим -File: процесс запущен только ради этого скрипта (тогда — Job Object и exit 130 после Ctrl+C).
# Строго: путь скрипта сразу после -File/-f, без -NoExit — иначе это интерактивная сессия, её не трогаем.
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

# -MaxMin нужен Job Object, а он есть только в режиме -File: иначе отказ до взятия замка
if ($MaxMin -gt 0 -and -not $FileMode) {
    Say '-MaxMin работает только в режиме -File (powershell -File <скрипт> ...): без него нет задания, которым можно остановить команду'; exit 2
}

# слоты: 1 — <Lock>.lock (как раньше), k — <Lock>-k.lock; порядок попыток — со старшего
$SlotNames = @(for ($k = $Slots; $k -ge 1; $k--) { if ($k -eq 1) { $opt.Lock + '.lock' } else { "$($opt.Lock)-$k.lock" } })
$StaleLog = Join-Path $opt.LockDir 'stale.log'
$Utf8 = New-Object Text.UTF8Encoding $false
$IsoFmt = "yyyy-MM-dd'T'HH:mm:ss.fff'Z'"

if (-not ('TestsLockNative.Kernel32' -as [type])) {
    Add-Type -Namespace TestsLockNative -Name Kernel32 -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("kernel32.dll", CharSet = System.Runtime.InteropServices.CharSet.Unicode, SetLastError = true)]
private static extern bool CreateDirectoryW(string lpPathName, System.IntPtr lpSecurityAttributes);
// 0 — создан; 183/80 — уже есть; иное — код ошибки Win32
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
// дескриптор не закрываем: он закроется вместе с процессом обёртки — тогда KILL_ON_JOB_CLOSE
private static IntPtr held = IntPtr.Zero;
// 0 — процесс обёртки (и всё, что он запустит дальше) в задании с KILL_ON_JOB_CLOSE; иначе код Win32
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
// Команда закончилась: завершить оставшиеся процессы задания (кроме самой обёртки) и дождаться их —
// до снятия замка, чтобы следующий прогон не застал чужих потомков. Возвращает, сколько завершено.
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
    return "ошибка Win32 $e"
}

# $null — замка нет; '' — не прочитался (повторить позже); иначе содержимое owner.txt
$NoOwner = '<нет owner.txt>'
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
    try { [IO.File]::AppendAllText($StaleLog, $line + "`r`n", $Utf8) } catch { Say "не записал stale.log: $($_.Exception.Message)" }
}

# Снять брошенный замок $lockPath, если owner.txt всё ещё ровно $expected. true — снят.
function Remove-Stale([string]$lockPath, [string]$expected, [string]$why) {
    $name = Split-Path -Leaf $lockPath
    $reapPath = $lockPath + '.reap'
    $r = New-Dir $reapPath
    if ($r -ne 'ok') {
        if ($r -eq 'busy') {
            # вспомогательный замок живёт миллисекунды; старше 5 мин — остался от убитого процесса
            try {
                $age = ([DateTime]::UtcNow - [IO.Directory]::GetLastWriteTimeUtc($reapPath)).TotalMinutes
                if ($age -ge 5) { Remove-Item -LiteralPath $reapPath -Recurse -Force; Write-StaleLog "снят брошенный $name.reap" }
            } catch { }
        }
        return $false
    }
    try {
        if ((Read-Owner $lockPath) -cne $expected) { return $false }
        Remove-Item -LiteralPath $lockPath -Recurse -Force
        Write-StaleLog "снят брошенный $name — владелец: '$(First-Line $expected)'; $why"
        Say "снял брошенный замок $name ($(First-Line $expected); $why)"
        return $true
    } catch {
        if (-not $script:removeSayAt.ContainsKey($name) -or $sw.Elapsed.TotalSeconds - $script:removeSayAt[$name] -ge $PollSec) {
            $script:removeSayAt[$name] = $sw.Elapsed.TotalSeconds
            Say "не смог снять брошенный замок $($name): $($_.Exception.Message)"
        }
        return $false
    } finally {
        Remove-Item -LiteralPath $reapPath -Recurse -Force -ErrorAction SilentlyContinue
    }
}

# --- 1. взять замок (любой свободный слот; все заняты — ждать и следить, не брошен ли какой)
$sw = [Diagnostics.Stopwatch]::StartNew()
$seen = @{}; $seenAt = @{}
$script:removeSayAt = @{}      # когда в последний раз сообщили, что брошенный замок снять не удалось (раз в PollSec, а не при каждой проверке)
$confirmSec = 2 * $BeatSec + 15
$LockName = $null
$lastSay = -1e9
$pollStep = [Math]::Max(0.5, [Math]::Min([Math]::Min($PollSec, $CheckSec), 3600))      # замок проверяется часто (освободившийся берётся за секунды); сообщение — раз в PollSec
while (-not $LockName) {
    $busy = @(); $retry = $false; $lines = @()
    foreach ($n in $SlotNames) {
        $p = Join-Path $opt.LockDir $n
        $r = New-Dir $p
        if ($r -eq 'ok') { $LockName = $n; break }
        if ($r -ne 'busy') { $lines += "$($n): не могу создать ($r)"; continue }
        $busy += $n
    }
    if ($LockName) { break }
    foreach ($n in $busy) {
        $p = Join-Path $opt.LockDir $n
        $content = Read-Owner $p
        if ($null -eq $content) { $retry = $true; break }   # освободился между попытками
        if ($content -eq '') { $lines += "$($n): owner.txt не прочитался"; continue }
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
            $state = "отметка $(if ($null -ne $age) { Fmt $age } else { '?' }) мин назад"
        } else {
            # замок старого вида: возраст — по времени записи owner.txt (или каталога), порог — 3 ч
            $threshold = $LegacyStaleMin
            $op = Join-Path $p 'owner.txt'
            try {
                if ([IO.File]::Exists($op)) { $t = [IO.File]::GetLastWriteTimeUtc($op) }
                else { $t = [IO.Directory]::GetLastWriteTimeUtc($p) }
                $age = ([DateTime]::UtcNow - $t).TotalMinutes
            } catch { }
            $state = "старого вида, взят $(if ($null -ne $age) { Fmt $age } else { '?' }) мин назад"
        }
        $confirm = [Math]::Min($threshold, $confirmSec / 60)
        $stale = ($unchanged -ge $threshold) -or ($null -ne $age -and $age -ge $threshold -and $unchanged -ge $confirm)
        if ($stale) {
            $why = "без изменений $(Fmt $unchanged) мин, $state, порог $(Fmt $threshold) мин"
            if (Remove-Stale $p $content $why) { $retry = $true; break }
        }
        $where = ''
        if (Get-Field $content 'host') { $where = " [$(Get-Field $content 'host') pid $(Get-Field $content 'pid')]" }
        $slot = if ($Slots -gt 1) { "$($n): " } else { '' }
        $lines += "$slot$(First-Line $content)$where; $state, без изменений $(Fmt $unchanged) мин"
    }
    if ($retry) { Start-Sleep -Milliseconds 500; continue }
    $all = if ($Slots -gt 1) { " (все слоты, $Slots)" } else { '' }
    $what = if ($busy.Count) { "занято$all" } else { 'не могу взять замок' }
    if ($sw.Elapsed.TotalSeconds - $lastSay -ge $PollSec) {
        $lastSay = $sw.Elapsed.TotalSeconds
        Say "$($what): $($lines -join ' | ') — жду (сообщение раз в $PollSec с, замок проверяется раз в $(Fmt $pollStep) с)"
    }
    Start-Sleep -Milliseconds ([int]($pollStep * 1000))
}
$LockPath = Join-Path $opt.LockDir $LockName
$OwnerPath = Join-Path $LockPath 'owner.txt'

# --- 2. owner.txt и отметка жизни
$token = [guid]::NewGuid().ToString('N')
$start = Get-Date
$cmdText = ($cmd | ForEach-Object { $s = [string]$_; if ($s -match '\s') { '"' + $s + '"' } else { $s } }) -join ' '
$head = "{0} {1:yyyy-MM-dd HH:mm:ss}`r`nwho={0}`r`nhost={2}`r`npid={3}`r`ntoken={4}`r`nstarted={5}`r`ncmd={6}`r`n" -f `
    $Who, $start, $env:COMPUTERNAME, $PID, $token, $start.ToUniversalTime().ToString($IsoFmt), $cmdText
try {
    [IO.File]::WriteAllText($OwnerPath, $head + "beat=$($start.ToUniversalTime().ToString($IsoFmt))`r`nbeats=0`r`n", $Utf8)
} catch {
    Say "не записал owner.txt: $($_.Exception.Message)"
    Remove-Item -LiteralPath $LockPath -Recurse -Force -ErrorAction SilentlyContinue
    exit 2
}
Say "замок $LockName взят ($Who) — запускаю: $cmdText"

$beatScript = {
    param($ownerPath, $token, $head, $beatSec, $stopEvt, $state, $isoFmt)
    $enc = New-Object Text.UTF8Encoding $false
    $n = 0
    while (-not $stopEvt.WaitOne([TimeSpan]::FromSeconds($beatSec))) {
        $n++
        try {
            $cur = [IO.File]::ReadAllText($ownerPath)
            if ($cur -notmatch ('(?m)^token=' + [regex]::Escape($token) + '\s*$')) { $state.Lost = 'в owner.txt чужой token'; break }
            [IO.File]::WriteAllText($ownerPath, $head + "beat=$([DateTime]::UtcNow.ToString($isoFmt))`r`nbeats=$n`r`n", $enc)
            $state.Beats = $n
        } catch [IO.FileNotFoundException], [IO.DirectoryNotFoundException] {
            $state.Lost = 'каталог замка удалён'; break
        } catch {
            $state.Err = $_.Exception.Message   # временная ошибка (SMB) — повтор на следующем шаге
        }
    }
}
$stopEvt = New-Object Threading.ManualResetEvent $false
$beatState = [hashtable]::Synchronized(@{ Lost = $null; Beats = 0; Err = $null; TimedOut = $false })
$ps = [powershell]::Create()
[void]$ps.AddScript($beatScript.ToString()).AddArgument($OwnerPath).AddArgument($token).AddArgument($head).
    AddArgument($BeatSec).AddArgument($stopEvt).AddArgument($beatState).AddArgument($IsoFmt)
$beatHandle = $ps.BeginInvoke()

# --- 3. команда; замок снимается в finally (ошибка, Ctrl+C)
if ($FileMode) {
    # обёртка в задании с KILL_ON_JOB_CLOSE: команда и её потомки наследуют задание и завершатся вместе с обёрткой
    $je = [TestsLockNative.Job]::KillOnClose()
    if ($je -ne 0) { Say "Job Object не включён (ошибка Win32 $je) — убитая обёртка оставит команду работать" }
    # python из WindowsApps — псевдоним пакета Python Manager: пакетный процесс Windows сажает в своё задание,
    # и наше его не завершит. Каталог настоящего интерпретатора — первым в PATH (только для команды:
    # процесс -File свой), тогда и "python x.py", и "cmd /c python ..." идут мимо псевдонима.
    if ($je -eq 0 -and $cmdText -match 'python') {
        $eap = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
        try {
            $py = Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($py -and $py.Source -match '\\WindowsApps\\') {
                $real = ($null | & $py.Source -c 'import sys; print(sys.executable)' 2>$null | Select-Object -First 1)
                if ($real -and (Test-Path -LiteralPath $real) -and $real -notmatch '\\WindowsApps\\') {
                    $env:PATH = (Split-Path -Parent $real) + ';' + $env:PATH
                    Say "python — псевдоним WindowsApps; для Job Object беру $real"
                } else {
                    Say "python — псевдоним WindowsApps, настоящий интерпретатор не нашёл — Job Object python не накроет"
                }
            }
        } catch {
            Say "проверка python не удалась ($($_.Exception.Message)) — Job Object python может не накрыть"
        } finally { $ErrorActionPreference = $eap }
    }
}
# сторож лимита времени: по истечении -MaxMin завершает процессы задания (кроме обёртки); команда возвращается, код ниже станет 124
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
        Say "лимит времени: $(Fmt $MaxMin) мин"
    } else {
        Say "-MaxMin не действует: Job Object не включён"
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
    Say "команда не найдена: $exe"
    $code = 127
    $finished = $true
} catch {
    Say "ошибка запуска: $($_.Exception.Message)"
    $code = 1
    $finished = $true
} finally {
    if (-not $finished) {
        # Ctrl+C: PowerShell остановит скрипт после finally, exit ниже не выполнится
        $code = 130
        $global:LASTEXITCODE = 130
        Say 'прервано (Ctrl+C)'
    }
    [void]$stopEvt.Set()
    [void]$beatHandle.AsyncWaitHandle.WaitOne(15000)
    $ps.Dispose()
    if ($wd) { [void]$wdHandle.AsyncWaitHandle.WaitOne(5000); $wd.Dispose() }
    if ($FileMode) {
        # потомки команды (серверы на портах, файлы в TEMP) — завершить до снятия замка, а не после выхода обёртки
        try {
            $kn = [TestsLockNative.Job]::KillOthers($PID)
            if ($kn -gt 0) { Say "завершил оставшиеся процессы команды: $kn" }
        } catch { }
    }
    # итоговый код решается здесь, один раз: строка «снят» ниже и выход в конце берут его (75 — замок отняли — добавляется после, если код 0)
    if ($finished -and $beatState.TimedOut) { $code = 124 }
    $cur = Read-Owner $LockPath
    if ($cur -and $cur -match ('(?m)^token=' + [regex]::Escape($token) + '\s*$')) {
        $removed = $false
        for ($k = 0; $k -lt 10 -and -not $removed; $k++) {
            try { Remove-Item -LiteralPath $LockPath -Recurse -Force -ErrorAction Stop; $removed = $true }
            catch { Start-Sleep -Milliseconds 300 }
        }
        if ($removed) { Say "замок $LockName снят, код $code" }
        else { Say "НЕ снял замок $LockPath — он снимется сам через $StaleMin мин" }
    } else {
        Say "замок $LockName уже не наш — не трогаю"
        if (-not $beatState.Lost) { $beatState.Lost = 'замок сменил владельца' }
    }
    if (-not $finished) {
        # после Ctrl+C powershell -File вернул бы 0; процесс запущен только ради этого скрипта — выходим с 130
        if ($FileMode) { [Environment]::Exit(130) }
    }
}
# лимит времени вышел раньше, чем команда закончилась (код 124 уже задан выше, до снятия замка; гонка в пределах миллисекунд при совпадении — допустима)
if ($beatState.TimedOut) {
    Say "лимит времени $(Fmt $MaxMin) мин исчерпан — команда остановлена; запускайте частями или поднимите -MaxMin"
}
if ($beatState.Lost) {
    Say "ВНИМАНИЕ: замок отняли посреди прогона ($($beatState.Lost)) — прогон мог пересечься с чужим, перепрогнать"
    if ($code -eq 0) { $code = 75 }
}
exit $code

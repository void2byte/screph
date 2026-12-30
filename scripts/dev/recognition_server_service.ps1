<#
.SYNOPSIS
Run Screph's LAN recognition server (ADR-044) as a per-user background task, without the Screph window.

.DESCRIPTION
The server process (python -m automation_runtime.recognition_lan_server) runs from an exported
release of the repository, not from a working checkout, so edits and branch switches in a checkout
never change a running server. A Windows scheduled task starts it at logon and the task body
restarts it after a crash. Its data directory (settings, private revision snapshots) is its own;
read-only resources (OCR models, runtime dependencies, the shared key store) are junctions to the
Screph data directory. The server reads only the recognition reuse controls from the desktop's
settings_modules\settings.json under -ScrephData at startup. Keep cv.ocr.server.autostart off in Screph while this task runs: both would
bind the same port.

Actions:
  install  Prepare the data directory, export -Revision, register the logon task and start it.
  update   Export -Revision, switch to it and restart the server (about 15 s without answers;
           a running client keeps its pinned markup revision while the published file is unchanged).
  start    Start the task.        stop    Stop the server and the task.
           -NoRestart stages only the code for the next task start.
  restart  -Diagnostics enables optional monitoring for this task instance.
           Stop the server and start it again from the same release (about 15 s without answers).
  status   Task state, release, server process, last log events.
  run      Task body: run the server from the current release, restart it after an exit.
  allow-vm Once, from an elevated PowerShell: the firewall admits Hyper-V virtual machines behind
           the Default Switch (172.16.0.0/12) to the server port. With 172.16.0.0/12 listed in
           cv.ocr.server.allowed_clients the server also listens on this computer's switch address,
           which a VM finds as <computer>.mshome.net (the switch's NAT does not pass VM packets to
           the LAN address).
  hardware  What this computer offers (processor, OpenCL devices) and the stored selection of the
            device of template search.
  benchmark Measure template search on the processor and on every device with the test set
            (-TestSet auto: the stored set, else collected from the first published project, else a
            generated one; -Device limits the devices; -Repeats the timed rounds). Changes nothing.
  tune      The same measurement, stored as this computer's benchmark, and a server restart: under
            the auto policy the server then uses the device the benchmark selected.
  select    -Policy auto, cpu or opencl:<device name>, and a server restart.
            tune and select take -NoRestart; the stored result then applies at the next start.

Examples (from a checkout of the repository):
  scripts\dev\recognition_server_service.ps1 -Action install -SettingsFrom <dir with settings.json>
  scripts\dev\recognition_server_service.ps1 -Action update -RuntimePorts 47632,47633
  scripts\dev\recognition_server_service.ps1 -Action status
  scripts\dev\recognition_server_service.ps1 -Action tune -Device 'opencl:Intel(R) UHD Graphics 630'

RuntimePorts assigns one data port per simultaneous recognition session. Omitting it on update
keeps the existing assignment. Passing an empty list disables network recognition sessions.
RuntimeLoopback adds a local listener for this PC only, sharing the LAN service's
model, queues, assigned projects and key. RuntimePackages selects the owner's
private package directory. Pass -RuntimeLoopback:$false explicitly to remove
the extra listener. These options never modify firewall rules.
#>
param(
    [ValidateSet('install', 'update', 'start', 'stop', 'status', 'run', 'allow-vm', 'restart', 'hardware', 'benchmark', 'tune', 'select')]
    [string]$Action = 'status',
    [string]$Revision = 'origin/main',
    [string]$Base = (Join-Path $env:LOCALAPPDATA 'Screph\RecognitionServer'),
    [string]$Python = '',
    [string[]]$Device = @(),
    [ValidateSet('auto', 'project', 'builtin')]
    [string]$TestSet = 'auto',
    [ValidateRange(0, 50)]
    [int]$Repeats = 0,
    [string]$Policy = '',
    [switch]$NoRestart,
    [switch]$Diagnostics,
    [ValidateRange(1024, 65535)]
    [int[]]$RuntimePorts = @(),
    [switch]$RuntimeLoopback,
    [string]$RuntimePackages = '',
    [ValidateRange(2, 20)]
    [int]$KeepReleases = 2,
    [string]$SettingsFrom = '',
    [string]$ScrephData = (Join-Path $env:LOCALAPPDATA 'Screph\ScrephData')
)
$ErrorActionPreference = 'Stop'
$TaskName = 'Screph Recognition Server'
# Resources the server reads from the Screph data directory; settings and snapshots stay its own.
$SharedDataDirs = @('automation_runtime', 'deps', 'extensions', 'llm', 'local_state', 'logs', 'model',
                    'runtime', 'screen_selector', 'screph_input', 'tools', 'voice_control')
# Not needed to serve recognition; leaving them out halves a release (artifacts also holds symlinks Windows tar cannot create).
$ExcludedFromRelease = @('experiments', 'docs', 'tests', 'artifacts')
$KeepLogs = 10
$RestartDelaySeconds = 10
# allow-vm: Hyper-V's Default Switch picks its subnets from 172.16.0.0/12.
$VmSwitchAlias = 'vEthernet (Default Switch)'
$VmNetwork = '172.16.0.0/12'
$VmRuleName = 'Screph recognition server (Hyper-V VMs, TCP 47631)'
$ServerPort = 47631

$ServiceFile = Join-Path $Base 'service.json'
$CurrentFile = Join-Path $Base 'current.txt'
$PendingFile = Join-Path $Base 'pending.txt'
$PidFile = Join-Path $Base 'server.pid'
$StopFlag = Join-Path $Base 'stop.flag'
$DiagnosticFlag = Join-Path $Base 'diagnostics.once'
if ($Diagnostics -and ($Action -ne 'restart' -or $NoRestart)) {
    throw 'Use -Diagnostics with -Action restart only.'
}
$LogDir = Join-Path $Base 'logs'
$ConfigDir = Join-Path $Base 'config'

if ($PSBoundParameters.ContainsKey('RuntimePorts')) {
    if ($Action -notin 'install', 'update' -or $RuntimePorts.Count -gt 7 -or
            @($RuntimePorts | Sort-Object -Unique).Count -ne $RuntimePorts.Count) {
        throw 'Use up to seven distinct Runtime data ports with install or update.'
    }
}

if ($PSBoundParameters.ContainsKey('RuntimePackages') -or $PSBoundParameters.ContainsKey('RuntimeLoopback')) {
    if ($Action -notin 'install', 'update') { throw 'Set the Runtime listener only during install or update.' }
    if ($RuntimePackages) {
        $RuntimePackages = (Resolve-Path -LiteralPath $RuntimePackages -ErrorAction Stop).ProviderPath
        if (-not (Test-Path -LiteralPath $RuntimePackages -PathType Container)) { throw 'Expected a package directory.' }
    }
}

function Read-Service {
    if (-not (Test-Path $ServiceFile)) { throw "Not installed: $ServiceFile is missing (run -Action install)" }
    Get-Content $ServiceFile -Raw -Encoding UTF8 | ConvertFrom-Json
}

function Get-RepoRoot {
    $root = (& git -C $PSScriptRoot rev-parse --show-toplevel 2>$null)
    if (-not $root) { throw "Run install/update from a checkout of the repository ($PSScriptRoot is not one)" }
    $root.Trim()
}

function New-Release([string]$Repo, [string]$Wanted) {
    if ($Wanted -like 'origin/*') { & git -C $Repo fetch --quiet origin | Out-Null }
    $commit = (& git -C $Repo rev-parse --verify "$Wanted^{commit}").Trim()
    $short = $commit.Substring(0, 12)
    $releases = Join-Path $Base 'releases'
    $target = Join-Path $releases $short
    if (-not (Test-Path (Join-Path $target 'automation_runtime\recognition_lan_server.py'))) {
        New-Item -ItemType Directory -Force $target | Out-Null
        $tar = Join-Path $releases "$short.tar"
        $paths = @('.') + ($ExcludedFromRelease | ForEach-Object { ":(exclude)$_" })
        & git -C $Repo archive --format=tar -o $tar $commit -- @paths
        if ($LASTEXITCODE -ne 0) { throw "git archive failed for $commit" }
        # Windows tar: Git's GNU tar reads C:\ paths as remote hosts.
        & (Join-Path $env:SystemRoot 'System32\tar.exe') -xf $tar -C $target
        if ($LASTEXITCODE -ne 0) { throw "tar failed for $tar" }
        Remove-Item $tar -Force
        Set-Content (Join-Path $target 'RELEASE.txt') "$commit`r`n$Wanted`r`n$(Get-Date -Format o)" -Encoding UTF8
    }
    $target
}

function Remove-OldReleases {
    $current = if (Test-Path $CurrentFile) { (Get-Content $CurrentFile -Raw).Trim() } else { '' }
    Get-ChildItem (Join-Path $Base 'releases') -Directory -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -Skip $KeepReleases |
        Where-Object { $_.FullName -ne $current } |
        ForEach-Object { Remove-Item $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }
}

function Initialize-Config {
    New-Item -ItemType Directory -Force $ConfigDir | Out-Null
    foreach ($name in $SharedDataDirs) {
        $link = Join-Path $ConfigDir $name
        $source = Join-Path $ScrephData $name
        if (-not (Test-Path $link) -and (Test-Path $source)) {
            New-Item -ItemType Junction -Path $link -Target $source | Out-Null
        }
    }
    $settings = Join-Path $ConfigDir 'settings_modules'
    if (-not (Test-Path (Join-Path $settings 'settings.json'))) {
        $from = if ($SettingsFrom) { $SettingsFrom } else { Join-Path $ScrephData 'settings_modules' }
        if (-not (Test-Path (Join-Path $from 'settings.json'))) { throw "No settings.json in $from" }
        New-Item -ItemType Directory -Force $settings | Out-Null
        Copy-Item (Join-Path $from 'settings.json') $settings
        Write-Output "Settings copied from $from; publish projects with cv.ocr.server.projects in $settings\settings.json"
    }
}

function Stop-Server {
    if (Test-Path $PidFile) {
        $serverPid = (Get-Content $PidFile -Raw).Trim()
        if ($serverPid -and (Get-Process -Id $serverPid -ErrorAction SilentlyContinue)) {
            & taskkill.exe /PID $serverPid /T /F | Out-Null
        }
        Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
    }
}

function Move-Log([string]$Name) {
    # A stopped server keeps its logs open until Windows has taken back all its memory. Its
    # successor starts at once and must wait for that, not fail.
    $path = Join-Path $LogDir $Name
    if (-not (Test-Path $path)) { return }
    $stamp = (Get-Item $path).LastWriteTime.ToString('yyyyMMdd-HHmmss')
    $target = Join-Path $LogDir ($Name -replace '\.log$', "-$stamp.log")
    $deadline = (Get-Date).AddSeconds(60)
    while ($true) {
        try {
            Move-Item $path $target -Force
            return
        } catch [System.IO.IOException] {
            if ((Get-Date) -gt $deadline) { throw }
            Start-Sleep -Milliseconds 250
        }
    }
}

function Register-Task {
    $script = Join-Path $Base 'service.ps1'
    $arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`" -Action run -Base `"$Base`""
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arguments -WorkingDirectory $Base
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
        -MultipleInstances IgnoreNew -Priority 4
    $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
        -Principal $principal -Description 'Screph LAN recognition server (ADR-044); scripts/dev/recognition_server_service.ps1' -Force | Out-Null
}

function Invoke-Hardware([string[]]$Arguments) {
    # The hardware commands run in the server's release with the server's own data directory.
    $service = Read-Service
    $release = (Get-Content $CurrentFile -Raw).Trim()
    $env:SCREPH_CONFIG_DIR = $ConfigDir
    $env:QT_QPA_PLATFORM = 'offscreen'
    Push-Location $release
    # Progress lines on stderr must not end the script when its output is captured.
    $ErrorActionPreference = 'Continue'
    try {
        & $service.python -X utf8 -m automation_runtime.recognition_hardware @Arguments
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = 'Stop'
        Pop-Location
    }
    if ($code -ne 0) { throw "recognition_hardware $($Arguments[0]) failed with exit code $code" }
}

function Get-MeasureArguments {
    $arguments = @('--set', $TestSet)
    if ($Repeats) { $arguments += @('--repeats', "$Repeats") }
    foreach ($key in $Device) { $arguments += @('--device', $key) }
    $arguments
}

function Restart-Server([string]$Stored) {
    if ($NoRestart) {
        Write-Output "$Stored; it applies at the next server start"
        return
    }
    New-Item -ItemType File -Force $StopFlag | Out-Null
    Stop-Server
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $StopFlag -Force
    if ($Diagnostics) { New-Item -ItemType File -Force $DiagnosticFlag | Out-Null }
    else { Remove-Item -LiteralPath $DiagnosticFlag -Force -ErrorAction SilentlyContinue }
    Start-ScheduledTask -TaskName $TaskName
    Write-Output "$Stored; the server restarts with it (about 15 s without answers)"
}

switch ($Action) {
    'install' {
        New-Item -ItemType Directory -Force $Base, $LogDir | Out-Null
        $repo = Get-RepoRoot
        $python = if ($Python) { $Python } else { Join-Path $repo '.venv\Scripts\python.exe' }
        if (-not (Test-Path $python)) {
            # A worktree has no .venv: the main checkout's interpreter serves it.
            $common = (& git -C $repo rev-parse --path-format=absolute --git-common-dir).Trim()
            $python = Join-Path (Split-Path $common -Parent) '.venv\Scripts\python.exe'
        }
        if (-not (Test-Path $python)) { throw "Python not found: $python (pass -Python)" }
        Initialize-Config
        $release = New-Release $repo $Revision
        Remove-Item -LiteralPath $PendingFile -Force -ErrorAction SilentlyContinue
        Set-Content $CurrentFile $release -Encoding UTF8
        @{ python = $python; repo = $repo; revision = $Revision; runtimePorts = $RuntimePorts
           reuseSettings = (Join-Path $ScrephData 'settings_modules\settings.json')
           runtimeLoopback = [bool]$RuntimeLoopback; runtimePackages = $RuntimePackages } |
            ConvertTo-Json | Set-Content $ServiceFile -Encoding UTF8
        Copy-Item $PSCommandPath (Join-Path $Base 'service.ps1') -Force
        Register-Task
        Remove-Item $StopFlag -Force -ErrorAction SilentlyContinue
        Start-ScheduledTask -TaskName $TaskName
        Write-Output "Installed: release $release, task '$TaskName' started"
    }
    'update' {
        $service = Read-Service
        $repo = Get-RepoRoot
        $release = New-Release $repo $Revision
        if ($PSBoundParameters.ContainsKey('ScrephData') -or -not $service.reuseSettings) {
            $service | Add-Member -NotePropertyName reuseSettings -Force -NotePropertyValue (
                Join-Path $ScrephData 'settings_modules\settings.json')
        }
        if ($NoRestart) {
            if ($PSBoundParameters.ContainsKey('RuntimePackages') -or $PSBoundParameters.ContainsKey('RuntimeLoopback') -or $RuntimePorts) {
                throw 'Deferred updates only change the release, not the listener or packages.'
            }
            $commit = (Get-Content (Join-Path $release 'RELEASE.txt') -First 1).Trim()
            $service | ConvertTo-Json | Set-Content $ServiceFile -Encoding UTF8
            Copy-Item $PSCommandPath (Join-Path $Base 'service.ps1') -Force
            Set-Content -LiteralPath $PendingFile -Value $commit -Encoding ASCII
            Write-Output "Staged $commit for the next task start"
            return
        }
        Register-Task  # the task definition follows this script (its priority)
        Remove-Item -LiteralPath $PendingFile -Force -ErrorAction SilentlyContinue
        if ($PSBoundParameters.ContainsKey('RuntimePorts')) {
            $service | Add-Member -NotePropertyName runtimePorts -NotePropertyValue $RuntimePorts -Force
        }
        if ($PSBoundParameters.ContainsKey('RuntimeLoopback')) {
            $service | Add-Member -NotePropertyName runtimeLoopback -NotePropertyValue ([bool]$RuntimeLoopback) -Force
        }
        if ($PSBoundParameters.ContainsKey('RuntimePackages')) {
            $service | Add-Member -NotePropertyName runtimePackages -NotePropertyValue $RuntimePackages -Force
        }
        $service.revision = $Revision
        $service | ConvertTo-Json | Set-Content $ServiceFile -Encoding UTF8
        Set-Content $CurrentFile $release -Encoding UTF8
        Copy-Item $PSCommandPath (Join-Path $Base 'service.ps1') -Force
        # Restart the task body as well, so it reads the new launcher and port assignment.
        New-Item -ItemType File -Force $StopFlag | Out-Null
        Stop-Server
        Stop-ScheduledTask -TaskName $TaskName
        Remove-Item -LiteralPath $StopFlag -Force
        Start-ScheduledTask -TaskName $TaskName
        Remove-OldReleases
        Write-Output "Updated to $release (python $($service.python))"
    }
    'start' {
        Remove-Item $StopFlag -Force -ErrorAction SilentlyContinue
        Start-ScheduledTask -TaskName $TaskName
    }
    'stop' {
        New-Item -ItemType File -Force $StopFlag | Out-Null
        Stop-Server
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    }
    'status' {
        $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        $info = if ($task) { Get-ScheduledTaskInfo -TaskName $TaskName } else { $null }
        Write-Output ("task: " + $(if ($task) { "$($task.State), last run $($info.LastRunTime), result $($info.LastTaskResult)" } else { 'not registered' }))
        if (Test-Path $CurrentFile) { Write-Output "release: $((Get-Content $CurrentFile -Raw).Trim())" }
        if (Test-Path $PendingFile) { Write-Output "next start: $(Get-Content $PendingFile)" }
        $serverPid = if (Test-Path $PidFile) { (Get-Content $PidFile -Raw).Trim() } else { '' }
        $alive = $serverPid -and (Get-Process -Id $serverPid -ErrorAction SilentlyContinue)
        Write-Output ("server pid: " + $(if ($alive) { $serverPid } else { 'none' }))
        $log = Join-Path $LogDir 'server.log'
        if (Test-Path $log) {
            Get-Content $log -Encoding UTF8 | Where-Object { $_ -notmatch '"event": "request"' } | Select-Object -Last 3
            Get-Content $log -Encoding UTF8 -Tail 1
        }
    }
    'restart' { Restart-Server 'Server stopped' }
    'hardware' {
        Invoke-Hardware @('detect')
        Invoke-Hardware @('status')
    }
    'benchmark' { Invoke-Hardware (@('benchmark') + (Get-MeasureArguments)) }
    'tune' {
        Invoke-Hardware (@('tune') + (Get-MeasureArguments))
        Restart-Server 'Benchmark stored'
    }
    'select' {
        if (-not $Policy) { throw 'Pass -Policy auto, cpu or opencl:<device name>' }
        Invoke-Hardware @('select', $Policy)
        Restart-Server "Policy $Policy stored"
    }
    'allow-vm' {
        $identity = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
        if (-not $identity.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
            throw 'allow-vm changes the firewall: run it from an elevated PowerShell'
        }
        Get-NetFirewallRule -DisplayName $VmRuleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
        # The remote range and the port bound the rule; the server still admits only allowed_clients
        # and signed requests.
        New-NetFirewallRule -DisplayName $VmRuleName -Direction Inbound -Action Allow -Protocol TCP -LocalPort $ServerPort `
            -RemoteAddress $VmNetwork -Profile Any | Out-Null
        Write-Output ("VMs on '$VmSwitchAlias' ($VmNetwork) may reach TCP $ServerPort; list $VmNetwork in " +
                      "cv.ocr.server.allowed_clients and point the VM at $($env:COMPUTERNAME.ToLower()).mshome.net")
    }
    'run' {
        $service = Read-Service
        if (Test-Path -LiteralPath $PendingFile) {
            $commit = (Get-Content -LiteralPath $PendingFile -Raw).Trim()
            if ($commit -notmatch '^[0-9a-f]{40}$') { throw 'Invalid pending release' }
            $release = Join-Path $Base ('releases\' + $commit.Substring(0, 12))
            if ((Get-Content (Join-Path $release 'RELEASE.txt') -First 1).Trim() -ne $commit -or
                -not (Test-Path (Join-Path $release 'automation_runtime\recognition_lan_server.py'))) {
                throw 'Pending release mismatch'
            }
            $service.revision = $commit
            $service | ConvertTo-Json | Set-Content $ServiceFile -Encoding UTF8
            Set-Content $CurrentFile $release -Encoding UTF8
            Remove-Item -LiteralPath $PendingFile -Force
        }
        $serverArguments = @('-X', 'utf8', '-u', '-m', 'automation_runtime.recognition_lan_server')
        # Only the reuse controls come from the desktop. Listener and project settings stay private.
        $serverArguments += @('--reuse-settings-from', ('"{0}"' -f $service.reuseSettings))
        # Opt in for this task instance only. An ordinary restart stays quiet.
        if (Test-Path -LiteralPath $DiagnosticFlag) {
            Remove-Item -LiteralPath $DiagnosticFlag -Force
            $serverArguments += '--diagnostics'
        }
        if ($service.runtimeLoopback) { $serverArguments += '--runtime-loopback' }
        if ($service.runtimePackages) {
            $env:PYTHONPATH = (Resolve-Path -LiteralPath $service.runtimePackages -ErrorAction Stop).ProviderPath
            $env:PYTHONNOUSERSITE = '1'
        }
        foreach ($port in $service.runtimePorts) {
            $serverArguments += @('--runtime-port', [int]$port)
        }
        New-Item -ItemType Directory -Force $LogDir | Out-Null
        $env:SCREPH_CONFIG_DIR = $ConfigDir
        $env:QT_QPA_PLATFORM = 'offscreen'
        while (-not (Test-Path $StopFlag)) {
            $release = (Get-Content $CurrentFile -Raw).Trim()
            foreach ($name in 'server.log', 'server.err.log') { Move-Log $name }
            Get-ChildItem $LogDir -Filter 'server*-*.log' | Sort-Object LastWriteTime -Descending |
                Select-Object -Skip (2 * $KeepLogs) | Remove-Item -Force -ErrorAction SilentlyContinue
            $process = Start-Process -FilePath $service.python -WorkingDirectory $release -WindowStyle Hidden -PassThru `
                -ArgumentList $serverArguments `
                -RedirectStandardOutput (Join-Path $LogDir 'server.log') -RedirectStandardError (Join-Path $LogDir 'server.err.log')
            Set-Content $PidFile $process.Id -Encoding ASCII
            $process.WaitForExit()
            if (-not (Test-Path $StopFlag)) { Start-Sleep -Seconds $RestartDelaySeconds }
        }
    }
}

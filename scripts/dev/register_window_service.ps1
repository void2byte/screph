<# Install one resident Windows owner for the signed-in user. Run in an elevated PowerShell.
The guest never receives a host SSH key, a program checkout or permission to launch a scenario.
Remove stops only these tasks and removes only the verified rule. Drain running sessions first.
#>
param(
    [Parameter(Mandatory)][ValidateSet('Install', 'Start', 'Inspect', 'Remove')][string]$Action,
    [Parameter(Mandatory)][string]$Directory,
    [Parameter(Mandatory)][string]$Access
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $Directory).ProviderPath
$accessFile = (Resolve-Path -LiteralPath $Access).ProviderPath
$python = Join-Path $root 'python.exe'
$program = Join-Path $root 'pythonw.exe'
$lanes = @('commands', 'control', 'frames')
$prefix = 'Screph-WindowRuntime-'
$ruleName = 'Screph Runtime - assigned window (one host)'
$description = 'Screph remote input and capture node, interactive window owner'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
if (!(Test-Path -LiteralPath $program -PathType Leaf)) { throw 'Missing private interpreter' }
$public = Get-Content -LiteralPath (Join-Path (Split-Path -Parent $accessFile) 'public.json') -Raw | ConvertFrom-Json
$b = $public.binding
$ports = @($lanes | ForEach-Object { [int]$b.$_ } | Sort-Object)
if ($public.owner -ne $true -or $ports[0] -lt 1024 -or $ports[2] -gt 65535 -or
    $ports[0] -eq $ports[1] -or $ports[1] -eq $ports[2]) { throw 'Invalid owner or ports' }
$listener = [ipaddress]::Parse($b.host)
$caller = [ipaddress]::Parse($b.caller)
if ($listener -eq $caller -or $listener.AddressFamily -ne 'InterNetwork' -or
    $caller.AddressFamily -ne 'InterNetwork') { throw 'Expected a separate program host' }
$policy = New-Object -ComObject HNetCfg.FwPolicy2
$scheduler = New-Object -ComObject 'Schedule.Service'
$scheduler.Connect()
$folder = $scheduler.GetFolder('\')

function Get-LaneArguments([string]$Lane) {
    return ('-E -s -B -m runtime.host_execution.window_service serve ' + $Lane + ' "' + $accessFile + '"')
}
function Test-ExactIPv4([string]$Address, [string]$Expected) {
    return $Address -in @($Expected, ($Expected + '/32'), ($Expected + '/255.255.255.255'))
}
function Assert-OwnerRule {
    $rules = @($policy.Rules | Where-Object { $_.Name -eq $ruleName })
    if ($rules.Count -ne 1) { throw 'Missing or duplicate Runtime rule' }
    $r = $rules[0]
    $allowed = @($ports -join ',')
    if ($ports[2] - $ports[0] -eq 2) { $allowed += "$($ports[0])-$($ports[2])" }
    if ($r.ApplicationName -ne $program -or $r.Protocol -ne 6 -or $r.Direction -ne 1 -or
        $r.LocalPorts -notin $allowed -or $r.EdgeTraversal -or !$r.Enabled -or $r.Action -ne 1 -or
        !(Test-ExactIPv4 $r.LocalAddresses $b.host) -or !(Test-ExactIPv4 $r.RemoteAddresses $b.caller)) {
        throw 'Unexpected Runtime firewall filter'
    }
}
function Get-OwnedTask([string]$Lane) {
    $task = $folder.GetTask($prefix + $Lane)
    $d = $task.Definition
    $a = $d.Actions.Item(1)
    if ($d.Actions.Count -ne 1 -or $a.Path -ne $program -or $a.WorkingDirectory -ne $root -or
        $a.Arguments -cne (Get-LaneArguments $Lane) -or $d.Principal.LogonType -ne 3 -or
        $d.Principal.RunLevel -ne 0 -or $d.RegistrationInfo.Description -cne $description) {
        throw 'Unexpected Runtime task'
    }
    return $task
}

function Set-PairOwner {
    # Under an elevated token the default owner can be Administrators. Python's
    # private directory grants OWNER RIGHTS, which the limited logon task needs.
    $pair = Split-Path -Parent $accessFile
    $publicFile = Join-Path $pair 'public.json'
    if ((Split-Path -Leaf $accessFile) -cne 'access.bin' -or
        !(Get-Acl -LiteralPath $pair).AreAccessRulesProtected -or
        @(Get-ChildItem -LiteralPath $pair -Force).Count -ne 2) { throw 'Unexpected pairing directory' }
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent().User
    foreach ($path in @($pair, $accessFile, $publicFile)) {
        if ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Unexpected pairing link'
        }
        $acl = Get-Acl -LiteralPath $path
        if ($acl.GetOwner([Security.Principal.SecurityIdentifier]) -eq $identity) { continue }
        $acl.SetOwner($identity)
        Set-Acl -LiteralPath $path -AclObject $acl
    }
}

if ($Action -in @('Install', 'Start')) {
    # Never infer a different allowed peer from a changed IP address.
    if ($env:SSH_CONNECTION) {
        $pair = $env:SSH_CONNECTION.Split()
        if ($pair[0] -ne $b.caller -or $pair[2] -ne $b.host) { throw 'Different provisioning endpoints' }
    }
    $null = & $python -B -m runtime.host_execution.window_service check-owner $accessFile
    if ($LASTEXITCODE -ne 0) { throw 'Unverified Runtime pairing' }
    Set-PairOwner
}
function Wait-OwnerPorts {
    # "Running" alone is transient even if the task cannot read the keys or bind.
    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        $waiting = @($lanes | ForEach-Object { Get-OwnedTask $_ } | Where-Object { $_.State -ne 4 })
        $listening = @([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
            Where-Object { ($_.Address.Equals($listener) -or $_.Address.Equals([Net.IPAddress]::Any)) -and $_.Port -in $ports })
        if (!$waiting.Count -and $listening.Count -eq 3) { return }
        Start-Sleep -Milliseconds 250
    } while ($timer.Elapsed.TotalSeconds -lt 30)
    throw 'Runtime did not start all three listeners. Check port use and the interactive account.'
}
if ($Action -eq 'Install') {
    if (@($policy.Rules | Where-Object { $_.Name -eq $ruleName }).Count) { throw 'Rule already present' }
    # A client socket can own a port even when there is no listener.
    foreach ($port in $ports) {
        $probe = [Net.Sockets.Socket]::new('InterNetwork', 'Stream', 'Tcp')
        try {
            $probe.ExclusiveAddressUse = $true
            $probe.Bind([Net.IPEndPoint]::new($listener, $port))
        } finally { $probe.Dispose() }
    }
    $registered = @()
    $added = $false
    try {
        $rule = New-Object -ComObject HNetCfg.FwRule
        $rule.Name = $ruleName
        $rule.Direction = 1
        $rule.Protocol = 6
        $rule.LocalPorts = $ports -join ','
        $rule.ApplicationName = $program
        $rule.LocalAddresses = $b.host
        $rule.RemoteAddresses = $b.caller
        $rule.Action = 1
        $rule.EdgeTraversal = $false
        $rule.Enabled = $true
        $policy.Rules.Add($rule)
        $added = $true
        Assert-OwnerRule
        foreach ($lane in $lanes) {
            $d = $scheduler.NewTask(0)
            $d.RegistrationInfo.Description = $description
            $d.Principal.UserId = $user
            $d.Principal.LogonType = 3
            $d.Principal.RunLevel = 0
            $d.Settings.ExecutionTimeLimit = 'PT0S'
            $d.Settings.DisallowStartIfOnBatteries = $false
            $d.Settings.StopIfGoingOnBatteries = $false
            $d.Settings.RestartInterval = 'PT1M'
            $d.Settings.RestartCount = 3
            $d.Settings.MultipleInstances = 2
            $trigger = $d.Triggers.Create(9)
            $trigger.UserId = $user
            $a = $d.Actions.Create(0)
            $a.Path = $program
            $a.WorkingDirectory = $root
            $a.Arguments = Get-LaneArguments $lane
            $null = $folder.RegisterTaskDefinition($prefix + $lane, $d, 2, $user, $null, 3)
            $registered += $lane
        }
        foreach ($lane in $lanes) { $null = (Get-OwnedTask $lane).Run($null) }
        Wait-OwnerPorts
    }
    catch {
        foreach ($lane in $registered) {
            $task = $folder.GetTask($prefix + $lane)
            if ($task.State -eq 4) { $task.Stop(0) }
            $folder.DeleteTask($prefix + $lane, 0)
        }
        if ($added) { $policy.Rules.Remove($ruleName) }
        throw
    }
}
Assert-OwnerRule
$tasks = @($lanes | ForEach-Object { Get-OwnedTask $_ })
if ($Action -eq 'Start') {
    foreach ($task in $tasks) {
        if ($task.State -eq 3) { $null = $task.Run($null) }
    }
    Wait-OwnerPorts
}
if ($Action -eq 'Remove') {
    $active = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpConnections()
    if (@($active | Where-Object { $_.LocalEndPoint.Port -in $ports -and $_.State -eq 'Established' }).Count) {
        throw 'Close assigned sessions before removing the service'
    }
    $policy.Rules.Remove($ruleName)
    foreach ($task in $tasks) {
        if ($task.State -eq 4) { $task.Stop(0) }
        $folder.DeleteTask($task.Name, 0)
    }
    Write-Output 'Removed only the paired owner tasks and rule'
} else {
    foreach ($task in $tasks) {
        [pscustomobject]@{task=$task.Name; state=$task.State; last=$task.LastTaskResult; rule='verified'}
    }
}

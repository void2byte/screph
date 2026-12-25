[CmdletBinding()]
param([switch]$DryRun)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Get-ScrephLongPathsEnabled {
    $key = Get-Item -LiteralPath 'HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem'
    $value = $key.GetValue('LongPathsEnabled', $null)
    if ($null -eq $value) { return $false }
    return $key.GetValueKind('LongPathsEnabled') -eq [Microsoft.Win32.RegistryValueKind]::DWord -and $value -eq 1
}

function Enable-ScrephLongPaths {
    param([switch]$DryRun)

    if (Get-ScrephLongPathsEnabled) {
        return @{ enabled = $true; changed = $false; restart_required = $false }
    }
    if ($DryRun) {
        return @{ enabled = $false; changed = $false; would_enable = $true }
    }
    # Elevate only the Windows registry utility with these fixed arguments.
    # No user paths, scripts or application startup arguments run elevated.
    $registryTool = Join-Path ([Environment]::GetFolderPath('System')) 'reg.exe'
    $process = Start-Process -FilePath $registryTool -ArgumentList @(
        'add', 'HKLM\SYSTEM\CurrentControlSet\Control\FileSystem',
        '/v', 'LongPathsEnabled', '/t', 'REG_DWORD', '/d', '1', '/f'
    ) -Verb RunAs -WindowStyle Hidden -PassThru -ErrorAction Stop
    try {
        if (-not $process.WaitForExit(15000)) { throw 'long_paths_helper_timeout' }
        $process.Refresh()
        if ($process.ExitCode -ne 0) { throw 'long_paths_helper_failed' }
    }
    finally { $process.Dispose() }
    if (-not (Get-ScrephLongPathsEnabled)) { throw 'long_paths_readback_failed' }
    # Machine policy is shared. Never reset it on rollback or uninstall.
    return @{ enabled = $true; changed = $true; restart_required = $true }
}

# Dot-sourcing exposes the same small owner to bootstrap verification.
if ($MyInvocation.InvocationName -ne '.') {
    try {
        [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
        Enable-ScrephLongPaths -DryRun:$DryRun | ConvertTo-Json -Compress
    }
    catch {
        $baseException = $_.Exception.GetBaseException()
        $cancelled = $baseException -is [System.ComponentModel.Win32Exception] -and $baseException.NativeErrorCode -eq 1223
        @{ enabled = $false; changed = $null; error = $(if ($cancelled) { 'uac_cancelled' } else { 'long_paths_enable_failed' }) } | ConvertTo-Json -Compress
        exit 1
    }
}

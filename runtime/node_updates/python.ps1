# CPython 3.12 x64 for a newly provisioned node. Existing installations retain their own paths.
param([string]$Slot,[string]$Installer,[string]$Digest,[switch]$Executable)
$ErrorActionPreference = 'Stop'
if ($Slot -notmatch '^WindowRuntime/[a-zA-Z0-9_-]+$') { throw 'invalid slot' }
$existing = Join-Path (Join-Path $env:LOCALAPPDATA 'Screph') "$Slot/node/python.exe"
$standard = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'
function Test-RuntimePython([string]$path) {
    if (!$path -or !(Test-Path -LiteralPath $path -PathType Leaf) -or $path -like '*\WindowsApps\*') { return $false }
    $status = & $path -I -B -c "import sys,sysconfig;print(int(sys.implementation.name=='cpython' and sys.version_info[:2]==(3,12) and sysconfig.get_platform()=='win-amd64'))" 2>$null
    return ($LASTEXITCODE -eq 0 -and $status -eq '1')
}
if (Test-Path -LiteralPath $existing) {
    if (!(Test-RuntimePython $existing)) { throw 'installed interpreter must be repaired in place' }
    if ($Executable) { $existing } else { 'existing' }
    return
}
if (Test-RuntimePython $standard) { if ($Executable) { $standard } else { 'standard' }; return }
foreach ($python in Get-Command -Name 'python.exe','python3.exe' -CommandType Application -All -ErrorAction SilentlyContinue) {
    if (Test-RuntimePython $python.Source) { if ($Executable) { $python.Source } else { 'path' }; return }
}
if (!$Installer) { 'missing'; return }
if ($Installer -notmatch '^RuntimeTransfer-[a-f0-9]{32}\.exe$') { throw 'installer name' }
$file=Join-Path $env:USERPROFILE $Installer
if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ine $Digest) { throw 'installer hash' }
$sign=Get-AuthenticodeSignature -LiteralPath $file
if ($sign.Status -ne 'Valid' -or $sign.SignerCertificate.Subject -notmatch '(^|, )CN=Python Software Foundation(,|$)') {throw 'installer signature'}
$proc=Start-Process -FilePath $file -ArgumentList @('/quiet','/norestart','InstallAllUsers=0','PrependPath=0','Include_launcher=0','Include_test=0','AssociateFiles=0','Shortcuts=0') -PassThru -WindowStyle Hidden -Wait
if ($proc.ExitCode -notin @(0,3010) -or !(Test-RuntimePython $standard)) {throw 'python install failed'}
Remove-Item -LiteralPath $file
'installed'

param(
    [string]$ArduinoCli = "arduino-cli",
    [string]$Fqbn = "arduino:avr:leonardo",
    [ValidateSet("compatible", "hid-only", "input-only", "all")]
    [string]$Profile = "compatible"
)

$ErrorActionPreference = "Stop"
$SketchDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AssetDir = Split-Path -Parent $SketchDir
$UsbManufacturer = 'build.usb_manufacturer="Screph"'
$UsbProduct = 'build.usb_product="USB Input Device"'

function Quote-NativeArgument([string]$Value) {
    # Windows argv quoting, including embedded C-string quotes and trailing
    # backslashes. ProcessStartInfo avoids shell-version-dependent rewriting.
    $escaped = [regex]::Replace($Value, '(\\*)"', '$1$1\"')
    $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
    return '"' + $escaped + '"'
}

function Build-Profile([string]$ProfileName) {
    $OutputDir = Join-Path $SketchDir ("build\" + $ProfileName)
    $AssetName = switch ($ProfileName) {
        "compatible" { "leonardo_hid_bridge.ino.hex" }
        "hid-only" { "leonardo_hid_only.ino.hex" }
        "input-only" { "leonardo_input_only.ino.hex" }
    }
    $AssetPath = Join-Path $AssetDir $AssetName
    New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null

    $arguments = @(
        "compile",
        "--clean",
        "--fqbn", $Fqbn,
        "--output-dir", $OutputDir
    )
    if ($ProfileName -ne "compatible") {
        # 1209:0002 is reserved by pid.codes for private in-house testing only.
        # It must not be used on redistributed, sold, or manufactured devices.
        $flags = "-DCDC_DISABLED"
        if ($ProfileName -eq "input-only") {
            $flags += " -DSCREPH_FEATURE_CONTROL=1"
        }
        $arguments += @(
            "--build-property", "build.vid=0x1209",
            "--build-property", "build.pid=0x0002",
            "--build-property", $UsbManufacturer,
            "--build-property", $UsbProduct,
            "--build-property", "compiler.c.extra_flags=$flags",
            "--build-property", "compiler.cpp.extra_flags=$flags",
            "--build-property", "compiler.S.extra_flags=$flags"
        )
    }
    $arguments += $SketchDir
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = (Get-Command $ArduinoCli -ErrorAction Stop).Source
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    $startInfo.Arguments = ($arguments | ForEach-Object { Quote-NativeArgument $_ }) -join ' '
    $compiler = [System.Diagnostics.Process]::Start($startInfo)
    $stdout = $compiler.StandardOutput.ReadToEndAsync()
    $stderr = $compiler.StandardError.ReadToEndAsync()
    $compiler.WaitForExit()
    $exitCode = $compiler.ExitCode
    if ($stdout.Result) { Write-Host $stdout.Result }
    if ($stderr.Result) { Write-Host $stderr.Result }
    $compiler.Dispose()
    if ($exitCode -ne 0) {
        throw "arduino-cli compile failed for $ProfileName with exit code $exitCode"
    }

    $HexPath = Join-Path $OutputDir "leonardo_hid_bridge.ino.hex"
    if (-not (Test-Path -LiteralPath $HexPath)) {
        throw "Compiled firmware was not found: $HexPath"
    }
    Copy-Item -LiteralPath $HexPath -Destination $AssetPath -Force
    Write-Host "HID firmware asset updated: $AssetPath"
}

$profiles = if ($Profile -eq "all") {
    @("compatible", "hid-only", "input-only")
} else {
    @($Profile)
}
foreach ($item in $profiles) {
    Build-Profile $item
}

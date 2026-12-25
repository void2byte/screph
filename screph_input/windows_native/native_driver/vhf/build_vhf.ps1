param(
    [ValidateSet("Debug", "Release")]
    [string]$Configuration = "Release",
    # Explicit source compile/link mode for a locally extracted Microsoft WDK.
    # This mode does not create a catalog or sign/install the driver.
    [string]$WdkRoot,
    [string]$SdkRoot = "${env:ProgramFiles(x86)}\Windows Kits\10",
    [string]$KitVersion = "10.0.26100.0",
    [ValidateSet("1.33")]
    [string]$KmdfVersion = "1.33"
)

$ErrorActionPreference = "Stop"
$driverRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$vswhere = Join-Path ${env:ProgramFiles(x86)} "Microsoft Visual Studio\Installer\vswhere.exe"
if (-not (Test-Path -LiteralPath $vswhere)) {
    throw "Visual Studio C++ Build Tools and WDK are required; vswhere.exe is missing."
}
$installation = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if ($LASTEXITCODE -ne 0 -or -not $installation) { throw "Visual Studio C++ toolchain was not found." }
$msbuild = Join-Path $installation "MSBuild\Current\Bin\MSBuild.exe"
$SdkRoot = (Resolve-Path -LiteralPath $SdkRoot).Path
$sharedInclude = Join-Path $SdkRoot "Include\$KitVersion\shared"
$ucrtInclude = Join-Path $SdkRoot "Include\$KitVersion\ucrt"
foreach ($required in @($sharedInclude, $ucrtInclude)) {
    if (-not (Test-Path -LiteralPath $required)) { throw "Required SDK path is missing: $required" }
}
if ($WdkRoot) {
    $WdkRoot = (Resolve-Path -LiteralPath $WdkRoot).Path
    $versionFile = Join-Path $installation "VC\Auxiliary\Build\Microsoft.VCToolsVersion.default.txt"
    $vcVersion = (Get-Content -LiteralPath $versionFile -Raw).Trim()
    $vcRoot = Join-Path $installation "VC\Tools\MSVC\$vcVersion"
    $vcBin = Join-Path $vcRoot "bin\Hostx64\x64"
    $compiler = Join-Path $vcBin "cl.exe"
    $linker = Join-Path $vcBin "link.exe"
    $vcInclude = Join-Path $vcRoot "include"
    $kmInclude = Join-Path $WdkRoot "Include\$KitVersion\km"
    $wdfInclude = Join-Path $WdkRoot "Include\wdf\kmdf\$KmdfVersion"
    $kmLib = Join-Path $WdkRoot "Lib\$KitVersion\km\x64"
    $wdfLib = Join-Path $WdkRoot "Lib\wdf\kmdf\x64\$KmdfVersion"
    $stampinf = Join-Path $WdkRoot "bin\$KitVersion\x64\stampinf.exe"
    $infverif = Join-Path $WdkRoot "tools\$KitVersion\x64\infverif.exe"
    foreach ($required in @($compiler, $linker, $vcInclude, $kmInclude, $wdfInclude,
        $kmLib, $wdfLib, $stampinf, $infverif)) {
        if (-not (Test-Path -LiteralPath $required)) { throw "Required toolchain path is missing: $required" }
    }
    $outputDir = Join-Path $driverRoot "out\x64\$Configuration-source"
    New-Item -ItemType Directory -Path $outputDir -Force | Out-Null
    $source = Join-Path $driverRoot "screph_vhf.c"
    $object = Join-Path $outputDir "screph_vhf.obj"
    $binary = Join-Path $outputDir "ScrephVhf.sys"
    # WDK headers contain intentional alignment padding. Treat those headers as
    # external, preserving /W4 /WX for all Screph source and shared ABI headers.
    $compileArgs = @("/nologo", "/c", "/kernel", "/Zl", "/GS", "/W4", "/WX", "/X", "/external:W0",
        "/D_AMD64_", "/DAMD64", "/D_WIN64", "/D_WIN32_WINNT=0x0A00", "/DNTDDI_VERSION=0x0A00000B",
        "/DKMDF_VERSION_MAJOR=1", "/DKMDF_VERSION_MINOR=33", "/external:I$kmInclude",
        "/external:I$sharedInclude", "/external:I$wdfInclude", "/external:I$ucrtInclude",
        "/external:I$vcInclude", "/Fo$object", $source)
    $linkArgs = @("/nologo", "/DRIVER", "/SUBSYSTEM:NATIVE", "/ENTRY:FxDriverEntry", "/NODEFAULTLIB",
        "/INTEGRITYCHECK", "/MANIFEST:NO", "/MACHINE:X64", "/OUT:$binary", "/LIBPATH:$kmLib",
        "/LIBPATH:$wdfLib", $object, "ntoskrnl.lib", "hal.lib", "wmilib.lib", "BufferOverflowFastFailK.lib",
        "WdfDriverEntry.lib", "WdfLdr.lib", "vhfkm.lib")
    if ($Configuration -eq "Debug") {
        $compileArgs += @("/Od", "/Zi", "/DDBG=1", "/Fd$(Join-Path $outputDir 'ScrephVhf-compile.pdb')")
        $linkArgs += @("/DEBUG", "/PDB:$(Join-Path $outputDir 'ScrephVhf.pdb')")
    } else { $compileArgs += "/O2" }
    & $compiler @compileArgs
    if ($LASTEXITCODE -ne 0) { throw "VHF source compile failed with exit code $LASTEXITCODE" }
    & $linker @linkArgs
    if ($LASTEXITCODE -ne 0) { throw "VHF source link failed with exit code $LASTEXITCODE" }
    $inf = Join-Path $outputDir "screph_vhf.inf"
    Copy-Item -LiteralPath (Join-Path $driverRoot "screph_vhf.inx") -Destination $inf
    & $stampinf -f $inf -a amd64 -k $KmdfVersion -d 10/24/2026 -v 0.1.0.0
    if ($LASTEXITCODE -ne 0) { throw "StampInf failed with exit code $LASTEXITCODE" }
    & $infverif /w $inf
    if ($LASTEXITCODE -ne 0) { throw "InfVerif /w failed with exit code $LASTEXITCODE" }
    Write-Output "Unsigned source-check binary and verified INF: $outputDir. Catalog/signing/install and runtime qualification were not performed."
    return
}
$targets = Join-Path $SdkRoot "build\$KitVersion\WindowsDriver.common.targets"
foreach ($required in @($msbuild, $targets)) {
    if (-not (Test-Path -LiteralPath $required)) { throw "Required installed WDK/MSBuild path is missing: $required" }
}
$sdkDirectory = $SdkRoot.TrimEnd('\') + '\'
$msbuildArgs = @((Join-Path $driverRoot "screph_vhf.vcxproj"), "/t:Rebuild", "/m",
    "/p:Configuration=$Configuration", "/p:Platform=x64", "/p:KmdfVersion=$KmdfVersion",
    "/p:WindowsTargetPlatformVersion=$KitVersion", "/p:WindowsSdkDir=$sdkDirectory",
    "/p:UniversalCRTSdkDir=$sdkDirectory", "/p:WDKContentRoot=$sdkDirectory", "/p:WDKBuildFolder=$KitVersion")
& $msbuild @msbuildArgs
if ($LASTEXITCODE -ne 0) { throw "VHF driver build failed with exit code $LASTEXITCODE" }

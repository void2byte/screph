$ErrorActionPreference = "Stop"

function Write-JsonResult {
    param([object]$Result)
    $Result | ConvertTo-Json -Depth 8 -Compress
    exit 0
}

function Get-JsonValue {
    param([object]$Object, [string]$Name, [object]$Default)
    if ($null -eq $Object) { return $Default }
    if ($Object.PSObject.Properties.Name -contains $Name) {
        $value = $Object.$Name
        if ($null -ne $value) { return $value }
    }
    return $Default
}

function Get-BoolProperty {
    param([System.Windows.Automation.AutomationElement]$Element, [object]$Property, [bool]$Default)
    try {
        return [bool]$Element.GetCurrentPropertyValue($Property, $true)
    } catch {
        return $Default
    }
}

function Get-PatternFlag {
    param([System.Windows.Automation.AutomationElement]$Element, [object]$Property)
    try {
        return [bool]$Element.GetCurrentPropertyValue($Property, $true)
    } catch {
        return $false
    }
}

function Get-ElementKey {
    param([System.Windows.Automation.AutomationElement]$Element)
    try {
        $runtimeId = $Element.GetRuntimeId()
        if ($runtimeId -and $runtimeId.Length -gt 0) {
            return ($runtimeId -join ".")
        }
    } catch {
    }
    $rect = $Element.Current.BoundingRectangle
    return "{0}:{1}:{2}:{3}:{4}:{5}" -f `
        $Element.Current.ControlType.ProgrammaticName, `
        $Element.Current.ClassName, `
        [int]($rect.X / 8), `
        [int]($rect.Y / 8), `
        [int]($rect.Width / 8), `
        [int]($rect.Height / 8)
}

function Get-CodeWindow {
    param([string]$Workspace)

    $root = [System.Windows.Automation.AutomationElement]::RootElement
    $children = $root.FindAll(
        [System.Windows.Automation.TreeScope]::Children,
        [System.Windows.Automation.Condition]::TrueCondition
    )
    $windows = @()
    for ($i = 0; $i -lt $children.Count; $i++) {
        $element = $children.Item($i)
        try {
            $pid = [int]$element.Current.ProcessId
            if ($pid -le 0) { continue }
            $process = Get-Process -Id $pid -ErrorAction Stop
            if ($process.ProcessName -notmatch "^Code") { continue }
            $rect = $element.Current.BoundingRectangle
            if ($rect.Width -lt 200 -or $rect.Height -lt 200) { continue }
            if (Get-BoolProperty $element ([System.Windows.Automation.AutomationElement]::IsOffscreenProperty) $true) { continue }
            $score = 10
            $title = [string]$element.Current.Name
            if ($Workspace -and $title -like "*$Workspace*") { $score += 20 }
            if ($title -like "*Visual Studio Code*") { $score += 10 }
            $windows += [pscustomobject]@{
                Element = $element
                ProcessId = $pid
                Score = $score
                Rect = $rect
                TitlePresent = [bool]$title
            }
        } catch {
        }
    }

    try {
        Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class ScrephUiaWin32 {
  [DllImport("user32.dll")]
  public static extern IntPtr GetForegroundWindow();
}
"@
        $foregroundHandle = [ScrephUiaWin32]::GetForegroundWindow()
        if ($foregroundHandle -ne [IntPtr]::Zero) {
            $foreground = [System.Windows.Automation.AutomationElement]::FromHandle($foregroundHandle)
            $foregroundPid = [int]$foreground.Current.ProcessId
            foreach ($window in $windows) {
                if ($window.ProcessId -eq $foregroundPid) {
                    return $window.Element
                }
            }
        }
    } catch {
    }

    if ($windows.Count -eq 1) { return $windows[0].Element }
    if ($windows.Count -gt 1) {
        $best = $windows | Sort-Object -Property Score -Descending | Select-Object -First 2
        if ($best.Count -eq 1 -or $best[0].Score -gt $best[1].Score) {
            return $best[0].Element
        }
        throw "ambiguous_code_window"
    }
    throw "no_code_window"
}

function Find-ComposerCandidate {
    param([System.Windows.Automation.AutomationElement]$Window)

    $windowRect = $Window.Current.BoundingRectangle
    $conditions = [System.Windows.Automation.Condition[]]@(
        ([System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
            [System.Windows.Automation.ControlType]::Edit
        )),
        ([System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
            [System.Windows.Automation.ControlType]::Document
        )),
        ([System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
            [System.Windows.Automation.ControlType]::Custom
        ))
    )
    $condition = [System.Windows.Automation.OrCondition]::new($conditions)
    $elements = $Window.FindAll([System.Windows.Automation.TreeScope]::Descendants, $condition)
    $best = $null
    $scanned = 0

    for ($i = 0; $i -lt $elements.Count; $i++) {
        $element = $elements.Item($i)
        $scanned += 1
        try {
            $rect = $element.Current.BoundingRectangle
            if ($rect.Width -lt 120 -or $rect.Height -lt 18 -or $rect.Height -gt 280) { continue }
            if (Get-BoolProperty $element ([System.Windows.Automation.AutomationElement]::IsOffscreenProperty) $true) { continue }
            if (-not (Get-BoolProperty $element ([System.Windows.Automation.AutomationElement]::IsEnabledProperty) $false)) { continue }

            $score = 0
            $signals = @()
            $controlType = $element.Current.ControlType
            if ($controlType -eq [System.Windows.Automation.ControlType]::Edit) {
                $score += 30; $signals += "edit"
            } elseif ($controlType -eq [System.Windows.Automation.ControlType]::Document) {
                $score += 15; $signals += "document"
            } else {
                $score += 5; $signals += "custom"
            }

            $focusable = Get-BoolProperty $element ([System.Windows.Automation.AutomationElement]::IsKeyboardFocusableProperty) $false
            $focused = Get-BoolProperty $element ([System.Windows.Automation.AutomationElement]::HasKeyboardFocusProperty) $false
            if ($focusable -or $focused) { $score += 20; $signals += "focusable" }
            if (Get-PatternFlag $element ([System.Windows.Automation.AutomationElement]::IsTextPatternAvailableProperty)) {
                $score += 15; $signals += "textPattern"
            }
            if (Get-PatternFlag $element ([System.Windows.Automation.AutomationElement]::IsValuePatternAvailableProperty)) {
                $score += 15; $signals += "valuePattern"
            }

            $centerX = $rect.X + ($rect.Width / 2.0)
            $centerY = $rect.Y + ($rect.Height / 2.0)
            $relativeX = ($centerX - $windowRect.X) / [Math]::Max($windowRect.Width, 1)
            $relativeY = ($centerY - $windowRect.Y) / [Math]::Max($windowRect.Height, 1)
            if ($relativeY -ge 0.50) { $score += 20; $signals += "lowerHalf" }
            if ($relativeX -le 0.42 -or $relativeX -ge 0.58) { $score += 15; $signals += "sidebarBand" }
            if ($rect.Width -ge 180) { $score += 10; $signals += "wide" }

            $name = ([string]$element.Current.Name).ToLowerInvariant()
            if ($name -match "ask|message|prompt|codex|chatgpt|composer|reply|сообщ|запрос") {
                $score += 20; $signals += "labelHint"
            }

            if ($score -lt 70) { continue }
            $candidate = [pscustomobject]@{
                Key = Get-ElementKey $element
                Score = $score
                ControlType = $controlType.ProgrammaticName
                ClassName = [string]$element.Current.ClassName
                Rect = @{
                    x = [int]$rect.X
                    y = [int]$rect.Y
                    w = [int]$rect.Width
                    h = [int]$rect.Height
                }
                Signals = $signals
            }
            if ($null -eq $best -or $candidate.Score -gt $best.Score) {
                $best = $candidate
            }
        } catch {
        }
    }

    return [pscustomobject]@{
        Candidate = $best
        ElementsScanned = $scanned
    }
}

$started = Get-Date
$raw = [Console]::In.ReadToEnd()
$request = if ($raw.Trim()) { $raw | ConvertFrom-Json } else { [pscustomobject]@{} }
$timeoutMs = [int](Get-JsonValue $request "timeoutMs" 15000)
$stableMs = [int](Get-JsonValue $request "stableMs" 700)
$workspace = [string](Get-JsonValue $request "workspace" "")

try {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    $window = Get-CodeWindow -Workspace $workspace
    $deadline = (Get-Date).AddMilliseconds($timeoutMs)
    $lastKey = ""
    $stableSince = $null
    $lastScan = $null

    while ((Get-Date) -lt $deadline) {
        $scan = Find-ComposerCandidate -Window $window
        $lastScan = $scan
        if ($null -ne $scan.Candidate) {
            if ($scan.Candidate.Key -eq $lastKey) {
                if ($null -eq $stableSince) { $stableSince = Get-Date }
                $stableFor = ((Get-Date) - $stableSince).TotalMilliseconds
                if ($stableFor -ge $stableMs) {
                    Write-JsonResult @{
                        ready = $true
                        status = "ready"
                        method = "uia"
                        confidence = [Math]::Min(1.0, $scan.Candidate.Score / 100.0)
                        elapsedMs = [int](((Get-Date) - $started).TotalMilliseconds)
                        diagnostics = @{
                            candidate = $scan.Candidate
                            elementsScanned = $scan.ElementsScanned
                        }
                    }
                }
            } else {
                $lastKey = $scan.Candidate.Key
                $stableSince = Get-Date
            }
        } else {
            $lastKey = ""
            $stableSince = $null
        }
        Start-Sleep -Milliseconds 250
    }

    Write-JsonResult @{
        ready = $false
        status = "timeout"
        method = "uia"
        details = "No stable visible composer-like UIA element was found."
        elapsedMs = [int](((Get-Date) - $started).TotalMilliseconds)
        diagnostics = @{
            elementsScanned = if ($lastScan) { $lastScan.ElementsScanned } else { 0 }
            candidate = if ($lastScan) { $lastScan.Candidate } else { $null }
        }
    }
} catch {
    Write-JsonResult @{
        ready = $false
        status = "error"
        method = "uia"
        details = $_.Exception.Message
        elapsedMs = [int](((Get-Date) - $started).TotalMilliseconds)
    }
}

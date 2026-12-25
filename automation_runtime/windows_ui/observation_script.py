"""Fixed read-only UIA helper, hosted by the system Windows PowerShell.

The script is embedded so packaged and source runs use exactly the same helper.
Requests are JSON data on stdin, never interpolated into executable code.
"""

UIA_OBSERVER_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
function Emit($value) {
    [Console]::Out.WriteLine((ConvertTo-Json -InputObject $value -Depth 12 -Compress))
    [Console]::Out.Flush()
}
function ShortText($value) {
    $text = [string]$value
    $truncated = $text.Length -ge 256
    if ($truncated) {
        # Reserve a code unit below the Python-side selector limit and never
        # split a UTF-16 surrogate pair.
        $length = 255
        if ([char]::IsHighSurrogate($text[$length - 1])) { $length-- }
        $text = $text.Substring(0, $length)
    }
    return [pscustomobject]@{ text = $text; truncated = $truncated }
}
function InsideRegion($rect, $region) {
    return (-not $rect.IsEmpty -and $rect.Width -gt 0 -and $rect.Height -gt 0 `
        -and $rect.Left -ge $region[0] -and $rect.Top -ge $region[1] `
        -and $rect.Right -le ($region[0] + $region[2]) `
        -and $rect.Bottom -le ($region[1] + $region[3]))
}
function Describe($element, $region) {
    $info = $element.Current
    $rect = $info.BoundingRectangle
    $node = @{
        process_id = $info.ProcessId
        native_window_handle = $info.NativeWindowHandle
        control_type = $info.ControlType.ProgrammaticName
        is_password = $info.IsPassword
        is_enabled = $info.IsEnabled
        bounds = @($rect.X, $rect.Y, $rect.Width, $rect.Height)
    }
    if (-not $info.IsPassword -and (InsideRegion $rect $region)) {
        $name = ShortText $info.Name
        $automationId = ShortText $info.AutomationId
        $className = ShortText $info.ClassName
        $node.name = $name.text
        $node.automation_id = $automationId.text
        $node.class_name = $className.text
        if ($name.truncated -or $automationId.truncated -or $className.truncated) {
            $node.labels_truncated = $true
        }
    } else {
        $node.labels_omitted = $true
    }
    return $node
}
try {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    Add-Type -AssemblyName WindowsBase
    Emit @{kind='ready'}
} catch {
    Emit @{kind='unavailable'; reason='uia_initialization_failed'}
    exit 1
}
while ($null -ne ($line = [Console]::In.ReadLine())) {
    $request = $null
    try {
        $request = ConvertFrom-Json -InputObject $line
        $started = [DateTime]::UtcNow.ToString('o')
        if ($request.mode -eq 'point') {
            $point = [System.Windows.Point]::new([double]$request.x, [double]$request.y)
            $element = [System.Windows.Automation.AutomationElement]::FromPoint($point)
        } elseif ($request.mode -eq 'focus') {
            $element = [System.Windows.Automation.AutomationElement]::FocusedElement
        } else { throw 'Invalid observation mode' }
        $result = @{kind='result'; request_id=$request.request_id; status='unavailable';
            reason='element_unavailable'; observation_started_at_utc=$started}
        if ($null -ne $element) {
            $bounds = $element.Current.BoundingRectangle
            $region = $request.region
            # A keyboard focus outside the recorded region must not disclose labels.
            $inside = InsideRegion $bounds $region
            if (-not $inside) {
                $result.reason = 'outside_capture_region'
            } elseif ($element.Current.IsPassword) {
                $result.status = 'protected'
                $result.reason = 'password_element'
            } else {
                $parents = @()
                $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
                $current = $element
                $matchedWindow = ($null -eq $request.expected_window) -or `
                    ($element.Current.NativeWindowHandle -eq $request.expected_window.hwnd)
                $reachedWindow = ($element.Current.ControlType -eq [System.Windows.Automation.ControlType]::Window)
                for ($i = 0; $i -lt 8 -and -not $reachedWindow; $i++) {
                    $parent = $walker.GetParent($current)
                    if ($null -eq $parent -or $parent.Current.ProcessId -ne $element.Current.ProcessId) { break }
                    $parents += $parent
                    if ($null -ne $request.expected_window -and $parent.Current.NativeWindowHandle -eq $request.expected_window.hwnd) {
                        $matchedWindow = $true
                    }
                    $reachedWindow = ($parent.Current.ControlType -eq [System.Windows.Automation.ControlType]::Window)
                    $current = $parent
                }
                if (-not $matchedWindow -or ($null -ne $request.expected_window -and `
                    $element.Current.ProcessId -ne $request.expected_window.process_id)) {
                    $result.reason = 'capture_window_mismatch'
                } else {
                    $result.status = 'ok'
                    $result.Remove('reason')
                    $result.target = Describe $element $region
                    $result.ancestors = @()
                    foreach ($parent in $parents) { $result.ancestors += (Describe $parent $region) }
                    $result.ancestor_path_complete = $reachedWindow
                }
            }
        }
        $result.observed_at_utc = [DateTime]::UtcNow.ToString('o')
        Emit $result
    } catch {
        # Do not serialize provider exceptions: they can contain window text.
        Emit @{kind='result'; request_id=$request.request_id; status='unavailable'; reason='uia_read_failed'}
    }
}
"""

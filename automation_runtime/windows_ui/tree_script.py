"""Finite ControlView metadata inspection; no Invoke/Value/Text/input calls."""

UIA_TREE_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
function Emit($value) {
    [Console]::Out.WriteLine((ConvertTo-Json -InputObject $value -Depth 8 -Compress))
}
function Matches($element, $selector) {
    $i = $element.Current
    if ($i.IsPassword -or $i.ControlType.ProgrammaticName -cne $selector.control_type) { return $false }
    if ($selector.automation_id -and $i.AutomationId -cne $selector.automation_id) { return $false }
    if ($selector.name -and $i.Name -cne $selector.name) { return $false }
    if ($selector.class_name -and $i.ClassName -cne $selector.class_name) { return $false }
    return $true
}
function Label([string]$text) {
    $truncated = $text.Length -gt 255
    $length = [Math]::Min(255, $text.Length)
    if ($length -gt 0 -and [char]::IsHighSurrogate($text[$length-1])) { $length--; $truncated=$true }
    $label = $text.Substring(0,$length)
    for ($j=0; $j -lt $label.Length; $j++) {
        if ($label[$j] -eq [char]0) { throw 'invalid_label' }
        if ([char]::IsHighSurrogate($label[$j])) {
            if ($j+1 -ge $label.Length -or -not [char]::IsLowSurrogate($label[$j+1])) { throw 'invalid_label' }
            $j++
        } elseif ([char]::IsLowSurrogate($label[$j])) { throw 'invalid_label' }
    }
    return @{text=$label; truncated=$truncated}
}
try {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    Add-Type -AssemblyName WindowsBase
    $request = ConvertFrom-Json -InputObject ([Console]::In.ReadLine())
    if ($request.max_nodes -isnot [int] -or $request.max_nodes -lt 1 -or $request.max_nodes -gt 2048 -or
        $request.max_depth -isnot [int] -or $request.max_depth -lt 0 -or $request.max_depth -gt 32) { throw 'invalid_limits' }
    $result = @{request_id=$request.request_id; status='not_found'; reason='window_not_found'; window=$null; nodes=@()}
    $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
    $root = [System.Windows.Automation.AutomationElement]::RootElement
    $window = $null
    $child = $walker.GetFirstChild($root)
    $count = 0
    while ($null -ne $child) {
        $count++
        if ($count -gt 128) { $result.status='incomplete'; $result.reason='window_limit'; break }
        if (Matches $child $request.window) {
            if ($null -ne $window) { $result.status='ambiguous'; $result.reason='multiple_windows'; break }
            $window = $child
        }
        $child = $walker.GetNextSibling($child)
    }
    if ($result.status -eq 'not_found' -and $null -ne $window) {
        if (-not (Matches $window $request.window)) { throw 'window_changed' }
        $pidScope = $window.Current.ProcessId
        if ($pidScope -le 0) { throw 'process_unavailable' }
        $result.window = @{process_id=$pidScope; native_window_handle=$window.Current.NativeWindowHandle}
        $result.status='complete'; $result.reason=''
        $queue = New-Object System.Collections.Queue
        $queue.Enqueue(@{element=$window; depth=0; parent=$null; path=@()})
        $scheduled = 1
        while ($queue.Count -gt 0) {
            $entry = $queue.Dequeue()
            $element = $entry.element
            $info = $element.Current
            if ($info.ProcessId -ne $pidScope) { throw 'process_changed' }
            if ($info.IsPassword) { $result.status='incomplete'; $result.reason='protected_control'; break }
            $name = Label $info.Name
            $aid = Label $info.AutomationId
            $class = Label $info.ClassName
            $rect = $info.BoundingRectangle
            $bounds = $null
            if (-not $rect.IsEmpty -and $rect.Width -gt 0 -and $rect.Height -gt 0) {
                $bounds = @($rect.X,$rect.Y,$rect.Width,$rect.Height)
            }
            $selected = $null
            $pattern = $null
            if ($element.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$pattern)) {
                $selected = $pattern.Current.IsSelected
            }
            $verticallyScrollable = $null
            $verticalScrollPercent = $null
            $horizontallyScrollable = $null
            if ($info.ControlType.ProgrammaticName -in @('ControlType.List','ControlType.Pane')) {
                $scrollPattern = $null
                if ($element.TryGetCurrentPattern([System.Windows.Automation.ScrollPattern]::Pattern, [ref]$scrollPattern)) {
                    $verticallyScrollable = $scrollPattern.Current.VerticallyScrollable
                    $verticalScrollPercent = $scrollPattern.Current.VerticalScrollPercent
                    $horizontallyScrollable = $scrollPattern.Current.HorizontallyScrollable
                }
            }
            $index = $result.nodes.Count
            $result.nodes += @{
                index=$index; parent_index=$entry.parent; path=@($entry.path)
                control_type=$info.ControlType.ProgrammaticName
                automation_id=$aid.text; name=$name.text; class_name=$class.text
                labels_truncated=($name.truncated -or $aid.truncated -or $class.truncated)
                bounds=$bounds; is_enabled=$info.IsEnabled; is_offscreen=$info.IsOffscreen; is_selected=$selected
                vertically_scrollable=$verticallyScrollable; vertical_scroll_percent=$verticalScrollPercent
                horizontally_scrollable=$horizontallyScrollable
            }
            $next = $walker.GetFirstChild($element)
            $ordinal = 0
            while ($null -ne $next) {
                if ($next.Current.ProcessId -eq $pidScope) {
                    if ($entry.depth -ge $request.max_depth) {
                        $result.status='incomplete'; $result.reason='depth_limit'; break
                    }
                    $scheduled++
                    if ($scheduled -gt $request.max_nodes) {
                        $result.status='incomplete'; $result.reason='node_limit'; break
                    }
                    $queue.Enqueue(@{element=$next; depth=($entry.depth+1); parent=$index; path=@($entry.path)+@($ordinal)})
                }
                $ordinal++
                # Bound skipped foreign siblings as well as included nodes.
                $count++
                if ($count -gt 4096) { $result.status='incomplete'; $result.reason='walk_limit'; break }
                $next = $walker.GetNextSibling($next)
            }
            if ($result.status -eq 'incomplete') { break }
        }
        if (-not (Matches $window $request.window) -or $window.Current.ProcessId -ne $pidScope) { throw 'window_changed' }
    }
    Emit $result
} catch {
    Emit @{request_id=$request.request_id; status='unavailable'; reason='uia_read_failed'; window=$null; nodes=@()}
}
"""

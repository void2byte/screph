"""Bounded, read-only ControlView search. No input, patterns or Value/Text reads."""

UIA_SEARCH_SCRIPT = r"""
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
function Same($left, $right) {
    return [System.Windows.Automation.Automation]::Compare($left, $right)
}
function PathMatches($element, $window, $locator, $walker) {
    if (Same $element $window) { return (@($locator.ancestors).Count -eq 0) }
    $current = $walker.GetParent($element)
    foreach ($selector in $locator.ancestors) {
        if ($null -eq $current -or (Same $current $window) -or -not (Matches $current $selector)) { return $false }
        $current = $walker.GetParent($current)
    }
    return ($null -ne $current -and (Same $current $window))
}
try {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    Add-Type -AssemblyName WindowsBase
    $request = ConvertFrom-Json -InputObject ([Console]::In.ReadLine())
    $locator = $request.locator
    $result = @{request_id=$request.request_id; status='not_found'; reason='window_not_found'; candidates=@()}
    $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
    $root = [System.Windows.Automation.AutomationElement]::RootElement
    $window = $null
    $child = $walker.GetFirstChild($root)
    $count = 0
    while ($null -ne $child) {
        $count++
        if ($count -gt 128) { $result.status='incomplete'; $result.reason='window_limit'; break }
        if (Matches $child $locator.window) {
            if ($null -ne $window) { $result.status='ambiguous'; $result.reason='multiple_windows'; break }
            $window = $child
        }
        $child = $walker.GetNextSibling($child)
    }
    if ($result.status -eq 'not_found' -and $null -ne $window) {
        $result.reason='element_not_found'
        $queue = New-Object System.Collections.Queue
        $queue.Enqueue(@{element=$window; depth=0})
        $visited = 0
        $scheduled = 1
        $pidScope = $window.Current.ProcessId
        $limited = $false
        while ($queue.Count -gt 0) {
            $entry = $queue.Dequeue()
            $element = $entry.element
            $visited++
            if ($visited -gt 2048) { $limited=$true; break }
            if ($element.Current.ProcessId -ne $pidScope) { continue }
            if ((Matches $element $locator.target) -and (PathMatches $element $window $locator $walker)) {
                $info = $element.Current
                $rect = $info.BoundingRectangle
                if ($rect.IsEmpty -or $rect.Width -le 0 -or $rect.Height -le 0) {
                    $result.status='unavailable'; $result.reason='bounds_unavailable'; break
                }
                $result.candidates += @{
                    bounds=@($rect.X,$rect.Y,$rect.Width,$rect.Height)
                    is_enabled=$info.IsEnabled; is_offscreen=$info.IsOffscreen
                }
                if ($result.candidates.Count -ge 2) {
                    $result.status='ambiguous'; $result.reason='multiple_elements'; break
                }
            }
            $next = $walker.GetFirstChild($element)
            if ($null -ne $next -and $entry.depth -ge 32) { $limited=$true; break }
            while ($null -ne $next) {
                $scheduled++
                if ($scheduled -gt 2048) { $limited=$true; break }
                $queue.Enqueue(@{element=$next; depth=($entry.depth+1)})
                $next = $walker.GetNextSibling($next)
            }
            if ($limited) { break }
        }
        if ($limited) { $result.status='incomplete'; $result.reason='tree_limit' }
        elseif ($result.status -eq 'not_found' -and $result.candidates.Count -eq 1) {
            $result.status='matched'; $result.reason=''
        }
    }
    Emit $result
} catch {
    Emit @{request_id=$request.request_id; status='unavailable'; reason='uia_read_failed'; candidates=@()}
}
"""

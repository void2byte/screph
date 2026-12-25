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

function Send-CdpMessage {
    param(
        [System.Net.WebSockets.ClientWebSocket]$Socket,
        [object]$Message
    )
    $json = $Message | ConvertTo-Json -Depth 12 -Compress
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($json)
    $segment = [System.ArraySegment[byte]]::new($bytes)
    $Socket.SendAsync(
        $segment,
        [System.Net.WebSockets.WebSocketMessageType]::Text,
        $true,
        [System.Threading.CancellationToken]::None
    ).GetAwaiter().GetResult()
}

function Receive-CdpMessage {
    param([System.Net.WebSockets.ClientWebSocket]$Socket)
    $buffer = New-Object byte[] 131072
    $builder = New-Object System.Text.StringBuilder
    do {
        $segment = [System.ArraySegment[byte]]::new($buffer)
        $result = $Socket.ReceiveAsync(
            $segment,
            [System.Threading.CancellationToken]::None
        ).GetAwaiter().GetResult()
        if ($result.Count -gt 0) {
            [void]$builder.Append(
                [System.Text.Encoding]::UTF8.GetString($buffer, 0, $result.Count)
            )
        }
    } while (-not $result.EndOfMessage)
    return $builder.ToString() | ConvertFrom-Json
}

function Invoke-CdpEvaluate {
    param(
        [string]$WebSocketUrl,
        [string]$Expression
    )
    $socket = [System.Net.WebSockets.ClientWebSocket]::new()
    try {
        $socket.ConnectAsync(
            [Uri]$WebSocketUrl,
            [System.Threading.CancellationToken]::None
        ).GetAwaiter().GetResult()
        Send-CdpMessage $socket @{
            id = 1
            method = "Runtime.enable"
        }
        Send-CdpMessage $socket @{
            id = 2
            method = "Runtime.evaluate"
            params = @{
                expression = $Expression
                returnByValue = $true
                awaitPromise = $false
            }
        }
        while ($true) {
            $message = Receive-CdpMessage $socket
            if ($message.id -eq 2) {
                if ($message.result.exceptionDetails) {
                    return @{
                        ready = $false
                        status = "exception"
                        details = [string]$message.result.exceptionDetails.text
                    }
                }
                $value = $message.result.result.value
                if ($null -ne $value) {
                    return $value
                }
                return @{
                    ready = $false
                    status = "no_value"
                }
            }
        }
    } finally {
        try {
            $socket.Dispose()
        } catch {
        }
    }
}

$probeExpression = @'
(() => {
  const selectors = [
    "textarea",
    "[contenteditable='true']",
    "[role='textbox']",
    "input[type='text']",
    "input:not([type])",
    "[aria-multiline='true']"
  ];
  const nodes = [];
  for (const selector of selectors) {
    try {
      nodes.push(...document.querySelectorAll(selector));
    } catch (_) {}
  }
  function visible(el) {
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    return rect.width >= 120 &&
      rect.height >= 18 &&
      rect.height <= 280 &&
      style.visibility !== "hidden" &&
      style.display !== "none" &&
      Number(style.opacity || "1") > 0.05;
  }
  function enabled(el) {
    return !el.disabled &&
      el.getAttribute("aria-disabled") !== "true" &&
      !el.readOnly;
  }
  function score(el) {
    const rect = el.getBoundingClientRect();
    const text = [
      el.getAttribute("aria-label"),
      el.getAttribute("placeholder"),
      el.getAttribute("data-testid"),
      el.getAttribute("role"),
      String(el.className || "")
    ].filter(Boolean).join(" ").toLowerCase();
    let value = 0;
    if (visible(el)) value += 30;
    if (enabled(el)) value += 30;
    if (rect.top > window.innerHeight * 0.50) value += 20;
    if (rect.width >= 180) value += 10;
    if (/codex|chatgpt|ask|message|prompt|composer|reply|сообщ|запрос/.test(text)) value += 20;
    return value;
  }
  const candidates = nodes
    .filter(el => visible(el) && enabled(el))
    .map(el => {
      const rect = el.getBoundingClientRect();
      return {
        tag: el.tagName,
        role: el.getAttribute("role") || "",
        rect: { x: Math.round(rect.x), y: Math.round(rect.y), w: Math.round(rect.width), h: Math.round(rect.height) },
        score: score(el),
        labelPresent: Boolean(el.getAttribute("aria-label") || el.getAttribute("placeholder"))
      };
    })
    .sort((a, b) => b.score - a.score);
  const best = candidates[0] || null;
  return {
    ready: Boolean(best && best.score >= 70),
    status: best && best.score >= 70 ? "ready" : "no_composer_candidate",
    method: "cdp",
    confidence: best ? Math.min(1, best.score / 100) : 0,
    diagnostics: {
      count: candidates.length,
      best,
      titlePresent: Boolean(document.title),
      hrefKind: location.href && location.href.indexOf("vscode-webview") >= 0 ? "vscode-webview" : "other"
    }
  };
})()
'@

$started = Get-Date
$raw = [Console]::In.ReadToEnd()
$request = if ($raw.Trim()) { $raw | ConvertFrom-Json } else { [pscustomobject]@{} }
$timeoutMs = [int](Get-JsonValue $request "timeoutMs" 15000)
$port = [int](Get-JsonValue $request "cdpPort" 9333)
$deadline = (Get-Date).AddMilliseconds($timeoutMs)
$lastResult = $null

try {
    while ((Get-Date) -lt $deadline) {
        $targetsJson = (New-Object System.Net.WebClient).DownloadString("http://127.0.0.1:$port/json/list")
        $targets = $targetsJson | ConvertFrom-Json
        foreach ($target in @($targets)) {
            $url = [string]$target.url
            $title = [string]$target.title
            $ws = [string]$target.webSocketDebuggerUrl
            if (-not $ws) { continue }
            $haystack = ($url + " " + $title).ToLowerInvariant()
            if ($haystack -notmatch "vscode|webview|workbench|codex|chatgpt|openai") { continue }
            try {
                $result = Invoke-CdpEvaluate -WebSocketUrl $ws -Expression $probeExpression
                $lastResult = $result
                if ($result.ready) {
                    $result.elapsedMs = [int](((Get-Date) - $started).TotalMilliseconds)
                    Write-JsonResult $result
                }
            } catch {
                $lastResult = @{
                    ready = $false
                    status = "target_error"
                    details = $_.Exception.Message
                    method = "cdp"
                }
            }
        }
        Start-Sleep -Milliseconds 350
    }

    Write-JsonResult @{
        ready = $false
        status = "timeout"
        method = "cdp"
        details = "No DOM textbox/contenteditable candidate was found through CDP. Start VS Code with --remote-debugging-port=$port and keep Codex sidebar open."
        elapsedMs = [int](((Get-Date) - $started).TotalMilliseconds)
        diagnostics = @{
            lastResult = $lastResult
        }
    }
} catch {
    Write-JsonResult @{
        ready = $false
        status = "error"
        method = "cdp"
        details = $_.Exception.Message
        elapsedMs = [int](((Get-Date) - $started).TotalMilliseconds)
    }
}

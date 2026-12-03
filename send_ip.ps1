param(
    [string]$EnvFile = (Join-Path $PSScriptRoot ".env")
)

function Load-DotEnv([string]$Path) {
    $map = @{}
    if (-not (Test-Path -LiteralPath $Path)) {
        return $map
    }
    foreach ($rawLine in (Get-Content -LiteralPath $Path -Encoding UTF8)) {
        $line = $rawLine.Trim()
        if (-not $line -or $line.StartsWith("#")) { continue }
        $idx = $line.IndexOf("=")
        if ($idx -lt 1) { continue }
        $key = $line.Substring(0, $idx).Trim()
        $val = $line.Substring($idx + 1).Trim()
        if (($val.StartsWith('"') -and $val.EndsWith('"')) -or ($val.StartsWith("'") -and $val.EndsWith("'"))) {
            if ($val.Length -ge 2) {
                $val = $val.Substring(1, $val.Length - 2)
            }
        }
        $map[$key] = $val
    }
    return $map
}

function Get-Setting([hashtable]$EnvMap, [string]$Name, [string]$DefaultValue = "") {
    if ($EnvMap.ContainsKey($Name) -and -not [string]::IsNullOrWhiteSpace($EnvMap[$Name])) {
        return $EnvMap[$Name]
    }
    $envVal = [Environment]::GetEnvironmentVariable($Name)
    if (-not [string]::IsNullOrWhiteSpace($envVal)) {
        return $envVal.Trim()
    }
    return $DefaultValue
}

$dotenv = Load-DotEnv $EnvFile

$Token = Get-Setting $dotenv "TG_BOT_TOKEN"
$ChatID = Get-Setting $dotenv "TG_CHAT_ID"
$GoogleRelayUrl = Get-Setting $dotenv "GOOGLE_RELAY_URL"
$InterfaceAlias = Get-Setting $dotenv "INTERFACE_ALIAS" "Ethernet"
$FallbackGateway = Get-Setting $dotenv "FALLBACK_GATEWAY" "192.168.0.1"
$LocalProxyPortsRaw = Get-Setting $dotenv "LOCAL_PROXY_PORTS"
$LogPath = Get-Setting $dotenv "LOG_PATH" (Join-Path $PSScriptRoot "logs\send_ip.log")

$RelayWaitSeconds = 45
$relayWaitRaw = Get-Setting $dotenv "RELAY_WAIT_SECONDS" "45"
if ($relayWaitRaw -match '^\d+$') {
    $RelayWaitSeconds = [int]$relayWaitRaw
}

if ([string]::IsNullOrWhiteSpace($Token) -or $Token -eq "YOUR_TELEGRAM_BOT_TOKEN" -or
    [string]::IsNullOrWhiteSpace($ChatID) -or $ChatID -eq "YOUR_CHAT_ID") {
    Write-Error "TG_BOT_TOKEN and TG_CHAT_ID must be configured in .env or environment variables."
    exit 1
}

$logDir = Split-Path -Parent $LogPath
if ($logDir -and -not (Test-Path -LiteralPath $logDir)) {
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
}

function Write-Log([string]$Text) {
    $Line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') | $Text"
    Write-Host $Line
    Add-Content -Path $LogPath -Value $Line -Encoding UTF8 -ErrorAction SilentlyContinue
}

function Test-IsPublicIPv4([string]$ip) {
    if ($ip -notmatch '^\d{1,3}(\.\d{1,3}){3}$') { return $false }
    if ($ip -match '^(10\.|127\.|169\.254\.|192\.168\.)') { return $false }
    if ($ip -match '^172\.(1[6-9]|2\d|3[0-1])\.') { return $false }
    if ($ip -match '^100\.(6[4-9]|[7-9]\d|1[0-1]\d|12[0-7])\.') { return $false }
    return $true
}

function Test-LocalPortOpen([int]$Port, [int]$TimeoutMs = 150) {
    $tcp = $null
    try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $ar = $tcp.BeginConnect("127.0.0.1", $Port, $null, $null)
        if ($ar.AsyncWaitHandle.WaitOne($TimeoutMs, $false)) {
            $tcp.EndConnect($ar)
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        if ($tcp) { try { $tcp.Dispose() } catch {} }
    }
}

$localProxyPorts = @()
if (-not [string]::IsNullOrWhiteSpace($LocalProxyPortsRaw)) {
    foreach ($part in ($LocalProxyPortsRaw -split ",")) {
        $p = $part.Trim()
        if ($p -match '^\d+$') {
            $localProxyPorts += [int]$p
        }
    }
}

Write-Log "=========================================="
Write-Log "Start script"

[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

# 1. Получаем реальный внешний IP: сначала UPnP SOAP к шлюзу, затем резервные HTTP-сервисы
$gwIp = Get-NetRoute -InterfaceAlias $InterfaceAlias -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.DestinationPrefix -in @("0.0.0.0/0", "0.0.0.0/1") -and $_.NextHop -ne "0.0.0.0" } |
    Sort-Object RouteMetric | Select-Object -First 1 -ExpandProperty NextHop
if (-not $gwIp) { $gwIp = $FallbackGateway }

$upnpUrl = "http://${gwIp}:1900/ctl/IPConn"
$serviceType = "urn:schemas-upnp-org:service:WANIPConnection:1"
$getIpSoap = @"
<?xml version="1.0"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">
  <s:Body>
    <u:GetExternalIPAddress xmlns:u="$serviceType"></u:GetExternalIPAddress>
  </s:Body>
</s:Envelope>
"@

$IpServices = @("https://icanhazip.com", "https://ident.me", "https://api.ipify.org")
$IP = $null
$attempt = 0

while (-not $IP) {
    $attempt++
    try {
        $ipResp = Invoke-WebRequest -Uri $upnpUrl -Method Post -ContentType 'text/xml; charset="utf-8"' -Headers @{ SOAPAction = "`"${serviceType}#GetExternalIPAddress`"" } -Body $getIpSoap -TimeoutSec 3 -UseBasicParsing
        if ($ipResp.Content -match '<NewExternalIPAddress>([^<]+)</NewExternalIPAddress>') {
            $cand = $Matches[1].Trim()
            if (Test-IsPublicIPv4 $cand) {
                $IP = $cand
                Write-Log "Attempt ${attempt} - Real IP received via UPnP (${gwIp}): $IP"
                break
            }
        }
    } catch {}

    foreach ($url in $IpServices) {
        try {
            $rawIp = (Invoke-RestMethod -Uri $url -TimeoutSec 5 -UseBasicParsing).Trim()
            if (Test-IsPublicIPv4 $rawIp) {
                $IP = $rawIp
                Write-Log "Attempt ${attempt} - Real IP received from ${url}: $IP"
                break
            }
        } catch {}
    }
    if (-not $IP) {
        Write-Log "Attempt ${attempt} - Waiting for internet..."
        Start-Sleep -Seconds 4
    }
}

# 2. Отправка в Telegram Bot API с фолбэком на Google Apps Script Relay
$HtmlMessage = "<code>$IP</code>"
$PlainMessage = "$IP"
$sent = $false
$tgAttempt = 0
$htmlDeadline = (Get-Date).AddSeconds($RelayWaitSeconds)
$relayCooldownUntil = [DateTime]::MinValue

while (-not $sent) {
    $tgAttempt++

    $proxiesToTry = @()
    foreach ($port in $localProxyPorts) {
        if (Test-LocalPortOpen $port) {
            $proxiesToTry += "http://127.0.0.1:${port}"
        }
    }
    $proxiesToTry += ""

    foreach ($px in $proxiesToTry) {
        try {
            $tgUrl = "https://api.telegram.org/bot${Token}/sendMessage"
            $resp = if ($px) {
                & curl.exe -s --connect-timeout 3 --max-time 6 -x $px -X POST $tgUrl -d "chat_id=$ChatID" -d "parse_mode=HTML" --data-urlencode "text=$HtmlMessage"
            } else {
                & curl.exe -s --connect-timeout 3 --max-time 6 -X POST $tgUrl -d "chat_id=$ChatID" -d "parse_mode=HTML" --data-urlencode "text=$HtmlMessage"
            }
            if ("$resp" -match '"ok":true') {
                $sent = $true
                Write-Log "SUCCESS: Sent HTML via curl (proxy='$px') on attempt ${tgAttempt}!"
                break
            }
        } catch {}
    }
    if ($sent) { break }

    if (((Get-Date) -ge $htmlDeadline) -and ($GoogleRelayUrl -match '^https://script\.google\.com/') -and ((Get-Date) -ge $relayCooldownUntil)) {
        try {
            $encodedText = [uri]::EscapeDataString($PlainMessage)
            $relayFullUrl = "${GoogleRelayUrl}?token=${Token}&chat_id=${ChatID}&text=${encodedText}"
            $relayResp = Invoke-RestMethod -Uri $relayFullUrl -TimeoutSec 25 -UseBasicParsing
            if ($relayResp.ok -eq $true -or "$relayResp" -match '"ok":true') {
                $sent = $true
                Write-Log "SUCCESS: Sent plain IP via Google Relay (fallback) on attempt ${tgAttempt}!"
                break
            }
        } catch {
            Write-Log "Attempt ${tgAttempt} - Google Relay timeout/error, cooling down 90s..."
            $relayCooldownUntil = (Get-Date).AddSeconds(90)
        }
    }

    if (-not $sent) {
        Write-Log "Attempt ${tgAttempt} - Waiting for Telegram delivery (or Relay window)..."
        Start-Sleep -Seconds 5
    }
}

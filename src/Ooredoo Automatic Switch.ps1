param([switch]$Install, [switch]$Worker, [switch]$Test, [switch]$ProbeOnly)

$ErrorActionPreference = 'Stop'
$taskName = 'Wi-Fi and Ooredoo Automatic Switch'
$installDir = Join-Path $env:ProgramFiles 'Ooredoo Automatic Switch'
$wifiId = [guid]'__WIFI_GUID__'
$phoneId = [guid]'__USB_GUID__'
$markerMetric = 12001
$workerVersion = 7
$panId = [guid]'__PAN_GUID__'
$panOnly = $false
$nextPanCheck = [datetime]::MinValue
$lastTransport = ''
$wifiName = ''
$nextName = [datetime]::MinValue
$powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

function Get-Decision($Wifi, $Phone, [bool]$UsingPhone) {
    if (!$Phone.OK) {
        if ($UsingPhone -and $Phone.SecondaryOK -and !$Wifi.OK) { return 'phone' }
        return 'wifi'
    }
    if (!$Wifi.OK) {
        if ($Wifi.SecondaryOK) { return 'wifi' }
        if (!$Wifi.SecondaryChecked -or !$Phone.SecondaryOK) {
            if ($UsingPhone) { return 'phone' }
            return 'wifi'
        }
        return 'phone'
    }
    if ($UsingPhone) {
        if ($Wifi.Mbps -ge 7 -or $Wifi.Mbps -ge $Phone.Mbps * 0.8) { return 'wifi' }
        return 'phone'
    }
    if ($Wifi.Mbps -lt 5 -and $Phone.Mbps -ge 6 -and $Phone.Mbps -ge $Wifi.Mbps * 1.4) {
        return 'phone'
    }
    return 'wifi'
}

function Get-MobileProbeMode($Wifi, [bool]$UsingPhone, $State, [datetime]$Now, [bool]$Managed) {
    if (!$Managed) {
        $State.WiFiSlow = 0
        $State.Inadequate = 0
        $State.ProbeAfter = [datetime]::MinValue
        return 'none'
    }
    if (!$Wifi.OK -or $Wifi.Mbps -ge 5) {
        $State.WiFiSlow = 0
        $State.Inadequate = 0
        $State.ProbeAfter = [datetime]::MinValue
    } else {
        $State.WiFiSlow = [math]::Min(3, $State.WiFiSlow + 1)
    }
    if (!$Wifi.OK -and $Wifi.SecondaryChecked -and !$Wifi.SecondaryOK) { return 'reachability' }
    if ($UsingPhone) {
        if (!$Wifi.OK -or $Wifi.Mbps -ge 7) { return 'reachability' }
        return 'speed'
    }
    if ($State.WiFiSlow -ge 2 -and $Now -ge $State.ProbeAfter) { return 'speed' }
    return 'none'
}

function Update-MobileProbeCooldown($State, [string]$Decision, [string]$Mode, [bool]$UsingPhone, [datetime]$Now) {
    if ($Mode -ne 'speed' -or $UsingPhone) { return }
    if ($Decision -eq 'phone') {
        $State.Inadequate = 0
        return
    }
    $State.Inadequate++
    if ($State.Inadequate -ge 2) {
        $State.ProbeAfter = $Now.AddSeconds(60)
        $State.Inadequate = 0
    }
}

function Get-RequiredSamples([string]$Mode, $State) {
    if ($Mode -eq 'speed' -and $State.WiFiSlow -ge 3) { return 2 }
    return 3
}

function Update-SwitchEvidence($State, [string]$Decision, [string]$ProbeMode, [bool]$UsingPhone) {
    $kind = if ($Decision -eq 'phone' -and !$UsingPhone) {
        if ($ProbeMode -eq 'reachability') { 'outage' } else { 'slowdown' }
    } else { $Decision }
    if ($kind -eq $State.Kind) {
        $State.Count = [math]::Min($State.Count + 1, 3)
    } else {
        $State.Kind = $kind
        $State.Count = 1
    }
    if ($kind -eq 'outage' -and $State.Count -lt 3) { return 5 }
    return 15
}

function Update-UsbHandoff($State, [datetime]$Now, [bool]$Active, [bool]$PhoneUp, [bool]$WifiUp, [string]$Decision) {
    if (!$Active) {
        $State.Misses = 0
        if ($WifiUp) { $State.Good++ } else { $State.Good = 0 }
        if ($State.Good -ge 3) { $State.Delay = 0; $State.Retry = [datetime]::MinValue }
        if ($Now -lt $State.Retry) { return 'cooldown' }
        return $Decision
    }
    $State.Good = 0
    if ($PhoneUp) {
        $State.Misses = 0
        return $Decision
    }
    $State.Misses++
    if ($State.Misses -lt 2) { return 'confirm' }
    # A phone that worked on standby can fail under the full workload.
    $State.Delay = [math]::Min(240, [math]::Max(60, 2 * $State.Delay))
    $State.Retry = $Now.AddSeconds($State.Delay)
    return 'rollback'
}

function Get-WifiCounter {
    try {
        foreach ($nic in [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
            if ($nic.Id -eq $wifiId.ToString('B') -and $nic.OperationalStatus -eq 'Up') {
                return @{ Bytes = $nic.GetIPv4Statistics().BytesReceived; Tick = [Diagnostics.Stopwatch]::GetTimestamp() }
            }
        }
    } catch { }
}

function Test-DownloadProgress($Before, $After) {
    if (!$Before -or !$After) { return $false }
    $elapsed = ($After.Tick - $Before.Tick) / [double][Diagnostics.Stopwatch]::Frequency
    if ($elapsed -lt 0.4 -or $elapsed -gt 60) { return $false }
    # Require more than a handshake or a handful of discovery packets.
    return ($After.Bytes - $Before.Bytes) -ge [math]::Max(12288.0,4096.0 * $elapsed)
}

if ($Test) {
    $guard = @{Misses=0;Good=0;Delay=0;Retry=[datetime]::MinValue}
    $t = [datetime]::UtcNow
    if ((Update-UsbHandoff $guard $t $true $false $true 'wifi') -ne 'confirm') {throw 'Premature reversal'}
    if ((Update-UsbHandoff $guard $t $true $true $false 'phone') -ne 'phone') {throw 'Recovery ignored'}
    foreach ($delay in 60,120,240,240) {
        if ((Update-UsbHandoff $guard $t $true $false $true 'wifi') -ne 'confirm') {throw 'Missing confirmation'}
        if ((Update-UsbHandoff $guard $t $true $false $true 'wifi') -ne 'rollback') {throw 'Failed to leave dead phone'}
        if ((Update-UsbHandoff $guard $t.AddSeconds($delay-1) $false $true $false 'phone') -ne 'cooldown') {throw 'Early retry'}
        $t=$t.AddSeconds($delay)
        if ((Update-UsbHandoff $guard $t $false $true $false 'phone') -ne 'phone') {throw 'Retry blocked'}
    }
    foreach ($i in 1..3) { $null=Update-UsbHandoff $guard $t $false $false $true 'wifi' }
    if ($guard.Delay -ne 0) {throw 'Stable Wi-Fi did not clear backoff'}
    'Passed USB reversal, confirmation and retry checks.'
    $baseline = @{Bytes=100000;Tick=1}
    foreach ($delta in @(0,3000,-10000,20000,2000000)) {
        $next = @{Bytes=(100000+$delta);Tick=(1+4*[Diagnostics.Stopwatch]::Frequency)}
        if ((Test-DownloadProgress $baseline $next) -ne ($delta -ge 16384)) {throw 'Download guard failed'}
    }
    'Passed five receive counter tests.'
    $offline = @{ OK = $false; Mbps = 0; SecondaryChecked = $true; SecondaryOK = $false }
    $slow = @{ OK = $true; Mbps = 3 }
    $good = @{ OK = $true; Mbps = 9; SecondaryOK = $true }
    $middle = @{ OK = $true; Mbps = 6 }
    $oneProvider = @{ OK = $false; Mbps = 0; SecondaryChecked = $true; SecondaryOK = $true }
    $unknown = @{ OK = $false; Mbps = 0; SecondaryChecked = $false; SecondaryOK = $false }
    $unconfirmedPhone = @{ OK = $true; Mbps = 9; SecondaryChecked = $true; SecondaryOK = $false }
    $cases = @(
        @{ W = $good; P = $good; Active = $false; Want = 'wifi' }
        @{ W = $slow; P = $good; Active = $false; Want = 'phone' }
        @{ W = $offline; P = $good; Active = $false; Want = 'phone' }
        @{ W = $slow; P = $offline; Active = $true; Want = 'wifi' }
        @{ W = $middle; P = $good; Active = $true; Want = 'phone' }
        @{ W = $good; P = $good; Active = $true; Want = 'wifi' }
        @{ W = $middle; P = $good; Active = $false; Want = 'wifi' }
        @{ W = $oneProvider; P = $good; Active = $false; Want = 'wifi' }
        @{ W = $unknown; P = $good; Active = $false; Want = 'wifi' }
        @{ W = $offline; P = $unconfirmedPhone; Active = $false; Want = 'wifi' }
        @{ W = $offline; P = $oneProvider; Active = $true; Want = 'phone' }
        @{ W = $oneProvider; P = $good; Active = $true; Want = 'wifi' }
    )
    foreach ($case in $cases) {
        if ((Get-Decision $case.W $case.P $case.Active) -ne $case.Want) { throw 'Decision test failed.' }
    }
    "Passed $($cases.Count) automatic routing decision checks."
    $testTime = [datetime]::UtcNow
    $traffic = @{WiFiSlow = 0; Inadequate = 0; ProbeAfter = [datetime]::MinValue}
    if ((Get-MobileProbeMode $slow $false $traffic $testTime $true) -ne 'none') { throw 'A brief Wi-Fi dip used cellular.' }
    if ((Get-MobileProbeMode $slow $false $traffic $testTime $true) -ne 'speed') { throw 'The second slow sample did not probe cellular.' }
    if ((Get-RequiredSamples 'speed' $traffic) -ne 3) { throw 'A slowdown switched Wi-Fi early.' }
    if ((Get-MobileProbeMode $slow $false $traffic $testTime $true) -ne 'speed' -or
        (Get-RequiredSamples 'speed' $traffic) -ne 2) { throw 'Sustained slowdown detection regressed.' }
    Update-MobileProbeCooldown $traffic 'wifi' 'speed' $false $testTime
    Update-MobileProbeCooldown $traffic 'wifi' 'speed' $false $testTime
    if ((Get-MobileProbeMode $slow $false $traffic $testTime.AddSeconds(30) $true) -ne 'none') { throw 'A weak tether was immediately retested.' }
    if ((Get-MobileProbeMode $slow $false $traffic $testTime.AddSeconds(61) $true) -ne 'speed') { throw 'Cellular capacity was not rechecked after cooldown.' }
    if ((Get-MobileProbeMode $offline $false $traffic $testTime $true) -ne 'reachability') { throw 'Outage recovery was stalled by the cooldown.' }
    if ((Get-RequiredSamples 'reachability' $traffic) -ne 3) { throw 'Outage threshold changed.' }
    if ((Get-MobileProbeMode $good $true $traffic $testTime $true) -ne 'reachability') { throw 'Wi-Fi recovery ran a full cellular speed test.' }
    'Passed nine mobile probe and cooldown checks.'
    $evidence = @{Kind = 'wifi'; Count = 3}
    $interval = Update-SwitchEvidence $evidence 'phone' 'speed' $false
    if ($interval -ne 15 -or $evidence.Count -ne 1) { throw 'A slowdown accelerated the polling rate.' }
    $interval = Update-SwitchEvidence $evidence 'phone' 'reachability' $false
    if ($interval -ne 5 -or $evidence.Count -ne 1) { throw 'A slowdown counted toward confirming an outage.' }
    $interval = Update-SwitchEvidence $evidence 'wifi' 'none' $false
    if ($interval -ne 15 -or $evidence.Count -ne 1) { throw 'Wi-Fi recovery did not cancel rapid confirmation.' }
    foreach ($sample in 1..3) {
        $interval = Update-SwitchEvidence $evidence 'phone' 'reachability' $false
        $expectedInterval = if ($sample -lt 3) { 5 } else { 15 }
        if ($interval -ne $expectedInterval -or $evidence.Count -ne $sample) { throw 'The outage confirmation sequence regressed.' }
    }
    $interval = Update-SwitchEvidence $evidence 'phone' 'reachability' $true
    if ($interval -ne 15) { throw 'An active cellular route continued rapid confirmation.' }
    'Passed seven outage confirmation and scheduling checks.'
    return
}

if ($Install) {
    if(Get-ScheduledTask -TaskName 'WiFi Merge System Router' -ErrorAction SilentlyContinue){throw 'Remove System Merge before installing legacy failover.'}
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    if (!$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        $args = '-NoProfile -ExecutionPolicy RemoteSigned -File "{0}" -Install' -f $PSCommandPath
        $setup = Start-Process -FilePath $powershell -ArgumentList $args -Verb RunAs -WindowStyle Hidden -PassThru
        if (!$setup.WaitForExit(40000)) {
            'Waiting for Windows administrator approval or installation.'
            return
        }
        if ($setup.ExitCode -ne 0) { throw "Administrator setup returned $($setup.ExitCode)." }
        return
    }
    New-Item -ItemType Directory -Path $installDir -Force | Out-Null
    $installedScript = Join-Path $installDir 'Ooredoo Automatic Switch.ps1'
    $previousTask = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    $backupScript = "$installedScript.previous"
    if ($previousTask) {
        $wifiAdapter = Get-NetAdapter | Where-Object { [guid]$_.InterfaceGuid -eq $wifiId } | Select-Object -First 1
        if ($wifiAdapter -and (Get-NetRoute -InterfaceIndex $wifiAdapter.ifIndex -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue |
            Where-Object RouteMetric -eq $markerMetric)) {
            throw 'Upgrade deferred while Windows prefers the phone.'
        }
        Copy-Item -LiteralPath $installedScript -Destination $backupScript -Force
        Stop-ScheduledTask -TaskName $taskName
        try {
            $started = [datetime]::UtcNow
            Copy-Item -LiteralPath $PSCommandPath -Destination $installedScript -Force
            Start-ScheduledTask -TaskName $taskName
            $statusPath = Join-Path $installDir 'status.json'
            for ($verify = 0; $verify -lt 18; $verify++) {
                Start-Sleep -Seconds 1
                $status = $null
                try { $status = Get-Content -LiteralPath $statusPath -Raw | ConvertFrom-Json } catch { }
                if ($status.Version -ne $workerVersion -or !$status.UTC -or
                    ([datetimeoffset]::Parse($status.UTC)).UtcDateTime -lt $started) { continue }
                if ($status.Error) { throw $status.Error }
                return
            }
            throw 'The upgraded task did not publish its first health check.'
        } catch {
            Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
            Copy-Item -LiteralPath $backupScript -Destination $installedScript -Force
            Start-ScheduledTask -TaskName $taskName
            throw
        }
    }
    Copy-Item -LiteralPath $PSCommandPath -Destination $installedScript -Force
    $actionArgs = '-NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -WindowStyle Hidden -File "{0}" -Worker' -f $installedScript
    $action = New-ScheduledTaskAction -Execute $powershell -Argument $actionArgs
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([timespan]::Zero) -MultipleInstances IgnoreNew -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
    $trigger = New-ScheduledTaskTrigger -AtStartup
    Register-ScheduledTask -TaskName $taskName -Action $action -Settings $settings -Trigger $trigger -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
    Start-ScheduledTask -TaskName $taskName
    return
}

if (!$Worker -and !$ProbeOnly) { throw 'Use -Install to enable the Windows background task, or -Test to check its policy.' }

Add-Type -TypeDefinition @'
using System;
using System.Diagnostics;
using System.Net;
using System.Net.Security;
using System.Net.Sockets;
using System.Text;

public sealed class LinkSample {
    public bool OK;
    public double Mbps;
    public bool SecondaryChecked;
    public bool SecondaryOK;
}

public static class LinkProbe {
    public static LinkSample Measure(IPAddress endpoint, string host, string path, int status,
                                     int payload, int index, string source) {
        var sample = new LinkSample();
        try {
            using (var socket = new Socket(AddressFamily.InterNetwork, SocketType.Stream, ProtocolType.Tcp)) {
                // IP_UNICAST_IF takes an interface index in network byte order on Windows.
                socket.SetSocketOption(SocketOptionLevel.IP, (SocketOptionName)31, IPAddress.HostToNetworkOrder(index));
                socket.Bind(new IPEndPoint(IPAddress.Parse(source), 0));
                socket.ReceiveTimeout = socket.SendTimeout = 2200;
                IAsyncResult pending = socket.BeginConnect(new IPEndPoint(endpoint, 443), null, null);
                using (var signal = pending.AsyncWaitHandle) {
                    if (!signal.WaitOne(2200)) return sample;
                    socket.EndConnect(pending);
                }
                using (var stream = new SslStream(new NetworkStream(socket), false)) {
                    stream.ReadTimeout = stream.WriteTimeout = 2200;
                    stream.AuthenticateAsClient(host);
                    byte[] request = Encoding.ASCII.GetBytes("GET " + path + " HTTP/1.1\r\nHost: " + host + "\r\nAccept-Encoding: identity\r\nConnection: close\r\n\r\n");
                    var watch = Stopwatch.StartNew();
                    stream.Write(request, 0, request.Length);
                    byte[] buffer = new byte[8192];
                    int first = stream.Read(buffer, 0, buffer.Length);
                    while (first > 0 && first < 12) {
                        int read = stream.Read(buffer, first, buffer.Length - first);
                        if (read == 0) break;
                        first += read;
                    }
                    if (first < 12 || Encoding.ASCII.GetString(buffer, 9, 3) != status.ToString()) return sample;
                    if (payload == 0) {
                        sample.OK = true;
                        return sample;
                    }
                    int total = first;
                    while (total < payload && watch.ElapsedMilliseconds < 4500) {
                        int count = stream.Read(buffer, 0, buffer.Length);
                        if (count == 0) break;
                        total += count;
                    }
                    sample.OK = total >= payload;
                    sample.Mbps = sample.OK ? payload * 8 / 1000000.0 / Math.Max(watch.Elapsed.TotalSeconds, 0.001) : 0;
                }
            }
        } catch (System.IO.IOException) { }
          catch (SocketException) { }
          catch (System.Security.Authentication.AuthenticationException) { }
        return sample;
    }
}
'@

$savedRoute = Join-Path $installDir 'wifi-metric.json'
$statusFile = Join-Path $installDir 'status.json'
$historyFile = Join-Path $installDir 'health.jsonl'
$probeHost = 'speed.cloudflare.com'
$fallbackEndpoint = [ipaddress]'162.159.140.220'
$secondaryEndpoint = $null
$resolveAt = [datetime]::MinValue
$evidence = @{Kind = 'wifi'; Count = 0}
$mobileState = @{WiFiSlow = 0; Inadequate = 0; ProbeAfter = [datetime]::MinValue}

function Get-SecondaryEndpoint {
    if ([datetime]::UtcNow -ge $script:resolveAt) {
        $script:resolveAt = [datetime]::UtcNow.AddMinutes(2)
        try {
            $query = [net.dns]::GetHostAddressesAsync('www.google.com')
            if ($query.Wait(1400)) {
                $resolved = $query.Result | Where-Object AddressFamily -eq InterNetwork | Select-Object -First 1
                if ($resolved) {
                    $script:secondaryEndpoint = $resolved
                    $script:resolveAt = [datetime]::UtcNow.AddMinutes(20)
                }
            }
        } catch { }
    }
    return $script:secondaryEndpoint
}

function Read-Link($Link, [bool]$Payload, [bool]$CrossCheck) {
    if (!$Link) { return [LinkSample]::new() }
    $path = if ($Payload) { '/__down?bytes=262144' } else { '/cdn-cgi/trace' }
    $bytes = if ($Payload) { 262144 } else { 0 }
    $sample = [LinkProbe]::Measure($fallbackEndpoint, $probeHost, $path, 200, $bytes, $Link.Index, $Link.IP)
    if ($CrossCheck -or !$sample.OK) {
        $secondary = if ($pan) { [ipaddress]'8.8.8.8' } else { Get-SecondaryEndpoint }
        if ($secondary) {
            $sample.SecondaryChecked = $true
            $sample.SecondaryOK = if ($pan) {
                [LinkProbe]::Measure($secondary, 'dns.google', '/resolve?name=example.com', 200, 0, $Link.Index, $Link.IP).OK
            } else {
                [LinkProbe]::Measure($secondary, 'www.google.com', '/generate_204', 204, 0, $Link.Index, $Link.IP).OK
            }
        }
    }
    return $sample
}

function Write-Health($Data) {
    $line = $Data | ConvertTo-Json -Compress
    $line | Set-Content -LiteralPath $statusFile -Encoding utf8
    try {
        if ((Test-Path -LiteralPath $historyFile) -and (Get-Item -LiteralPath $historyFile).Length -ge 65536) {
            Move-Item -LiteralPath $historyFile -Destination "$historyFile.previous" -Force
        }
        $line | Add-Content -LiteralPath $historyFile -Encoding utf8
    } catch {
        # Diagnostics must never prevent the switch from evaluating the next probe.
    }
}

function Get-Link([guid]$Id, $Adapters, $Routes) {
    $adapter = $Adapters | Where-Object { [guid]$_.InterfaceGuid -eq $Id -and $_.Status -eq 'Up' } | Select-Object -First 1
    if (!$adapter) { return }
    $route = $Routes | Where-Object InterfaceIndex -eq $adapter.ifIndex | Sort-Object RouteMetric | Select-Object -First 1
    if (!$route) { return }
    $ip = Get-NetIPAddress -InterfaceIndex $adapter.ifIndex -AddressFamily IPv4 -AddressState Preferred -ErrorAction SilentlyContinue |
        Where-Object { !$_.SkipAsSource -and $_.IPAddress -notlike '169.254.*' } | Select-Object -First 1
    if ($ip) { return @{ Route = $route; Index = $adapter.ifIndex; IP = $ip.IPAddress } }
}

while ($true) {
    $interval = 15
    try {
        $routes = @(Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' -PolicyStore ActiveStore -ErrorAction SilentlyContinue)
        $adapters = @(Get-NetAdapter)
        $wifi = Get-Link $wifiId $adapters $routes
        $phone = Get-Link $phoneId $adapters $routes
        $transport = 'USB'
        if (!$phone) {
            $phone = Get-Link $panId $adapters $routes
            $transport = if ($phone) { 'Bluetooth' } else { 'None' }
        }
        $pan = $transport -eq 'Bluetooth'
        if ($lastTransport -ne $transport) {
            $evidence.Count = 0
            $nextPanCheck = [datetime]::MinValue
            $lastTransport = $transport
            $usbGuard = @{Misses=0;Good=0;Delay=0;Retry=[datetime]::MinValue}
        }
        if (!$wifi) { $wifiName = ''; $nextName = [datetime]::MinValue }
        elseif ([datetime]::UtcNow -ge $nextName) {
            $wifiName = (Get-NetConnectionProfile -InterfaceIndex $wifi.Index -ErrorAction SilentlyContinue | Select-Object -First 1).Name
            $nextName = [datetime]::UtcNow.AddSeconds(30)
        }
        $managedRoutes = @($routes | Where-Object { $_.InterfaceIndex -eq $wifi.Index -or $_.InterfaceIndex -eq $phone.Index })
        $maySwitch = $wifi -and $phone -and $managedRoutes.Count -eq $routes.Count
        $usingPhone = $wifi -and $wifi.Route.RouteMetric -eq $markerMetric -and (Test-Path -LiteralPath $savedRoute)
        $watchDownload = $pan -and $maySwitch -and !$usingPhone -and !$ProbeOnly
        $before = if ($watchDownload) { Get-WifiCounter }
        $wifiSample = Read-Link $wifi ([bool](($maySwitch -and !$pan) -or $ProbeOnly)) ([bool](($usingPhone -and !$pan) -or $ProbeOnly))
        $phoneSample = [LinkSample]::new()
        $now = [datetime]::UtcNow
        $wifiUp = $wifiSample.OK -or $wifiSample.SecondaryOK
        $downloadHold = $false
        if ($watchDownload -and (!$wifiUp -or $panOnly)) {
            if ($before -and ([Diagnostics.Stopwatch]::GetTimestamp()-$before.Tick) -lt [Diagnostics.Stopwatch]::Frequency/2) {
                Start-Sleep -Milliseconds 500
            }
            $downloadHold = Test-DownloadProgress $before (Get-WifiCounter)
        }
        if ($pan) {
            $phoneMode = if ($usingPhone -or (($panOnly -or !$wifiUp) -and !$downloadHold) -or $now -ge $nextPanCheck) { 'reachability' } else { 'none' }
        } else {
            $phoneMode = Get-MobileProbeMode $wifiSample $usingPhone $mobileState $now ([bool]$maySwitch)
        }
        if ($ProbeOnly) {
            if (!$wifi -or !$phone) { throw 'Both IPv4 routes must be present for this probe.' }
            $phoneMode = 'speed'
        }
        if ($phoneMode -ne 'none') {
            $phoneSample = Read-Link $phone ($phoneMode -eq 'speed') ([bool]($ProbeOnly -or $phoneMode -eq 'reachability'))
        }

        $panUp = $phoneSample.OK -or $phoneSample.SecondaryOK
        if ($pan -and $phoneMode -ne 'none') {
            $nextPanCheck = if ($panUp) { $now.AddMinutes(5) } else { $now.AddSeconds(30) }
        }
        if (!$downloadHold -and $watchDownload -and (!$wifiUp -or $panOnly) -and $panUp) {
            $downloadHold = Test-DownloadProgress $before (Get-WifiCounter)
        }
        # With no Wi-Fi route, Windows already sends traffic via the PAN.
        # Hold that preference through the first checks when Wi-Fi returns.
        if ($pan -and $maySwitch -and $panOnly -and $panUp -and !$usingPhone -and !$ProbeOnly -and !$downloadHold) {
            @{ Metric = [int]$wifi.Route.RouteMetric } | ConvertTo-Json -Compress | Set-Content -LiteralPath $savedRoute
            $wifi.Route | Set-NetRoute -RouteMetric $markerMetric
            $usingPhone = $true
            $evidence.Count = 0
        }
        $panOnly = $pan -and !$wifi -and $routes.Count -eq 1
        $decision = if ($pan -and ($maySwitch -or $panOnly)) {
            if ($downloadHold) { 'wifi' }
            elseif (!$wifiUp -and $panUp) { 'phone' }
            elseif (!$wifiUp -and $usingPhone) { 'phone' }
            else { 'wifi' }
        } elseif ($maySwitch -or $ProbeOnly) { Get-Decision $wifiSample $phoneSample $usingPhone } else { 'wifi' }
        if ($ProbeOnly) {
            @{ Transport = $transport; WiFi = $wifiSample; Ooredoo = $phoneSample; Managed = [bool]$maySwitch; Decision = $decision } |
                ConvertTo-Json -Compress
            return
        }
        $guardAction = ''
        if (!$pan -and $maySwitch) {
            $guardAction = Update-UsbHandoff $usbGuard ([datetime]::UtcNow) $usingPhone $panUp $wifiUp $decision
            if ($guardAction -eq 'confirm') { $decision = 'phone' }
            if ($guardAction -in 'cooldown','rollback') { $decision = 'wifi' }
        }
        Update-MobileProbeCooldown $mobileState $decision $phoneMode $usingPhone $now
        $interval = Update-SwitchEvidence $evidence $decision $phoneMode ([bool]$usingPhone)
        if ($downloadHold) { $evidence.Kind = 'download'; $evidence.Count = 0 }
        $required = Get-RequiredSamples $phoneMode $mobileState
        if ($pan) {
            $required = 2
            $interval = if ($downloadHold) { 6 } elseif ($maySwitch -and !$usingPhone -and !$wifiUp) { 2 } elseif ($usingPhone -or $panOnly) { 6 } elseif ($maySwitch) { 10 } else { 15 }
        }
        if ($guardAction -eq 'confirm') { $interval = 2 }
        if ($guardAction -eq 'cooldown') { $evidence.Kind='cooldown'; $evidence.Count=0 }
        if ($usingPhone -and ($evidence.Count -ge 3 -or !$maySwitch -or $guardAction -eq 'rollback' -or ($pan -and !$panUp)) -and $decision -eq 'wifi') {
            $original = Get-Content -LiteralPath $savedRoute -Raw | ConvertFrom-Json
            $wifi.Route | Set-NetRoute -RouteMetric ([uint16]$original.Metric)
            Remove-Item -LiteralPath $savedRoute
            $usingPhone = $false
        } elseif (!$usingPhone -and $maySwitch -and $decision -eq 'phone' -and $evidence.Count -ge $required) {
            @{ Metric = [int]$wifi.Route.RouteMetric } | ConvertTo-Json -Compress | Set-Content -LiteralPath $savedRoute
            $wifi.Route | Set-NetRoute -RouteMetric $markerMetric
            $usingPhone = $true
        }

        Write-Health @{
            Version = $workerVersion
            UTC = [datetime]::UtcNow.ToString('o')
            Managed = [bool]$maySwitch
            UsbGuard = $guardAction
            Transport = $transport
            DownloadHold = $downloadHold
            WiFiName = $wifiName
            PrefersOoredoo = [bool]($usingPhone -or $panOnly)
            PhoneOnly = $panOnly
            WiFiHealthy = $wifiSample.OK -or $wifiSample.SecondaryOK
            WiFiSecondary = if ($wifiSample.SecondaryChecked) { $wifiSample.SecondaryOK } else { $null }
            OoredooChecked = $phoneSample.OK -or $phoneSample.SecondaryChecked
            OoredooHealthy = $phoneSample.OK -or $phoneSample.SecondaryOK
            OoredooSecondary = if ($phoneSample.SecondaryChecked) { $phoneSample.SecondaryOK } else { $null }
            OoredooProbe = $phoneMode
            OoredooRequestedTestBytes = if ($phoneMode -eq 'speed') { 262144 } else { 0 }
            WiFiSlowStreak = $mobileState.WiFiSlow
            WiFiMbps = [math]::Round($wifiSample.Mbps, 2)
            OoredooMbps = [math]::Round($phoneSample.Mbps, 2)
            Consecutive = $evidence.Count
            Evidence = $evidence.Kind
            NextProbeSeconds = $interval
            Decision = $decision
        }
    } catch {
        if ($ProbeOnly) { throw }
        $evidence.Count = 0
        $mobileState.WiFiSlow = 0
        $interval = 15
        Write-Health @{ Version = $workerVersion; UTC = [datetime]::UtcNow.ToString('o'); Error = $_.Exception.Message }
    }
    Start-Sleep -Seconds $interval
}

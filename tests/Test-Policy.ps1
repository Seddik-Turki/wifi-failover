param([string]$SourcePath)
$ErrorActionPreference = 'Stop'
$installed = Join-Path $PSScriptRoot '..\build\Ooredoo Automatic Switch.ps1'
if ($SourcePath) { $installed = $SourcePath }
$source = Get-Content -LiteralPath $installed -Raw
$fixturePath = Join-Path ([IO.Path]::GetTempPath()) ('wifi-test-' + [guid]::NewGuid())
New-Item -ItemType Directory -Path $fixturePath | Out-Null
$fixture = @{
    Step = 0
    States = @('one-provider','outage','download','download','outage','outage','recovered','recovered','recovered')
    Intervals = @(10,2,6,6,2,2,6,6,6)
    RouteWrites = [Collections.Generic.List[int]]::new()
    WiFi = @{ Index = 9901; Route = [pscustomobject]@{InterfaceIndex = 9901; RouteMetric = 25} }
    Phone = @{ Index = 9902; Route = [pscustomobject]@{InterfaceIndex = 9902; RouteMetric = 10} }
    Counter = 0
}
$replacements = [ordered]@{
    'Join-Path $env:ProgramFiles ''Ooredoo Automatic Switch''' = '$fixturePath'
    'function Read-Link(' = 'function Read-UnusedLink('
    'function Get-WifiCounter {' = 'function Get-UnusedCounter {'
    '$phone = Get-Link $phoneId $adapters $routes' = '$phone = $null'
    '$wifiName = (Get-NetConnectionProfile -InterfaceIndex $wifi.Index -ErrorAction SilentlyContinue | Select-Object -First 1).Name' = '$wifiName = "Fixture"'
    'Start-Sleep -Milliseconds 500' = '$null = 0'
    '$routes = @(Get-NetRoute -AddressFamily IPv4 -DestinationPrefix ''0.0.0.0/0'' -PolicyStore ActiveStore -ErrorAction SilentlyContinue)' = '$routes = @($fixture.WiFi.Route, $fixture.Phone.Route)'
    '$adapters = @(Get-NetAdapter)' = '$adapters = @()'
    '$wifi = Get-Link $wifiId $adapters $routes' = '$wifi = $fixture.WiFi'
    '$phone = Get-Link $panId $adapters $routes' = '$phone = $fixture.Phone'
    '| Set-NetRoute -RouteMetric' = '| Set-FixtureRoute -RouteMetric'
    'Start-Sleep -Seconds $interval' = 'if (!(Invoke-FixturePause $interval)) { break }'
}
foreach ($entry in $replacements.GetEnumerator()) {
    if (!$source.Contains($entry.Key)) { throw "Installed worker no longer matches fixture anchor $($entry.Key)." }
    $source = $source.Replace($entry.Key, $entry.Value)
}
if ($source -match '\b(Set|New|Remove)-NetRoute\b') { throw 'Fixture must never modify live routes.' }

function Get-WifiCounter {
    $fixture.Counter++
    $bytes = if ($fixture.States[$fixture.Step] -eq 'download') {8000000} else {250}
    return @{Bytes=($bytes*$fixture.Counter); Tick=([Diagnostics.Stopwatch]::GetTimestamp()+$fixture.Counter*4*[Diagnostics.Stopwatch]::Frequency)}
}

function Read-Link($Link, [bool]$Payload, [bool]$CrossCheck) {
    if ($Link.Index -eq $fixture.Phone.Index) { return @{ OK=$true; SecondaryChecked=$true; SecondaryOK=$true; Mbps=0 } }
    switch ($fixture.States[$fixture.Step]) {
        'one-provider' { return @{OK = $false; SecondaryChecked = $true; SecondaryOK = $true; Mbps = 0} }
        { $_ -in 'outage','download' } { return @{OK = $false; SecondaryChecked = $true; SecondaryOK = $false; Mbps = 0} }
        'recovered' { return @{OK = $true; SecondaryChecked = $CrossCheck; SecondaryOK = $CrossCheck; Mbps = 9} }
    }
}

function Set-FixtureRoute {
    param([Parameter(ValueFromPipeline)]$Route, [int]$RouteMetric)
    process {
        if ($Route.InterfaceIndex -ne $fixture.WiFi.Index) { throw 'Unexpected route change.' }
        $fixture.RouteWrites.Add($RouteMetric)
        $Route.RouteMetric = $RouteMetric
    }
}
function Invoke-FixturePause([int]$Seconds) {
    if ($Seconds -ne $fixture.Intervals[$fixture.Step]) { throw "Unexpected interval at fixture step $($fixture.Step)." }
    $fixture.Step++
    return $fixture.Step -lt $fixture.States.Count
}
& ([scriptblock]::Create($source)) -Worker
$history = @(Get-Content -LiteralPath (Join-Path $fixturePath 'health.jsonl') | ForEach-Object { ConvertFrom-Json $_ })
if ($history.Count -ne 9 -or @($history | Where-Object Error).Count) { throw 'Incomplete fixture run.' }
if (($history.PrefersOoredoo -join ',') -ne 'False,False,False,False,False,True,True,True,False') { throw 'Unexpected switch or recovery sequence.' }
if (($fixture.RouteWrites -join ',') -ne '12001,25' -or (Test-Path -LiteralPath (Join-Path $fixturePath 'wifi-metric.json'))) {
    throw 'The original metric was not restored cleanly.'
}
if (@($history[4..5] | Where-Object { !$_.OoredooSecondary -or !$_.OoredooHealthy -or $_.OoredooProbe -ne 'reachability' }).Count) {
    throw 'Ooredoo did not verify against both providers throughout the fixture.'
}
$history | Select-Object UTC,Evidence,Consecutive,PrefersOoredoo,OoredooProbe,NextProbeSeconds | Format-Table -AutoSize
foreach ($row in $history[2..3]) {
    if (!$row.DownloadHold -or $row.Consecutive -ne 0 -or $row.WiFiHealthy -or $row.OoredooChecked) {throw 'Invalid download handling'}
}
'Passed mixed outage, busy download, idle failure, failover and stable recovery test.'

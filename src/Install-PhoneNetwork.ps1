$ErrorActionPreference='Stop'
$dir=Join-Path $env:ProgramFiles 'Ooredoo Automatic Switch'
$dashboard=Join-Path $dir 'Dashboard'
$source=Join-Path $PSScriptRoot 'network-dashboard'
$log=Join-Path $dir 'installation.log'
$name='OoredooDashboard'
$exe=Join-Path $dashboard 'Dashboard.exe'
$files=@('Dashboard.exe','index.html','app.js','style.css','favicon.svg')
foreach ($file in $files) {
    if (!(Test-Path -LiteralPath (Join-Path $source $file) -PathType Leaf)) {throw "Missing $file"}
}
foreach ($script in 'Ooredoo Automatic Switch.ps1','Update-Dashboard.ps1') {
    if (!(Test-Path -LiteralPath (Join-Path $PSScriptRoot $script) -PathType Leaf)) {throw "Missing $script"}
}
$existing=Get-CimInstance Win32_Service -Filter "Name='OoredooDashboard'"
if ($existing -and $existing.PathName -ne ('"'+$exe+'"')) {throw 'Unexpected service path'}
$occupied=Get-NetTCPConnection -LocalPort 48177 -State Listen -ErrorAction SilentlyContinue |
    Where-Object { $_.LocalAddress -in '127.0.0.1','0.0.0.0','::' -and (!$existing -or $_.OwningProcess -ne $existing.ProcessId) }
if ($occupied) {throw 'Port 48177 is occupied by a different program'}
try {
    New-Item -ItemType Directory -Force -Path $dashboard | Out-Null
    "Starting $(Get-Date -Format o)" | Set-Content $log
    & (Join-Path $PSScriptRoot 'Ooredoo Automatic Switch.ps1') -Install
    'Switch updated' | Add-Content $log
    if ($existing) {
        & (Join-Path $PSScriptRoot 'Update-Dashboard.ps1')
        'Dashboard service updated and verified' | Add-Content $log
        return
    }
    foreach ($file in $files) {
        Copy-Item -LiteralPath (Join-Path $source $file) -Destination $dashboard -Force
    }
    if (!$existing) {
        $account='NT AUTHORITY\LocalService'
        $result=Invoke-CimMethod -ClassName Win32_Service -MethodName Create -Arguments @{
            Name=$name; DisplayName='Wi-Fi and phone dashboard'; PathName=('"'+$exe+'"')
            ServiceType=[byte]16; ErrorControl=[byte]1; StartMode='Automatic'; DesktopInteract=$false; StartName=$account
        }
        if($result.ReturnValue -ne 0){throw "Service creation failed: $($result.ReturnValue)"}
    }
    sc.exe failure $name reset= 86400 actions= restart/10000/restart/30000/restart/60000 | Add-Content $log
    if($LASTEXITCODE){throw 'Service recovery configuration failed'}
    $owner=Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort 48177 -State Listen -ErrorAction SilentlyContinue
    if($owner) {throw 'Port 48177 is occupied by a different program'}
    Start-Service $name
    Start-Sleep 2
    $response=Invoke-RestMethod -Uri 'http://127.0.0.1:48177/api/status' -TimeoutSec 8
    if($response.version -ne 5){throw 'Dashboard service did not answer'}
    'Dashboard service verified' | Add-Content $log
} catch {
    "$($_.Exception.Message) at $($_.InvocationInfo.ScriptLineNumber)" | Add-Content $log
    throw
}

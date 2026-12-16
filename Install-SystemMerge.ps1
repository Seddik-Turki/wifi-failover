#Requires -RunAsAdministrator
[CmdletBinding()]
param([switch]$Remove)
$ErrorActionPreference='Stop'
$name='WiFi Merge System Router'
$legacy='Wi-Fi and Ooredoo Automatic Switch'
$dir=Join-Path $env:ProgramFiles 'WiFi Merge Router'
$exe=Join-Path $dir 'MergeRouter.exe'
$marker=Join-Path $dir 'restore-switch'
$src=Join-Path $PSScriptRoot 'build'
$task=Get-ScheduledTask -TaskName $name -TaskPath '\' -ErrorAction SilentlyContinue
if($task -and ($task.Actions.Execute -ne $exe -or $task.Actions.Arguments -ne '-system')){throw 'Task name already in use'}
if((Test-Path $dir) -and ((Get-Item $dir).Attributes -band [IO.FileAttributes]::ReparsePoint)){throw 'Unexpected installation path'}
function Restore-Switch {
    if(Test-Path -LiteralPath $marker){
        Enable-ScheduledTask -TaskName $legacy -TaskPath '\' | Out-Null
        Start-ScheduledTask -TaskName $legacy -TaskPath '\'
        Remove-Item -LiteralPath $marker
    }
}
function Stop-SystemMerge {
    Disable-ScheduledTask -TaskName $name -TaskPath '\' | Out-Null
    Set-Content "$dir\stop.request" 'stop'
    for($i=0;$i -lt 25;$i++){
        if(!(Get-Process -Name MergeRouter -ErrorAction SilentlyContinue | Where-Object Path -eq $exe)){break}
        Start-Sleep -Seconds 1
    }
    if(Get-Process -Name MergeRouter -ErrorAction SilentlyContinue | Where-Object Path -eq $exe){
        Stop-ScheduledTask -TaskName $name -TaskPath '\'
        Start-Sleep -Seconds 3
    }
    if(Get-Process -Name MergeRouter -ErrorAction SilentlyContinue | Where-Object Path -eq $exe){throw 'Router is still running'}
    Push-Location $dir
    try {
        & $exe -cleanup
        if($LASTEXITCODE){throw 'Router cleanup failed'}
    } finally {Pop-Location}
    $iface=Get-NetAdapter -Name 'net-merge' -ErrorAction SilentlyContinue
    if($iface -and (Get-NetRoute -InterfaceIndex $iface.ifIndex -ErrorAction SilentlyContinue | Where-Object DestinationPrefix -like '*/1')){throw 'Capture routes remain'}
    Unregister-ScheduledTask -TaskName $name -TaskPath '\' -Confirm:$false
    Remove-Item -LiteralPath "$dir\stop.request"
    Remove-Item -LiteralPath "$dir\system.key" -ErrorAction SilentlyContinue
}
if($Remove){
    try {if($task){Stop-SystemMerge}} finally {Restore-Switch}
    return
}
if($task){throw 'Run with -Remove before replacing an installed system router.'}
if((Get-Service NetSetupSvc).StartType -eq 'Disabled'){throw 'Windows Network Setup Service disabled'}
if(Get-Process -Name net-merge -ErrorAction SilentlyContinue){throw 'Exit standalone net-merge first'}
$key=[IO.File]::ReadAllText("$env:LOCALAPPDATA\WiFiMerge\controller.key")
if($key -notmatch '^[a-f0-9]{64}$'){throw 'Install Merge for this account first'}
$api='http://127.0.0.1:48178/api/status'
$state=Invoke-RestMethod $api -TimeoutSec 4
if(!$state.ready -or $state.engine -notin 'app','system' -or !($state.links|Where-Object kind -eq 'Wi-Fi')){
    throw 'Start the updated dashboard on working Wi-Fi first'
}
$driver=Join-Path $src 'wintun.dll'
if((Get-FileHash $driver).Hash -ne 'E5DA8447DC2C320EDC0FC52FA01885C103DE8C118481F683643CACC3220DAFCE' -or
    (Get-AuthenticodeSignature $driver).Status -ne 'Valid'){throw 'Unexpected Wintun build'}
$old=Get-ScheduledTask -TaskName $legacy -TaskPath '\' -ErrorAction SilentlyContinue
function Assert-NormalRoutes {
    $routes=Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0'
    if($routes | Where-Object RouteMetric -eq 12001){throw 'Wait until the switch restores the Wi-Fi metric'}
    if(Get-NetRoute -DestinationPrefix '0.0.0.0/1','128.0.0.0/1','::/1','8000::/1' -ErrorAction SilentlyContinue){
        throw 'Another tunnel has active capture routes'
    }
}
Assert-NormalRoutes
if(!$old -and (Test-Path "$env:ProgramFiles\Ooredoo Automatic Switch\status.json")){throw 'Cannot confirm legacy task ownership'}
$wifi=$state.links | Where-Object { $_.kind -eq 'Wi-Fi' -and $_.health -eq 'up' } | Select-Object -First 1
if(!$wifi){throw 'Wait for Wi-Fi health checks to pass'}
$ip=(Get-NetIPAddress -InterfaceAlias $wifi.name -AddressFamily IPv4 | Select-Object -First 1).IPAddress
if(!$ip){throw 'Wi-Fi has no IPv4 address'}
$baseline=& curl.exe -4 --interface $ip --noproxy '*' --max-time 10 -sS -o NUL -w '%{http_code}' https://www.google.com/generate_204
if($LASTEXITCODE -or $baseline -ne '204'){throw 'Wi-Fi HTTPS check failed'}
New-Item -ItemType Directory -Force $dir | Out-Null
$files=@('MergeRouter.exe','wintun.dll','wintun-LICENSE.txt','net-merge-LICENSE.txt','THIRD-PARTY-NOTICES.md')
foreach($file in $files){if(!(Test-Path "$src\$file")){throw "Missing $file"}}
if(Get-ChildItem -LiteralPath $dir -Force | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint }){throw 'Unexpected installation file'}
$created=$false
try {
    Assert-NormalRoutes
    foreach($file in $files){Copy-Item -LiteralPath "$src\$file" -Destination $dir -Force}
    $keyFile=Join-Path $dir 'system.key'
    New-Item -ItemType File -Path $keyFile -Force | Out-Null
    & icacls.exe $keyFile /inheritance:r /grant:r '*S-1-5-18:F' '*S-1-5-32-544:F' | Out-Null
    if($LASTEXITCODE){throw 'Cannot protect system key'}
    [IO.File]::WriteAllText($keyFile,$key)
    if($old -and $old.State -ne 'Disabled'){
        Set-Content -LiteralPath $marker -Value 'restore'
        Disable-ScheduledTask -InputObject $old | Out-Null
        Stop-ScheduledTask -InputObject $old
        Assert-NormalRoutes
    }
    $action=New-ScheduledTaskAction -Execute $exe -Argument '-system' -WorkingDirectory $dir
    $settings=New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([timespan]::Zero) -RestartCount 100 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $name -Action $action -Trigger @((New-ScheduledTaskTrigger -AtStartup),(New-ScheduledTaskTrigger -AtLogOn)) -Settings $settings -User 'SYSTEM' -RunLevel Highest | Out-Null
    $created=$true
    Start-ScheduledTask -TaskName $name
    for($i=0;$i -lt 45;$i++){
        Start-Sleep -Seconds 1
        if((Invoke-RestMethod $api -TimeoutSec 3).engine -eq 'system'){break}
    }
    $tun=Get-NetAdapter -Name 'net-merge' -ErrorAction Stop
    $routes=@(Get-NetRoute -InterfaceIndex $tun.ifIndex -DestinationPrefix '0.0.0.0/1','128.0.0.0/1')
    if($routes.Count -ne 2 -or (Invoke-RestMethod $api -TimeoutSec 3).engine -ne 'system'){throw 'System routing was not verified'}
    $ok=$false
    foreach($url in 'https://www.google.com/generate_204','https://www.cloudflare.com/cdn-cgi/trace'){
        $result=& curl.exe -4 --noproxy '*' --max-time 10 -sS -o NUL -w '%{http_code}' $url
        if($LASTEXITCODE -eq 0 -and $result -in '200','204'){$ok=$true;break}
    }
    if(!$ok){throw 'Internet check failed after switching'}
    'System-wide net-merge active'
} catch {
    try {
        if($created){Stop-SystemMerge}
        elseif($keyFile){Remove-Item -LiteralPath $keyFile -ErrorAction SilentlyContinue}
    } finally {Restore-Switch}
    throw
}

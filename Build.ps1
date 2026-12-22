[CmdletBinding()]
param([string]$Wifi='Wi-Fi',[string]$Bluetooth,[string]$Usb)
$ErrorActionPreference='Stop'
$adapters=@(Get-NetAdapter -IncludeHidden)
function Resolve-Adapter([string]$Name) {
    $items=@($adapters | Where-Object Name -eq $Name)
    if($items.Count -ne 1){throw "Expected one adapter named '$Name'. Run Get-NetAdapter to see available names."}
    return ([guid]$items[0].InterfaceGuid).ToString('D')
}
if(!$Bluetooth -and !$Usb){
    $pan=@($adapters | Where-Object InterfaceDescription -match 'Bluetooth.*(Personal Area Network|PAN)')
    if($pan.Count -ne 1){throw 'Provide -Bluetooth or -Usb with the adapter name.'}
    $Bluetooth=$pan[0].Name
}
$ids=@{WIFI=Resolve-Adapter $Wifi;PAN=[guid]::Empty.ToString();USB=[guid]::Empty.ToString()}
if($Bluetooth){$ids.PAN=Resolve-Adapter $Bluetooth}
if($Usb){$ids.USB=Resolve-Adapter $Usb}
if(($ids.Values|Sort-Object -Unique).Count -ne 3){throw 'Use distinct interfaces.'}
$build=Join-Path $PSScriptRoot 'build'
$src=Join-Path $PSScriptRoot 'src'
$dashboard=Join-Path $build 'network-dashboard'
New-Item -ItemType Directory -Force -Path $dashboard | Out-Null
foreach($file in 'Install-PhoneNetwork.ps1','Update-Dashboard.ps1','Open Network Dashboard.cmd','network-dashboard\index.html','network-dashboard\style.css','network-dashboard\app.js','network-dashboard\favicon.svg'){
    Copy-Item -LiteralPath (Join-Path $src $file) -Destination (Join-Path $build $file) -Force
}
foreach($file in 'Ooredoo Automatic Switch.ps1','network-dashboard\Dashboard.cs'){
    $text=Get-Content -LiteralPath (Join-Path $src $file) -Raw -Encoding UTF8
    foreach($key in $ids.Keys){$text=$text.Replace("__"+$key+"_GUID__",$ids[$key])}
    if($text -match '__[A-Z]+_GUID__'){throw 'Unresolved interface placeholder'}
    $text | Set-Content -LiteralPath (Join-Path $build $file) -Encoding utf8
}
$compiler=Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
& $compiler /nologo /optimize+ /platform:x64 /r:System.Management.dll /r:System.ServiceProcess.dll /r:System.Web.Extensions.dll "/out:$dashboard\Dashboard.exe" "$dashboard\Dashboard.cs"
if($LASTEXITCODE){throw 'Dashboard build failed'}
'Built locally in build\. Review and run tests before installation.'

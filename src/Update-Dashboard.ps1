param([string]$HotspotAdapter)
$ErrorActionPreference='Stop'
$base=Join-Path $env:ProgramFiles 'Ooredoo Automatic Switch'
$dest=Join-Path $base 'Dashboard'
$backup=Join-Path $base 'Dashboard.previous'
$source=Join-Path $PSScriptRoot 'network-dashboard'
$service=Get-CimInstance Win32_Service -Filter "Name='OoredooDashboard'"
if ($service.PathName -ne ('"'+(Join-Path $dest Dashboard.exe)+'"')) {throw 'Unexpected service path'}
$files=@('Dashboard.exe','app.js','style.css','index.html','favicon.svg')
$hadIcon=Test-Path -LiteralPath (Join-Path $dest 'favicon.svg')
New-Item -ItemType Directory -Force -Path $backup | Out-Null
foreach($name in $files) {
  if($name -eq 'favicon.svg' -and !$hadIcon){continue}
  Copy-Item -LiteralPath (Join-Path $dest $name) -Destination $backup -Force
}
$log=Join-Path $base 'dashboard-update.log'
$config=Join-Path $dest 'phone.json'
$hadConfig=Test-Path -LiteralPath $config
if($HotspotAdapter){
  $phone=if($hadConfig){Get-Content -LiteralPath $config -Raw -Encoding UTF8 | ConvertFrom-Json}else{[pscustomobject]@{}}
  if($hadConfig){Copy-Item -LiteralPath $config -Destination $backup -Force}
  $phone | Add-Member -NotePropertyName hotspotAdapter -NotePropertyValue $HotspotAdapter -Force
}
"Update $(Get-Date -Format o)" | Set-Content $log
try {
  Stop-Service OoredooDashboard
  if($HotspotAdapter){$phone | ConvertTo-Json | Set-Content -LiteralPath $config -Encoding UTF8}
  foreach($name in $files) {
    Copy-Item -LiteralPath (Join-Path $source $name) -Destination $dest -Force
  }
  Start-Service OoredooDashboard
  Start-Sleep 2
  $url='http://127.0.0.1:48177/api/status'
  $a=Invoke-RestMethod $url -TimeoutSec 7
  Start-Sleep 3
  $b=Invoke-RestMethod $url -TimeoutSec 7
  if ($b.version -ne 5 -or $b.links.cell.counterError -or $b.links.wifi.counterError) {throw 'Service health check failed'}
  $page=Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:48177/' -TimeoutSec 5
  if(!$page.Content.Contains('id="merge-panel"') -or $page.Headers['Content-Security-Policy'] -notmatch '127\.0\.0\.1:48178'){throw 'Unified dashboard check failed'}
  'Version 5 active' | Add-Content $log
} catch {
  $_.Exception.Message | Add-Content $log
  Stop-Service OoredooDashboard -ErrorAction SilentlyContinue
  if($HotspotAdapter){
    if($hadConfig){Copy-Item -LiteralPath (Join-Path $backup 'phone.json') -Destination $config -Force}
    elseif(Test-Path -LiteralPath $config){Remove-Item -LiteralPath $config}
  }
  foreach ($name in $files){
    if($name -eq 'favicon.svg' -and !$hadIcon){
      Remove-Item -LiteralPath (Join-Path $dest $name) -ErrorAction SilentlyContinue
      continue
    }
    Copy-Item -LiteralPath (Join-Path $backup $name) -Destination $dest -Force
  }
  Start-Service OoredooDashboard
  throw
}

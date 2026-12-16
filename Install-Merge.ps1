[CmdletBinding()]
param(
    [ValidateRange(-1,1000000)][int]$MobileMB=5,
    [string[]]$Phone=@(),
    [switch]$Remove
)
$ErrorActionPreference='Stop'
$root=Join-Path $env:LOCALAPPDATA 'WiFiMerge'
$startup=Join-Path ([Environment]::GetFolderPath('Startup')) 'WiFi Merge.lnk'
$desktop=[Environment]::GetFolderPath('Desktop')
$browser=Join-Path $desktop 'Merge Browser.lnk'
$download=Join-Path $desktop 'Merge Download.lnk'
$panel=Join-Path $desktop 'Merge Dashboard.url'
$engine=Join-Path $root 'merge\engine.py'
$shell=New-Object -ComObject WScript.Shell
$shortcuts=@($startup,$panel,$browser,$download)
foreach($item in $shortcuts){
    if(!(Test-Path -LiteralPath $item)){continue}
    $existing=$shell.CreateShortcut($item)
    $owned=if($item -eq $panel){$existing.TargetPath -eq 'http://127.0.0.1:48178/'}
           elseif($item -eq $browser){$existing.Arguments.Contains('"' + $root + '\Edge"')}
           elseif($item -eq $startup){$existing.Arguments.StartsWith('"'+$engine+'"')}
           else{$existing.Arguments -eq ('"'+$root+'\merge\save.py"')}
    if(!$owned){throw "Existing unrelated shortcut at $item"}
}
function Stop-MergeInstance {
    $workers=@(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object {
        $_.CommandLine -and $_.CommandLine.Contains(('"' + $engine + '"'))
    })
    foreach($worker in $workers){
        Stop-Process -Id $worker.ProcessId -ErrorAction Stop
    }
    if($workers.Count){Start-Sleep -Seconds 5}
}
if($Remove){
    if(Test-Path "$env:ProgramFiles\WiFi Merge Router\system.key"){throw 'Remove System Merge first'}
    Stop-MergeInstance
    foreach($item in $shortcuts){
        if(Test-Path -LiteralPath $item){Remove-Item -LiteralPath $item}
    }
    "Stopped. Files, browser profile and allowance history retained in $root"
    return
}
$python=(& python -c "import pathlib,sys;assert sys.version_info>=(3,11);print(pathlib.Path(sys.executable).with_name('pythonw.exe'))")
if($LASTEXITCODE -or !(Test-Path -LiteralPath $python)){throw 'Install Python 3.11+ with pythonw.exe'}
$edge=Join-Path ${env:ProgramFiles(x86)} 'Microsoft\Edge\Application\msedge.exe'
if(!(Test-Path -LiteralPath $edge)){throw 'Microsoft Edge not found'}
& (Join-Path $PSScriptRoot 'Build-Merge.ps1')
& (Join-Path $PSScriptRoot 'Build-NetMerge.ps1')
$argsLine='"'+$engine+'" --mobile-mb '+$MobileMB
foreach($aliasName in $Phone){
    if($aliasName -match '["\r\n\\]' -or !$aliasName){throw 'Invalid phone alias'}
    $argsLine+=' --phone="'+$aliasName+'"'
}
$files=@('engine.py','router.py','download.py','save.py','view.js','style.css','index.html','overview.html','overview.css','app.js','favicon.svg')
$overview=@{'overview.html'='index.html';'overview.css'='style.css';'app.js'='app.js';'favicon.svg'='favicon.svg'}
$original=@{}
$targets=$shortcuts + @("$root\build\Links.exe") + @($files | ForEach-Object {Join-Path "$root\merge" $_})
$native=@('MergeRouter.exe','net-merge-LICENSE.txt','THIRD-PARTY-NOTICES.md')
$targets+=@($native | ForEach-Object {Join-Path "$root\build" $_})
foreach($item in $targets){
    if(Test-Path -LiteralPath $item){$original[$item]=[IO.File]::ReadAllBytes($item)}
}
$previous=if($original.ContainsKey($startup)){$shell.CreateShortcut($startup)}
$oldTarget=if($previous){$previous.TargetPath}
$oldArgs=if($previous){$previous.Arguments}
$process=$null
$state=$null
Stop-MergeInstance
try {
foreach($port in 48178,48179){
    if(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue){throw "Port $port already in use"}
}
New-Item -ItemType Directory -Force -Path "$root\build","$root\merge" | Out-Null
if(!(Test-Path "$root\controller.key")){
    $key=& python -c "import secrets;print(secrets.token_hex(32))"
    if($LASTEXITCODE -or $key -notmatch '^[a-f0-9]{64}$'){throw 'Cannot create controller key'}
    [IO.File]::WriteAllText("$root\controller.key",$key)
}
Copy-Item -LiteralPath "$PSScriptRoot\build\Links.exe" -Destination "$root\build" -Force
foreach($item in $native){Copy-Item -LiteralPath "$PSScriptRoot\build\$item" -Destination "$root\build" -Force}
foreach($file in $files){
    $source=if($overview.ContainsKey($file)){Join-Path "$PSScriptRoot\src\network-dashboard" $overview[$file]}else{"$PSScriptRoot\merge\$file"}
    Copy-Item -LiteralPath $source -Destination "$root\merge\$file" -Force
}
$process=Start-Process -FilePath $python -ArgumentList $argsLine -WorkingDirectory $root -WindowStyle Hidden -PassThru
for($i=0;$i -lt 12;$i++){
    Start-Sleep -Milliseconds 500
    if($process.HasExited){throw 'Merge exited. Run python merge/engine.py in the console to inspect the error.'}
    try{
        $state=Invoke-RestMethod 'http://127.0.0.1:48178/api/status' -TimeoutSec 2
        if($state.ready -and $state.engine -in 'app','system'){break}
    }catch{}
}
if(!$state.ready){throw 'Adapter scanner did not respond'}
if($state.engine -notin 'app','system'){throw 'net-merge did not start'}
$login=$shell.CreateShortcut($startup)
$login.TargetPath=$python
$login.Arguments=$argsLine
$login.WorkingDirectory=$root
$login.Save()
$dashboard=$shell.CreateShortcut($panel)
$dashboard.TargetPath='http://127.0.0.1:48178/'
$dashboard.Save()
$shortcut=$shell.CreateShortcut($browser)
$shortcut.TargetPath=$edge
$shortcut.Arguments='--user-data-dir="'+$root+'\Edge" --no-first-run --proxy-server="https=127.0.0.1:48179" http://127.0.0.1:48178/'
$shortcut.Save()
$hasTk=(& python -c "import importlib.util;print(int(importlib.util.find_spec('tkinter') is not None))")
if($hasTk -eq '1'){
    $save=$shell.CreateShortcut($download)
    $save.TargetPath=$python
    $save.Arguments='"'+$root+'\merge\save.py"'
    $save.WorkingDirectory=$root
    $save.Save()
}else{Write-Warning 'Tk unavailable. Use merge/download.py instead.'}
} catch {
    if($process -and !$process.HasExited){Stop-Process -InputObject $process;Start-Sleep -Seconds 5}
    foreach($item in $targets){
        if($original.ContainsKey($item)){[IO.File]::WriteAllBytes($item,$original[$item])}
        elseif(Test-Path -LiteralPath $item){Remove-Item -LiteralPath $item}
    }
    if($oldTarget){Start-Process -FilePath $oldTarget -ArgumentList $oldArgs -WorkingDirectory $root -WindowStyle Hidden}
    throw
}
$display=if($MobileMB -eq -1){'Unlimited'}else{"$MobileMB MB/day"}
"Running at http://127.0.0.1:48178/ with default $display per phone. Use Merge Browser for HTTPS."

$ErrorActionPreference='Stop'
$build=Join-Path $PSScriptRoot '..\build'
$worker=Join-Path $build 'Ooredoo Automatic Switch.ps1'
& $worker -Test
& (Join-Path $PSScriptRoot 'Test-Policy.ps1') -SourcePath $worker
$compiler=Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
& $compiler /nologo /main:TestQuality /platform:x64 /r:System.Management.dll /r:System.ServiceProcess.dll /r:System.Web.Extensions.dll "/out:$build\TestQuality.exe" "$build\network-dashboard\Dashboard.cs" "$PSScriptRoot\Test-Quality.cs"
if($LASTEXITCODE){throw 'Quality test compilation failed'}
& "$build\TestQuality.exe"
if($LASTEXITCODE){throw 'Quality tests failed'}

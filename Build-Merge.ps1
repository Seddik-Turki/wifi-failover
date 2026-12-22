$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    New-Item -ItemType Directory -Force build | Out-Null
    $compiler = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    & $compiler /nologo /optimize+ /platform:x64 /main:Links /r:System.Management.dll /r:System.ServiceProcess.dll /r:System.Web.Extensions.dll /out:build\Links.exe merge\Links.cs src\network-dashboard\Dashboard.cs
    if ($LASTEXITCODE) {throw 'Adapter discovery build failed'}
} finally { Pop-Location }

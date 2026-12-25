[CmdletBinding()]
param([switch]$Driver)
$ErrorActionPreference='Stop'
$pin='884264a29b798b0e34f693e02918f3b59864210d'
$root=Join-Path $PSScriptRoot 'build'
$up=Join-Path $root 'upstream'
$go=Join-Path $root 'go\bin\go.exe'
if(!(Test-Path $go)){$go=(Get-Command go.exe -ErrorAction Stop).Source}
if(!(Test-Path "$up\.git")){
    git clone --no-checkout https://github.com/net-merge/net-merge.git $up
    if($LASTEXITCODE){throw 'Cannot download net-merge'}
    git -C $up checkout --detach $pin
}
if((git -C $up rev-parse HEAD) -ne $pin){throw 'Unexpected upstream revision'}
# Export the pinned tree so a local change in the upstream checkout cannot enter the build.
$tree=Join-Path $root ('source-'+[guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tree | Out-Null
git -C $up archive --format=tar -o "$tree\source.tar" $pin
if($LASTEXITCODE){throw 'Cannot export net-merge'}
tar.exe -xf "$tree\source.tar" -C $tree
if($LASTEXITCODE){throw 'Cannot extract net-merge'}
New-Item -ItemType Directory "$tree\cmd\wifi-merge" | Out-Null
Copy-Item "$PSScriptRoot\native\*.go" "$tree\cmd\wifi-merge"
Copy-Item "$PSScriptRoot\native\adaptive\*.go" "$tree\internal\engine"
git -C $tree apply --whitespace=nowarn "$PSScriptRoot\native\adaptive.patch"
if($LASTEXITCODE){throw 'Adaptive scheduling hooks failed'}
$flow=Join-Path $tree 'internal\engine\flowconn.go'
$s=[IO.File]::ReadAllText($flow)
$edits=[ordered]@{
    'type slotConn struct {'="var AllowPayload func(string,int,int) bool`nfunc (c *slotConn) InterfaceIndex() int { return c.sl.Index() }`ntype slotConn struct {"
    'n, err := c.TCPConn.Read(p)'="n, err := c.TCPConn.Read(p)`n if n>0 && AllowPayload!=nil && !AllowPayload(c.sl.Name,c.sl.Index(),n){return 0,net.ErrClosed}"
    'n, err := c.sl.writePaced(c.TCPConn, p, false)'="if AllowPayload!=nil && !AllowPayload(c.sl.Name,c.sl.Index(),len(p)){return 0,net.ErrClosed}`n n, err := c.sl.writePaced(c.TCPConn, p, false)"
    'n, a, err := c.PacketConn.ReadFrom(p)'="n, a, err := c.PacketConn.ReadFrom(p)`n if n>0 && AllowPayload!=nil && !AllowPayload(c.sl.Name,c.sl.Index(),n){return 0,nil,net.ErrClosed}"
    'c.sl.throttlePacket(false, len(p))'="if AllowPayload!=nil && !AllowPayload(c.sl.Name,c.sl.Index(),len(p)){return 0,net.ErrClosed}`n c.sl.throttlePacket(false, len(p))"
}
foreach($item in $edits.GetEnumerator()){
    if(!$s.Contains($item.Key)){throw 'Upstream quota hook mismatch'}
    $s=$s.Replace($item.Key,$item.Value)
}
[IO.File]::WriteAllText($flow,$s)
$win=Join-Path $tree 'internal\tun\tun_windows.go'
$source=[IO.File]::ReadAllText($win)
# The router runs and recovers in the same protected working directory.
$source=$source.Replace('filepath.Join(os.TempDir(), "net-merge-weakhost.txt")','filepath.Join(".", "net-merge-weakhost.txt")').Replace('prepareHook = ensureNetSetup','prepareHook = nil')
[IO.File]::WriteAllText($win,$source)
Push-Location $tree
try{
    & $go test -mod=readonly ./internal/engine ./internal/tun ./cmd/wifi-merge
    if($LASTEXITCODE){throw 'net-merge tests failed'}
    & $go build -mod=readonly -trimpath -buildvcs=false -o "$root\MergeRouter.exe" ./cmd/wifi-merge
    if($LASTEXITCODE){throw 'net-merge build failed'}
    Copy-Item LICENSE "$root\net-merge-LICENSE.txt" -Force
    Copy-Item THIRD-PARTY-NOTICES.md "$root\THIRD-PARTY-NOTICES.md" -Force
    if($Driver){ & .\scripts\fetch-wintun.ps1 -OutDir $root }
} finally {Pop-Location}

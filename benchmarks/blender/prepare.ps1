#Requires -Version 7.2
[CmdletBinding()]
param([Parameter(Mandatory)][string]$ValenCheckout,[string]$Build='target/rover-image')
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$checkout = (Resolve-Path -LiteralPath $ValenCheckout).Path
if ((git -C $checkout rev-parse HEAD) -cne 'c026bbb09c38da9d01f240e2e7a848dfa2f9f27c') {throw 'Unexpected Open Skydive checkout'}
$expected = @{
    'localhost/dcc-buddy-private-blender:5.1.1-ed30d927c6' = '05d52678b7eeb1921c979da86e90f77bd2cb7ec12e0b85d35aedf8e13091faa1'
    'docker.io/library/node:22.22.3-bookworm' = '6eeb7d0d7d0ff8fc48d63cfc203ae16233d36ba7fa575a5e904e70af15861f44'
}
foreach ($tag in $expected.Keys) {
    if ((podman image inspect --format '{{.ID}}' $tag) -cne $expected[$tag]) { throw "Missing pinned local image $tag" }
}
$dir = (New-Item -Path $Build -ItemType Directory).FullName
Push-Location $dir
try {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'Containerfile') -Destination .
    gh release download v0.2.0 -R ThinkFlowLab/openSkydive --pattern openSkydive-Linux.deb
    if ($LASTEXITCODE -or (Get-FileHash openSkydive-Linux.deb).Hash -ine '41b4d8a8696c3ac7a52ffa7c4c305c911d3f5f99c9c80b617bec4162fe93de46') {throw 'openSkydive download failed verification'}
    tar -xf openSkydive-Linux.deb data.tar.gz
    if ($LASTEXITCODE) {throw 'Unable to extract package'}
    $archive = 'deskdive-x86_64-unknown-linux-gnu.tar.gz'
    gh release download v0.4.2 -R lymvista/DeskDive --pattern $archive
    if ($LASTEXITCODE -or (Get-FileHash $archive).Hash -ine '6c64b9d9e853a53164dc81fe7acb91f263c5de068c850fa8fd3ecc34d60ca0ec') {throw 'DeskDive download failed verification'}
    git -C $checkout archive --format=tar HEAD desktop src package.json -o (Join-Path $dir 'valen.tar')
    if ($LASTEXITCODE) {throw 'Unable to export Valen'}
    $lock = git -C $checkout show HEAD:package-lock.json | ConvertFrom-Json -AsHashtable
    foreach ($name in 'koffi','@koromix/koffi-linux-x64') {
        $file = (vx npm pack "$name@3.5.0" --silent --ignore-scripts | Select-Object -First 1)
        if ($LASTEXITCODE -or $file -notmatch '^[a-z0-9.-]+\.tgz$') { throw 'Dependency download failed' }
        $raw = [IO.File]::ReadAllBytes((Join-Path $dir $file))
        $digest = 'sha512-' + [Convert]::ToBase64String([Security.Cryptography.SHA512]::HashData($raw))
        if ($digest -cne $lock.packages["node_modules/$name"].integrity) {throw 'Package integrity mismatch'}
    }
    Invoke-WebRequest https://dl.suckless.org/dwm/dwm-6.8.tar.gz -OutFile dwm-6.8.tar.gz
    if ((Get-FileHash dwm-6.8.tar.gz).Hash -ine 'bcf540589ad174d4073f4efa658828411e2f5ba63196cfaf6b71363700f590b7') {throw 'Unexpected dwm archive'}
    podman build --pull=never --network=none --iidfile image.id .
    if ($LASTEXITCODE) {throw 'Build failed'}
} finally { Pop-Location }

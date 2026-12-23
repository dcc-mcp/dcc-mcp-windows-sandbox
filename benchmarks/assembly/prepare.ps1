#Requires -Version 7.2
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-f0-9]{64}$')][string]$Base,
    [Parameter(Mandatory)][string]$OpenSky,
    [Parameter(Mandatory)][string]$DiveMakeup,
    [string]$Output='target/assembly-image'
)
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest

function Export-DriverSource($path,$revision,$outputPath,$folders) {
    if ((git -C $path rev-parse HEAD) -cne $revision) { throw "Unexpected revision in $path" }
    git -C $path archive --format=tar -o $outputPath $revision @folders
    if ($LASTEXITCODE) { throw "Source export failed for $path" }
}

$root = (New-Item -Path $Output -ItemType Directory).FullName
$goDir = (New-Item -Path (Join-Path $root 'src') -ItemType Directory).FullName
$context = (New-Item -Path (Join-Path $root 'build') -ItemType Directory).FullName
Export-DriverSource $OpenSky '5c2ade734129fccf3c625f95fe31f2262b5455cc' (Join-Path $context 'sky.tar') @('app','package.json')
$archive = Join-Path $root 'makeup.tar'
Export-DriverSource $DiveMakeup '56f29b57d9ab7266b5fa34ed3cce9af9509fbb7d' $archive @('internal','go.mod','go.sum')
tar -xf $archive -C $goDir
if ($LASTEXITCODE) {throw 'Cannot unpack DiveMakeup'}
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'drivers/target.go') -Destination (Join-Path $goDir 'internal/executor/rover_target_linux.go')
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'drivers/target_test.go') -Destination (Join-Path $goDir 'internal/executor/rover_target_linux_test.go')
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'drivers/driver.go') -Destination (Join-Path $goDir 'internal/executor/rover_trial_linux.go')
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'drivers/main.go') -Destination $goDir
$prior = @($env:GOOS,$env:GOARCH,$env:CGO_ENABLED)
Push-Location $goDir
try {
    $env:GOOS='linux'
    $env:GOARCH='amd64'
    $env:CGO_ENABLED='0'
    vx go build -trimpath -o (Join-Path $context 'makeup') ./main.go
    if ($LASTEXITCODE) {throw 'DiveMakeup adapter build failed'}
} finally {
    $env:GOOS,$env:GOARCH,$env:CGO_ENABLED=$prior
    Pop-Location
}
$deb=Join-Path $context 'xdotool.deb'
Invoke-WebRequest 'https://archive.ubuntu.com/ubuntu/pool/universe/x/xdotool/xdotool_3.20160805.1-5.1build1_amd64.deb' -OutFile $deb
if ((Get-FileHash $deb).Hash -ine 'fda12b12adf99fa7d93cbc89baf53def35449e9ea04ec0f34dc5a92042a6a68f') {throw 'Wrong Ubuntu package'}
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'Containerfile') -Destination $context
if ((podman image inspect $Base --format '{{.ID}}') -cne $Base) { throw 'Missing local base image' }
podman build --pull=never --network=none --build-arg "BASE=$Base" --iidfile (Join-Path $root 'image.id') $context
if ($LASTEXITCODE) {throw 'Assembly image build failed'}

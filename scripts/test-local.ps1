#Requires -Version 7.2
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Executable,
    [Parameter(Mandatory)][string]$BlenderDirectory,
    [string]$SevenZipDirectory = "$env:ProgramFiles\7-Zip",
    [string]$OutputRoot = 'target'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$exe = (Get-Item -LiteralPath $Executable).FullName
$root = (New-Item -ItemType Directory -Path (Join-Path $OutputRoot ("sandbox-" + [guid]::NewGuid().ToString('N')))).FullName
Write-Host "Results in $root"
& $exe doctor | Out-Host
if ($LASTEXITCODE -ne 0) { throw 'Sandbox host checks failed.' }
foreach ($fixture in @(
    @{name='7zip-smoke'; source=$SevenZipDirectory; artifact='roundtrip.7z'},
    @{name='blender-smoke'; source=$BlenderDirectory; artifact='sandbox-cube.blend'}
)) {
    $run = Join-Path $root $fixture.name
    $summary = & $exe smoke $fixture.name $fixture.source $run
    if ($LASTEXITCODE -ne 0) { throw "$($fixture.name) failed. $summary" }
    $evidence = $summary | ConvertFrom-Json
    $artifact = Get-Item -LiteralPath (Join-Path $run "output/$($fixture.artifact)")
    if ($evidence.receipt.preset -cne $fixture.name -or $evidence.receipt.passed -ne $true -or
        $evidence.receipt.guest_state -cne 'completed' -or $artifact.Length -lt 1 -or
        $evidence.cleanup.state -notin 'owned_session_closed','owned_session_not_running') {
        throw "Incomplete test or cleanup evidence in $run."
    }
    $summary | Set-Content -LiteralPath (Join-Path $run 'summary.json') -Encoding utf8NoBOM
    $summary
}

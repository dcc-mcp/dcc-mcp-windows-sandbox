$ErrorActionPreference = 'Stop'
$inputRoot = 'C:\ProbeInput'
$outputRoot = 'C:\ProbeOutput'
$result = [ordered]@{ schema_version = 1; preset = 'blender-smoke'; state = 'initializing'; guest_handshake = $false; guest_build = [Environment]::OSVersion.Version.Build }
function Write-Receipt {
    $tmp = Join-Path $outputRoot 'receipt.next'
    $result | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $tmp -Encoding UTF8
    Move-Item -LiteralPath $tmp -Destination (Join-Path $outputRoot 'receipt.json') -Force
}
try {
    $runFile = Join-Path $inputRoot 'run.id'
    if (Test-Path -LiteralPath $runFile -PathType Leaf) {
        $result['run_id'] = [IO.File]::ReadAllText($runFile)
    }
    $batch = [Security.Principal.WindowsIdentity]::GetCurrent().IsSystem -and $result['run_id'] -cmatch '^[a-f0-9]{32}$'
    if (($env:USERNAME -ine 'WDAGUtilityAccount' -and !$batch) -or -not (Test-Path -LiteralPath $inputRoot -PathType Container) -or -not (Test-Path -LiteralPath $outputRoot -PathType Container)) {
        throw 'Guest identity or mapped test folders are unavailable.'
    }
    $result['guest_handshake'] = $true
    $result['state'] = 'ready'
    Write-Receipt
    $result['state'] = 'running'
    Write-Receipt
    $zip = Join-Path $inputRoot 'blender-5.1.1-windows-x64.zip'
    $want = (Get-Content -Raw -LiteralPath (Join-Path $inputRoot 'blender.sha256')).Trim()
    if ($want -notmatch '^[a-fA-F0-9]{64}$' -or (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ine $want) { throw 'The Blender archive does not match the pinned digest.' }
    $staging = Join-Path $env:TEMP 'blender-sandbox-smoke-511'
    New-Item -ItemType Directory $staging | Out-Null
    & "$env:SystemRoot\System32\tar.exe" -xf $zip -C $staging
    if ($LASTEXITCODE -ne 0) { throw 'Blender extraction failed.' }
    $blender = Join-Path $staging 'blender-5.1.1-windows-x64\blender.exe'
    if (-not (Test-Path -LiteralPath $blender -PathType Leaf)) { throw 'Pinned Blender executable missing.' }
    & $blender --background --factory-startup --disable-autoexec --python-exit-code 9 --python (Join-Path $inputRoot 'create_fixture.py')
    if ($LASTEXITCODE -ne 0) { throw "Blender creation failed: exit $LASTEXITCODE." }
    & $blender --background --factory-startup --disable-autoexec (Join-Path $outputRoot 'sandbox-cube.blend') --python-exit-code 9 --python (Join-Path $inputRoot 'verify_fixture.py')
    if ($LASTEXITCODE -ne 0) { throw "Blender independent reopen failed: exit $LASTEXITCODE." }
    $proof = Get-Content -Raw -LiteralPath (Join-Path $outputRoot 'blender-proof.json') | ConvertFrom-Json
    $result['state'] = 'completed'
    $result['proof'] = $proof
    $result['passed'] = $true
    $result['scene_saved'] = $true
    $result['scene_reopened'] = $proof.reopened
    $result['geometry_verified'] = $true
    $result['blender_version'] = $proof.blender_version
    $result['object_count'] = $proof.object_count
    $result['artifact'] = 'sandbox-cube.blend'
} catch {
    $result['state'] = 'failed'
    $result['error'] = $_.Exception.Message
}
Write-Receipt

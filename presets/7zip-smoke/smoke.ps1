$ErrorActionPreference = 'Stop'
$inputRoot = 'C:\ProbeInput'
$outputRoot = 'C:\ProbeOutput'
$result = [ordered]@{ schema_version = 1; preset = '7zip-smoke'; state = 'running' }
function Write-Receipt {
    $tmp = Join-Path $outputRoot 'receipt.next'
    $result | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $tmp -Encoding UTF8
    Move-Item -LiteralPath $tmp -Destination (Join-Path $outputRoot 'receipt.json') -Force
}
try {
    $result.run_id = [IO.File]::ReadAllText((Join-Path $inputRoot 'run.id'))
    if ($result.run_id -cnotmatch '^[0-9a-f]{32}$' -or
        ($env:USERNAME -ine 'WDAGUtilityAccount' -and ![Security.Principal.WindowsIdentity]::GetCurrent().IsSystem)) {
        throw 'Expected a batch or interactive Sandbox run.'
    }
    Write-Receipt
    $work = (New-Item -ItemType Directory -Path (Join-Path $env:TEMP '7zip-smoke')).FullName
    $source = Join-Path $work 'payload.txt'
    [IO.File]::WriteAllText($source, $result.run_id)
    $zip = Join-Path $outputRoot 'roundtrip.7z'
    $exe = Join-Path $inputRoot '7z.exe'
    & $exe a -t7z $zip $source | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Archive creation failed.' }
    $dest = Join-Path $work 'reopened'
    & $exe x $zip "-o$dest" | Out-Null
    if ($LASTEXITCODE -ne 0 -or [IO.File]::ReadAllText((Join-Path $dest 'payload.txt')) -cne $result.run_id) {
        throw 'Archive verification failed.'
    }
    $result.artifact = 'roundtrip.7z'
    $result.roundtrip_verified = $true
    $result.passed = $true
    $result.state = 'completed'
} catch {
    $result.state = 'failed'
    $result.error = $_.Exception.Message
}
Write-Receipt

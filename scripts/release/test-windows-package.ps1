[CmdletBinding()]
param([Parameter(Mandatory)][string]$Executable)
$ErrorActionPreference = 'Stop'
$tool = Join-Path $PSScriptRoot 'windows-package.ps1'
$exe = (Resolve-Path -LiteralPath $Executable).Path
$tag = 'v0.1.0'
$commit = '0' * 40
$temp = (Resolve-Path -LiteralPath ([IO.Path]::GetTempPath())).Path.TrimEnd('\') + '\'
$probe = (New-Item -Path (Join-Path $temp ('sandbox-package-test-' + [guid]::NewGuid().ToString('N'))) -ItemType Directory).FullName
$startingLocalAppData = $env:LOCALAPPDATA
try {
    $env:LOCALAPPDATA = $probe
    $output = Join-Path $probe 'candidate'
    $candidate = & $tool -Mode Pack -Tag $tag -SourceCommit $commit -Executable $exe -OutputDirectory $output
    if ($candidate.sha256 -ne (Get-FileHash -LiteralPath $candidate.asset -Algorithm SHA256).Hash.ToLowerInvariant()) {
        throw 'Candidate digest did not match the package.'
    }
    $zip = [IO.Compression.ZipFile]::OpenRead($candidate.asset)
    try {
        foreach ($entry in 'presets/7zip-smoke/smoke.ps1','scripts/start-podman-blender.ps1','scripts/test-local.ps1','docs/local-tests.md') {
            if (!$zip.GetEntry($entry)) { throw "Candidate is missing $entry." }
        }
        $reader = [IO.StreamReader]::new($zip.GetEntry('release.json').Open())
        try { $manifest = $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
        if ($manifest.windows_authenticode -cne 'unsigned' -or $manifest.source_commit -cne $commit) {
            throw 'Candidate is not explicitly labelled unsigned or did not bind the source.'
        }
    } finally { $zip.Dispose() }

    $missing = Join-Path $probe 'missing.bundle.json'
    $tampered = Join-Path $probe 'tampered.bundle.json'
    [IO.File]::WriteAllText($tampered, '{"mediaType":"application/vnd.dev.sigstore.bundle.v0.3+json","verificationMaterial":{}}')
    foreach ($case in @(
        @{bundle=$missing; sha=('0' * 64); error='Package digest mismatch'},
        @{bundle=$missing; sha=$candidate.sha256; error='Release provenance bundle is missing'},
        @{bundle=$tampered; sha=$candidate.sha256; error='Release provenance verification failed'}
    )) {
        try {
            & $tool -Mode Install -Tag $tag -SourceCommit $commit -Package $candidate.asset -Bundle $case.bundle -Sha256 $case.sha | Out-Null
            throw "Install accepted negative test $($case.error)."
        } catch {
            if (!$_.Exception.Message.Contains($case.error)) { throw }
        }
    }
    if (Test-Path -LiteralPath (Join-Path $probe 'dcc-mcp')) {
        throw 'A negative install changed the per-user package directory.'
    }
    Write-Output 'Pack labelled the candidate unsigned; install rejected the wrong digest and missing/malformed provenance.'
} finally {
    $env:LOCALAPPDATA = $startingLocalAppData
    $path = (Resolve-Path -LiteralPath $probe).Path
    if ($path.StartsWith($temp, [StringComparison]::OrdinalIgnoreCase) -and (Split-Path -Leaf $path) -match '^sandbox-package-test-[a-f0-9]{32}$') {
        Remove-Item -LiteralPath $path -Recurse -Force
    }
}
exit 0

[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Package,
    [Parameter(Mandatory)][string]$Bundle,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{64}$')][string]$Sha256,
    [Parameter(Mandatory)][ValidatePattern('^v[0-9]+\.[0-9]+\.[0-9]+$')][string]$Tag
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$repo = 'dcc-mcp/dcc-mcp-windows-sandbox'
$ref = 'refs/heads/test/windows-package-provenance'
if ($env:GITHUB_ACTIONS -cne 'true' -or $env:GITHUB_REPOSITORY -cne $repo -or
    $env:GITHUB_REF -cne $ref -or $env:GITHUB_SHA -cnotmatch '^[0-9a-f]{40}$') {
    throw 'This trust policy is reserved for the preview workflow on GitHub-hosted CI.'
}
if ((Get-FileHash -LiteralPath $Package -Algorithm SHA256).Hash -ine $Sha256) {
    throw 'The built preview asset does not match its recorded digest.'
}
$workflow = "$repo/.github/workflows/windows-preview-attestation.yml"
gh attestation verify $Package --bundle $Bundle --repo $repo --signer-workflow $workflow --source-ref $ref --source-digest $env:GITHUB_SHA --deny-self-hosted-runners
if ($LASTEXITCODE -ne 0) { throw 'Authentic preview provenance did not verify.' }

$consumer = Join-Path $PSScriptRoot 'windows-package.ps1'
$testRoot = (New-Item -Path (Join-Path $env:RUNNER_TEMP ('preview-install-' + [guid]::NewGuid().ToString('N'))) -ItemType Directory).FullName
$name = "dcc-mcp-windows-sandbox-$Tag-x86_64-pc-windows-msvc.zip"
$alias = Join-Path $testRoot $name
Copy-Item -LiteralPath $Package -Destination $alias

$common = @{Mode='Install'; Tag=$Tag; SourceCommit=$env:GITHUB_SHA; Package=$alias; Bundle=$Bundle; Sha256=$Sha256}
$defaultLocalAppData = $env:LOCALAPPDATA
try {
    $env:LOCALAPPDATA = Join-Path $testRoot 'release-rejection'
    try {
        & $consumer @common | Out-Null
        throw 'Release tooling accepted a preview proof.'
    } catch {
        if (!$_.Exception.Message.Contains('Release provenance verification failed')) { throw }
    }
    if (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'dcc-mcp/windows-sandbox/versions')) { throw 'Rejected release install created an app directory.' }

    # Exercise the actual installer logic without adding a preview override to it.
    # Make a throwaway copy with the two trust literals replaced; never upload it.
    $source = Get-Content -LiteralPath $consumer -Raw
    $keys = @('.github/workflows/windows-release-candidate.yml', 'refs/tags/$Tag')
    foreach ($key in $keys) {
        if ([regex]::Matches($source, [regex]::Escape($key)).Count -ne 1) {
            throw 'Production trust anchor changed; inspect before preview testing.'
        }
    }
    $copy = Join-Path $testRoot 'test-only-consumer.ps1'
    $source = $source.Replace($keys[0], '.github/workflows/windows-preview-attestation.yml').Replace($keys[1], $ref)
    [IO.File]::WriteAllText($copy, $source)

    # A recomputed hash cannot turn modified bytes into the attested subject.
    $alteredDir = (New-Item -Path (Join-Path $testRoot 'altered') -ItemType Directory).FullName
    $altered = Join-Path $alteredDir $name
    Copy-Item -LiteralPath $alias -Destination $altered
    [IO.File]::AppendAllText($altered, 'ALTERED PREVIEW')
    $alteredArgs = $common.Clone()
    $alteredArgs.Package = $altered
    $alteredArgs.Sha256 = (Get-FileHash -LiteralPath $altered -Algorithm SHA256).Hash.ToLowerInvariant()
    $env:LOCALAPPDATA = Join-Path $testRoot 'tamper-rejection'
    try {
        & $copy @alteredArgs | Out-Null
        throw 'The preview verifier accepted bytes outside the authentic provenance.'
    } catch {
        if (!$_.Exception.Message.Contains('Release provenance verification failed')) { throw }
    }
    if (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'dcc-mcp/windows-sandbox/versions')) { throw 'Rejected tampered install created an app directory.' }

    $env:LOCALAPPDATA = Join-Path $testRoot 'preview-success'
    Set-Content -LiteralPath $alias -Stream Zone.Identifier -Value ("[ZoneTransfer]" + [Environment]::NewLine + "ZoneId=4" + [Environment]::NewLine)
    $installed = & $copy @common
    if ($installed.windows_authenticode -cne 'unsigned' -or $installed.sandbox_feature_changed -or
        !(Test-Path -LiteralPath $installed.executable -PathType Leaf)) {
        throw 'Preview test installer did not produce the expected unsigned executable.'
    }
    $zone = Get-Content -LiteralPath $installed.executable -Stream Zone.Identifier -Raw
    if ($zone -notmatch '(?m)^ZoneId=4\s*$') { throw 'The Restricted Zone marker was not preserved.' }
} finally {
    $env:LOCALAPPDATA = $defaultLocalAppData
}

$receipt = [ordered]@{
    kind='ci-preview-only-not-a-release'
    source_ref=$ref
    source_commit=$env:GITHUB_SHA
    workflow='.github/workflows/windows-preview-attestation.yml'
    artifact_sha256=$Sha256
    authentic_preview_verified=$true
    release_installer_rejected_preview=$true
    recomputed_digest_tamper_rejected=$true
    preview_trust_installed_into_disposable_directory=$true
    restricted_zone_mark_preserved=$true
    unsigned=$true
    sandbox_launched=$false
}
$dir = Split-Path -Parent $Package
Copy-Item -LiteralPath $Bundle -Destination "$Package.sigstore.json"
$receipt | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $dir 'preview-verification-receipt.json') -Encoding utf8NoBOM
$receipt | ConvertTo-Json
exit 0

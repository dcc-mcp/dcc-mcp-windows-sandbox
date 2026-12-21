[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Pack','Install')][string]$Mode,
    [Parameter(Mandatory)][ValidatePattern('^v[0-9]+\.[0-9]+\.[0-9]+$')][string]$Tag,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{40}$')][string]$SourceCommit,
    [Parameter(Mandatory)][ValidateNotNullOrEmpty()][string]$ExpectedPublisher,
    [string]$Executable,
    [string]$OutputDirectory,
    [string]$Package,
    [string]$Bundle,
    [ValidatePattern('^[0-9a-f]{64}$')][string]$Sha256
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (!$IsWindows) { throw 'Windows is required.' }

$repository = 'dcc-mcp/dcc-mcp-windows-sandbox'
$workflow = "$repository/.github/workflows/windows-release-candidate.yml"
$exeName = 'dcc-mcp-windows-sandbox.exe'
$version = $Tag.Substring(1)
$zipName = "dcc-mcp-windows-sandbox-$Tag-x86_64-pc-windows-msvc.zip"
$files = @(
    $exeName, 'LICENSE', 'README.md', 'release.json',
    'presets/blender-smoke/blender.sha256',
    'presets/blender-smoke/create_fixture.py',
    'presets/blender-smoke/smoke.cmd',
    'presets/blender-smoke/smoke.ps1',
    'presets/blender-smoke/verify_fixture.py',
    'skills/dcc-mcp-windows-sandbox/SKILL.md'
)
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

function Assert-Publisher([string]$Path) {
    $s = Get-AuthenticodeSignature -LiteralPath $Path
    if ($s.Status -ne 'Valid' -or !$s.SignerCertificate -or !$s.TimeStamperCertificate) {
        throw "A valid timestamped Authenticode signature is required (status: $($s.Status))."
    }
    if (![string]::Equals($s.SignerCertificate.Subject, $ExpectedPublisher, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'The Authenticode signer does not match the approved publisher.'
    }
}

if ($Mode -eq 'Pack') {
    if (!$Executable -or !$OutputDirectory) { throw 'Pack needs -Executable and -OutputDirectory.' }
    $binary = (Get-Item -LiteralPath $Executable).FullName
    Assert-Publisher $binary
    $reported = (& $binary --version | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $reported -ne "dcc-mcp-windows-sandbox $version") {
        throw 'Signed executable version does not match the requested tag.'
    }
    $root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
    $out = (New-Item -Path $OutputDirectory -ItemType Directory -Force).FullName
    $dest = Join-Path $out $zipName
    $sum = Join-Path $out 'SHA256SUMS.txt'
    if ((Test-Path -LiteralPath $dest) -or (Test-Path -LiteralPath $sum)) {
        throw 'Output already exists; choose a fresh release-candidate directory.'
    }
    $tempZip = "$dest.pending"
    $zip = [IO.Compression.ZipFile]::Open($tempZip, [IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($name in $files) {
            if ($name -eq 'release.json') {
                $data = $zip.CreateEntry($name)
                $writer = [IO.StreamWriter]::new($data.Open(), [Text.UTF8Encoding]::new($false))
                try {
                    $writer.WriteLine((@{schema = 1; tag = $Tag; source_commit = $SourceCommit; target = 'x86_64-pc-windows-msvc'} | ConvertTo-Json -Compress))
                } finally { $writer.Dispose() }
                continue
            }
            $source = if ($name -eq $exeName) { $binary } else { Join-Path $root $name }
            [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $source, $name) | Out-Null
        }
    } finally { $zip.Dispose() }
    Move-Item -LiteralPath $tempZip -Destination $dest
    $digest = (Get-FileHash -LiteralPath $dest -Algorithm SHA256).Hash.ToLowerInvariant()
    [IO.File]::WriteAllText($sum, "$digest  $zipName" + [Environment]::NewLine)
    [pscustomobject]@{ tag = $Tag; source_commit = $SourceCommit; asset = $dest; sha256 = $digest }
    return
}

if (!$Package -or !$Bundle -or !$Sha256) { throw 'Install needs -Package, -Bundle, and -Sha256.' }
$zipFile = Get-Item -LiteralPath $Package
if ($zipFile.Name -cne $zipName -or $zipFile.Length -gt 33554432) {
    throw 'The file does not match the expected Windows package name or size.'
}
$asset = $zipFile.FullName
# Keep the exact archive bytes immutable between verification and extraction.
$assetLease = [IO.File]::Open($asset, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
try {
    if ((Get-FileHash -LiteralPath $asset -Algorithm SHA256).Hash -ine $Sha256) {
        throw 'Package digest mismatch; nothing was installed.'
    }
    $bundleFile = (Get-Item -LiteralPath $Bundle).FullName
    $gh = (Get-Command gh.exe -CommandType Application -ErrorAction Stop).Source
    & $gh attestation verify $asset --bundle $bundleFile --repo $repository --signer-workflow $workflow --source-ref "refs/tags/$Tag" --source-digest $SourceCommit --deny-self-hosted-runners
    if ($LASTEXITCODE -ne 0) { throw 'Release provenance verification failed; nothing was installed.' }

    # Only create folders after the archive's digest and provenance have been verified.
    $prefix = Join-Path $env:LOCALAPPDATA 'dcc-mcp/windows-sandbox/versions'
    $prefix = (New-Item -Path $prefix -ItemType Directory -Force).FullName
    $dest = Join-Path $prefix $Tag
    if (Test-Path -LiteralPath $dest) { throw 'This version is already present. It will not be replaced.' }
    $stage = (New-Item -Path (Join-Path $prefix ('.staging-' + [guid]::NewGuid().ToString('N'))) -ItemType Directory).FullName
    try {
        $zip = [IO.Compression.ZipFile]::OpenRead($asset)
        try {
            if ($zip.Entries.Count -ne $files.Count -or ($zip.Entries | Measure-Object Length -Sum).Sum -gt 67108864) {
                throw 'Unexpected archive file count or expanded size.'
            }
            foreach ($name in $files) {
                $entry = $zip.GetEntry($name)
                if (!$entry) { throw "Package is missing $name." }
                $target = Join-Path $stage $name
                New-Item -Path (Split-Path -Parent $target) -ItemType Directory -Force | Out-Null
                [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target)
            }
        } finally { $zip.Dispose() }
        $manifest = Get-Content -LiteralPath (Join-Path $stage 'release.json') -Raw | ConvertFrom-Json
        if ($manifest.schema -ne 1 -or $manifest.tag -cne $Tag -or $manifest.source_commit -ine $SourceCommit -or $manifest.target -cne 'x86_64-pc-windows-msvc') {
            throw 'The verified package manifest does not match this release.'
        }
        $binary = Join-Path $stage $exeName
        Assert-Publisher $binary
        $reported = (& $binary --version | Out-String).Trim()
        if ($LASTEXITCODE -ne 0 -or $reported -ne "dcc-mcp-windows-sandbox $version") {
            throw 'The signed executable version does not match this release.'
        }
        $scope = $prefix.TrimEnd('\') + '\'
        $resolved = (Resolve-Path -LiteralPath $stage).Path
        if (!$resolved.StartsWith($scope, [StringComparison]::OrdinalIgnoreCase) -or !$dest.StartsWith($scope, [StringComparison]::OrdinalIgnoreCase)) {
            throw 'Install paths escaped the dedicated versions directory.'
        }
        [IO.Directory]::Move($resolved, $dest)
        [pscustomobject]@{ tag = $Tag; executable = (Join-Path $dest $exeName); mcp_args = @('mcp'); sandbox_feature_changed = $false }
    } finally {
        if (Test-Path -LiteralPath $stage) {
            $resolved = (Resolve-Path -LiteralPath $stage).Path
            if ($resolved.StartsWith(($prefix.TrimEnd('\') + '\'), [StringComparison]::OrdinalIgnoreCase)) {
                Remove-Item -LiteralPath $resolved -Recurse -Force
            }
        }
    }
} finally { $assetLease.Dispose() }

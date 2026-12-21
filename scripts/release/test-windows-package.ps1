[CmdletBinding()]
param([Parameter(Mandatory)][string]$UnsignedExecutable)
$ErrorActionPreference = 'Stop'
$tool = Join-Path $PSScriptRoot 'windows-package.ps1'
$exe = (Resolve-Path -LiteralPath $UnsignedExecutable).Path
$tag = 'v0.1.0'
$commit = '0' * 40
$subject = 'CN=Not a production signer'
$temp = (Resolve-Path -LiteralPath ([IO.Path]::GetTempPath())).Path.TrimEnd('\') + '\'
$probe = (New-Item -Path (Join-Path $temp ('sandbox-package-test-' + [guid]::NewGuid().ToString('N'))) -ItemType Directory).FullName
try {
    $output = Join-Path $probe 'candidate'
    try {
        & $tool -Mode Pack -Tag $tag -SourceCommit $commit -ExpectedPublisher $subject -Executable $exe -OutputDirectory $output | Out-Null
        throw 'Unsigned pack must not succeed.'
    } catch {
        if ($_.Exception.Message -notmatch 'valid timestamped Authenticode signature is required') { throw }
    }
    if (Test-Path -LiteralPath $output) { throw 'Unsigned pack touched the output directory.' }
    $broken = Join-Path $probe "dcc-mcp-windows-sandbox-$tag-x86_64-pc-windows-msvc.zip"
    [IO.File]::WriteAllText($broken, 'not a release package')
    try {
        & $tool -Mode Install -Tag $tag -SourceCommit $commit -ExpectedPublisher $subject -Package $broken -Bundle (Join-Path $probe 'nonexistent.json') -Sha256 ('0' * 64) | Out-Null
        throw 'Bad archive digest must not succeed.'
    } catch {
        if ($_.Exception.Message -notmatch 'Package digest mismatch') { throw }
    }
    Write-Output 'Package entry points reject unsigned executables and bad digests.'
} finally {
    $path = (Resolve-Path -LiteralPath $probe).Path
    if ($path.StartsWith($temp, [StringComparison]::OrdinalIgnoreCase) -and (Split-Path -Leaf $path) -match '^sandbox-package-test-[a-f0-9]{32}$') {
        Remove-Item -LiteralPath $path -Recurse -Force
    }
}

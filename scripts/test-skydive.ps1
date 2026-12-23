#Requires -Version 7.2
[CmdletBinding()]
param([Parameter(Mandatory)][string]$CheckoutRoot)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
# Use separate, reviewed local checkouts. This runner never fetches or updates source.
$checkout = (Resolve-Path -LiteralPath $CheckoutRoot).Path
$pins = @{
    'ThinkFlowLab' = '98539708f9bcc538c2fb41ce56a10cc2f9a267e7'
    'Valen-Team' = 'c026bbb09c38da9d01f240e2e7a848dfa2f9f27c'
    'lymvista' = '50f0b03a6792bba593bbe6c72013dd4a2f12b6db'
}
foreach ($key in $pins.Keys) {
    $path = Join-Path $checkout $key
    $commit = git -C $path rev-parse HEAD
    if ($LASTEXITCODE -ne 0 -or $commit -cne $pins[$key]) { throw "Unexpected revision for $key." }
    $changed = git -C $path status --porcelain
    if ($LASTEXITCODE -ne 0 -or $changed) { throw "Use a clean checkout for $key." }
}
$bridge = Join-Path $checkout 'ThinkFlowLab/bridge'
Push-Location $bridge
try {
    vx uv run --no-project --isolated --python 3.12 --with pytest --with pytest-asyncio --with 'mcp>=1.2,<2' --with pillow python -m pytest -q tests/test_mcp_server.py tests/test_protocol.py tests/test_scope.py
    if ($LASTEXITCODE -ne 0) { throw 'openSkydive contract tests failed.' }
} finally { Pop-Location }
Push-Location (Join-Path $checkout 'Valen-Team')
try {
    vx node --test tests/mcp.test.mjs tests/mcp-hardening.test.mjs tests/window-policy.test.mjs
    if ($LASTEXITCODE -ne 0) { throw 'Valen contract tests failed.' }
} finally { Pop-Location }
$previousDebug = $env:CARGO_PROFILE_TEST_DEBUG
try {
    $env:CARGO_PROFILE_TEST_DEBUG = '0'
    vx cargo test --manifest-path (Join-Path $checkout 'lymvista/Cargo.toml') --locked --target-dir (Join-Path $PSScriptRoot '../target/bench-build') --no-default-features --test mcp_suite -j 4
    if ($LASTEXITCODE -ne 0) { throw 'DeskDive contract tests failed.' }
} finally { $env:CARGO_PROFILE_TEST_DEBUG = $previousDebug }
vx uv run --no-project --isolated --python 3.12 --with pillow --with 'mcp>=1.2,<2' python (Join-Path $PSScriptRoot 'benchmark-discovery.py') $bridge --rounds 12
if ($LASTEXITCODE -ne 0) { throw 'Discovery benchmark failed.' }

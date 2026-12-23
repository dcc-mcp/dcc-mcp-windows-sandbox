#Requires -Version 7.2
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{64}$')][string]$ImageId,
    [string]$WindowsRun
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

# This is an isolated Linux desktop. No host display, input devices, mounts,
# network, model keys, container socket or Windows handles enter the guest.
$startup = @'
set -eu
umask 077
mkdir -m 700 "$XDG_RUNTIME_DIR"
touch "$XAUTHORITY"
xauth -f "$XAUTHORITY" add "$DISPLAY" . "$(mcookie)"
Xvfb "$DISPLAY" -auth "$XAUTHORITY" -screen 0 1440x900x24 -nolisten tcp -noreset > /tmp/x.log 2>&1 &
for i in $(seq 1 100); do
    test -S /tmp/.X11-unix/X91 && break
    sleep .1
done
# A non-reparenting window manager gives the guest application keyboard
# focus while preserving the same client XID for StageCut and DCC-CUA.
command -v dwm >/dev/null
dwm >/tmp/wm.log 2>&1 &
wm=$!
dccmcp cua -- host-ensure > /tmp/host.log
dccmcp cua -- ping
kill -0 "$wm"
set --
if test -f /tmp/sandbox-cube.blend; then set -- /tmp/sandbox-cube.blend; fi
/opt/blender-5.1.1-linux-x64/blender --factory-startup --disable-autoexec -p 60 50 1320 800 "$@" >/tmp/blender.log 2>&1 &
app=$!
echo "$app" >/tmp/blender.pid
wait "$app"
'@
function Invoke-LocalPodman {
    $output = & podman @args
    if ($LASTEXITCODE -ne 0) { throw "Podman $($args[0]) failed ($LASTEXITCODE)." }
    $output
}
if ($WindowsRun) {
    $root = (Get-Item -LiteralPath $WindowsRun).FullName
    $receipt = Get-Content -LiteralPath (Join-Path $root 'output/receipt.json') -Raw | ConvertFrom-Json
    $runId = Get-Content -LiteralPath (Join-Path $root 'input/run.id') -Raw
    $scene = Get-Item -LiteralPath (Join-Path $root 'output/sandbox-cube.blend')
    if ($runId -cnotmatch '^[0-9a-f]{32}$' -or $receipt.run_id -cne $runId -or
        $receipt.preset -cne 'blender-smoke' -or $receipt.state -cne 'completed' -or
        $receipt.passed -isnot [bool] -or !$receipt.passed -or $receipt.proof.object_name -cne 'SandboxProofCube' -or
        $scene.Attributes.HasFlag([IO.FileAttributes]::ReparsePoint) -or $scene.Length -le 0 -or $scene.Length -gt 64MB) {
        throw 'Expected a completed local Blender smoke run.'
    }
}
$container = Invoke-LocalPodman create --pull=never --network=none --cap-drop=all --security-opt=no-new-privileges --shm-size=512m --memory=5g --pids-limit=1024 -e DISPLAY=:91 -e LIBGL_ALWAYS_SOFTWARE=1 -e XAUTHORITY=/tmp/blender.Xauthority -e XDG_RUNTIME_DIR=/tmp/blender-runtime -e DCC_BUDDY_DISABLE=1 -e DCC_CUA_NO_UPDATE_CHECK=1 -e DCC_MCP_DISABLE_UPDATE_CHECK=1 --entrypoint /bin/bash $ImageId -c $startup.Replace("$([char]13)",'')
if ($container -cnotmatch '^[0-9a-f]{64}$') { throw 'No exact container ID returned.' }
$handedOff = $false
try {
    if ($WindowsRun) {
        Invoke-LocalPodman cp $scene.FullName "${container}:/tmp/sandbox-cube.blend" | Out-Null
    }
    Invoke-LocalPodman start $container | Out-Null
    $deadline = [DateTime]::UtcNow.AddSeconds(75)
    do {
        $appId = Invoke-LocalPodman exec $container sh -c 'if test -s /tmp/blender.pid; then cat /tmp/blender.pid; fi'
        if ($appId -match '^[1-9][0-9]*$') {
            $windows = @(Invoke-LocalPodman exec $container dccmcp cua -- list --pid $appId --on-screen | ConvertFrom-Json | Where-Object { $_.pid -eq $appId -and $_.is_on_screen -and $_.window_id -gt 0 })
            if ($windows.Count -eq 1 -and (!$WindowsRun -or $windows[0].title -like '*sandbox-cube.blend*')) {
                $window = $windows[0]
                $sources = Invoke-LocalPodman exec $container stagecut record --list --json | ConvertFrom-Json
                $matchesWindow = @($sources.sources | Where-Object { $_.kind -eq 'window' -and $_.id -eq [string]$window.window_id })
                if ($matchesWindow.Count -eq 1) {
                    $ping = Invoke-LocalPodman exec $container dccmcp cua -- ping | ConvertFrom-Json
                    if ($ping.type -ne 'pong') { throw 'DCC-CUA host unavailable.' }
                    $binding = [pscustomobject]@{ container=$container; image=$ImageId; provider='dcc-cua'; runtime=$ping.host_version; pid=$window.pid; hwnd=$window.window_id; platform='linux-x11'; stagecut_window=$true; input_authorized=$false }
                    $handedOff = $true
                    return $binding
                }
            }
        }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'Timed out waiting for exactly one matching DCC-CUA and StageCut Blender window.'
} finally {
    if (!$handedOff) { Invoke-LocalPodman rm -f $container | Out-Null }
}

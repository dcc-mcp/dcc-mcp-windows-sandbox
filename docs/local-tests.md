# Local acceptance on Windows and Podman

## Decide which environment is under test

| Check | Execution environment | Evidence |
| --- | --- | --- |
| CLI and MCP contracts | Rust tests on the build host | Protocol, negative input cases, receipt checks |
| Windows executables | Windows Sandbox, serialized | Matching run ID, preset, proof, artifact and closure |
| Interactive Blender | Separate Linux Podman guest | Same Windows scene, guest-local DCC-CUA identity, observed changes and StageCut window video |
| Third-party desktop agents | Upstream tests on Windows using test desktops or stub transports | Test results and MCP discovery timings only |

Use the [Windows quick start](../README.md#local-acceptance) first. `test-local.ps1` creates a fresh directory and prints its location. The source directory should contain the exact Windows ZIP named `blender-5.1.1-windows-x64.zip`. Only the pinned x64 `7z.exe` and `7z.dll` from 26.06 are staged for 7-Zip. Other versions fail before guest allocation. Hash pins live in `src/preset.rs` and `presets/blender-smoke/blender.sha256`. Use a fresh run directory for every invocation. A missing archive, modified script, extra input, reused run ID or ambiguous result requires a new run.

The runner expects a trusted host and exclusive access to its run directories. A random generation ID prevents mixing up runs. Guest receipts are self-reports from the reviewed fixture and provide no attestation against a compromised guest. The accepted completion proof includes the expected non-empty artifact. The CLI reports the exact ID if cleanup fails after ownership is established. No recovery operation should close a different guest.

The 60-second start budget is followed by a 15-second grace period for the exact CLI receipt after the deadline. A late ID triggers cleanup without running a probe. The CLI sends the owned ID to local stderr before the batch starts. Keep stderr private. On 'late_start_cleanup_unconfirmed', retry 'sandbox_close' in the same MCP session or inspect the exact ID locally. On 'start_outcome_unknown', inspect Windows Sandbox locally before launching again. A list entry alone cannot establish ownership. If the CLI never returns a valid ID, automatic cleanup is unavailable.

## Start a preinstalled Podman desktop

Use a trusted, local Linux amd64 image. The launcher expects an unprivileged user, Bash, Xvfb, xauth, mcookie, dwm, software OpenGL, Blender at `/opt/blender-5.1.1-linux-x64/blender`, and `dccmcp`, `dcc-cua` and `stagecut` on PATH. The tested stack used DCC-CUA 1.32.0 and StageCut 0.11.0. The image is supplied locally and is not part of the Windows package. No images are pulled. No cloud credentials or cloud resources are involved.

```powershell
podman images --no-trunc
# Select a trusted local image and use its full 64-character ID without the sha256 prefix.
$desktop = ./scripts/start-podman-blender.ps1 -ImageId $imageId -WindowsRun target/cube-run
$desktop | Format-List
```

Omit `-WindowsRun` for a blank test session with Blender defaults. With that option the only host file copied to the guest is the test scene. The guest uses `--network=none`, a private X11 socket, a fresh Xauthority cookie, software rendering and no host input devices. The non-reparenting window manager gives the client focus and preserves its XID for recording. The returned PID and XID belong to the container only. Never feed them to a Windows control process. A running window grants no permission to send input.

1. Confirm the container ID, provider, runtime, PID and window handle. Report the exact binding before observing or driving the window. Re-discover after any recreation, even if numbers repeat.
2. Use a persistent `podman exec -i $desktop.container dccmcp cua -- task-jsonl` connection from the authorized agent. Scope `start_task` to that window in pixels-only mode. Keep the same connection through observation, action, verification and `stop_task`. Stop on lost focus, changes in identity, occlusion or uncertain effects.
3. Start StageCut in the container against that exact XID before the first action. Record through the final visible result. Confirm the recording starts, ends and plays correctly. A valid Blender test dismisses Quick Setup if present, verifies the visible SandboxProofCube, then drags the view gizmo with the primary button and verifies the changed perspective. Do not assume middle-button support or use unverified coordinates.
4. Copy the recording out before removing the exact owned container. In a separate terminal the following commands illustrate recording and cleanup. Choose the duration to cover the whole interaction.

```powershell
podman exec $desktop.container stagecut record --window $desktop.hwnd --duration-ms 15000 --fps 15 -o /tmp/acceptance.mp4 --json
podman cp "$($desktop.container):/tmp/acceptance.mp4" ./acceptance.mp4
stagecut audit ./acceptance.mp4 --json
# After the scoped task has stopped and the recording is verified
podman rm -f $desktop.container
```

A Linux desktop exercise does not validate Windows GUI input, hardware GPU acceleration, audio, native Windows overlays or Windows host pointer isolation. The Windows batch route never opens a desktop. The separate interactive Windows MCP mode may open an RDP window and take focus.

## Compare desktop agent contracts

Use separate, clean, reviewed local checkouts under a disposable test root. The optional script runs upstream code with the privileges of the test user and resolves test dependencies through vx, uv, Node and Cargo. It is excluded from the default CI and from the release package. Inspect upstream changes before updating the pinned commits.

| Directory | Upstream revision | Checks |
| --- | --- | --- |
| ThinkFlowLab | [openSkydive](https://github.com/ThinkFlowLab/openSkydive/tree/98539708f9bcc538c2fb41ce56a10cc2f9a267e7) | Bridge, protocol and scope |
| Valen-Team | [Open Skydive](https://github.com/Valen-Team/open-skydive/tree/c026bbb09c38da9d01f240e2e7a848dfa2f9f27c) | MCP, request handling and window policy |
| lymvista | [DeskDive](https://github.com/lymvista/DeskDive/tree/50f0b03a6792bba593bbe6c72013dd4a2f12b6db) | MCP with a fake desktop |

```powershell
pwsh -NoProfile -File scripts/test-skydive.ps1 -CheckoutRoot target/bench
```

The final benchmark rotates launch order over 12 rounds. Each cold sample includes starting a new process, MCP initialization and the first complete tool list. A warm sample repeats discovery on the same pipe 20 times per process. The comparison includes the project forwarding command, the direct DCC-CUA server and the [ThinkFlowLab Python bridge](https://github.com/ThinkFlowLab/openSkydive/blob/98539708f9bcc538c2fb41ce56a10cc2f9a267e7/bridge/openskydive_bridge/mcp_server.py). Its MCP version string identifies the server library. Use the pinned revision to identify the product. The desktop app connection is lazy. OS caches and the resident host can already be warm. These numbers exclude model inference, screenshots, actual clicks, rendering and result verification. Report response sizes alongside timings. A fair end-to-end comparison still needs equal task scopes, the same scene, model, input policy and independently observed completion in an authorized environment.

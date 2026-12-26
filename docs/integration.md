# Integration design

The ownership boundary is host launcher → owned Windows Sandbox generation → guest worker. Local MCP exposes only fixed lifecycle and receipt tools. CueMesh can later own the task ID and events shown in Desktop; Magpie/model credentials stay on the host. The first release does not broker model credentials, open a network service or pass host window handles across the guest boundary.

## Acceptance ladder

1. A fresh Windows host can inspect prerequisites. An administrator can opt in to the Sandbox feature and resume setup after a user-controlled reboot.
2. An already-running guest is reported as busy rather than reused or closed. Launch returns a session ID; a separate exact-run receipt is required before claiming the guest is ready. The operator-only --connect-guest flag requests Windows' own interactive connection to that exact session, allowing LogonCommand to run after login. It may open a window or briefly take focus. No connection is requested by default.
3. A locally configured, verified, offline Blender fixture creates and independently reopens its own artifact. A non-empty or stale result directory is not evidence of a new run.
4. The standalone MCP process accepts only the one documented preset armed by the operator. The batch CLI runs its fixed command in a separate offline guest with no login command. Both require fresh output and a generation-bound receipt. No MCP call can select a process identity, execute an arbitrary command, elevate the host or close another guest.
5. Once a signed installable release exists, add routing to the DCC MCP Skill package. The Skill should use capability discovery, explain missing Windows prerequisites, and route structured Blender work through a verified guest-local DCC MCP instance. Publish no catalog installer claim before artifacts and digest verification exist.
6. Measure host focus and pointer independently for any future UI-driven task. The first headless Blender fixture is not proof of those UI properties.

## CueMesh execution-node adapter

The `node-execute` and loopback-only `node-serve` commands bridge CueMesh `MeshExecute` (`POST /api/v1/mesh/local-execute`) to the existing stdio MCP tools without adding a second scheduler, desktop UI, arbitrary guest commands, or local/SSH fallback:

- Capability discovery advertises `execution_node:sandbox:<instance>` only when `sandbox_doctor` reports Windows prerequisites and the armed offline `blender-smoke` preset as ready. It never advertises `execution_node:local` or `desktop:interactive` (`desktop_capability` stays `headless` or `unavailable`, and `local_fallback` is always `false`).
- Explicit lifecycle states are `allocated`, `connected`, `guest_ready`, `executing`, `result_verified`, `closed`, and `failed`. `interactive_connect` is persisted across `sandbox_status` calls, and `guest_ready` is reported only after a run-bound guest handshake (`guest_handshake: true`).
- Structured receipts bind the external CueMesh `run_id` / `attempt_id` to the managed `sandbox_id` and `sandbox_run_id`, emit a `cuemesh.command_receipt.v1` `CommandReceipt` with `execution_node.kind = "sandbox"`, and preserve `another_sandbox_is_running`, `receipt_pending`, `artifact_missing`, `receipt_proof_invalid`, and `receipt_run_mismatch`.
- The verified `sandbox-cube.blend` artifact, `blender-proof.json`, and pre-close receipt are atomically forwarded to the operator handoff directory strictly before calling `sandbox_close`. `guest_completed` and `host_cleanup_completed` are tracked separately.

See [local tests](local-tests.md) for 7-Zip, Blender, Podman and the boundaries of the desktop agent benchmarks.

## Packaging gate

On a Windows image with no previous app installation, run the released installer and observe explicit sidecar health. Record Visual C++ runtime presence separately from Desktop launch. If a signed runtime is added manually for diagnosis, that run does not prove that the released Desktop installer provisions it automatically.

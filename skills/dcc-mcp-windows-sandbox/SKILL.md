---
name: dcc-mcp-windows-sandbox
description: Run an approved Windows Sandbox fixture as an isolated DCC MCP workflow and verify its guest receipt.
license: MIT
metadata:
  dcc-mcp:
    dcc: windows-sandbox
    layer: infrastructure
    version: "0.1.0"
    compatibility: "Windows Sandbox with Microsoft wsb CLI"
---

# Windows Sandbox workflows

Use this companion Skill when the user explicitly asks to run work in a Windows Sandbox. It is not the normal route for an existing host Blender scene.

1. Discover the local sandbox MCP tools. If unavailable, report that the local runner and its MCP registration are missing. Do not install software or elevate the machine from an MCP call.
2. Call `sandbox_doctor` and check `sandbox_status`. Do not close or adopt pre-existing guests. If the selected Windows host cannot create a guest, stop; do not route work to the host DCC as a fallback.
3. When the user asks for the built-in Blender fixture and the operator already armed it, call `sandbox_start` with `{"preset":"blender-smoke"}`. A start acknowledgement is not proof of guest startup. If the operator supplied the local --connect-guest flag, Windows can open an interactive guest window that may take focus and stay in front while the fixture runs. Do not describe this as background or noninterrupting execution. Do not assume the flag is enabled or open another session to compensate for a missing login.
4. For an operator-armed 7-Zip test, use `{"preset":"7zip-smoke"}` instead. Poll `sandbox_read_receipt` with a bounded deadline. Require the armed preset, `guest_state=completed` and `passed=true`. Blender must save and independently reopen the fixture. 7-Zip must report `roundtrip_verified=true`. Missing results stay unverified.
5. If asked to stop, call `sandbox_close` only for this run. Do not copy host keys, projects or settings into the guest.

This preview cannot execute arbitrary Blender tasks from prompts. A future release must bind a verified guest-local Blender MCP instance before exposing structured Blender tools for other work.

The local CLI `smoke` command is a separate batch route. It does not attach a desktop. A Podman Blender window is a different Linux guest with its own DCC-CUA process and XID. Use [local tests](../../docs/local-tests.md) for the operator handoff. Never transfer host grants or window handles between environments.

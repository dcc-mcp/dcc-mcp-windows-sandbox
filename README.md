# DCC MCP Windows Sandbox

An experimental, local Windows Sandbox runner for the DCC MCP ecosystem. It uses the Windows Sandbox feature rather than shipping a guest operating system. It keeps host setup, local MCP control and guest execution separate.

## Scope

- A Windows Rust CLI checks Sandbox compatibility, prepares a disposable profile and allows explicit administrator setup. It does not restart Windows automatically.
- A local MCP process uses fixed presets, not arbitrary shell commands. Offline runs have no network or clipboard, take only approved read-only inputs and write to a dedicated results directory.
- Windows Sandbox can have one guest at a time. A returned session ID is not evidence of a guest login, an installed app or completed work.
- The first Blender preset uses a new scene, saves a cube and verifies the file in a second process. It tests guest execution and artifact verification, not CUA input, background operation, or Blender MCP integration.

## Windows setup

Windows Sandbox requires a compatible Windows edition and hardware virtualization. On a Windows host that permits the feature, run the initializer from an administrator terminal for the opt-in setup. If Windows requests a restart, save your work, restart normally, then resume the same run directory. The MCP service never enables the feature or reboots the host.

See [Microsoft's installation guide](https://learn.microsoft.com/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-install) and [Windows Sandbox command line](https://learn.microsoft.com/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-cli).

## Blender fixture

Use the official [Blender 5.1.1 Windows x64 ZIP](https://download.blender.org/release/Blender5.1/) and the pinned SHA-256 in `presets/blender-smoke/blender.sha256`. Put only the fixed preset files and that archive in the approved input folder. Run it in a newly opened, offline guest. The binary is not bundled or downloaded automatically.

A run is successful only when its own guest receipt verifies that one mesh named `SandboxProofCube` was saved and reopened. The receipt and `sandbox-cube.blend` are test artifacts, not a general-purpose script interface. Do not map a host home, DCC project, browser profile or account directory.

## DCC MCP integration

MCP is the local control interface for the Sandbox lifecycle. For structured Blender work, the planned route is a Blender adapter inside the guest using DCC MCP. DCC-CUA is reserved for guest-local UI interaction when a structured tool cannot do the job. Never fall back to a host Blender window. This repository does not yet modify the central DCC MCP Skill catalog or claim that a single Skill installation configures Windows, creates a guest and completes a DCC task.

See [the integration design](docs/integration.md).

## Local CLI and MCP

Build with `cargo build --release --locked`. For host setup, run `dcc-mcp-windows-sandbox init <new-run-directory> --enable --launch` from an administrator terminal. Use `resume <run-directory>` after a user-approved restart. The CLI never restarts Windows on its own.

Launch `dcc-mcp-windows-sandbox mcp` as a local stdio MCP server for read-only discovery. To arm the single reviewed Blender fixture, launch it with `mcp --blender-preset-dir <locally-prepared-directory>`. Initialize that fresh local directory with `init <new-run-directory> --guest-script smoke.cmd` and stage the approved files from the fixture before serving MCP. The MCP request contains no host path or command. It cannot enable Windows features. On hosts where an allocated guest does not log in automatically, opt in with the additional host argument **--connect-guest**. This is an interactive launch: it asks Windows to open the RDP client for the exact owned guest. The window may take foreground focus and remain in front while the fixture runs. This mode is not background or noninterrupting execution. Without the flag, MCP does not open a client. A connect receipt is not readiness; wait for a recognized guest receipt state. Startup and shutdown may be blocked by an unrelated Sandbox instance; do not stop it.

| Tool | Arguments | Meaning |
| --- | --- | --- |
| `sandbox_doctor` | `{}` | Read host prerequisites |
| `sandbox_status` | `{}` | Read the owned run and guest receipt state |
| `sandbox_start` | `{"preset":"blender-smoke"}` | Allocate the opted-in test guest |
| `sandbox_read_receipt` | `{}` | Read the current guest's projected evidence |
| `sandbox_close` | `{}` | Close only a guest this process owns |

The companion [Skill](skills/dcc-mcp-windows-sandbox/SKILL.md) documents discovery and precise result wording. Install or register it explicitly; the central DCC MCP Skill does not automatically distribute this preview.

See [the Windows candidate and verified install procedure](docs/windows-release.md). This repository does not yet advertise a stable binary. Windows candidates are unsigned; GitHub provenance is verified separately.

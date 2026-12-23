# DCC Buddy Windows Sandbox

A local Windows Sandbox runner for DCC Buddy. It uses the Windows Sandbox feature and keeps host setup, local MCP control and guest execution separate. A companion Podman launcher opens the test scene on a disposable Linux desktop with a preinstalled Blender, DCC-CUA and StageCut.

## Local acceptance

From PowerShell 7 on a Windows machine with the Sandbox feature and `wsb.exe` enabled, build the runner and exercise both fixtures. Supply a directory containing the pinned Blender ZIP. The second fixture uses the x64 7-Zip 26.06 installation under Program Files. Both jobs run offline in separate Windows guests.

```powershell
vx cargo build --release --locked --target-dir target
$exe = ".\target\release\dcc-mcp-windows-sandbox.exe"
& $exe doctor
./scripts/test-local.ps1 -Executable $exe -BlenderDirectory C:\Fixtures
```

To run just one job, choose a new output directory each time.

```powershell
& $exe smoke blender-smoke C:\Fixtures target\cube-run
& $exe smoke 7zip-smoke "$env:ProgramFiles\7-Zip" target\archive-run
```

`smoke` copies only the fixed inputs, checks the pinned hashes, creates an offline guest without a login command and runs a fixed batch entry as SYSTEM **inside that guest**. It never requests a desktop connection. The guest command has a 300 second deadline. Check the exit code and the returned JSON for both a passing receipt and confirmed cleanup. A failed start without an ID can leave ownership unknown. Inspect `wsb --raw list` before retrying and never stop an unidentified guest. Keep the generated input and output directories private to the run. They retain the copied binaries and test artifacts.

For the optional virtual desktop, preinstalled image requirements, the DCC-CUA handoff and SkyDive comparisons, see [local test instructions](docs/local-tests.md).

See [Blender benchmarks](benchmarks/README.md) for the offline desktop control trace, the Kestrel single-image modeling task and the separate OSWorld 2.1 prerequisite check.

## Scope

- A Windows Rust CLI checks Sandbox compatibility, prepares a disposable profile and allows explicit administrator setup. It does not restart Windows automatically.
- A local MCP process uses fixed presets, not arbitrary shell commands. Offline runs have no network or clipboard, take only approved read-only inputs and write to a dedicated results directory.
- Windows Sandbox can have one guest at a time. A returned session ID is not evidence of a guest login, an installed app or completed work.
- The Blender preset creates a scene, saves a cube and verifies the file in a second process. The 7-Zip preset archives and extracts a unique payload and compares its contents. Neither Windows batch job sends GUI input.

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

Launch `dcc-mcp-windows-sandbox mcp` for read-only discovery. To arm one interactive fixture, use one matching pair of commands.

```powershell
& $exe prepare blender-smoke C:\Fixtures target\interactive-cube
& $exe mcp --blender-preset-dir target\interactive-cube

& $exe prepare 7zip-smoke "$env:ProgramFiles\7-Zip" target\interactive-archive
& $exe mcp --7zip-preset-dir target\interactive-archive
```

The MCP request contains no host path, command or SYSTEM option. Only the operator can append **--connect-guest** to the server command to open the exact guest's RDP client for login. This window may take focus and stay in front. Without the flag, MCP never opens a client and the login command may remain pending. Wait for a matching receipt. Never adopt or close an unrelated Sandbox instance.

| Tool | Arguments | Meaning |
| --- | --- | --- |
| `sandbox_doctor` | `{}` | Read host prerequisites |
| `sandbox_status` | `{}` | Read the owned run and guest receipt state |
| `sandbox_start` | `{"preset":"blender-smoke"}` or `{"preset":"7zip-smoke"}` | Allocate only the opted-in test guest |
| `sandbox_read_receipt` | `{}` | Read the current guest's projected evidence |
| `sandbox_close` | `{}` | Close only a guest this process owns |

The companion [Skill](skills/dcc-mcp-windows-sandbox/SKILL.md) documents discovery and precise result wording. Install or register it explicitly; the central DCC MCP Skill does not automatically distribute this preview.

See [the Windows candidate and verified install procedure](docs/windows-release.md). This repository does not yet advertise a stable binary. Windows candidates are unsigned; GitHub provenance is verified separately.

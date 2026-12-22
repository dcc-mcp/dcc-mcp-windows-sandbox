# Windows release candidate and verified install

No stable Windows binary is advertised yet. The Windows x64 binary produced by
this workflow is **unsigned**. Verification checks that GitHub built the exact
ZIP from the reviewed repository, workflow, tag, and commit; it is not an
Authenticode certificate and does not guarantee that Windows trusts the binary.
SmartScreen or your organisation's policies may warn or block it. Do not
override those protections or change your execution policy to continue.

## Maintainers: build a provenance-bound candidate

1. Review the exact source on main (`1682157d` for `v0.1.0`), then create the
   stable version tag matching `Cargo.toml` (`0.1.0`). Dispatch **Windows
   verified release candidate** against that tag, not against a branch. Continue
   only after the tag, checkout, Cargo metadata and provenance all identify the
   same source commit. Repository ruleset inheritance is currently none (no
   repository rulesets; org rulesets are unavailable on the Free plan), so tag
   creation and dispatch require explicit maintainer approval and manual source
   review.
2. The job runs VX + just checks, builds the Windows binary, packages it with an
   explicit unsigned marker and SHA-256, and issues and verifies GitHub provenance
   for the exact ZIP. The candidate contains the ZIP, SHA256SUMS.txt and its
   matching .sigstore.json bundle. It needs GitHub's artifact attestation
   permissions, not an Authenticode signer, cloud signing credentials or
   a Windows signing environment.
3. The package is retained as a CI artifact; this workflow cannot create or
   modify a public GitHub Release. On a clean supported Windows host, validate
   the verified install below against the candidate's exact bytes, record any
   Windows policy prompts, then check doctor and stdio discovery. With explicit
   user authorization and a prepared offline Blender fixture, verify the
   MCP-owned guest saves and independently reopens its model, returns a
   receipt, and closes that guest. No release ZIP may contain third-party
   Blender binaries. Publish only after those checks and a separate
   publication review.

References: [GitHub artifact attestation verification](https://cli.github.com/manual/gh_attestation_verify)
and [Windows Sandbox requirements](https://learn.microsoft.com/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-install).

## Exact v0.1.0 candidate acceptance on clean Windows

Prerequisites: explicit approval for tag and dispatch (no tag or release is
created by default), a clean supported Windows host with no unrelated Sandbox
guest or occupied desktop interaction, Windows `gh` with attestation support,
PowerShell 7, and the official Blender 5.1.1 Windows x64 ZIP matching
`presets/blender-smoke/blender.sha256`. Never substitute preview evidence for a
stable tag-bound candidate, bypass SmartScreen or execution policy, or enable
Windows features without administrator action.

1. **Exact candidate and provenance.** Confirm the `v0.1.0` tag resolves to
   `1682157d` (or the approved reviewed commit), `Cargo.toml` version is
   `0.1.0`, and **Windows verified release candidate** succeeded on
   `refs/tags/v0.1.0`. Download the artifact
   `attested-unsigned-windows-candidate-v0.1.0` and check `SHA256SUMS.txt`
   against the ZIP, the ZIP against `release.json` (`tag=v0.1.0`,
   `source_commit=<tag commit>`, `windows_authenticode=unsigned`), and the
   `.sigstore.json` bundle with Windows `gh attestation verify` using
   `--repo dcc-mcp/dcc-mcp-windows-sandbox`,
   `--signer-workflow dcc-mcp/dcc-mcp-windows-sandbox/.github/workflows/windows-release-candidate.yml`,
   `--source-ref refs/tags/v0.1.0`, `--source-digest <tag commit>`, and
   `--deny-self-hosted-runners`. Confirm `Zone.Identifier` is preserved on
   extracted files and record any Windows policy prompt without bypassing it.
2. **Installed binary, doctor, and stdio.** From the reviewed `v0.1.0` source
   checkout run `./scripts/release/windows-package.ps1 -Mode Install -Tag v0.1.0
   -SourceCommit <tag commit> -Package <zip> -Bundle <bundle> -Sha256 <digest>`.
   Confirm `--version` prints `dcc-mcp-windows-sandbox 0.1.0` and `doctor`
   reports edition, virtualization, `feature`, `launcher_present`, and
   `wsb_cli_present` without modifying the host. Launch `mcp` as a local stdio
   server and verify `initialize`, `tools/list` (five tools),
   `sandbox_doctor`, `sandbox_status` (`no_owned_session`), and rejection of
   unknown tools and unexpected arguments. Leave the Blender preset off for
   this read-only discovery step.
3. **Focus sampling, then owned offline Blender save and reopen receipt.** With
   explicit user authorization, prepare a fresh preset directory via
   `init <new-run-directory> --guest-script smoke.cmd`, stage only the approved
   preset files and the digest-matched Blender 5.1.1 ZIP, and ensure the output
   directory is empty and no other Sandbox guest is running. On a host that does
   not log in automatically, the guest's `LogonCommand` cannot run unless an
   interactive connection is made; obtain explicit authorization for
   `--connect-guest` before starting the server, or stop acceptance if that
   authorization is not granted. Start the stdio server with
   `mcp --blender-preset-dir <prepared-test-dir>` (and only add
   `--connect-guest` if interactive guest login is explicitly accepted). Before
   calling `sandbox_start`, start sampling the host foreground window and
   pointer focus to establish the pre-launch baseline and carry that sampling
   through the launch interval; if the host desktop is occupied, defer the
   launch and focus measurement rather than experimenting on it. Call
   `sandbox_start {"preset":"blender-smoke"}`, keep sampling through the launch
   interval, then poll `sandbox_read_receipt` until a recognized same-run
   receipt reports `state=receipt_available`, `guest_state=completed`,
   `passed=true`, `scene_saved=true`, `scene_reopened=true`,
   `geometry_verified=true`, and `blender_version=5.1.1`. If a receipt reports
   `guest_state=failed`, record that failure, stop polling, and close the owned
   guest with `sandbox_close`; do not treat the run as accepted. Check
   `artifact=sandbox-cube.blend` separately in the same-run output receipt
   (`receipt.json`), because `sandbox_read_receipt` projects only bounded scalar
   proof fields and never exposes `artifact`. Use the captured focus samples to
   record whether foreground focus moved to the guest window and whether it
   stayed in front; never infer background or noninterrupting behavior from the
   Blender fixture receipt. Confirm `sandbox_status` reports the owned session
   and `sandbox_close` closes only that session. Treat a session ID, a connect
   receipt, or stale output as insufficient evidence.
4. **Evidence boundary for focus.** Focus observations in step 3 are recorded
   alongside the same-run receipt, not inferred from the projected receipt
   fields. A separate fresh run is required if either the pre-launch baseline or
   the during-launch focus observation was missed.
5. **Evidence boundary.** A passing candidate and clean install are distinct
   from a published release. Create no public Release or catalog entry until
   all of the above pass and a separate publication review approves it.

## Interactive preview evidence

The [separately attested preview](https://github.com/dcc-mcp/dcc-mcp-windows-sandbox/actions/runs/50859613026)
verified preview-only provenance, rejection by the release installer, digest
tamper rejection, and a restricted-zone-marked disposable install
(`preview-verification-receipt.json`, `sandbox_launched=false`). It did not
launch a Sandbox or run the Blender fixture, so it is not evidence of guest
execution. Any separately observed interactive Blender smoke that took
foreground focus must still be recorded as interactive, not background or
noninterrupting, and never substituted for stable tag-bound candidate evidence.

Ordinary MCP registration remains read-only. Connecting an armed guest is
opt-in through the operator's `--connect-guest` flag; the caller cannot turn it
on.

## Install a reviewed package after publication

Use PowerShell 7 and GitHub CLI with attestation verification support. Use the
installer from the reviewed source checkout for the exact release commit, not
a script embedded in an unverified archive. Use the exact tag and release
commit and the matching ZIP, SHA-256 and attestation bundle for the independently
reviewed release.

~~~powershell
./scripts/release/windows-package.ps1 -Mode Install -Tag $tag -SourceCommit $commit -Package $zip -Bundle $bundle -Sha256 $digest
~~~

This explicitly requested install verifies the ZIP digest and the GitHub
repository, workflow, tag, and commit attestation before it creates an install
directory. Missing or invalid proof stops installation. It places the verified
version under the current user's LocalAppData/dcc-mcp/windows-sandbox/versions
folder and prints the exact executable and default stdio arguments. It
preserves Windows Internet/Restricted Zone marking on extracted files (or
applies the Internet Zone if absent), does not run the installed binary, and
does not replace existing versions, modify PATH, register an MCP client,
elevate, enable Windows features, or restart the machine.

Register the reported executable in your local MCP client only after explicit
approval. Default stdio is read-only, and the Blender preset is off. If Windows
blocks the unsigned binary, report the blocker; do not try to bypass it. To
remove a version, stop its MCP process, remove its client registration, and
remove only the reported version directory. Other versions and any user-created
guest output remain independent.

The installer does not change Core's adapter installer or publish a central
Skill package. Do not add a catalog download or automatic installation route
before a real public release passes the clean Windows validation.

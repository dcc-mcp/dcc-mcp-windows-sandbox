# Windows release candidate and verified install

No signed stable release or automatic installer is advertised by this source
tree. The release candidate workflow is gated on a real approved signing
profile. A build that cannot sign or verify its output produces no candidate.
Windows x64 is the only distribution target in this workflow.

## Maintainers: build an eligible candidate

1. Review the exact source on main, then create the protected stable version
   tag matching Cargo.toml. Dispatch **Windows verified release candidate**
   against that tag, not against a branch. Continue only after the tag,
   checkout, Cargo metadata and provenance all identify the same source commit.
2. Provision the protected **windows-release-signing** GitHub environment
   with reviewers and a restricted stable-tag deployment policy. Configure
   an approved public-trust Azure Artifact Signing profile and OIDC identity
   limited to that environment and signing profile. The workflow expects
   environment variables WINDOWS_SANDBOX_SIGNING_ENABLED (explicit true),
   WINDOWS_SIGNING_ENDPOINT, WINDOWS_SIGNING_ACCOUNT, WINDOWS_SIGNING_PROFILE,
   WINDOWS_SIGNING_PUBLISHER (the independently verified full signer subject),
   and OIDC secrets AZURE_SIGNING_CLIENT_ID, AZURE_SIGNING_TENANT_ID,
   AZURE_SIGNING_SUBSCRIPTION_ID. Keep signer policy in the protected
   environment; do not invent a publisher or use a self-signed test identity.
3. The job runs VX + just checks, builds the Windows binary, signs and
   timestamps it, verifies its publisher and version, packages the binary,
   records SHA-256, and issues and verifies provenance for the exact ZIP.
   The candidate contains the ZIP, SHA256SUMS.txt and the matching .sigstore.json
   bundle. It is retained as a CI artifact; this workflow cannot create or
   modify a public GitHub Release.
4. On a clean supported Windows host, validate the verified install below
   against the candidate's exact bytes, then check doctor and stdio discovery.
   With explicit user authorization and a prepared offline Blender fixture,
   verify the MCP-owned guest saves and independently reopens its model,
   returns a receipt, and closes the exact guest. Do not reuse a legacy guest
   receipt. Only complete the actual stable publication after this evidence
   and independent review. No release ZIP may contain third-party Blender
   binaries or recordings.

Links: [Artifact Signing](https://learn.microsoft.com/azure/artifact-signing/quickstart),
[GitHub artifact attestation verification](https://cli.github.com/manual/gh_attestation_verify),
[Windows Sandbox requirements](https://learn.microsoft.com/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-install).

## Install a reviewed package after publication

Use PowerShell 7 and GitHub CLI with attestation verification support. Use the
installer from the reviewed source checkout for the exact release commit, not
a downloaded script embedded in an unverified archive. Choose the approved
publisher from the release trust policy and the exact release commit, SHA-256,
ZIP and attestation bundle from the independently reviewed release. Do not
learn the expected publisher from the ZIP itself.

~~~powershell
./scripts/release/windows-package.ps1 -Mode Install -Tag $tag -SourceCommit $commit -ExpectedPublisher $publisher -Package $zip -Bundle $bundle -Sha256 $digest
~~~

The installer verifies the ZIP digest, GitHub repository/workflow/tag/commit
provenance and timestamped Windows signature before executing even the version
probe. It places the verified version under the current user's
LocalAppData/dcc-mcp/windows-sandbox/versions folder and prints the exact
executable and stdio arguments as the installation result. It never replaces
an installed version, changes PATH, registers an MCP client, enables Windows
features, or restarts the machine. Register the reported executable in your
local MCP client only after user approval; default stdio is read-only and the
Blender preset is off. To remove a version, stop its MCP process, remove that
client registration, and remove only its reported version directory. Other
versions and any user-created guest output remain independent.

The installation does not add support to Core's adapter installer or publish
a central Skill package. The central route may discover this independent MCP
service only after a verified binary exists; no manifest should advertise a
native download or automatic installation from this draft.

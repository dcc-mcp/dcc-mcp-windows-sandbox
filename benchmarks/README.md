# Local Blender controls and image-to-model benchmark

Start with the [33-step Kestrel assembly benchmark](assembly/README.md) to compare real controller input, model planning, time to first visible part, sustained operation, saving, video checks and independent reopen from an empty scene.

The [pure-CUA registry](freeform/registry.json) tracks the additional OpenSky,
Freefall, MiniSkydive, localdive, iCode Dive and related transports. The
[model backend contract](freeform/model-backends.md) covers local llama.cpp,
Ollama and the future ONNX adapter. Run the sensitive-content scan before
packaging reports.

Use the same reference, model and `trial.py --seed` across engines for paired comparisons. The default base seed is 1000, incremented once per round. Earlier runs with engine-specific seeds belong in separate groups. The transport test now requests zero additional delay for all modes and waits 550 ms outside the timed action before checking the effect. Keep previous timings separate.

Build the DiveMakeup keyboard adapter from the pinned executor source in the registry. Use the Go build steps in `assembly/prepare.ps1` with `freeform/keyboard/makeup.go` in place of `drivers/driver.go`. Supply the resulting `makeup` binary to the freeform image. The controller requires the adapter to acknowledge the guest PID and window binding before accepting keys. Older images without that handshake are rejected. Copy the shared X11 target checks from `assembly/drivers/target.go` for both builds. The assembly recipe includes this step.

Freefall, DeskDive, Anil and the two other Freefall clients use a guest-side wrapper to check the active XID and PID before and after every chord. These checks add latency. A separate driver connection cannot make the check and delivery atomic. Only use these adapters with a single application on an isolated test display. Never retry uncertain input.

Freefall uses `clients/core` and `clients/linux` from the walidboulanouar workspace. The separate `ffclient` uses the colonelpanic8 Linux client. The registry hashes identify the local test binaries. They do not establish reproducible builds.

The following diagnostics remain independent. Keep the fixed UI trace, the geometry submission and OSWorld scores separate.

## 1. Native control trace

Run on an isolated local Podman engine with trusted preinstalled images. `blender/prepare.ps1` pins the tested images by ID and expects the reviewed Valen checkout described in [local tests](../docs/local-tests.md). The preparation phase downloads Linux packages with gh and npm. It verifies the inputs, including the two Koffi packages against the checkout lockfile. The image build and every application run are offline. The local base image isn't distributed here. Do not publish a derived image without reviewing all licenses.

```powershell
./benchmarks/blender/prepare.ps1 -ValenCheckout target/bench/Valen-Team
$image = (Get-Content target/rover-image/image.id -Raw).Trim()
# Use the same reviewed Kestrel scene for every launch.
python benchmarks/blender/lab.py prepare target/test-01 $image $fixture
```

The launcher creates a fresh non-networked container without host mounts or input devices. One local X11 display and one visible Blender window belong to this run. The window manager has no border because the ThinkFlowLab driver rejects mismatches between XComposite and client dimensions. The test scene SHA-256 is `e53efc0371f858f2a1d3d79adfafd48fa1f26729cf38750b542f01a3865b64dc`. Use a fresh folder per engine.

Before each run, identify the exact container, provider, runtime, PID and XID in the returned binding and report them. Require authorization for the requested driver. A grant to DCC-CUA does not authorize competitor input. Inspect a bound DCC-CUA snapshot and confirm the reviewed Blender 5.1.1 layout. Window-local toolbar coordinates are (31,182), (31,220), (31,256), (31,108) for Move, Rotate, Scale and Box Select. Stop if the toolbar changed.

```powershell
# Run only the selected engine on its own newly bound instance.
python benchmarks/blender/lab.py run target/test-01 reuse 16
python benchmarks/blender/lab.py close target/test-01
python benchmarks/blender/summarize.py target/test-01/reuse.json
```

| Engine | Client and action scope |
| --- | --- |
| baseline | DCC-CUA task-jsonl. Original client policy with a separate snapshot before each action and a requested 220 ms post-capture delay. This is a client configuration, not a native driver default. |
| reuse | Same runtime. Move to let Blender establish hover, use the resulting observation for the press, and reuse verified post-action observations within the same live task. |
| think | ThinkFlowLab openSkydive Linux v0.2.0. ComputerUseDesktop and the packaged OpenJiuwen helper. Uses its own application/window references. |
| desk | DeskDive v0.4.2 headless MCP. Uses desktop_observe and client-managed desktop_act with post-observation. |
| valen | Valen-Team Open Skydive native X11 driver with a 50 ms hover interval. No Electron application, model call or native screenshot round trip. |

This is a deterministic agent-driven input workload. Tool positions are known. It measures a client starting on an already running workstation through the requested state in Blender. It does not time speech, model reasoning, tool discovery in a chat client, network inference, account setup, Blender loading or VM creation. Driver layers and observation costs differ. Compare integrated paths and disclose these differences. Never present native input timing as an autonomous task score.

The Blender timer samples the active tool on the main thread. The observer does not select tools. First operation includes control process startup and the later of application confirmation and client response. Each measured loop ends on both signals. Feedback capture or command acknowledgement alone does not pass. Effect time is sampled Blender state, not a hardware display timestamp. The minimum 260 ms gap for video readability is excluded from action times. Stop at the first missing or wrong transition. Count attempted, verified and unattempted actions separately. A single trace gives one startup sample. Use multiple independent launches in counterbalanced order on an idle host before comparing percentiles.

Retain the guest receipt, events, StageCut window recording, and binding together. Check actual footage for visible transitions and recording completeness before reporting results. If collection is interrupted use `lab.py collect <folder>` before closing. Stop only the owned guest. Do not transfer grants across runs.

## 2. Single-image hard-surface task

Use the original 1536 × 1024 Kestrel concept, SHA-256 `a9465c62bea57471aed26d56be1cb44fb0a6ffab20b77525a42729dc0e4659d0`. Provide the image and a blank Blender session to the authoring agent. Withhold previous meshes, prior recipes, evaluation code and other agents' answers. A held-out reference scene may be used by the evaluator only. The earlier UI trace uses the existing asset and is not a blind model-generation run.

**Prompt**. Build an editable six-wheel exploration rover matching the supplied three-quarter reference. Preserve its stance, wheelbase, body taper, independent links, front winch, binocular mast, orange strapped equipment case and material separation. Use solid components and consistent normals. Save a native Blender file and a matching three-quarter studio view. Record assumptions about invisible surfaces. No image planes, imported answer meshes or external services.

```powershell
python benchmarks/rover/run.py $blenderImageId $reference target/entry-01
```

The included entry is a procedural interpretation authored from the concept. Replaying it measures build time only. It is not four independent reconstructions. The build and evaluation use separate offline Blender processes and separate containers. The evaluator opens the saved .blend with auto-execution disabled. The submitted script receives the output directory as its last argument, reads rover.png there and writes candidate.blend with a camera and the reference hash in scene["source_sha256"]. Name wheel bodies Tire and eyes Lens with Blender's numeric suffixes. This evaluator also uses the sample's part names. For other generators, map names independently, preserve the original submission and review the actual geometry.

Automatic gates cover component counts, axle pairing, approximate ground contact, editable modifiers and mesh topology. They cannot certify reference fidelity or real suspension mechanics. Review the silhouette and proportions (35 points), chassis and wheel construction (25), mast, lenses, case, winch and panels (20), materials and edge treatment (10), and editability (10) separately. Report per-axis scores only after a blind reviewer inspects the reopened model. A single image cannot determine the camera, underbody or rear surfaces exactly.

## 3. OSWorld 2.1

Run `python benchmarks/osworld.py` for the public release and task hash manifests. The tool uses the local gh CLI and checks digests before caching data. Optional `--tasks`, `--assets`, `--vm` and `--web` check the authorized local snapshots. Exit 2 means prerequisites are missing. A nonempty asset directory and a matching website revision are preliminary checks. They prove neither a complete deployment nor a benchmark result.

Follow the [pinned release](https://github.com/xlang-ai/OSWorld-V2/releases/tag/osworld-v2.1) and [public evaluation guide](https://github.com/xlang-ai/OSWorld-V2/blob/osworld-v2.1/docs/PUBLIC_EVALUATION_GUIDELINE_v2.1.md). Use the authorized task and asset snapshots, matching VM and self-hosted websites. Keep evaluator code out of reach of the agent. Record the model, action policy, task subset, observation channel, step budget, elapsed wall time and official scores. A local Podman Blender trace and a StageCut recording do not provide continuous video to a model or establish OSWorld performance.

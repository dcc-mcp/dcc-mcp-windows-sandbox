# Kestrel assembly benchmark

This local workload measures how desktop controllers use the same Blender component tools. All engines start with a fresh zero-object scene. The planner sees the supplied concept once. The guest receives a plan, the concept and scripts. It receives no previous mesh, saved answer or credentials. No external model endpoint is used.

## What runs

1. A local [Qwen3-VL-2B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/tree/52d6c8ffea26cc873ac5ad116f8631268d7eb503) reads the reference. `plan.py` checks both weight files, passes a bounded schema and validates nine decisions. The prompt, weights, exact input digest and runtime digest are kept in the plan. Runtime measured from launching llama.cpp through receiving the full response includes loading the model. Download and hashing are excluded.
2. Each Podman guest starts DCC-CUA, Xvfb, dwm and Blender 5.1.1 offline. Blender registers a temporary modeling palette. Each button invokes one independent function in [the shared component library](../rover/candidate.py). It creates editable geometry in the current document. The observed plan yields 31 geometry actions, one lighting setup and Save. A different plan can select different counts, body shape, colors and accessories. The reference is displayed as a guide only.
3. A deterministic controller reads an exact-window screenshot from DCC-CUA and finds the palette markers. It follows the ordered tool list, sends input through the selected driver and waits for the corresponding visible color change. A Blender event must independently confirm the step, object count progression and timing. Unknown outcomes stop the trial without replay. Only DCC-CUA supplies the common feedback channel. The experimental third-party drivers are limited to disposable instances with one target and no host display, host mounts or networking.
4. StageCut records a single approved window from before the first input until after save. Its X11 recorder uses a hidden pointer and can duplicate frames in software-rendered guests. The visual checker decodes the original video, compares the full progression to the recorded steps, and reports missing transitions. Closing the recorder uses SIGINT to finalize the continuous file normally.
5. A second guest opens each saved file with automatic execution disabled, confirms the model identity, evaluates geometry, checks the assembly and renders. The trial ID, engine, planner, parameter set, source and output digest must agree. An editable result and nonempty geometry are necessary. Appearance and mechanical plausibility require separate review.

The model chooses constrained parameters. It does not generate a new program for every engine or infer every click. The operations and reference-specific proportions are authored in advance. This tests integrated desktop control with shared tools. It cannot rank autonomous image-to-mesh quality, general image understanding, voice control or OSWorld performance.

Use a fresh evidence directory when rechecking archived attempts. Verification binds the current video digest to both visual and reopen results. Older verdicts without these digests require a full verification before aggregation. A video-only check cannot certify a replacement file.

## Reproduce on the Windows host

Use PowerShell 7, Python 3.12, local Git and gh, Podman, FFmpeg, vx, a reviewed local llama.cpp multimodal CLI and the [Blender image described here](../../docs/local-tests.md). The benchmark base can be built with [the previous image recipe](../blender/prepare.ps1). The native DCC-CUA, StageCut, Blender and all third-party packages stay local. To test the pointer binding on Linux without a desktop, run `go test ./internal/executor -run ^TestTrialWindowFence$` from the prepared `src` directory. The test uses a synthetic X11 peer. Only the preparation phase fetches dependencies. Inspect source, hashes and licenses before use.

The benchmark used llama.cpp build 13594 on the CPU with 8 threads. Put both files from the pinned Qwen revision in a model directory and supply the Kestrel concept matching the hash in `host.py`. Reuse the resulting plan for every driver.

```powershell
$base = (Get-Content target/wm.image -Raw).Trim().Replace('sha256:','')
./benchmarks/assembly/prepare.ps1 -Base $base -OpenSky target/bench/opensky -DiveMakeup target/bench/divemakeup
$image = (Get-Content target/assembly-image/image.id -Raw).Trim()
$ref = 'target/reference/rover.png'
$plan = 'target/vision/plan.json'
python -B benchmarks/assembly/plan.py $llamaExecutable target/vision $ref $plan
python -B benchmarks/assembly/host.py prepare target/assembly/trial-01 dcc $image $ref $plan
```

Report the newly returned **provider, runtime, PID and window handle** with its container identity before making observations or sending input. Always obtain the required task scope. Never use a guest PID or XID on the host. Discovery and control are separate invocations so authorization can stay tied to a single newly created target. The capture and click loop uses one persistent task. The launcher's `inspect` mode is available to review the initial palette. Stop if the image, appearance or identity changed.

```powershell
python -B benchmarks/assembly/host.py inspect target/assembly/trial-01
python -B benchmarks/assembly/host.py run target/assembly/trial-01
python -B benchmarks/assembly/host.py close target/assembly/trial-01
python -B benchmarks/assembly/verify.py $ref target/assembly/trial-01
python -B benchmarks/assembly/aggregate.py target/assembly trial-01
```

If transfer is interrupted use `collect` before closing the same container. Keep the original receipt on failure. The launcher refuses a second attempt in the same scene. Only remove the guest whose ID, local label and image match the recorded binding. Use a new directory for the next driver and perform one timed interaction at a time.

| Engine argument | Execution layer |
| --- | --- |
| dcc | Direct click on the reviewed Blender palette. Reuse the post-action observation and request fresh frames until confirmed. |
| dcc-fixed | Move, then click with 40 ms post-capture delays. The original toolbar trace still has separate semantics. |
| dcc-roi | Adaptive delay based on previous visible completion. Local region checks on full authorized screenshots. The tag is retained for trial compatibility. Native live-stream probes were unavailable for this Linux window. |
| desk | [DeskDive 0.4.2](https://github.com/lymvista/DeskDive/releases/tag/v0.4.2), headless MCP with observation and client-managed input. |
| think | [ThinkFlowLab 0.2.0](https://github.com/ThinkFlowLab/openSkydive/releases/tag/v0.2.0), packaged Python desktop bridge with its own image read before each click. |
| valen | [Valen Open Skydive](https://github.com/Valen-Team/open-skydive/tree/c026bbb09c38da9d01f240e2e7a848dfa2f9f27c), native X11 driver. |
| opensky | [OpenSky](https://github.com/saadkamal/opensky/tree/5c2ade734129fccf3c625f95fe31f2262b5455cc), Linux input module and pinned Ubuntu xdotool. |
| makeup | [DiveMakeup](https://github.com/web-casa/divemakeup/tree/56f29b57d9ab7266b5fa34ed3cce9af9509fbb7d), Go X11 input backend compiled with a local guest adapter. |

[OpenDive](https://github.com/BOT-HARI-01/opendive/blob/83a6d0b8f60ea847ab7febfd25c73bd1b34aee1d/src/platform/injector.ts) uses the Linux RemoteDesktop portal. This X11 fixture has no portal service. Report this as incompatible. Do not substitute its virtual test executor.

## Metrics and assumptions

- Each row records one run. First operation includes the measurement client opening, first frame, dispatch and visible confirmation. Median and nearest-rank P95 cover successful intermediate steps only. Application startup is the GUI process launch through palette registration, separate from full provisioning and the shared planner run.
- `assembly_ms` includes all stages from client start through confirmed save. Reopen/render and video encoding completion are separate. `press_ms` measures when Blender received input. `geometry_ms` includes dependency-graph update. The remaining time includes drawing, capture and transport. Measurements use the guest monotonic clock, with host time for overall provisioning and reopen. Read timing is not a monitor refresh timestamp.
- `sensor_bytes` counts received DCC-CUA JSON lines, including encoded images, when instrumentation was enabled. It is not network usage or third-party app traffic. The pair summaries use the specifically designated directories control/fast, full2/paced2 and full3/paced3. Do not rename unrelated trials into pairs or merge runs made with different plans. Keep individual samples and control for host load.
- The UI is a benchmark fixture using the host viewport and the DCC Buddy dark palette. Artwork revision `29a830a3b32e3745afbcadd706adbb9e85d6ba18`, SHA-256 of studio/system.json `61b17ee077983f508677704f4c7c2b9d21bb7b165eb5ef31b9f7512eafbc52d6` and studio/ui/tokens.css `e7608365c29d3410247bbb59c4cf671ce18bda3542c6b9a8ecee434884bc0649`. The panel is transient and does not install a host add-on.

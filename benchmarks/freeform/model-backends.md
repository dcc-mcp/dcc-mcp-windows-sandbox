# Local model backends

The pure-CUA benchmark separates model planning from desktop input. A model backend receives the reference image and the current exact-window image. It returns a bounded keyboard action plan. The backend cannot call Blender, execute shell commands or access the host.

| Backend | Local endpoint | Current status |
| --- | --- | --- |
| llama.cpp | llama-server OpenAI-compatible /v1/chat/completions | Used locally |
| Ollama | http://127.0.0.1:11434/v1/chat/completions | Adapter planned |
| ONNX Runtime | Local worker or HTTP adapter with the same request envelope | Compatibility contract |
| CueMesh | Local agent or worker adapter | No verified ONNX benchmark run |

Every run records the backend name, model identifier, model digest, projector or tokenizer digest, runtime version, request seed, temperature, image digests and response digest.

## Ollama

Ollama should be connected through its local OpenAI-compatible endpoint. The benchmark must fail closed if the endpoint resolves outside loopback or if an API key is requested. Model names are configuration values and must be pinned in the run manifest.

## ONNX Runtime

ONNX support belongs behind a local adapter. The adapter accepts a reference image, a window image, a bounded pure-CUA instruction and a seed. It returns a bounded action plan and a model receipt. The receipt includes the ONNX model SHA-256, opset, execution provider, preprocessing digest and postprocessing version.

Model output cannot contain shell commands, Python, Blender API calls or arbitrary file paths. CueMesh can implement this adapter later through the same contract. The benchmark will only mark it available after a real local ONNX run and a separate input-policy test.

## Sensitive-information rules

Reports and videos must not contain home directories, email addresses, tokens, API keys, cookies, private repository paths or host environment dumps. Use relative artifact names and SHA-256 digests. Run `vx python -B benchmarks/sensitive_scan.py target/freeform` before packaging evidence. Review all media and binary files separately. Keep raw logs private.

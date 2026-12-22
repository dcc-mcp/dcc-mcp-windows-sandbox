"""Local, single-image planning. The VLM may choose options, never commands."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time

MODEL = "Qwen3VL-2B-Instruct-Q4_K_M.gguf"
PROJECTOR = "mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf"
PIN = {
    MODEL: "089d75c52f4b7ffc56ba998ffc50aae89fcafc755f9e7208aacca281dca6c2ae",
    PROJECTOR: "f9a68fabba69c3b81e153367b2c7521030b0fa8bb0de400c9599c8e6725f9c82",
}
OPTIONS = {
    "axles": [2, 3, 4],
    "paint": ["ivory", "blue", "black", "red"],
    "accent": ["blue", "orange", "green", "yellow"],
    "lenses": [1, 2],
    "cargo": [True, False],
    "winch": [True, False],
    "antenna": [True, False],
    "treads": ["smooth", "chevron"],
    "nose": ["sloped", "flat"],
}
PROMPT = """You are planning a Blender model from one vehicle reference image.
Examine the visible wheels along the near side. Each visible wheel along that side corresponds to one axle.
Select parameters for the modeling tools. Count the front camera lenses on the mast.
Paint means the main body, accent means the equipment color. Inspect the top cargo case,
front winch, antenna, tire tread pattern and nose slope. Return ONLY one JSON object.
Use each key in order, choose exactly one listed value per key. Options: """ + json.dumps(
    OPTIONS
)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def validate(value):
    if not isinstance(value, dict) or set(value) != set(OPTIONS):
        raise ValueError("Incomplete component decisions")
    for key, allowed in OPTIONS.items():
        if type(value[key]) is not type(allowed[0]) or value[key] not in allowed:
            raise ValueError(f"Invalid {key}")
    return value


def main():
    ap = argparse.ArgumentParser()
    for name in ("runtime", "models", "image", "output"):
        ap.add_argument(name, type=Path)
    args = ap.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    for file, digest in PIN.items():
        if sha(args.models / file) != digest:
            raise ValueError(f"Wrong weights: {file}")
    schema = {
        "type": "object",
        "properties": {k: {"enum": v} for k, v in OPTIONS.items()},
        "additionalProperties": False,
        "required": list(OPTIONS),
    }
    cmd = [
        args.runtime,
        "-m",
        args.models / MODEL,
        "--mmproj",
        args.models / PROJECTOR,
        "--image",
        args.image,
        "-p",
        PROMPT,
        "--temp",
        "0",
        "-c",
        "4096",
        "-n",
        "192",
        "-t",
        "8",
        "--seed",
        "42",
        "--json-schema",
        json.dumps(schema),
        "--no-warmup",
    ]
    before = time.monotonic()
    r = subprocess.run(cmd, capture_output=True, timeout=300)
    elapsed = round(time.monotonic() - before, 3)
    args.output.with_suffix(".log").write_bytes(r.stderr)
    args.output.with_suffix(".txt").write_bytes(r.stdout)
    r.check_returncode()
    text = r.stdout.decode(errors="replace")
    options = validate(json.loads(re.findall(r"\{[^{}]+\}", text)[-1]))
    result = dict(
        model="Qwen3-VL-2B-Instruct",
        quantization="Q4_K_M",
        projector="Q8_0",
        sha256=PIN,
        source=sha(args.image),
        prompt=PROMPT,
        settings=options,
        inference_seconds=elapsed,
        runtime=args.runtime.name,
        runtime_sha256=sha(args.runtime),
    )
    args.output.write_text(json.dumps(result, indent=2))
    print(options, elapsed)


if __name__ == "__main__":
    main()

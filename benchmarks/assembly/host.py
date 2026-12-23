"""One isolated local workspace per engine. Discovery and driving are separate calls."""

import argparse
import json
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "blender"))
try:
    from lab import inspect_target, pod, target
finally:
    sys.path.pop(0)
from plan import validate, sha, PIN

ENGINES = ("dcc", "dcc-fixed", "dcc-roi", "desk", "valen", "think", "opensky", "makeup")
REFERENCE = "a9465c62bea57471aed26d56be1cb44fb0a6ffab20b77525a42729dc0e4659d0"


def upload(cid, items):
    with tempfile.TemporaryDirectory() as directory:
        for path, name in items:
            dst = Path(directory) / name
            if name.endswith((".py", ".sh", ".mjs", ".cjs")):
                dst.write_bytes(path.read_text(encoding="utf-8-sig").encode())
            else:
                shutil.copyfile(path, dst)
        hashes = {name: sha(Path(directory) / name) for _, name in items}
        pod("cp", directory + "/.", cid + ":/tmp/")
        return hashes


def prepare(folder, engine, image, reference, plan):
    image = image.removeprefix("sha256:")
    payload = plan.read_bytes()
    spec = json.loads(payload)
    validate(spec["settings"])
    if (
        engine not in ENGINES
        or not re.fullmatch("[0-9a-f]{64}", image)
        or not (sha(reference) == spec["source"] == REFERENCE)
        or spec["sha256"] != PIN
        or spec["model"] != "Qwen3-VL-2B-Instruct"
    ):
        raise ValueError("Invalid trial configuration")
    folder.mkdir(parents=True, exist_ok=False)
    token = secrets.token_hex(16)
    (folder / "run.id").write_text(token)
    (folder / "plan.json").write_bytes(payload)
    started = time.monotonic()
    cid = pod(
        "create",
        "--pull=never",
        "--network=none",
        "--cap-drop=all",
        "--security-opt=no-new-privileges",
        "--shm-size=512m",
        "--memory=4g",
        "--cpus=6",
        "--pids-limit=768",
        "--label",
        f"rover.trial={token}",
        "-e",
        "DISPLAY=:91",
        "-e",
        "XAUTHORITY=/tmp/blender.Xauthority",
        "-e",
        "XDG_RUNTIME_DIR=/tmp/blender-runtime",
        "--entrypoint",
        "/bin/bash",
        image,
        "/tmp/guest.sh",
        engine,
    )
    if not re.fullmatch("[a-f0-9]{64}", cid):
        raise ValueError("No exact guest id")
    try:
        inspect_target(cid)
        items = [
            (folder / "run.id", "run.id"),
            (reference, "rover.png"),
            (folder / "plan.json", "plan.json"),
            (HERE.parent / "rover" / "candidate.py", "candidate.py"),
            (HERE.parent / "rover" / "audit.py", "audit.py"),
        ]
        items.extend((HERE / f, f) for f in ("panel.py", "guest.sh", "plan.py"))
        staged = upload(cid, items)
        if staged["rover.png"] != REFERENCE:
            raise ValueError("Reference changed during staging")
        ready = time.monotonic()
        pod("start", cid)
        elapsed = pod(
            "exec",
            cid,
            "bash",
            "-c",
            "for i in {1..500}; do test -s /tmp/loaded && cat /tmp/start.ns && exit 0; sleep .1; done; exit 1",
        )
        launched = time.monotonic()
        win = target(cid)
        event = json.loads(pod("exec", cid, "head", "-1", "/tmp/result/events.jsonl"))
        if event["trial"] != token or not event["empty"] or event["driver"] != engine:
            raise ValueError("Unexpected bootstrap")
        identity = dict(
            container=cid,
            trial=token,
            image=image,
            engine=engine,
            source=REFERENCE,
            plan_hash=staged["plan.json"],
            builder_hash=staged["candidate.py"],
            panel_hash=staged["panel.py"],
            **win,
            stage_count=event["operator_count"],
            host_prepare_ms=round((ready - started) * 1000),
            container_start_ms=round((launched - ready) * 1000),
            blender_start_ms=round((event["loaded_ns"] - int(elapsed)) / 1e6),
            binding_total_ms=round((time.monotonic() - started) * 1000),
        )
        (folder / "binding.json").write_text(json.dumps(identity, indent=2))
        print(
            engine,
            win,
            identity["stage_count"],
            identity["blender_start_ms"],
            cid,
            flush=True,
        )
    except BaseException:
        print("Guest startup failed", cid, flush=True)
        for path in ("/tmp/prefs.log", "/tmp/blender.log"):
            subprocess.run(
                ["podman", "cp", cid + ":" + path, str(folder / Path(path).name)]
            )
        pod("rm", "-f", cid)
        raise


def operate(folder, action):
    b = json.loads((folder / "binding.json").read_text())
    cid = b["container"]
    if not re.fullmatch("[a-f0-9]{64}", cid):
        raise ValueError("Invalid identity")
    state = inspect_target(cid)
    if (
        state["Config"]["Labels"].get("rover.trial") != b["trial"]
        or state["Image"] != b["image"]
    ):
        raise ValueError("Guest ownership changed")
    if action == "close":
        print(pod("rm", "-f", cid))
        return
    if action == "collect":
        pod("cp", cid + ":/tmp/result/.", folder.resolve())
        return
    if any(b[k] != v for k, v in target(cid).items()):
        raise ValueError("Binding changed")
    items = [
        (HERE.parent / "blender" / f, f)
        for f in ("engines.py", "think.py", "valen.mjs")
    ]
    items.extend((HERE / f, f) for f in ("sky.cjs", "vision.py", "operate.py"))
    upload(cid, items)
    try:
        print(
            pod(
                "exec",
                cid,
                "python3",
                "/tmp/operate.py",
                json.dumps(b),
                action,
                timeout=240,
            ),
            flush=True,
        )
    finally:
        pod("cp", cid + ":/tmp/result/.", folder.resolve())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action", choices=["prepare", "inspect", "run", "close", "collect"]
    )
    parser.add_argument("folder", type=Path)
    parser.add_argument("args", nargs="*")
    a = parser.parse_args()
    if a.action == "prepare":
        engine, image, ref, spec = a.args
        prepare(a.folder, engine, image, Path(ref), Path(spec))
    else:
        operate(a.folder, a.action)

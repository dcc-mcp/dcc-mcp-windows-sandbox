"""Host launcher. One local container per attempt, no mounts or credential forwarding."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import secrets
import subprocess
import time

HERE = Path(__file__).resolve().parent


def pod(*args, timeout=90):
    return subprocess.check_output(["podman", *map(str, args)], timeout=timeout, text=True).strip()


def inspect_target(cid):
    state = json.loads(pod("inspect", cid))[0]
    if state["Id"] != cid or state["HostConfig"]["NetworkMode"] != "none" or state["Mounts"]:
        raise ValueError("Expected exact container, no networking or mounts")
    return state


def target(cid):
    app = int(pod("exec", cid, "cat", "/tmp/blender.pid"))
    windows = json.loads(pod("exec", cid, "dccmcp", "cua", "--", "list", "--pid", app, "--on-screen"))
    windows = [w for w in windows if w["pid"] == app and "fixture.blend" in w["title"]]
    if len(windows) != 1:
        raise ValueError("Expected a unique Blender window")
    win = windows[0]
    host = json.loads(pod("exec", cid, "dccmcp", "cua", "--", "ping"))
    return dict(pid=app, hwnd=win["window_id"], bounds=win["bounds"],
                provider="dcc-cua", runtime=host["host_version"])


def prepare(folder, image, scene):
    image = image.removeprefix("sha256:")
    if not re.fullmatch("[0-9a-f]{64}", image) or not scene.is_file() or scene.is_symlink():
        raise ValueError("Expected full image ID and local Blender fixture")
    folder.mkdir(parents=True, exist_ok=False)
    token = secrets.token_hex(16)
    cid = pod("create", "--pull=never", "--network=none", "--cap-drop=all",
              "--security-opt=no-new-privileges", "--shm-size=512m", "--memory=4g",
              "--pids-limit=1024", "--label", f"rover.trial={token}",
              "-e", "DISPLAY=:91", "-e", "XAUTHORITY=/tmp/blender.Xauthority",
              "-e", "XDG_RUNTIME_DIR=/tmp/blender-runtime", "--entrypoint", "/bin/bash",
              image, "/tmp/guest.sh")
    if not re.fullmatch("[a-f0-9]{64}", cid):
        raise ValueError("Missing exact container identity")
    try:
        inspect_target(cid)
        (folder/"guest.sh").write_bytes((HERE/"guest.sh").read_text().encode())
        for path, name in [(folder/"guest.sh","guest.sh"), (HERE/"observer.py","observer.py"),
                           (scene, "fixture.blend")]:
            pod("cp", path.resolve(), f"{cid}:/tmp/{name}")
        pod("start", cid)
        pod("exec", cid, "bash", "-c",
            "for i in {1..300}; do test -s /tmp/loaded && sleep 3 && exit 0; sleep .2; done; exit 1")
        binding = dict(container=cid, image=image, trial=token,
                       scene=hashlib.sha256(scene.read_bytes()).hexdigest(), **target(cid))
        (folder/"binding.json").write_text(json.dumps(binding, indent=2))
        print(folder, binding, flush=True)
    except BaseException:
        print("Failed guest", cid, flush=True)
        subprocess.run(["podman", "logs", cid])
        subprocess.run(["podman", "exec", cid, "tail", "/tmp/blender.log"])
        pod("rm", "-f", cid)
        raise


def existing(folder, action, params):
    b = json.loads((folder/"binding.json").read_text())
    cid = b["container"]
    state = inspect_target(cid)
    if state["Config"]["Labels"].get("rover.trial") != b["trial"] or state["Image"] != b["image"]:
        raise ValueError("Wrong owner")
    if action == "close":
        pod("rm", "-f", cid)
        return
    if action == "collect":
        pod("cp", cid + ":/tmp/result/.", folder.resolve())
        return
    if any(b[k] != v for k,v in target(cid).items()):
        raise ValueError("Binding changed")
    pod("cp", str(HERE)+"/.", cid + ":/tmp/")
    try:
        pod("exec", cid, "python3", "/tmp/trial.py", json.dumps(b), *params, timeout=150)
    finally:
        pod("cp", cid + ":/tmp/result/.", folder.resolve())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["prepare","run","collect","close"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("args", nargs="*")
    opts = parser.parse_args()
    if opts.action == "prepare":
        image_id, fixture = opts.args
        prepare(opts.folder, image_id, Path(fixture))
    else:
        existing(opts.folder, opts.action, opts.args)

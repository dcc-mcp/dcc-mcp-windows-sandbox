"""Run a single-image entry and reopen in a separate process, without host mounts."""
import argparse
import json
import hashlib
from pathlib import Path
import re
import subprocess
import time
import tempfile

HOME = Path(__file__).resolve().parent
FIXTURE = "a9465c62bea57471aed26d56be1cb44fb0a6ffab20b77525a42729dc0e4659d0"
BLENDER = "/opt/blender-5.1.1-linux-x64/blender"


def pod(*args, timeout=180):
    return subprocess.check_output(["podman", *map(str,args)], text=True, timeout=timeout).strip()


def guest(image, source, destination, script, verify=False, *, settings=None):
    cid = pod("create","--pull=never","--network=none","--cap-drop=all",
              "--security-opt=no-new-privileges","--memory=4g","--cpus=6","--pids-limit=512",
              "--entrypoint",BLENDER,image,"-b","--factory-startup","--disable-autoexec",
              *(["/tmp/candidate.blend"] if verify else []),
              "--python-exit-code","9","--python","/tmp/entry.py","--","/tmp")
    if not re.fullmatch("[a-f0-9]{64}", cid):
        raise RuntimeError("Missing container id")
    try:
        pod("cp",source,f"{cid}:/tmp/rover.png")
        pod("cp",script,f"{cid}:/tmp/entry.py")
        if verify and settings is not None:
            with tempfile.TemporaryDirectory() as temp:
                plan = Path(temp) / "expected.json"
                plan.write_text(json.dumps(settings))
                pod("cp",plan,f"{cid}:/tmp/expected.json")
        if verify:
            pod("cp",destination/"candidate.blend",f"{cid}:/tmp/candidate.blend")
        begin = time.monotonic()
        log = pod("start","-a",cid,timeout=360)
        duration = round(time.monotonic()-begin,3)
        (destination/("reopen.log" if verify else "build.log")).write_text(log)
        if pod("inspect","--format","{{.State.ExitCode}}",cid) != "0":
            raise RuntimeError(log[-600:])
        for name in (["audit.json","candidate.png"] if verify else ["candidate.blend"]):
            pod("cp",f"{cid}:/tmp/{name}",destination/name)
        return duration
    finally:
        pod("rm","-f",cid)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image")
    parser.add_argument("reference", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--entry",type=Path,default=HOME/"candidate.py")
    args=parser.parse_args()
    if not re.fullmatch("[0-9a-f]{64}",args.image) or hashlib.sha256(args.reference.read_bytes()).hexdigest()!=FIXTURE:
        parser.error("Expected the full preinstalled image ID and the original Kestrel concept")
    dst=args.output.resolve()
    dst.mkdir(parents=True,exist_ok=False)
    ref = args.reference.resolve()
    with tempfile.TemporaryDirectory() as temp:
        staged = Path(temp) / "entry.py"
        payload = args.entry.read_bytes()
        staged.write_bytes(payload)
        build=guest(args.image,ref,dst,staged)
    reopen=guest(args.image,ref,dst,HOME/"audit.py",True)
    audit=json.loads((dst/"audit.json").read_text())
    report=dict(reference=FIXTURE,entry=hashlib.sha256(payload).hexdigest(),
                image=args.image,build_seconds=build,reopen_and_render_seconds=reopen,**audit)
    (dst/"result.json").write_text(json.dumps(report,indent=2))
    print(json.dumps(report))
    if not all(report["checks"].values()):
        raise SystemExit(1)


if __name__=="__main__":
    main()

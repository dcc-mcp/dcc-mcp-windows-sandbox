"""Launch and bind an isolated, unmodified Blender session for one trial."""
import argparse
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/"blender"))
try:
    from lab import pod,inspect_target
finally:
    sys.path.pop(0)
from planner import sha

def target(cid):
    info=json.loads(pod("exec",cid,"dcc-cua","ping"))
    app=int(pod("exec",cid,"cat","/tmp/blender.pid"))
    wins=json.loads(pod("exec",cid,"dcc-cua","list","--pid",app,"--on-screen"))
    chosen=[w for w in wins if w["pid"]==app and "fixture.blend" in w["title"]]
    if len(chosen)!=1:
        raise ValueError("Missing unique target")
    win=chosen[0]
    return dict(pid=app,hwnd=win["window_id"],bounds=win["bounds"],provider="dcc-cua",runtime=info["host_version"])


def prepare(folder,image):
    image=image.removeprefix("sha256:")
    if not re.fullmatch("[0-9a-f]{64}",image):
        raise ValueError("Expected full image digest")
    folder.mkdir(parents=True,exist_ok=False)
    token=secrets.token_hex(16)
    start=time.monotonic()
    cid=pod("create","--pull=never","--network=none","--cap-drop=all","--security-opt=no-new-privileges",
            "--shm-size=512m","--memory=4g","--cpus=6","--pids-limit=768","--label",f"rover.trial={token}",
            "-e","DISPLAY=:91","-e","XAUTHORITY=/tmp/blender.Xauthority","-e","XDG_RUNTIME_DIR=/tmp/blender-runtime",
            "-e","LP_NUM_THREADS=4","--entrypoint","/bin/bash",image,"/tmp/start.sh")
    if not re.fullmatch("[0-9a-f]{64}",cid):
        raise RuntimeError("No exact guest id")
    try:
        inspect_target(cid)
        import tempfile
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            stage=Path(tmp)
            shutil.copyfile(HERE/"guest_keyboard.py",stage/"guard.py")
            (stage/"start.sh").write_bytes((HERE/"guest.sh").read_text().encode())
            for src,dst,digest in (("fixture.blend","blank.blend","bb108c24dbf931bf94c53a303c6030751d1a7a3af2a6c3e4f16b15d6457c0070"),
                                    ("userpref.blend","userpref.blend","d4e20c1701c8be9888fd37fb9ceaac31584ad3aec6aabccc38200a55b11e25ec")):
                path=folder.parent/"blank"/src
                if sha(path)!=digest:
                    raise ValueError("Blank fixture or preferences changed: "+sha(path))
                shutil.copyfile(path,stage/dst)
            pod("cp",str(stage)+"/.",cid+":/tmp/")
        pod("start",cid)
        result=pod("exec",cid,"bash","-c",r"""set -eu
for i in {1..150}; do
  if test -s /tmp/blender.pid && dcc-cua list --pid "$(cat /tmp/blender.pid)" --on-screen | grep -q 'fixture.blend'; then
    echo "$((($(date +%s%N)-$(cat /tmp/started.ns))/1000000))"
    exit 0
  fi
  sleep .25
done
exit 1""")
        b=dict(container=cid,image=image,trial=token,blender_ms=int(result),**target(cid))
        b["binding_ms"]=round((time.monotonic()-start)*1000)
        (folder/"binding.json").write_text(json.dumps(b,indent=2))
        print(folder,b,flush=True)
    except BaseException:
        subprocess.run(["podman","exec",cid,"tail","-10","/tmp/blender.log","/tmp/empty.log"])
        pod("rm","-f",cid)
        raise


def owned(folder):
    b=json.loads((folder/"binding.json").read_text())
    cid=b["container"]
    if not re.fullmatch("[a-f0-9]{64}",cid):
        raise ValueError("Invalid container identity")
    state=inspect_target(cid)
    if state["Config"]["Labels"].get("rover.trial")!=b["trial"] or state["Image"]!=b["image"]:
        raise ValueError("Guest ownership changed")
    return b


def recheck(b):
    if any(b[k]!=v for k,v in target(b["container"]).items()):
        raise ValueError("Different Blender process or geometry")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=["prepare","close","collect"])
    parser.add_argument("folder",type=Path)
    parser.add_argument("image",nargs="?")
    a=parser.parse_args()
    if a.mode=="prepare":
        prepare(a.folder,a.image)
    else:
        b=owned(a.folder)
        if a.mode=="close":
            pod("rm","-f",b["container"])
        else:
            pod("cp",b["container"]+":/tmp/result/.",a.folder.resolve())

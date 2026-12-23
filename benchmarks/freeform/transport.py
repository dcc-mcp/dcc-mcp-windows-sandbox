"""Isolate launch, repeated exact observations and one native shortcut from model latency."""
import argparse
import json
import subprocess
import time
from pathlib import Path
from controller import Live,ms,search
from host import owned,recheck


class OneShot:
    record=Live.record
    recording_active=Live.recording_active
    finish_record=Live.finish_record

    def __init__(self,folder):
        self.b=owned(folder)
        recheck(self.b)
        self.folder=folder
        self.cid=self.b["container"]
        self.xid=self.b["hwnd"]
        self.flags=["--pid",str(self.b["pid"]),"--window-id",str(self.xid)]
        self.call_count=0

    def invoke(self,verb,*args):
        self.call_count+=1
        p=subprocess.run(["podman","exec",self.cid,"dcc-cua",verb,*self.flags,*args],
                         capture_output=True,timeout=25)
        (self.folder/f"{verb}-{self.call_count}.log").write_bytes(p.stdout+p.stderr)
        if p.returncode:
            raise RuntimeError((p.stderr or p.stdout).decode(errors="replace")[:540])

    def start(self):
        self.snap()

    def snap(self):
        self.invoke("snapshot","--pixels-only","--output","/tmp/result/oneshot.png")

    def send(self,keys,delay=32,settle=0):
        if settle:
            raise ValueError("One-shot act cannot request a post-snapshot delay")
        action=dict(action="key_sequence",keys=keys,delay_ms=delay,input_kind="raw_input",
                    intent="Exercise Blender's native primitive menu",delivery_mode="foreground")
        self.invoke("act","--observation-width","1440","--observation-height","881",
                    "--action-json",json.dumps(action),"--output","/tmp/result/after.png")

    def close(self):
        pass


def benchmark(folder,mode):
    report={"mode":mode,"reads_ms":[],"actions_ms":[], "requested_settle_ms":0, "effect_wait_ms":550}
    path=folder/"timing.json"
    path.touch(exist_ok=False)
    c=None
    rec=False
    try:
        # Host and process discovery occur outside repeated request measurements.
        if mode=="cli":
            c=OneShot(folder)
            start=time.monotonic()
        else:
            base=owned(folder)
            recheck(base)
            start=time.monotonic()
            c=Live(folder,mode)
            start=c.launch_time
        c.start()
        report["first_frame_ms"]=ms(start)
        for _ in range(8):
            tick=time.monotonic()
            c.snap()
            report["reads_ms"].append(ms(tick))
        c.record("transport")
        rec=True
        for index,keys in enumerate([search("cube"),["S","X","2","ENTER"],["G","Z","1","ENTER"]]):
            tick=time.monotonic()
            c.send(keys,delay=32,settle=report["requested_settle_ms"])
            report["actions_ms"].append(ms(tick))
            time.sleep(report["effect_wait_ms"]/1000)
            data=c.snap()
            if data:
                (folder/f"effect-{index}.png").write_bytes(data)
        report["finished"]=True
    except Exception as exc:
        report["error"]=str(exc)[:520]
    finally:
        try:
            if rec:
                c.finish_record("transport")
        except Exception as exc:
            report["record_error"]=str(exc)[:250]
            report["finished"]=False
        finally:
            try:
                if c:
                    c.close()
            except Exception as exc:
                report["cleanup_error"]=str(exc)[:250]
                report["finished"]=False
            finally:
                report.setdefault("finished",False)
                path.write_text(json.dumps(report,indent=2))
        print(report,flush=True)
    return report["finished"]


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("folder",type=Path)
    p.add_argument("mode",choices=("cli","mcp","dcc"))
    a=p.parse_args()
    if not benchmark(a.folder,a.mode):
        raise SystemExit(1)

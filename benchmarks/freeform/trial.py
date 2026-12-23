"""Model sees two images. Its entire action surface is validated UI key presses."""
import argparse
import re
import json
from pathlib import Path
import time
from controller import Live, moves, search, ms
from planner import LocalVision,sha
from host import pod

BLENDER="/opt/blender-5.1.1-linux-x64/blender"


def attempt(v,ref,folder,engine,seed):
    start=time.monotonic()
    report=dict(model=v.model,engine=engine,seed=seed,rounds=[],steps=[],success=False)
    path=folder/"trial.json"
    path.touch(exist_ok=False)
    c=None
    recording=False
    try:
        c=Live(folder,engine)
        report.update(binding=c.b,model_load_s=v.load_seconds)
        initial=c.start()
        report["client_ms"]=ms(start)
        (folder/"empty.png").write_bytes(initial)
        c.record("take")
        recording=True
        start=time.monotonic()
        history=""
        seen=set()
        for turn in (1,2):
            image=c.snap()
            (folder/f"input-{turn}.png").write_bytes(image)
            text,elapsed=v.infer(ref,image,folder/f"round-{turn}.json",seed+turn,history)
            commands=moves(text)
            report["rounds"].append(dict(elapsed_s=elapsed,count=len(commands)))
            print(engine,v.model,turn,elapsed,len(commands),flush=True)
            history+=text+"\n"
            c.recording_active()
            c.snap()
            for label,shape,keys in commands:
                tick=time.monotonic()
                one=dict(label=label,shape=shape,keys=keys,complete=False,turn=turn)
                report["steps"].append(one)
                signature=shape,tuple(keys)
                one["repeat"]=signature in seen
                seen.add(signature)
                add_frame=c.send(search(shape),delay=32,settle=210)
                one["add_ms"]=ms(tick)
                if keys:
                    c.send(keys,delay=22,settle=180)
                one.update(complete=True,elapsed_ms=ms(tick),sequence=c.seq)
                if len(report["steps"])==1:
                    report["first_ms"]=ms(start)
                    (folder/"first.png").write_bytes(add_frame)
            time.sleep(.35)
            (folder/f"pass-{turn}.png").write_bytes(c.snap())
        c.send(["HOME"],settle=550)
        c.send(["CTRL+S"],settle=600)
        report["elapsed_s"]=round(time.monotonic()-start,3)
        time.sleep(.55)
        (folder/"final.png").write_bytes(c.snap())
        recording=False
        c.finish_record("take")
        pod("cp",c.cid+":/tmp/fixture.blend",folder.resolve()/"result.blend")
        digest=sha(folder/"result.blend")
        if digest==(folder/"original.sha256").read_text().split()[0]:
            raise RuntimeError("Document did not change")
        before=time.monotonic()
        check=pod("exec",c.cid,BLENDER,"--background","--disable-autoexec","-t","3","/tmp/fixture.blend",timeout=60)
        (folder/"reopened.log").write_text(check)
        if "Read blend:" not in check or "Error:" in check:
            raise RuntimeError("No clean reopen")
        report.update(success=True,sha256=digest,reopen_ms=ms(before))
    except Exception as exc:
        report["error"]=str(exc)[:420]
        print(folder.name,type(exc).__name__,flush=True)
        if c is None:
            return
        try:
            (folder/"failure.png").write_bytes(c.snap())
        except Exception as failure:
            report["snapshot_error"]=str(failure)[:200]
    finally:
        if recording:
            try:
                c.finish_record("take")
            except Exception as exc:
                report["record_error"]=str(exc)[:220]
        try:
            if c is not None:
                c.close()
        except Exception as exc:
            report["success"]=False
            report["cleanup_error"]=str(exc)[:220]
        path.write_text(json.dumps(report,indent=2))
        print(folder.name,report["success"],report.get("elapsed_s"),len(report["steps"]),flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("model",choices=["2b","3b","4b"])
    p.add_argument("reference",type=Path)
    p.add_argument("trials",nargs="+")
    p.add_argument("--seed",type=int,default=1000)
    p.add_argument("--weights",type=Path,default=Path("target/vision"))
    p.add_argument("--root",type=Path,default=Path("target/freeform"))
    args=p.parse_args()
    if not all(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", tag) for tag in args.trials):
        p.error("Use simple trial names")
    with LocalVision(args.weights,args.model,args.root/(args.trials[0]+"-model.log")) as vlm:
        for tag in args.trials:
            engine=tag.split("-")[0]
            seed=args.seed
            attempt(vlm,args.reference,args.root/tag,engine,seed)

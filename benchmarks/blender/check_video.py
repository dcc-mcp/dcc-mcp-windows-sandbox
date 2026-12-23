"""Check for the visible blue active tool in the original StageCut X11 video."""
import json
from pathlib import Path
import subprocess
import sys
from summarize import validate_trace

TOOLS = {108:"builtin.select_box",182:"builtin.move",220:"builtin.rotate",256:"builtin.scale"}


def verify(path):
    receipt=json.loads(path.with_suffix(".json").read_text())
    source=json.loads(path.with_suffix(".record").read_text())["capture"]
    binding=json.loads((path.parent/"binding.json").read_text())
    if source["source"]["kind"]!="window" or int(source["source"]["id"])!=binding["hwnd"]:
        raise ValueError("Unexpected recording scope")
    raw=subprocess.check_output(["ffmpeg","-nostdin","-v","error","-i",str(path),
                                 "-vf","crop=48:200:4:80","-pix_fmt","rgb24","-f","rawvideo","-"])
    stride=48*200*3
    changes=[]
    for start in range(0,len(raw),stride):
        scores={}
        for cy,tool in TOOLS.items():
            blue=0
            for y in range(cy-89,cy-70,3):
                for x in range(10,44,3):
                    off=start+3*(y*48+x)
                    r,g,b=raw[off:off+3]
                    blue+=int(b>r+48 and b>g+20 and g>r+12)
            scores[tool]=blue
        active=max(scores,key=scores.get)
        if scores[active]>24 and (not changes or active!=changes[-1]["tool"]):
            changes.append(dict(tool=active,frame=start//stride))
    try:
        validate_trace(receipt, [c["tool"] for c in changes])
        matched = True
    except ValueError:
        matched = False
    result=dict(engine=receipt["engine"],frames=len(raw)//stride,transitions=changes,
                matches=matched,duplicated=source["duplicated_frames"])
    print(path.name,result["matches"],result["frames"],len(changes)-1)
    path.with_suffix(".visual.json").write_text(json.dumps(result,indent=2))
    return result["matches"]


if __name__=="__main__":
    outcomes=[verify(Path(arg)) for arg in sys.argv[1:]]
    sys.exit(0 if outcomes and all(outcomes) else 1)

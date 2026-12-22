"""LocalDive and MiniSkydive native X11 keyboard adapters, guest only."""
import json
import os
import sys
import time
from pathlib import Path

if not Path("/run/.containerenv").exists() or os.listdir("/sys/class/net")!=["lo"] or os.environ.get("DISPLAY")!=":91":
    raise RuntimeError("Private X11 display required")
sys.path[:0]=["/opt/additional/py","/opt/additional/src"]
from Xlib import display
link=display.Display()
name,pid,xid=sys.argv[1:]
if name=="mini":
    from skydive_agent.actions.linux_executor import _XTestFallback
    engine=_XTestFallback()
elif name=="local":
    from localdive.actions.input import PynputBackend
    engine=PynputBackend()
else:
    raise ValueError("Unsupported transport")

for line in sys.stdin:
    keys=json.loads(line)
    if len(keys)>64:
        raise RuntimeError("Long key batch")
    for chord in keys:
        target=link.get_input_focus().focus
        if target.id!=int(xid) or target.get_full_property(link.intern_atom("_NET_WM_PID"),0).value[0]!=int(pid):
            raise RuntimeError("Target focus changed")
        combo=chord.lower().split("+")
        if name=="mini":
            engine.press_keys([{"home":"Home","enter":"Return","-":"minus",".":"period"}.get(k,k) for k in combo])
        else:
            down=[]
            try:
                for k in combo:
                    engine.key_down(k)
                    down.append(k)
                time.sleep(.016)
            finally:
                for k in down[::-1]:
                    engine.key_up(k)
        time.sleep(.022)
    print("ok",flush=True)

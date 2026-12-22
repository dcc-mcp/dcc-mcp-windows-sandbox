"""Use the Linux keyboard backend bundled in openSkydive. No MCP server."""
import json
import os
from pathlib import Path
import sys
import time

if not Path("/run/.containerenv").exists() or os.listdir("/sys/class/net")!=["lo"] or os.environ["DISPLAY"]!=":91":
    raise RuntimeError("Expected isolated guest")
sys.path.insert(0,"/usr/lib/openSkydive/bridge/runtime/lib/python3.12/site-packages/computer_use/_resources/os_adapter/linux/.build/runtime")
from computer_use_linux.system.x11 import X11

pid,window=map(int,sys.argv[1:])
app=X11(lambda xid:None,allow_global_input=True)
class Target:
    sent_input=False
    def check(self):
        if (app.keyboard_focus()!=window or app.prop(app.native(window),"_NET_WM_PID",[None])[0]!=pid):
            raise RuntimeError("focus changed")
    def sent(self):
        self.sent_input=True

ctx=Target()
for line in sys.stdin:
    keys=json.loads(line)
    if len(keys)>64:
        raise ValueError("long sequence")
    for chord in keys:
        key="+".join({"enter":"Return","home":"Home"}.get(k,k) for k in chord.lower().split("+"))
        app.press_key(key,ctx,validate=ctx.check)
        time.sleep(.022)
    print("ok",flush=True)

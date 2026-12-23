"""Interactive, exact-window keyboard console. Only literal keystrokes; no macros."""
from pathlib import Path
import sys
from controller import Live
from host import pod

folder=Path(sys.argv[1])
session=Live(folder,"dcc")
recording=False
try:
    (folder/"current.png").write_bytes(session.start())
    print("ready",flush=True)
    for event in sys.stdin:
        keys=event.strip().upper().split()
        if not keys:
            continue
        if len(keys)>64:
            print("Rejected before dispatch, at most 64 keys",flush=True)
            continue
        if keys==["STOP"]:
            break
        if keys==["VIEW"]:
            data=session.snap()
        else:
            if not recording:
                session.record("manual",900000)
                recording=True
            session.snap()
            data=session.send(keys,delay=25,settle=270)
        (folder/"current.png").write_bytes(data)
        print("visible",session.seq,flush=True)
finally:
    try:
        if recording:
            session.finish_record("manual")
            pod("cp",session.cid+":/tmp/fixture.blend",folder.resolve()/"result.blend")
    finally:
        session.close()

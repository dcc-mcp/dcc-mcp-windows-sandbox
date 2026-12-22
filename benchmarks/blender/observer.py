"""Blender-side instrumentation. Never dispatch an action or change a tool."""
import bpy
import json
import time
from pathlib import Path

root = Path("/tmp/result")
last = None


def sample():
    global last
    # The operator must bind the exact guest before enabling observation.
    if not Path("/tmp/bound").exists():
        return 0.05
    tool = bpy.context.workspace.tools.from_space_view3d_mode("OBJECT", create=False)
    name = tool.idname if tool else None
    if name and name != last:
        row = dict(tool=name, ns=time.monotonic_ns(), mode=bpy.context.mode)
        with (root / "events.jsonl").open("a") as stream:
            print(json.dumps(row), file=stream)
        last = name
    return 0.005


if bpy.data.filepath != "/tmp/fixture.blend":
    raise RuntimeError("wrong fixture")
Path("/tmp/loaded").write_text(str(len(bpy.context.scene.objects)))
bpy.app.timers.register(sample)

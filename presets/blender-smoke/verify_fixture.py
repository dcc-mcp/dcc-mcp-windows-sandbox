import json
from pathlib import Path

import bpy

objects = list(bpy.context.scene.objects)
assert len(objects) == 1, f"Expected a single object, got {len(objects)}"
cube = objects[0]
assert cube.name == "SandboxProofCube" and cube.type == "MESH"
assert tuple(cube.location) == (1, 2, 3)
assert len(cube.data.vertices) == 8
proof = {
    "blender_version": bpy.app.version_string,
    "reopened": True,
    "object_name": cube.name,
    "object_count": len(objects),
    "type": cube.type,
    "vertices": len(cube.data.vertices),
}
Path("C:/ProbeOutput/blender-proof.json").write_text(json.dumps(proof), encoding="utf-8")

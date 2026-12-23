"""Run as a separate Blender process after opening the submitted .blend."""

import bpy
import bmesh
from pathlib import Path
import hashlib
import json
import sys

root = Path(sys.argv[-1])
scene = bpy.context.scene
source = root / "rover.png"
mesh = [o for o in scene.objects if o.type == "MESH" and o.name != "Ground"]
wheels = [o for o in mesh if o.name.split(".")[0] == "Tire"]
lenses = [o for o in mesh if o.name.split(".")[0] == "Lens"]
widths = [round(o.dimensions.x, 4) for o in wheels]
axles = sorted({round(o.location.x, 2) for o in wheels})


def pair(x):
    yy = sorted(round(o.location.y, 3) for o in wheels if round(o.location.x, 2) == x)
    return len(yy) == 2 and yy[0] < 0 < yy[1] and abs(yy[0] + yy[1]) < 0.01


deps = bpy.context.evaluated_depsgraph_get()
invalid = []
triangles = 0
plan = root / "expected.json"
settings = json.loads(plan.read_text()) if plan.exists() else None
smooth = settings is not None and settings["treads"] == "smooth"
touch = []
treads = [obj for obj in mesh if obj.name.split(".")[0] == "Chevron"]
for obj in mesh:
    m = bmesh.new()
    m.from_object(obj, deps)
    if (
        not m.faces
        or any(not e.is_manifold or not e.is_contiguous for e in m.edges)
        or any(f.calc_area() < 1e-10 for f in m.faces)
        or m.calc_volume(signed=True) <= 0
    ):
        invalid.append(obj.name)
    triangles += sum(len(f.verts) - 2 for f in m.faces)
    if obj in (wheels if smooth else treads) and m.verts:
        touch.append(min((obj.matrix_world @ v.co).z for v in m.verts))
    m.free()
checks = {
    "same_input": scene.get("source_sha256")
    == hashlib.sha256(source.read_bytes()).hexdigest(),
    "six_wheels": len(wheels) == 6 and max(widths) - min(widths) < 0.03,
    "three_paired_axles": len(axles) == 3 and all(pair(x) for x in axles),
    "binocular_pair": len(lenses) == 2
    and lenses[0].location.y * lenses[1].location.y < 0,
    "cargo_and_winch": all(
        scene.objects.get(n) for n in ("Hard case", "Winch barrel", "Tow mount")
    ),
    "ground": bool(touch) and abs(min(touch)) < 0.02,
    "solid_meshes": len(mesh) > 0 and not invalid,
    "editable": any(o.modifiers.get("Machined chamfer") for o in mesh),
}
if settings is not None:
    # Only the verifier supplies expected.json. The candidate cannot choose its rubric.
    for key in ("six_wheels", "three_paired_axles", "binocular_pair", "cargo_and_winch"):
        del checks[key]
    checks.update(
        wheel_count=len(wheels) == settings["axles"] * 2 and max(widths) - min(widths) < 0.03,
        paired_axles=len(axles) == settings["axles"] and all(pair(x) for x in axles),
        optics=len(lenses) == settings["lenses"]
        and (len(lenses) == 1 or lenses[0].location.y * lenses[1].location.y < 0),
        tow=scene.objects.get("Tow mount") is not None,
        cargo=("Hard case" in scene.objects) == settings["cargo"],
        winch=("Winch barrel" in scene.objects) == settings["winch"],
        antenna=("Whip" in scene.objects) == settings["antenna"],
        tread_style=not treads if smooth else len(treads) == 48 * len(wheels),
        ground=bool(touch) and (all(abs(z) < 0.02 for z in touch) if smooth else abs(min(touch)) < 0.02),
    )
receipt = dict(
    checks=checks,
    mesh_objects=len(mesh),
    triangles=triangles,
    invalid=invalid[:32],
    lowest_tread=min(touch) if touch else None,
    blender=bpy.app.version_string,
    trial=scene.get("trial"),
    driver=scene.get("driver"),
    planner=scene.get("planner"),
    decisions=scene.get("decisions"),
    assembly_steps=scene.get("assembly_steps"),
    candidate_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
)
(root / "audit.json").write_text(json.dumps(receipt, indent=2))
print(receipt)
scene.render.filepath = str(root / "candidate.png")
bpy.ops.render.render(write_still=True)

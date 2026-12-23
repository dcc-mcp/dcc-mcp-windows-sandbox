"""Reopen each native result and report conservative geometry facts."""
import bpy
import hashlib
import json
from pathlib import Path
import sys
from mathutils import Vector

path=Path(sys.argv[-1])
bpy.ops.wm.open_mainfile(filepath=str(path))
mesh=[o for o in bpy.context.scene.objects if o.type=="MESH"]
points=[]
for o in mesh:
    points.append(tuple(round(v,3) for v in o.location))
bounds=[]
for o in mesh:
    corners=[o.matrix_world@Vector(c) for c in o.bound_box]
    bounds.extend(corners)
if bounds:
    lo=[min(v[i] for v in bounds) for i in range(3)]
    hi=[max(v[i] for v in bounds) for i in range(3)]
else:
    lo=hi=[0,0,0]
duplicate=len(points)-len(set(points))
cylinderish=[]
for o in mesh:
    dims=sorted(round(v,3) for v in o.dimensions)
    if dims and dims[0]>0 and dims[1]>0 and dims[2]>0 and dims[-1]/dims[0] < 1.8:
        cylinderish.append(o)
report=dict(file=path.name,sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    objects=len(bpy.data.objects),meshes=len(mesh),unique_meshes=len({o.data.name for o in mesh}),
    bounds=[round(v,3) for v in (*lo,*hi)],
    extent=[round(hi[i]-lo[i],3) for i in range(3)],
    duplicate_locations=duplicate,cylinderish=len(cylinderish),
    has_camera=any(o.type=="CAMERA" for o in bpy.data.objects),
    has_lights=any(o.type=="LIGHT" for o in bpy.data.objects),
    nonzero_mesh=len(mesh)>0)
print(json.dumps(report))

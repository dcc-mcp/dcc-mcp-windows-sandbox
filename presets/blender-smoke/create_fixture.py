from pathlib import Path

import bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=2, location=(1, 2, 3))
bpy.context.object.name = "SandboxProofCube"
bpy.ops.wm.save_as_mainfile(filepath=str(Path("C:/ProbeOutput/sandbox-cube.blend")))

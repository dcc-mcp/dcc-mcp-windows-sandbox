"""Temporary Blender modeling palette. No geometry until a real button press."""
import hashlib
import json
import sys
import time
from pathlib import Path

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

ROOT=Path("/tmp")
sys.path.insert(0,str(ROOT))
import candidate
from plan import validate

OUT=ROOT/"result"
spec=json.loads((ROOT/"plan.json").read_text())
reference=ROOT/"rover.png"
if hashlib.sha256(reference.read_bytes()).hexdigest()!=spec["source"]:
    raise RuntimeError("Plan/reference mismatch")
options=validate(spec["settings"])
if len(bpy.data.objects) or len(bpy.data.meshes):
    raise RuntimeError("The input .blend must have no geometry")
candidate.initialize(reference,options)
preview=bpy.data.images.load(str(reference))
preview.pack()
preview.use_fake_user=True
preview.filepath="//rover.png"
scene=bpy.context.scene
scene["planner"]=spec["model"]
scene["driver"]=sys.argv[-1]
scene["trial"]=(ROOT/"run.id").read_text()
done=set()
steps=list(candidate.operations(options))
selected=""
last_duration=0
fault=""
shader=gpu.shader.from_builtin("UNIFORM_COLOR")
photo=gpu.shader.from_builtin("IMAGE_SCENE_LINEAR_TO_REC709_SRGB")
tex=gpu.texture.from_image(preview)


def save():
    if len(done)!=len(steps)-1 or "Studio rig" not in done:
        raise RuntimeError("Incomplete model")
    scene["assembly_steps"]=len(done)
    scene["geometry_source"]="Kestrel component tools, controlled by the guest desktop"
    scene.render.filepath="//candidate.png"
    outcome=bpy.ops.wm.save_as_mainfile(filepath=str(OUT/"candidate.blend"),compress=True)
    if outcome!={"FINISHED"}:
        raise RuntimeError("Save failed")


steps.append(("Save model",save))
if len(steps)>36:
    raise RuntimeError("Palette capacity exceeded")


def frame(area):
    space=area.spaces.active
    region=space.region_3d
    region.view_rotation=Vector((9.81,12.62,-4.33)).to_track_quat("-Z","Y")
    region.view_location=Vector((0,0,1.55))+region.view_rotation @ Vector((-1.03,0,0))
    region.view_distance=7.75
    region.view_perspective="ORTHO"
    space.overlay.show_overlays=False
    space.shading.type="SOLID"
    space.shading.light="STUDIO"
    space.shading.color_type="MATERIAL"
    space.shading.show_specular_highlight=True
    space.shading.background_type="VIEWPORT"
    space.shading.background_color=(.085,.10,.13)
    area.tag_redraw()


def rect(x,y,w,h,col):
    shader.bind()
    shader.uniform_float("color",(*col,1))
    batch_for_shader(shader,"TRI_FAN",{"pos":((x,y),(x+w,y),(x+w,y+h),(x,y+h))}).draw(shader)


def text(x,y,label,size=12,color=(.90,.94,.98)):
    blf.size(0,size)
    blf.color(0,*color,1)
    blf.position(0,x,y,0)
    blf.draw(0,label)


def slots(height):
    for i,(name,_) in enumerate(steps):
        yield i,77+128*(i%2),height-243-25*(i//2),name


def draw():
    h=bpy.context.region.height
    if h < 695:
        return
    accent=(.086,.725,.901)
    rect(65,21,277,h-38,(.055,.086,.14))
    rect(65,h-20,277,3,accent)
    text(78,h-77,"DCC Buddy",17)
    text(231,h-75,"KESTREL   /   01",11,accent)
    x,y=107,h-212
    photo.bind()
    photo.uniform_sampler("image",tex)
    batch_for_shader(photo,"TRI_FAN",{"pos":((x,y),(299,y),(299,y+128),(x,y+128)),
                       "texCoord":((0,0),(1,0),(1,1),(0,1))}).draw(photo)
    for i,x,y,name in slots(h):
        active=name in done
        rect(x,y,124,22,(.08,.24,.29) if active else (.132,.18,.252))
        rect(x+5,y+6,9,10,(.18,.89,.52) if active else accent)
        text(x+21,y+7,name,11)
    rect(77,66,253,3,(.18,.21,.29))
    rect(77,66,253*len(done)/len(steps),3,accent)
    text(78,45,f"{len(done):02} / {len(steps)}   {selected or 'Empty scene'}",12)
    text(78,29,f"{spec['model']}   /   {scene['driver']}",11,(.58,.75,.85))
    if fault:
        text(366,h-54,fault[:70],16,(1,.3,.2))


def log(row):
    with (OUT/"events.jsonl").open("a") as f:
        print(json.dumps(row),file=f)


class Assembly(bpy.types.Operator):
    bl_idname="wm.dcc_buddy_assembly_trial"
    bl_label="DCC Buddy assembly trial"

    def invoke(self,context,event):
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self,context,event):
        global selected, fault
        if event.type=="ESC":
            return {"CANCELLED"}
        if event.type!="LEFTMOUSE" or event.value!="PRESS":
            return {"PASS_THROUGH"}
        if fault:
            return {"CANCELLED"}
        x,y=event.mouse_x-viewport.x,event.mouse_y-viewport.y
        for i,left,bottom,name in slots(viewport.height):
            if not (left<=x<left+124 and bottom<=y<bottom+22):
                continue
            if name in done:
                return {"RUNNING_MODAL"}
            before=len(scene.objects)
            start=time.monotonic_ns()
            try:
                steps[i][1]()
                context.view_layer.update()
                if name!="Save model" and len(scene.objects)<=before:
                    raise RuntimeError("No new objects")
                done.add(name)
                selected=name
                area.tag_redraw()
                log(dict(step=i,name=name,before=before,after=len(scene.objects),
                         pressed_ns=start,finished_ns=time.monotonic_ns()))
            except Exception as exc:
                fault=str(exc)
                log(dict(step=i,error=fault))
                area.tag_redraw()
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}


def register():
    global area,viewport
    area=next(a for a in bpy.context.screen.areas if a.type=="VIEW_3D")
    viewport=next(r for r in area.regions if r.type=="WINDOW")
    frame(area)
    bpy.utils.register_class(Assembly)
    bpy.types.SpaceView3D.draw_handler_add(draw,(),"WINDOW","POST_PIXEL")
    with bpy.context.temp_override(window=bpy.context.window,area=area,region=viewport):
        bpy.ops.wm.dcc_buddy_assembly_trial("INVOKE_DEFAULT")
    if viewport.height<695:
        raise RuntimeError("Unreviewed viewport")
    log(dict(empty=len(scene.objects)==0,operator_count=len(steps),model=spec["model"],
             driver=scene["driver"],trial=scene["trial"],blender=bpy.app.version_string,
             loaded_ns=time.monotonic_ns(),buttons=[name for name,_ in steps]))
    (ROOT/"loaded").write_text("ready")


bpy.app.timers.register(register,first_interval=.5)

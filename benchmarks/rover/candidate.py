"""A single-view, agent-authored Blender entry. No template meshes or answer files."""
import bpy
import math
import json
import hashlib
import sys
from mathutils import Vector
from pathlib import Path
from functools import partial
from mathutils import Matrix

DEFAULT = dict(axles=3,paint="ivory",accent="orange",lenses=2,cargo=True,winch=True,
               antenna=True,treads="chevron",nose="sloped")
COLORS = dict(ivory=(.82,.74,.62),blue=(.04,.21,.55),black=(.04,.04,.045),red=(.65,.032,.025),
              orange=(.94,.194,.014),green=(.13,.52,.13),yellow=(.97,.66,.04))

pi = math.pi


def paint(name, color, metal=0, rough=.38):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    mat.diffuse_color = (*color, 1)
    bs = mat.node_tree.nodes.get("Principled BSDF")
    bs.inputs["Base Color"].default_value = mat.diffuse_color
    bs.inputs["Metallic"].default_value = metal
    bs.inputs["Roughness"].default_value = rough
    return mat

def initialize(reference, options):
    global scene, ivory, cream, iron, tire, tread, alloy, dark, orange, glass, lamp, ground, group, primitives
    if len(bpy.context.scene.objects):
        raise ValueError("Start from an empty scene")
    scene = bpy.context.scene
    scene["source_sha256"] = hashlib.sha256(reference.read_bytes()).hexdigest()
    scene["view_provenance"] = "synthetic_assumption"
    scene["input_count"] = 1
    scene["geometry_source"] = "procedural single-view interpretation"
    scene["decisions"]=json.dumps(options,sort_keys=True)
    ivory = paint("Porcelain enamel", COLORS[options["paint"]], .28)
    cream = paint("Service panels", (.66,.57,.48), .24)
    iron = paint("Anodized iron", (.095,.093,.09),.74)
    tire = paint("Rubber", (.022,.023,.025),0,.62)
    tread = paint("Tread", (.043,.043,.046),0,.58)
    alloy = paint("Machined alloy", (.48,.46,.43),.84,.26)
    dark = paint("Gasket", (.012,.013,.014),.1)
    orange = paint("Safety orange", COLORS[options["accent"]],.38,.29)
    glass = paint("Cobalt optics", (.009,.049,.27),.54,.14)
    lamp = paint("Headlamp", (1,.76,.38),.1)
    lamp.node_tree.nodes.get("Principled BSDF").inputs['Emission Color'].default_value = (1,.66,.29,1)
    lamp.node_tree.nodes.get("Principled BSDF").inputs['Emission Strength'].default_value = 4
    ground = paint("Studio", (.46,.435,.412))
    group = None
    primitives = {}

def section(name):
    global group
    group = scene.collection.children.get(name)
    if group is None:
        group = bpy.data.collections.new(name)
        scene.collection.children.link(group)


def finish(mesh, name, center, mat, bevel, rotation=None):
    obj = bpy.data.objects.new(name, mesh)
    group.objects.link(obj)
    obj.location = center
    if rotation:
        obj.rotation_euler = rotation
    if not mesh.materials:
        mesh.materials.append(mat)
    if bevel > 0:
        b = obj.modifiers.new("Machined chamfer", "BEVEL")
        b.width, b.segments, b.harden_normals = bevel, 2, True
        b.limit_method = "ANGLE"
        b.angle_limit = .48
        obj.modifiers.new("Weighted normals", "WEIGHTED_NORMAL")
    return obj


def solid(name, center, vertices, faces, mat, bevel=0, rot=None, smooth=0):
    key = (mat.name, tuple(vertices), smooth)
    if key not in primitives:
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(vertices, [], faces)
        mesh.update()
        for poly in list(mesh.polygons)[:smooth]:
            poly.use_smooth = True
        primitives[key] = mesh
    return finish(primitives[key], name, center, mat, bevel, rot)


def box(name, center, size, mat, bevel=.014, rot=None):
    x,y,z = (v/2 for v in size)
    pts = [(a,b,c) for c in (-z,z) for a,b in ((-x,-y),(x,-y),(x,y),(-x,y))]
    faces = [(0,3,2,1),(4,5,6,7)] + [(i,(i+1)%4,(i+1)%4+4,i+4) for i in range(4)]
    return solid(name,center,pts,faces,mat,min(bevel,x*.65,y*.65,z*.65),rot)


def drum(name, pos, r, length, mat, axis='Z', segments=32, bevel=.009):
    n = segments
    ring = [(r*math.cos(i*2*pi/n),r*math.sin(i*2*pi/n)) for i in range(n)]
    pts = [(x,y,h) for h in (-length/2,length/2) for x,y in ring]
    faces = [(i,(i+1)%n,(i+1)%n+n,n+i) for i in range(n)]
    faces += [tuple(reversed(range(n))),tuple(range(n,2*n))]
    rot = {'Z':None,'Y':(pi/2,0,0),'X':(0,pi/2,0)}[axis]
    return solid(name,pos,pts,faces,mat,min(bevel,length*.28,r*.2),rot,n if n>=20 else 0)


def rod(name,a,b,r,mat):
    axis = Vector(b)-Vector(a)
    obj = drum(name,(Vector(a)+Vector(b))*.5,r,axis.length,mat,segments=24)
    obj.rotation_euler=axis.to_track_quat('Z','Y').to_euler()
    return obj


def outline(name, sections, mat):
    pts=[]
    for x,w,z0,z1 in sections:
        for y,z in ((-w+.12,z0),(w-.12,z0),(w,z0+.11),(w,z1-.09),
                    (w-.1,z1),(-w+.1,z1),(-w,z1-.09),(-w,z0+.11)):
            pts.append((x,y,z))
    faces=[tuple(range(7,-1,-1)),tuple(range(len(pts)-8,len(pts)))]
    for j in range(len(sections)-1):
        for i in range(8):
            a,b=8*j+i,8*j+(i+1)%8
            faces.append((a,b,b+8,a+8))
    return solid(name,(0,0,0),pts,faces,mat,.023)

def chassis():
    section("01 | Chassis")
    box("Lower frame",(0,0,1.02),(4.82,1.72,.55),iron,.12)

def armor(nose):
    section("01 | Chassis")
    height = 1.57 if nose=="sloped" else 1.85
    outline("Armor",[(-2.91,.96,1.17,height),(-2.63,1.11,1.04,height+.14),
                     (-1.74,1.15,1.04,2.055),(-1.46,1.15,1.04,2.1),
                     (2.34,1.15,1.04,2.1),(2.76,1.05,1.23,2.0)],ivory)

def doors(s):
    section("01 | Chassis")
    for i,x in enumerate((-.68,.48,1.64)):
        box("Door seam",(x,1.151*s,1.64),(1.054,.035,.63),dark,.016)
        box("Service door",(x,1.175*s,1.64),(1.018,.048,.593),cream,.018)
        box("Door recess",(x-.31,1.202*s,1.75),(.16,.03,.146),iron)
        for dx in (-.426,.426):
            for dz in (-.217,.217):
                drum("Captive screw",(x+dx,1.21*s,1.64+dz),.026,.027,alloy,'Y',8)

def vents():
    section("01 | Chassis")
    for s in (-1,1):
        box("Side vent",(-1.546,1.149*s,1.685),(.53,.04,.315),dark)
        for h in range(5):
            box("Louver",(-1.546,1.18*s,1.575+.055*h),(.49,.036,.024),iron)

def handles(s):
    section("01 | Chassis")
    for x in (-1.00,1.67):
        ends=[(x+u,.91*s,z) for u,z in [(-.36,2.1),(-.285,2.225),(.285,2.225),(.36,2.1)]]
        for a,b in zip(ends,ends[1:]):
            rod("Grab handle",a,b,.031,alloy)
        for u in (-.36,.36):
            drum("Foot",(x+u,.91*s,2.11),.069,.04,iron)

def hatch(nose):
    section("02 | Nose")
    rise = 0 if nose=="sloped" else .142
    box("Inspection hatch",(-2.184,0,1.905+rise),(.777,1.27,.05),cream,.025,(0,-.367+rise*2,0))
    for s in (-1,1):
        box("Latch",(-2.39,s*.47,1.861+rise),(.2,.115,.068),iron,.02,(0,-.367+rise*2,0))

def lights():
    section("02 | Nose")
    for s in (-1,1):
        box("Light bezel",(-2.915,s*.61,1.405),(.076,.46,.144),dark)
        box("Light bar",(-2.96,s*.61,1.41),(.044,.335,.07),lamp)

def tow():
    section("02 | Nose")
    for s in (-1,1):
        box("Tow mount",(-2.918,s*.484,1.187),(.21,.099,.211),iron)
        for dy in (-.093,.093):
            rod("Tow shackle",(-3.021,s*.484+dy,1.185),(-3.021,s*.484+dy,1.036),.027,orange)
        rod("Tow shackle",(-3.021,s*.484-.093,1.036),(-3.021,s*.484+.093,1.036),.027,orange)

def winch():
    section("02 | Nose")
    box("Winch mount",(-2.94,0,1.302),(.21,.78,.34),dark)
    drum("Winch barrel",(-3.04,0,1.30),.102,.611,iron,'Y')
    for n in range(23):
        drum("Cable winding",(-3.04,(n-11)*.024,1.3),.115,.022,alloy,'Y',24,.005)
    for y in (-.318,.318):
        drum("Drum flange",(-3.04,y,1.30),.151,.057,iron,'Y')

def wheel(x, smooth=False):
    section("03 | Running gear")
    for s in (-1,1):
        y = 1.31*s
        z = .68
        drum("Tire", (x,y,z),.68 if smooth else .625,.495,tire,'Y',64,.048)

def treads(x):
    section("03 | Running gear")
    for s in (-1,1):
        y = 1.31*s
        z = .68
        for side in (-1,1):
            for i in range(24):
                a=2*pi*(i+side*.136)/24
                block = box("Chevron",(x+.624*math.sin(a),y+side*.127,z+.624*math.cos(a)),
                            (.136,.26,.11),tread,.022)
                block.rotation_euler=(Matrix.Rotation(a,3,'Y') @ Matrix.Rotation(.31*side,3,'Z')).to_euler()

def rims(x):
    section("03 | Running gear")
    for s in (-1,1):
        y = 1.31*s
        z = .68
        for radius,depth,offset,mat in [(.52,.052,.233,tire),(.411,.067,.265,alloy),
                                         (.356,.04,.297,iron),(.183,.069,.312,alloy),
                                         (.129,.077,.328,iron),(.095,.044,.374,alloy)]:
            drum("Rim",(x,y+s*offset,z),radius,depth,mat,'Y',48)
        for i in range(8):
            a=pi*i/4
            box("Spoke",(x+.25*math.sin(a),y+s*.319,z+.25*math.cos(a)),
                (.105,.066,.245),alloy,.018,(0,a,0))
            drum("Hex bolt",(x+.147*math.sin(a),y+s*.36,z+.147*math.cos(a)),.019,.028,dark,'Y',6)
        rod("Half shaft",(x,.78*s,z),(x,1.15*s,z),.132,iron)

def links(s, positions):
    section("03 | Running gear")
    for left, right in zip(positions,positions[1:]):
        x = (left+right)/2
        half = (right-left)/2
        drum("Pivot",(x,s*1.156,1.175),.213,.22,iron,'Y')
        drum("Orange insert",(x,s*1.29,1.175),.137,.09,orange,'Y')
        for d in (-1,1):
            rod("Link",(x,s*1.14,1.175),(x+d*half,s*1.14,.68),.107,iron)
            rod("Upper rail",(x,s*1.234,1.175),(x+d*half*.92,s*1.234,.73),.046,alloy)
            rod("Damper",(x+d*.39,1.007*s,1.35),(x+d*.77,1.16*s,.84),.057,alloy)
            rod("Damper sleeve",(x+d*.39,1.007*s,1.35),(x+d*.58,1.08*s,1.09),.083,iron)

def mast():
    section("04 | Optics")
    for z,r,h,mat in [(2.12,.286,.094,iron),(2.208,.201,.097,alloy),
                      (2.43,.145,.392,alloy),(2.54,.161,.071,iron),(2.726,.12,.349,alloy),
                      (2.88,.141,.064,iron),(2.958,.166,.13,alloy)]:
        drum("Mast",(-1.217,0,z),r,h,mat)

def head():
    section("04 | Optics")
    box("Twin optical pod",(-1.214,0,3.206),(.623,1.304,.497),orange,.107)
    box("Optical recess",(-1.532,0,3.205),(.058,1.144,.37),iron,.026)

def lenses(count):
    section("04 | Optics")
    for s in ((-1,1) if count==2 else (0,)):
        for dx,r,depth,mat in ((-.35,.173,.082,dark),(-.398,.143,.041,iron),(-.423,.115,.039,dark),(-.445,.092,.039,glass)):
            drum("Lens" if mat==glass else "Lens ring",(-1.214+dx,s*.321,3.205),r,depth,mat,'X',48)

def optics_vents():
    section("04 | Optics")
    for s in (-1,1):
        for i in range(4):
            box("Optics vent",(-1.20,.653*s,3.104+i*.064),(.29,.019,.032),dark,.005)

def case():
    section("05 | Cargo")
    box("Case rail",(1.216,0,2.145),(1.94,1.365,.104),iron)
    box("Hard case",(1.216,0,2.411),(1.85,1.306,.488),orange,.10)
    box("Case seal",(1.216,0,2.514),(1.853,1.314,.047),dark,.018)
    box("Case lid",(1.216,0,2.59),(1.873,1.326,.165),orange,.065)

def belts():
    section("05 | Cargo")
    for x in (.59,1.84):
        box("Tie strap",(x,0,2.683),(.12,1.334,.045),iron)
        for s in (-1,1):
            box("Belt",(x,s*.673,2.444),(.12,.067,.492),iron)
            box("Buckle",(x,s*.712,2.476),(.163,.045,.147),alloy)
            box("Buckle inlay",(x,s*.74,2.476),(.084,.028,.073),dark)

def ribs():
    section("05 | Cargo")
    for x in (.833,1.078,1.323,1.568):
        box("Stiffener",(x,0,2.681),(.111,1.13,.046),orange,.019)
    for i in range(4):
        box("Case grille",(.287,-.245,2.357+i*.045),(.041,.42,.023),iron)

def antenna():
    section("05 | Cargo")
    drum("Antenna collar",(2.228,-.675,2.16),.082,.148,alloy)
    drum("Whip",(2.228,-.675,2.674),.014,.97,iron)

def cooling():
    section("05 | Cargo")
    for i in range(9):
        box("Cooling slot",(-.382+.055*i,0,2.108),(.031,.78,.024),iron,.006)

def studio():
    section("06 | Studio")
    box("Ground",(0,0,-.072),(200,200,.129),ground,0)
    aim = Vector((0,0,1.49))
    cam_data = bpy.data.cameras.new("Review")
    cam = bpy.data.objects.new("Review",cam_data)
    group.objects.link(cam)
    cam.location = (-9.81,-12.62,5.82)
    cam.rotation_euler = (aim-cam.location).to_track_quat('-Z','Y').to_euler()
    cam_data.lens = 77
    scene.camera = cam
    for pos,power,size,color in [((-3,-5,8),910,5,(1,.93,.87)),((4,3,6),1200,4,(1,.83,.68)),
                                 ((-6,3,4),540,4,(.87,.93,1)),((1,-5,2),200,5,(.8,.88,1))]:
        light=bpy.data.lights.new("Softbox",type="AREA")
        light.energy=power
        light.shape='DISK'
        light.size=size
        light.color=color
        obj=bpy.data.objects.new("Softbox",light)
        group.objects.link(obj)
        obj.location=pos
        obj.rotation_euler=(aim-Vector(pos)).to_track_quat('-Z','Y').to_euler()
    world=bpy.data.worlds.new("Warm grey")
    world.use_nodes=True
    world.node_tree.nodes["Background"].inputs[0].default_value=(.42,.43,.44,1)
    scene.world=world
    scene.render.engine='CYCLES'
    scene.cycles.samples=10
    scene.cycles.max_bounces=3
    scene.cycles.use_denoising=True
    scene.render.resolution_x=1200
    scene.render.resolution_y=800
    scene.render.resolution_percentage=100
    scene.render.image_settings.file_format="PNG"
    scene.render.filepath="//candidate.png"
    for obj in group.objects:
        obj.hide_set(True)

def operations(options):
    """Each item is an independently addressable operation. Nothing is created by enumeration."""
    n = options["axles"]
    positions = tuple(-1.986+i*3.972/(n-1) for i in range(n))
    yield "Frame",chassis
    yield "Shell",partial(armor,options["nose"])
    yield "Port hatches",partial(doors,-1)
    yield "Starboard",partial(doors,1)
    yield "Side vents",vents
    yield "Port rails",partial(handles,-1)
    yield "Rear rails",partial(handles,1)
    yield "Hood",partial(hatch,options["nose"])
    yield "Headlights",lights
    yield "Tow eyes",tow
    if options["winch"]:
        yield "Winch",winch
    for s in (-1,1):
        yield ("Left links" if s<0 else "Right links"),partial(links,s,positions)
    for i,x in enumerate(positions,1):
        yield f"Tires {i}",partial(wheel,x,options["treads"]=="smooth")
        if options["treads"]=="chevron":
            yield f"Tread {i}",partial(treads,x)
        yield f"Hubs {i}",partial(rims,x)
    yield "Mast",mast
    yield "Camera",head
    yield "Lenses",partial(lenses,options["lenses"])
    yield "Optics grille",optics_vents
    if options["cargo"]:
        yield "Cargo box",case
        yield "Straps",belts
        yield "Box ribs",ribs
    if options["antenna"]:
        yield "Antenna",antenna
    yield "Cooling",cooling
    yield "Studio rig",studio


def compose():
    cam=scene.camera
    aim=Vector((0,0,1.49))
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type=="VIEW_3D":
                space=area.spaces.active
                space.region_3d.view_rotation=cam.rotation_euler.to_quaternion()
                space.region_3d.view_location=aim
                space.region_3d.view_distance=9
                space.overlay.show_overlays=False
                space.shading.color_type="MATERIAL"


if __name__ == "__main__":
    output=Path(sys.argv[-1])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    initialize(output/"rover.png", DEFAULT)
    for _,create in operations(DEFAULT):
        create()
    compose()
    bpy.ops.wm.save_as_mainfile(filepath=str(output/"candidate.blend"),compress=True)

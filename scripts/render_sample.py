"""Render the original ImagesToSTL sample with Blender in background mode."""
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

output = Path(sys.argv[sys.argv.index("--") + 1])
output.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=5)
marker = bpy.context.object
marker.name = "Ceramic marker"
for vertex in marker.data.vertices:
    x, y, z = vertex.co
    ridge = 0.15 * math.sin(4 * x + 2 * z) * math.cos(5 * y)
    vertex.co = (
        1.04 * x * (1 + ridge) + 0.18 * z * z,
        0.78 * y * (1 + ridge),
        max(-0.60, (0.86 + 0.20 * x) * z + 0.07 * y),
    )
for polygon in marker.data.polygons:
    polygon.use_smooth = True

material = bpy.data.materials.new("Speckled ceramic")
material.use_nodes = True
nodes = material.node_tree.nodes
links = material.node_tree.links
shader = nodes.get("Principled BSDF")
shader.inputs["Roughness"].default_value = 0.88
noise = nodes.new("ShaderNodeTexNoise")
noise.inputs["Scale"].default_value = 8
noise.inputs["Detail"].default_value = 5
ramp = nodes.new("ShaderNodeValToRGB")
ramp.color_ramp.elements.remove(ramp.color_ramp.elements[1])
for i, (at, color) in enumerate((
    (0.25, (0.017, 0.042, 0.08, 1)),
    (0.43, (0.028, 0.28, 0.29, 1)),
    (0.55, (0.80, 0.50, 0.12, 1)),
    (0.64, (0.89, 0.77, 0.47, 1)),
    (0.76, (0.18, 0.04, 0.018, 1)),
)):
    entry = ramp.color_ramp.elements[0] if i == 0 else ramp.color_ramp.elements.new(at)
    entry.position, entry.color = at, color
links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
links.new(ramp.outputs["Color"], shader.inputs["Base Color"])
marker.data.materials.append(material)

def point_at(obj, target):
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()

for name, location, energy, size in (
    ("Key", (2, -4, 4), 330, 5), ("Fill", (-3, 1, 3), 280, 4), ("Rim", (2, 3, 2), 210, 4)
):
    light = bpy.data.lights.new(name, "AREA")
    light.energy, light.shape, light.size = energy, "DISK", size
    obj = bpy.data.objects.new(name, light)
    scene.collection.objects.link(obj)
    obj.location = location
    point_at(obj, (0, 0, 0))

scene.world = bpy.data.worlds.new("Neutral")
scene.world.use_nodes = True
scene.world.node_tree.nodes.get("Background").inputs["Color"].default_value = (0.19, 0.19, 0.19, 1)
scene.world.node_tree.nodes.get("Background").inputs["Strength"].default_value = 0.7
camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
scene.collection.objects.link(camera)
camera.data.lens = 47
scene.camera = camera
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 8
scene.cycles.use_denoising = True
scene.render.resolution_x = scene.render.resolution_y = 768
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "JPEG"
scene.render.image_settings.quality = 89

index = 0
for elevation, count in ((-0.19, 12), (0.28, 12), (0.71, 8)):
    for step in range(count):
        angle = 2 * math.pi * (step + elevation) / count
        radius = 3.65
        camera.location = (radius * math.cos(elevation) * math.cos(angle),
                           radius * math.cos(elevation) * math.sin(angle),
                           radius * math.sin(elevation))
        point_at(camera, (0, 0, 0.02))
        scene.render.filepath = str((output / f"view-{index:02d}.jpg").resolve())
        bpy.ops.render.render(write_still=True)
        index += 1

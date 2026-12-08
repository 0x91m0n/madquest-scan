"""Build a Blender project from an exported scan without rendering a frame."""

import sys

import bpy
from mathutils import Vector


source, destination = sys.argv[sys.argv.index("--") + 1:]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=source)
meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
if not meshes:
    raise RuntimeError("В файле нет геометрии")

seen_images = set()
vertices = []
for mesh in meshes:
    mesh.name = "Скан комнаты"
    mesh.select_set(False)
    vertices.extend(mesh.matrix_world @ Vector(corner) for corner in mesh.bound_box)
    for material in mesh.data.materials:
        if material is None or material.node_tree is None:
            continue
        image_nodes = [node for node in material.node_tree.nodes if node.type == "TEX_IMAGE" and node.image]
        if not image_nodes:
            continue
        texture = image_nodes[0]
        material.node_tree.nodes.active = texture
        texture.select = True
        seen_images.add(texture.image.name)

if not seen_images:
    raise RuntimeError("В файле нет подключённой текстуры")
bpy.ops.file.pack_all()
assert all(bpy.data.images[name].packed_file for name in seen_images)

lower = Vector([min(point[i] for point in vertices) for i in range(3)])
upper = Vector([max(point[i] for point in vertices) for i in range(3)])
for screen in bpy.data.screens:
    for area in screen.areas:
        if area.type == "VIEW_3D":
            space = area.spaces.active
            space.shading.type = "SOLID"
            space.shading.color_type = "TEXTURE"
            space.shading.light = "FLAT"
            space.overlay.show_overlays = False
            space.region_3d.view_location = (lower + upper) * .5
            space.region_3d.view_distance = max((upper - lower).length * .85, .5)

bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=destination)
print(f"Текстура упакована в проект Blender · {len(bpy.data.images)}")

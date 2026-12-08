"""Clean a reconstructed surface against the dense stereo cloud on the CPU."""

import numpy as np
from scipy.spatial import cKDTree
import trimesh


def clean_surface(candidate, cloud, output):
    samples = trimesh.load(cloud, process=False).vertices
    mesh = trimesh.load_mesh(candidate, process=False)
    if not len(mesh.faces) or not len(samples):
        raise ValueError("Для построения сетки недостаточно точек")

    tree = cKDTree(samples)
    spacing = tree.query(samples[::max(1, len(samples) // 5000)], k=2, workers=4)[0][:, 1]
    radius = float(np.clip(np.median(spacing) * 5, .020, .055))
    vertices = tree.query(mesh.vertices, workers=4)[0]
    centers = tree.query(mesh.triangles_center, workers=4)[0]
    # Check face interiors as well as corners to reject sheets spanning unobserved holes.
    supported = (vertices[mesh.faces].max(axis=1) <= radius) & (centers <= radius)
    mesh.update_faces(supported & mesh.nondegenerate_faces() & mesh.unique_faces())
    mesh.remove_unreferenced_vertices()
    components = trimesh.graph.connected_components(
        mesh.face_adjacency, nodes=np.arange(len(mesh.faces)), min_len=24, engine="scipy")
    if not len(components):
        raise ValueError("В этой части скана мало подтверждённых поверхностей")
    mesh.update_faces(np.concatenate(components))
    mesh.remove_unreferenced_vertices()
    print(f"Поверхности подтверждены стереоданными · {len(mesh.faces):,} треугольников", flush=True)
    mesh.export(output)

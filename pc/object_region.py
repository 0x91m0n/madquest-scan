"""Transfer the Quest target into COLMAP coordinates and crop object exports."""

import numpy as np
from plyfile import PlyData, PlyElement
from scipy.spatial.transform import Rotation


def image_poses(path):
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            if not line.strip() or line.startswith("#"):
                continue
            fields = line.split(maxsplit=9)
            if len(fields) != 10:
                raise ValueError("Неполные позы COLMAP")
            _, qw, qx, qy, qz, tx, ty, tz, _, name = fields
            rotation = Rotation.from_quat([float(qx), float(qy), float(qz), float(qw)])
            yield name.strip().replace("\\", "/"), rotation.inv(), np.array([tx, ty, tz], dtype=float)
            next(lines, None)  # COLMAP writes one observation line per registered image, even when empty.


def align_target(target, capture_poses, poses_path):
    center = np.asarray(target["center"], dtype=float)
    radius = float(target["radius"])
    if center.shape != (3,) or not np.isfinite(center).all() or not .1 <= radius <= 3:
        raise ValueError("Зона объекта в скане повреждена")
    # Both the Quest pose and the point are reflected into right/down/forward coordinates.
    center = center * [1, -1, 1]
    estimates, vertical = [], []
    for name, camera_to_model, translation in image_poses(poses_path):
        headset = capture_poses.get(name)
        if not headset:
            continue
        tracker_position = np.asarray(headset["position"], dtype=float) * [1, -1, 1]
        tracker_rotation = Rotation.from_quat(np.asarray(headset["rotation_xyzw"], dtype=float) * [-1, 1, -1, 1])
        tracker_to_camera = tracker_rotation.inv()
        estimates.append(camera_to_model.apply(tracker_to_camera.apply(center - tracker_position) - translation))
        vertical.append(camera_to_model.apply(tracker_to_camera.apply([0, -1, 0])))
    if len(estimates) < 6:
        raise ValueError("Недостаточно кадров с трекингом, чтобы найти зону объекта")
    estimates = np.asarray(estimates)
    offsets = np.linalg.norm(estimates - np.median(estimates, axis=0), axis=1)
    close = offsets <= max(.075, radius * .22)
    if close.sum() < max(6, len(estimates) * .6):
        raise ValueError("Трекинг сместился во время скана. Центр объекта в модели определить не удалось.")
    up = np.mean(np.asarray(vertical)[close], axis=0)
    norm = np.linalg.norm(up)
    if not np.isfinite(estimates).all() or norm < .8:
        raise ValueError("Не удалось совместить координаты зоны объекта")
    aligned = np.median(estimates[close], axis=0)
    return {"center": aligned.tolist(), "up": (up / norm).tolist(), "radius": radius}


def floor_height(positions, vertices, region):
    if any(key not in vertices.dtype.names for key in ("nx", "ny", "nz")):
        return None
    up = np.asarray(region["up"])
    height = positions @ up
    radial = np.linalg.norm(positions - height[:, None] * up, axis=1)
    radius = region["radius"]
    normals = np.column_stack([vertices[key] for key in ("nx", "ny", "nz")])
    samples = ((radial > radius * .82) & (radial < radius * 1.65) &
               (height < -radius * .35) & (height > -radius * 1.12) & (abs(normals @ up) > .9))
    if samples.sum() < 140:
        return None
    levels, counts = np.unique(np.round(height[samples] / .025), return_counts=True)
    best = levels[np.argmax(counts)] * .025
    support = np.flatnonzero(samples & (abs(height - best) < .024))
    if len(support) < max(90, samples.sum() * .24):
        return None
    # Wide support beyond the target keeps the removal from picking a plane on the object.
    horizontal = positions[support] - height[support, None] * up
    span = np.linalg.svd(horizontal - horizontal.mean(axis=0), full_matrices=False, compute_uv=False)
    if span[1] / np.sqrt(len(support)) < radius * .15:
        return None
    return float(np.median(height[support]))


def crop_ply(source, destination, region, *, detect_floor=False, recenter=False):
    ply = PlyData.read(source)
    if [part.name for part in ply.elements] != ["vertex"]:
        raise ValueError("Ожидается PLY с точками")
    vertices = ply["vertex"].data
    center = np.asarray(region["center"])
    positions = np.column_stack([vertices[name] for name in ("x", "y", "z")]) - center
    inside = (positions ** 2).sum(axis=1) <= region["radius"] ** 2
    floor = floor_height(positions, vertices, region) if detect_floor else region.get("floor")
    if floor is not None:
        above = positions @ np.asarray(region["up"]) > floor + .018
        if np.count_nonzero(inside & above) >= max(24, np.count_nonzero(inside) * .15):
            inside &= above
            region["floor"] = floor
    clipped = vertices[inside]
    if len(clipped) < 24:
        raise ValueError("В зоне объекта слишком мало точек. Проверь дальность и размер зоны.")
    if recenter:
        for axis, key in enumerate(("x", "y", "z")):
            clipped[key] -= center[axis]
    partial = destination.with_suffix(".partial")
    PlyData([PlyElement.describe(clipped, "vertex", comments=ply["vertex"].comments)],
            text=ply.text, byte_order=ply.byte_order, comments=ply.comments, obj_info=ply.obj_info).write(partial)
    partial.replace(destination)
    return len(clipped)

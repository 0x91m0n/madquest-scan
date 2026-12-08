"""Import a MadQuest Scan stereo session and reconstruct it locally with COLMAP."""

import argparse
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid


APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
ROOT = next((path for path in (APP_DIR, *APP_DIR.parents) if (path / ".tools").is_dir()), APP_DIR)
PACKAGE = "dev.madquest.scan"
REMOTE = f"/sdcard/Android/data/{PACKAGE}/files/scans"
EYES = ("left", "right")
SESSION_NAME = re.compile(r"\d{8}-\d{6}-[0-9a-f]{8}")


def load_json(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def find_adb(override=None):
    sdk = Path(os.environ.get("ANDROID_HOME", Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Sdk"))
    executable = "adb.exe" if os.name == "nt" else "adb"
    found = override or shutil.which(executable) or sdk / "platform-tools" / executable
    if not Path(found).is_file():
        raise ValueError(f"ADB не найден: {found}")
    return Path(found).resolve()


def run_adb(adb, *args, **kwargs):
    if os.name == "nt":
        kwargs.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
    if not kwargs.get("capture_output") and sys.stdout is not None and sys.stdout is not sys.__stdout__:
        kwargs.setdefault("stdout", sys.stdout)
        kwargs.setdefault("stderr", subprocess.STDOUT)
    return subprocess.run([str(adb), "-d", *map(str, args)], check=True, **kwargs)


def remote_sessions(adb, timeout=None):
    result = run_adb(adb, "shell", f"if [ -d {REMOTE} ]; then ls -1 {REMOTE}; fi",
                     capture_output=True, text=True, timeout=timeout)
    return sorted(item for item in result.stdout.splitlines() if SESSION_NAME.fullmatch(item))


def pull_scan(adb, destination, name):
    if name is None:
        sessions = remote_sessions(adb)
        if not sessions:
            raise ValueError("На Quest пока нет сканов во внутреннем хранилище")
        name = sessions[-1]
    if not SESSION_NAME.fullmatch(name):
        raise ValueError("Укажи идентификатор скана из команды list")
    destination.mkdir(parents=True, exist_ok=True)
    final = destination / name
    if final.exists():
        raise ValueError(f"Скан уже есть в {final}")
    partial = destination / f".{name}-{uuid.uuid4().hex[:8]}.partial"
    run_adb(adb, "pull", f"{REMOTE}/{name}", partial)
    meta, pairs, _, _ = read_scan(partial)
    if meta["id"] != name or not pairs:
        raise ValueError(f"В копии нет сохранённых стереопар: {partial}")
    partial.rename(final)
    print(final)


def complete_jpeg(path):
    if not path.is_file() or path.stat().st_size < 4:
        return False
    with path.open("rb") as stream:
        return stream.read(2) == b"\xff\xd8" and stream.seek(-2, os.SEEK_END) > 0 and stream.read(2) == b"\xff\xd9"


def read_scan(directory):
    meta = load_json(directory / "scan.json")
    if meta["version"] != 1 or meta["position_unit"] != "m":
        raise ValueError("Неподдерживаемый формат скана")
    pairs, dropped = [], 0
    for pair in sorted((directory / "pairs").iterdir()):
        if not pair.is_dir() or not pair.name.isascii() or not pair.name.isdecimal():
            continue
        try:
            frame = load_json(pair / "pair.json")
            if not (0 <= frame["skew_ns"] <= 15_000_000):
                raise ValueError("Несинхронная пара")
            if not all(eye in frame and complete_jpeg(pair / f"{eye}.jpg") for eye in EYES):
                raise ValueError("Неполная пара")
            pairs.append((pair, frame))
        except (OSError, ValueError, KeyError, TypeError):
            dropped += 1
    marker = directory / "complete.json"
    finished = False
    if marker.is_file():
        try:
            finished = load_json(marker)["pairs"] == len(pairs)
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return meta, pairs, dropped, finished


def summarize_scan(directory):
    meta, pairs, dropped, finished = read_scan(directory)
    print(f"{meta['id']}: {len(pairs)} пар, {dropped} пропущено")
    posed = sum(all(frame[eye].get("world_from_camera") for eye in EYES) for _, frame in pairs)
    print(f"С позами: {posed}/{len(pairs)}. Завершён: {'да' if finished else 'нет'}")
    if pairs:
        print(f"Максимальный разрыв в паре: {max(frame['skew_ns'] for _, frame in pairs) / 1e6:.2f} мс")


def multiply_quaternion(a, b):
    w, x, y, z = a
    v, i, j, k = b
    return (w*v - x*i - y*j - z*k, w*i + x*v + y*k - z*j,
            w*j - x*k + y*v + z*i, w*k + x*j - y*i + z*v)


def conjugate(q):
    w, x, y, z = q
    return w, -x, -y, -z


def camera_pose(camera):
    pose = camera["head_from_camera"]
    x, y, z = pose["position"]
    qx, qy, qz, qw = pose["rotation_xyzw"]
    length = math.hypot(qw, qx, qy, qz)
    # Convert the Spatial SDK (right/up/forward) basis to COLMAP (right/down/forward).
    return (x, -y, z), tuple(value / length for value in (qw, -qx, qy, -qz))


def camera_parameters(camera):
    fx, fy, cx, cy, skew = camera["intrinsics"]
    left, top, right, bottom = camera["sensor_rect"]
    if camera["width"] != right - left or camera["height"] != bottom - top:
        raise ValueError("Размер JPEG должен совпадать с областью калибровки")
    if not all(map(math.isfinite, (fx, fy, cx, cy, skew))) or min(fx, fy) <= 0 or abs(skew) > 0.01:
        raise ValueError("Некорректная калибровка камеры")
    params = [fx, fy, cx, cy]
    distortion = camera["distortion"]
    if camera["distortion_off"] and distortion and any(distortion):
        k1, k2, k3, p1, p2 = distortion
        return "FULL_OPENCV", params + [k1, k2, p1, p2, k3, 0, 0, 0]
    return "PINHOLE", params


def rig_config(meta):
    cameras = {camera["eye"]: camera for camera in meta["cameras"]}
    left_position, left_rotation = camera_pose(cameras["left"])
    right_position, right_rotation = camera_pose(cameras["right"])
    right_from_head = conjugate(right_rotation)
    offset = tuple(left - right for left, right in zip(left_position, right_position, strict=True))
    if not .03 < math.hypot(*offset) < .15:
        raise ValueError("Межкамерное расстояние выходит за ожидаемый диапазон")
    right_from_left = multiply_quaternion(right_from_head, left_rotation)
    translation = multiply_quaternion(
        multiply_quaternion(right_from_head, (0, *offset)), right_rotation
    )[1:]
    sensors = []
    for eye in EYES:
        model, parameters = camera_parameters(cameras[eye])
        sensors.append({"image_prefix": f"{eye}/", "camera_model_name": model, "camera_params": parameters})
    sensors[0]["ref_sensor"] = True
    sensors[1].update(cam_from_rig_rotation=right_from_left, cam_from_rig_translation=translation)
    return [{"cameras": sensors}]


def colmap_path(override):
    installed = ROOT / ".tools" / "colmap-4.2.1" / "bin" / "colmap.exe"
    path = override or (installed if installed.is_file() else shutil.which("colmap"))
    if not path or not Path(path).is_file():
        raise ValueError("Укажи путь к COLMAP 4.2.1 CUDA через --colmap")
    return Path(path).resolve()


def cudss_mapper_path():
    path = ROOT / ".tools" / "colmap-4.2.1-cudss" / "bin" / "colmap.exe"
    return path if path.is_file() else None


def run_process(args):
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    if sys.stdout is not None and sys.stdout is not sys.__stdout__:
        return subprocess.run(args, stdout=sys.stdout, stderr=subprocess.STDOUT, check=True, **kwargs)
    return subprocess.run(args, check=True, **kwargs)


def run_colmap(executable, command, **options):
    print(f"COLMAP · {command}", flush=True)
    cli = [str(executable), command]
    for key, value in options.items():
        cli.extend([f"--{key}", str(value)])
    run_process(cli)


def select_model(executable, models):
    candidates = []
    # Read the registered image count for every connected component before choosing one.
    for directory in sorted(models.iterdir()):
        if not (directory / "images.bin").is_file():
            continue
        result = subprocess.run([str(executable), "model_analyzer", "--path", str(directory)],
                                check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        match = re.search(r"Registered images:\s*(\d+)", result.stdout)
        if match:
            candidates.append((int(match[1]), directory))
    if not candidates or max(count for count, _ in candidates) < 6:
        raise ValueError("Не удалось совместить достаточно кадров. Проверь перекрытие и резкость.")
    count, best = max(candidates)
    return best, count


def export_glb(mesh, output, surface_mesh=None, object_region=None):
    local_packages = ROOT / ".tools" / "python"
    try:
        import trimesh
    except ImportError:
        sys.path.append(str(local_packages))
        import trimesh
    scene = trimesh.load_scene(mesh, process=False)
    if not any(getattr(geometry.visual, "kind", None) == "texture" for geometry in scene.geometry.values()):
        raise ValueError("В текстурированной модели не найден атлас")
    if surface_mesh is not None:
        from scipy.spatial import cKDTree
        source = trimesh.load_mesh(surface_mesh, process=False)
        positions = cKDTree(source.vertices)
        for geometry in scene.geometry.values():
            geometry.vertex_normals = source.vertex_normals[positions.query(geometry.vertices, workers=4)[1]]
    if object_region is not None:
        import numpy as np
        transform = trimesh.geometry.align_vectors(object_region["up"], [0, 1, 0])
        transform[:3, 3] = -transform[:3, :3] @ np.asarray(object_region["center"])
        scene.apply_transform(transform)
    output.parent.mkdir(parents=True, exist_ok=True)
    binary = trimesh.exchange.gltf.export_glb(scene, include_normals=True)
    with output.open("xb") as stream:
        stream.write(binary)
    print(output, flush=True)


def ply_element_count(path, element):
    with path.open("rb") as stream:
        for line in stream:
            if line.strip() == b"end_header":
                break
            fields = line.split()
            if len(fields) == 3 and fields[:2] == [b"element", element]:
                return int(fields[2])
    return 0


def select_alignment_pairs(pairs, limit):
    if limit is None or len(pairs) <= limit:
        return pairs
    last = len(pairs) - 1
    return [pairs[round(index * last / (limit - 1))] for index in range(limit)]


def map_cameras(executable, gpu_mapper, database, images, output):
    options = {"Mapper.ba_refine_sensor_from_rig": 0, "Mapper.ba_refine_focal_length": 0,
               "Mapper.ba_refine_extra_params": 0}
    if gpu_mapper is not None:
        gpu_output = output / "sparse-gpu"
        gpu_output.mkdir()
        try:
            print("Совмещение · запрашиваю CUDA/cuDSS для уточнения камер", flush=True)
            run_colmap(gpu_mapper, "mapper", database_path=database, image_path=images,
                       output_path=gpu_output, **options, **{"Mapper.ba_use_gpu": 1})
            return select_model(executable, gpu_output)
        except (subprocess.CalledProcessError, ValueError, OSError) as error:
            print(f"Совмещение · CUDA/cuDSS прервалось. Повторяю уточнение на CPU. {error}", flush=True)

    sparse = output / "sparse"
    sparse.mkdir()
    run_colmap(executable, "mapper", database_path=database, image_path=images, output_path=sparse, **options)
    return select_model(executable, sparse)


def reconstruct(scan, output, executable, sparse_only, exhaustive, max_size, *,
                pair_limit=None, max_features=8192, gpu_mapper=None):
    meta, pairs, dropped, finished = read_scan(scan)
    total_pairs = len(pairs)
    if total_pairs < 6:
        raise ValueError("Для реконструкции нужно хотя бы шесть сохранённых пар с разных позиций")
    if not finished:
        print("Скан открыт или передан частично. Использую только целые пары.", flush=True)
    pairs = select_alignment_pairs(pairs, pair_limit)
    print(f"Совмещение · {len(pairs)} из {total_pairs} стереопар", flush=True)
    config = rig_config(meta)
    if output.exists() and any(output.iterdir()):
        raise ValueError("Папка реконструкции должна быть пустой. Выбери новую папку для следующего запуска.")
    output.mkdir(parents=True, exist_ok=True)
    images = output / "images"
    for eye in EYES:
        folder = images / eye
        folder.mkdir(parents=True)
        for pair, _ in pairs:
            source = pair / f"{eye}.jpg"
            target = folder / f"{pair.name}.jpg"
            try:
                os.link(source, target)
            except OSError:
                shutil.copyfile(source, target)

    database = output / "database.db"
    rig = output / "rig.json"
    write_json(rig, config)
    run_colmap(executable, "feature_extractor", database_path=database, image_path=images,
               **{"ImageReader.single_camera_per_folder": 1, "SiftExtraction.max_num_features": max_features})
    run_colmap(executable, "rig_configurator", database_path=database, rig_config_path=rig)
    matching = {"FeatureMatching.guided_matching": 1}
    if not exhaustive:
        matching["SequentialMatching.overlap"] = 16
    run_colmap(executable, "exhaustive_matcher" if exhaustive else "sequential_matcher",
               database_path=database, **matching)
    model, registered = map_cameras(executable, gpu_mapper, database, images, output)
    print(f"Совмещено {registered}/{len(pairs) * 2} кадров", flush=True)
    if meta.get("mode") == "object":
        from object_region import align_target
        poses = {f"{eye}/{directory.name}.jpg": frame[eye].get("world_from_camera")
                 for directory, frame in pairs for eye in EYES}
        with tempfile.TemporaryDirectory(prefix="madquest-target-") as temp:
            run_colmap(executable, "model_converter", input_path=model, output_path=temp, output_type="TXT")
            region = align_target(meta["object_target"], poses, Path(temp) / "images.txt")
        write_json(output / "object-region.json", region)
    write_json(output / "report.json", dict(session=meta["id"], pairs=total_pairs, used_pairs=len(pairs), dropped=dropped,
                                             registered_images=registered, sparse_model=str(model.relative_to(output)),
                                             mode=meta.get("mode", "room")))
    if sparse_only:
        return
    build_mesh(output, model, executable, max_size)


def build_mesh(output, model, executable, max_size, *, destination=None, profile=None):
    destination = destination or output
    dense = destination / "dense"
    cloud = dense / "fused.ply"
    region_file = output / "object-region.json"
    if region_file.is_file() and destination != output:
        destination.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(region_file, destination / region_file.name)
    geometric = profile.mesh_geometric if profile else True
    undistort = {"num_patch_match_src_images": profile.mesh_sources} if profile else {}
    if not (dense / "sparse" / "images.bin").is_file():
        run_colmap(executable, "image_undistorter", image_path=output / "images", input_path=model, output_path=dense,
                   max_image_size=max_size, **undistort)
    options = {"PatchMatchStereo.geom_consistency": int(geometric), "PatchMatchStereo.max_image_size": max_size}
    if profile:
        options.update({"PatchMatchStereo.num_iterations": profile.mesh_iterations,
                        "PatchMatchStereo.window_step": profile.mesh_window_step,
                        "PatchMatchStereo.filter": 1})
    run_colmap(executable, "patch_match_stereo", workspace_path=dense,
               **options)
    run_colmap(executable, "stereo_fusion", workspace_path=dense,
               input_type="geometric" if geometric else "photometric", output_path=cloud,
               **{"StereoFusion.num_threads": geometry_threads(), "StereoFusion.cache_size": 8})
    if not ply_element_count(cloud, b"vertex"):
        raise ValueError("Глубину не удалось подтвердить по нескольким ракурсам")
    rebuild_surface(dense, destination, executable)


def geometry_threads():
    return min(14, os.cpu_count() or 8)


def rebuild_surface(dense, output, executable):
    try:
        from surface import clean_surface
    except ImportError:
        sys.path.append(str(ROOT / ".tools" / "python"))
        from surface import clean_surface
    cloud = dense / "fused.ply"
    if not cloud.is_file() or not ply_element_count(cloud, b"vertex"):
        raise ValueError("Не найдено облако точек уже рассчитанного скана")
    output.mkdir(parents=True, exist_ok=True)
    mesh = output / "mesh.ply"
    candidate = output / "surface.ply"
    region_file = dense.parent / "object-region.json"
    region = load_json(region_file) if region_file.is_file() else None
    if region is not None:
        from object_region import crop_ply
        clipped = output / "object-cloud.ply"
        count = crop_ply(cloud, clipped, region, detect_floor=True)
        cloud = clipped
        write_json(output / "object-region.json", region)
        print(f"Зона объекта · {count:,} точек", flush=True)
    run_colmap(executable, "poisson_mesher", input_path=cloud, output_path=candidate,
               **{"PoissonMeshing.depth": 9, "PoissonMeshing.trim": 5, "PoissonMeshing.num_threads": geometry_threads()})
    if not candidate.is_file() or not ply_element_count(candidate, b"face"):
        run_colmap(executable, "delaunay_mesher", input_path=dense, output_path=candidate)
    print("Сетка · проверка поверхности по облаку точек", flush=True)
    clean_surface(candidate, cloud, mesh)
    run_colmap(executable, "mesh_texturer", workspace_path=dense, input_path=mesh, output_path=output / "textured",
               **{"MeshTextureMapping.num_threads": geometry_threads()})
    textured = output / "textured" / "mesh.ply"
    print(f"Текстурированная модель: {textured}", flush=True)
    name = "object.glb" if region is not None else "room.glb"
    export_glb(textured, output / name, surface_mesh=mesh, object_region=region)


def complete_splat(path):
    """A numbered Brush snapshot is usable once all vertex attributes have landed on disk."""
    try:
        with path.open("rb") as stream:
            if stream.readline(100).strip() != b"ply" or stream.readline(100).strip() != b"format binary_little_endian 1.0":
                return False
            count, stride, elements = 0, 0, 0
            widths = {b"float": 4, b"float32": 4, b"double": 8, b"uchar": 1, b"uint8": 1}
            for _ in range(256):
                parts = stream.readline(512).split()
                if parts == [b"end_header"]:
                    return elements == 1 and count > 0 and stride > 0 and path.stat().st_size == stream.tell() + count * stride
                if parts[:1] == [b"element"]:
                    if len(parts) != 3 or parts[1] != b"vertex":
                        return False
                    elements += 1
                    count = int(parts[2])
                if parts[:1] == [b"property"]:
                    if len(parts) != 3 or parts[1] not in widths:
                        return False
                    stride += widths[parts[1]]
    except (OSError, ValueError):
        return False
    return False


def train_splat(project, output, brush_override, colmap_override, steps, max_size,
                *, interval=None, splat_limit=1_500_000):
    built_in = ROOT / ".tools" / "brush-0.3.0" / "brush_app.exe"
    brush = brush_override or (built_in if built_in.is_file() else shutil.which("brush_app"))
    if not brush or not Path(brush).is_file():
        raise ValueError("Укажи путь к Brush 0.3.0 через --brush")
    if steps <= 0 or max_size < 320:
        raise ValueError("Укажи положительное число итераций и разрешение от 320")
    interval = interval or steps
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError("Папка экспорта splat должна быть пустой")
    model = project / load_json(project / "report.json")["sparse_model"]
    dense = project / "dense"
    if not (dense / "sparse" / "images.bin").is_file():
        run_colmap(colmap_path(colmap_override), "image_undistorter", image_path=project / "images",
                   input_path=model, output_path=dense, max_image_size=1728)
    cache = ROOT / ".tools" / "brush-runtime"
    cache.mkdir(parents=True, exist_ok=True)
    # Brush stores autotuning data at the working directory.
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    if sys.stdout is not None and sys.stdout is not sys.__stdout__:
        kwargs.update(stdout=sys.stdout, stderr=subprocess.STDOUT)
    region_file = project / "object-region.json"
    region = load_json(region_file) if region_file.is_file() else None
    command = [str(Path(brush).resolve()), str(dense), "--export-path", str(output),
               "--total-steps", str(steps), "--export-every", str(interval),
               "--max-resolution", str(max_size), "--max-splats", str(splat_limit)]
    if steps < 30_000:
        command.extend(["--growth-stop-iter", str(max(1, steps * 4 // 5))])
    reported = set()

    def publish_intermediate():
        for step in range(interval, steps, interval):
            candidate = output / f"export_{step}.ply"
            if step in reported or not complete_splat(candidate):
                continue
            reported.add(step)
            if region is not None:
                from object_region import crop_ply
                try:
                    crop_ply(candidate, output / f"object_{step}.ply", region, recenter=True)
                except ValueError as error:
                    print(f"Промежуточный экспорт объекта · {error}", flush=True)
                    continue
            print(f"Splat сохранён · {step}/{steps}", flush=True)

    print(f"Gaussian Splat · {steps:,} шагов · первый экспорт на шаге {interval:,}", flush=True)
    with subprocess.Popen(command, cwd=cache, **kwargs) as trainer:
        while True:
            try:
                status = trainer.wait(timeout=2)
                break
            except subprocess.TimeoutExpired:
                publish_intermediate()
    if status != 0:
        raise subprocess.CalledProcessError(status, command)
    publish_intermediate()
    result = output / f"export_{steps}.ply"
    if not complete_splat(result):
        raise ValueError("Brush не создал Gaussian Splat")
    if region is not None:
        from object_region import crop_ply
        cropped = output / "object.ply"
        count = crop_ply(result, cropped, region, recenter=True)
        print(f"Зона объекта · {count:,} гауссиан", flush=True)
        result = cropped
    print(f"Splat сохранён · {steps}/{steps}", flush=True)
    print(result, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list")
    listing.add_argument("--adb", type=Path)
    pull = commands.add_parser("pull")
    pull.add_argument("--adb", type=Path)
    pull.add_argument("--output", required=True, type=Path)
    pull.add_argument("--id")
    check = commands.add_parser("check")
    check.add_argument("scan", type=Path)
    export = commands.add_parser("export-glb")
    export.add_argument("mesh", type=Path)
    export.add_argument("--output", required=True, type=Path)
    clean = commands.add_parser("repair-mesh")
    clean.add_argument("dense", type=Path)
    clean.add_argument("--output", required=True, type=Path)
    clean.add_argument("--colmap", type=Path)
    process = commands.add_parser("reconstruct")
    process.add_argument("scan", type=Path)
    process.add_argument("--output", required=True, type=Path)
    process.add_argument("--colmap", type=Path)
    process.add_argument("--sparse-only", action="store_true")
    process.add_argument("--exhaustive", action="store_true")
    process.add_argument("--max-size", type=int, default=1728)
    splat = commands.add_parser("splat")
    splat.add_argument("project", type=Path)
    splat.add_argument("--output", required=True, type=Path)
    splat.add_argument("--brush", type=Path)
    splat.add_argument("--colmap", type=Path)
    splat.add_argument("--steps", type=int, default=30000)
    splat.add_argument("--max-size", type=int, default=1728)
    args = parser.parse_args()
    try:
        if args.command == "list":
            print("\n".join(remote_sessions(find_adb(args.adb))))
        elif args.command == "pull":
            pull_scan(find_adb(args.adb), args.output.resolve(), args.id)
        elif args.command == "check":
            summarize_scan(args.scan)
        elif args.command == "export-glb":
            export_glb(args.mesh, args.output)
        elif args.command == "repair-mesh":
            rebuild_surface(args.dense.resolve(), args.output.resolve(), colmap_path(args.colmap))
        elif args.command == "splat":
            train_splat(args.project.resolve(), args.output.resolve(), args.brush, args.colmap,
                        args.steps, args.max_size)
        else:
            if args.max_size < 320:
                raise ValueError("--max-size должен быть не меньше 320")
            reconstruct(args.scan.resolve(), args.output.resolve(), colmap_path(args.colmap),
                        args.sparse_only, args.exhaustive, args.max_size,
                        gpu_mapper=cudss_mapper_path() if args.colmap is None else None)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

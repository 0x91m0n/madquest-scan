"""Execute a user-selected desktop operation in an isolated process."""

import ctypes
from contextlib import redirect_stderr, redirect_stdout
import os
from pathlib import Path
import shutil
import sys

import scan
from profiles import PROFILES


def brush_path():
    bundled = scan.ROOT / ".tools" / "brush-0.3.0" / "brush_app.exe"
    if bundled.is_file():
        return bundled
    found = shutil.which("brush_app")
    if not found:
        raise ValueError("Brush не найден в папке .tools")
    return Path(found)


def blender_path():
    found = shutil.which("blender")
    if found:
        return Path(found)
    if os.name == "nt":
        from winreg import HKEY_LOCAL_MACHINE, OpenKey, QueryValue
        try:
            with OpenKey(HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\blender.exe") as key:
                path = Path(QueryValue(key, None))
                if path.is_file():
                    return path
        except OSError:
            pass
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if mask & (1 << i):
                path = Path(f"{chr(65+i)}:/SteamLibrary/steamapps/common/Blender/blender.exe")
                if path.is_file():
                    return path
        paths = list((Path(os.environ["ProgramFiles"]) / "Blender Foundation").glob("*/blender.exe"))
        if paths:
            return sorted(paths)[-1]
    return None


def prepare_blender(model):
    executable = blender_path()
    if executable is None:
        return
    bundle = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    script = bundle / "pc" / "blender_view.py"
    print("Blender · упаковка текстуры в проект", flush=True)
    scan.run_process([str(executable), "--background", "--factory-startup", "--python-exit-code", "1",
                      "--python", str(script), "--", str(model), str(model.with_suffix(".blend"))])


def process_scan(source, project, kind, profile_name, destination):
    profile = PROFILES[profile_name]
    executable = scan.colmap_path(None)
    report_file = project / "report.json"
    cached = report_file.is_file()
    if not cached:
        scan.reconstruct(source, project, executable, True, False, 1728,
                         pair_limit=profile.alignment_pair_limit, max_features=profile.alignment_max_features,
                         gpu_mapper=scan.cudss_mapper_path())
    report = scan.load_json(report_file)
    if report["session"] != scan.load_json(source / "scan.json")["id"]:
        raise ValueError("Папка результатов относится к другому скану")
    if cached and "registered_images" in report and "pairs" in report:
        used = report.get("used_pairs", report["pairs"])
        print(f"Совмещено {report['registered_images']}/{used * 2} кадров", flush=True)
    destination.mkdir(parents=True, exist_ok=True)
    if kind == "splat":
        region = project / "object-region.json"
        if region.is_file():
            shutil.copyfile(region, destination / region.name)
        scan.train_splat(project, destination / "splat", brush_path(), executable,
                        profile.splat_steps, profile.splat_resolution,
                        interval=profile.splat_interval, splat_limit=profile.splat_limit)
    else:
        scan.build_mesh(project, project / report["sparse_model"], executable, profile.mesh_size,
                        destination=destination, profile=profile)
        prepare_blender(destination / ("object.glb" if report.get("mode") == "object" else "room.glb"))


def run_worker(spec_file):
    spec = scan.load_json(spec_file)
    with Path(spec["log"]).open("w", encoding="utf-8", buffering=1) as log, redirect_stdout(log), redirect_stderr(log):
        try:
            action = spec["action"]
            if action == "pull":
                print("Копирование скана с Quest", flush=True)
                scan.pull_scan(scan.find_adb(), Path(spec["storage"]), spec["id"])
            elif action == "repair":
                output = Path(spec["project"])
                scan.rebuild_surface(Path(spec["dense"]), output, scan.colmap_path(None))
                prepare_blender(output / ("object.glb" if (output / "object-region.json").is_file() else "room.glb"))
            elif action in {"mesh", "splat"}:
                process_scan(Path(spec["source"]), Path(spec["project"]), action, spec["profile"],
                             Path(spec["destination"]))
            else:
                raise ValueError(f"Неизвестная операция: {action}")
            print("Готово", flush=True)
            return 0
        except Exception as error:
            print(f"Ошибка: {error}", flush=True)
            return 1

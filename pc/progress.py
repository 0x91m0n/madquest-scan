"""Progress that can be observed from the COLMAP and Brush logs."""

import re
from dataclasses import dataclass


ALIGNMENT = (("images", "Снимки"), ("matches", "Совпадения"), ("cameras", "Камеры"))
PIPELINES = {
    "splat": (*ALIGNMENT, ("prepare", "Подготовка"), ("splat", "Splat")),
    "mesh": (*ALIGNMENT, ("depth", "Глубина"), ("surface", "Сетка"), ("texture", "Текстуры")),
    "repair": (("surface", "Сетка"), ("texture", "Текстуры")),
    "pull": (("transfer", "Копирование"),),
}
COLMAP = {
    "feature_extractor": ("images", "Поиск деталей на снимках"),
    "rig_configurator": ("images", "Настройка стереокамер"),
    "sequential_matcher": ("matches", "Сопоставление снимков"),
    "mapper": ("cameras", "Уточнение положения камер"),
    "patch_match_stereo": ("depth", "Расчёт глубины"),
    "stereo_fusion": ("depth", "Сборка облака точек"),
    "delaunay_mesher": ("surface", "Построение поверхности"),
    "poisson_mesher": ("surface", "Построение поверхности на CPU"),
    "mesh_texturer": ("texture", "Нанесение текстуры"),
}
COUNTERS = {
    "images": (re.compile(r"Processed file\s+\[(\d+)\s*/\s*(\d+)\]", re.I), "Снимки"),
    "matches": (re.compile(r"Processing image\s+\[(\d+)\s*/\s*(\d+)\]"), "Снимки"),
    "prepare": (re.compile(r"Undistorting image\s+\[(\d+)\s*/\s*(\d+)\]", re.I), "Снимки"),
    "depth": (re.compile(r"Processing view\s+(\d+)\s*/\s*(\d+)"), "Ракурсы"),
}


def count(value):
    return f"{value:,}".replace(",", "\u202f")


@dataclass
class JobProgress:
    action: str
    phase: str = ""
    title: str = "Запускаю обработку"
    detail: str = ""
    counter: str = ""
    current: int = 0
    total: int = 0
    stereo: str = ""
    registered: str = ""
    backend: str = ""
    checkpoint: int = 0
    export_interval: int = 0
    model_pairs: int = 0
    error: str = ""

    def stage(self, phase, title):
        self.phase, self.title = phase, title
        self.detail, self.counter = "", ""
        self.current, self.total = 0, 0

    def observe(self, line):
        if line.startswith("Ошибка:"):
            self.error = line.partition(":")[2].strip()
        elif line.startswith("COLMAP · "):
            command = line.removeprefix("COLMAP · ")
            phase = COLMAP.get(command)
            if command == "image_undistorter":
                phase = ("prepare" if self.action == "splat" else "depth", "Подготовка снимков")
            if phase:
                self.stage(*phase)
                if command == "mapper":
                    self.model_pairs = 0
                    self.backend = self.backend or "CPU"
        elif line.startswith("Совмещение · "):
            message = line.removeprefix("Совмещение · ")
            if "прервалось" in message:
                self.backend = "CPU после сбоя CUDA"
            elif "CUDA/cuDSS" in message:
                self.backend = "CUDA/cuDSS"
            else:
                self.stereo = message
        elif "Falling back to CPU" in line and self.phase == "cameras":
            self.backend = "CPU после сбоя CUDA"
        elif line.startswith("Совмещено "):
            self.registered = line
        elif line.startswith("Копирование"):
            self.stage("transfer", "Копирование с Quest")
        elif line.startswith("Blender ·"):
            self.stage("texture", "Подготовка файла Blender")
        elif line.startswith("Gaussian Splat · "):
            self.stage("splat", "Обучение Gaussian Splat")
            steps = re.search(r"([\d,]+) шагов · первый экспорт на шаге ([\d,]+)", line)
            if steps:
                self.total, self.export_interval = (int(value.replace(",", "")) for value in steps.groups())
                self.counter = "Сохранённые шаги"
        elif saved := re.fullmatch(r"Splat сохранён · (\d+)/(\d+)", line):
            self.checkpoint, self.total = map(int, saved.groups())
            self.current = self.checkpoint
            self.counter = "Сохранённые шаги"
        elif self.phase == "cameras":
            if registered := re.search(r"num_reg_frames=(\d+)", line):
                self.model_pairs = int(registered[1])
                self.detail = "Добавляю ракурсы"
            elif "Global bundle adjustment" in line:
                self.detail = "Пересчёт всей сцены"
        elif counter := COUNTERS.get(self.phase):
            pattern, unit = counter
            if measured := pattern.search(line):
                self.current, self.total = map(int, measured.groups())
                self.counter = unit

    def metrics(self):
        if self.phase == "splat" and self.export_interval:
            next_export = min(self.total, self.checkpoint + self.export_interval)
            return f"Следующий экспорт на шаге {count(next_export)}" if self.checkpoint < self.total else "Финальный файл сохранён"
        if self.phase == "cameras" and self.model_pairs:
            return f"{count(self.model_pairs)} стереопар в текущей модели"
        return ""

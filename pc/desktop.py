"""MadQuest Scan for Windows."""

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time

from PySide6.QtCore import QProcess, QSettings, QSize, Qt, QTimer, QStandardPaths, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

import scan
from desktop_worker import blender_path, brush_path, run_worker
from profiles import PROFILES
from progress import JobProgress, PIPELINES, count


STYLE = """
QWidget { background: #151a18; color: #edf2ef; font: 14px "Segoe UI"; }
QLabel { background: transparent; }
QWidget#library { background: #111613; border-right: 1px solid #29342f; }
QWidget#bar { background: #181f1b; border-bottom: 1px solid #29342f; }
QWidget#options { background: transparent; }
QFrame[card="true"] { background: #1c2420; border: 1px solid #313d36; border-radius: 12px; }
QLabel[role="muted"] { color: #a4b2aa; }
QLabel[role="number"] { color: #d9e7df; font: 13px Consolas; }
QLabel[role="heading"] { font-size: 30px; font-weight: 600; }
QLabel[role="section"] { font-size: 17px; font-weight: 600; }
QLabel[role="preview"] { background: #101512; border: 1px solid #313d36; border-radius: 8px; }
QLabel[step="pending"] { border-bottom: 2px solid #3a463f; color: #82928a; padding: 0 0 8px; }
QLabel[step="done"] { border-bottom: 2px solid #687c71; color: #bdccc3; padding: 0 0 8px; }
QLabel[step="active"] { border-bottom: 2px solid #91dcc0; color: #e4f6ed; font-weight: 600; padding: 0 0 8px; }
QPushButton, QComboBox { border: 1px solid #3b4840; background: #252e29; border-radius: 8px; padding: 8px 12px; min-height: 20px; }
QPushButton:hover, QComboBox:hover { background: #303d35; }
QPushButton:focus, QComboBox:focus, QListWidget:focus { border: 1px solid #8cc9af; }
QPushButton:disabled { color: #82928a; background: #232b26; border-color: #313d36; }
QPushButton[primary="true"] { background: #91dcc0; color: #14291f; font-weight: 600; border-color: #91dcc0; }
QPushButton[primary="true"]:hover { background: #b3ebd5; }
QPushButton[primary="true"]:disabled { background: #34473d; color: #a8b8b0; border-color: #34473d; }
QListWidget { background: #111613; border: 1px solid transparent; outline: none; }
QListWidget::item { padding: 8px 12px; margin-bottom: 4px; border-radius: 8px; color: #d3dad6; }
QListWidget::item:hover { background: #212b25; }
QListWidget::item:selected { background: #293d33; color: #e0f2e7; }
QComboBox QAbstractItemView { background: #252e29; border: 1px solid #3b4840; selection-background-color: #33493d; }
QScrollArea { border: 0; }
QPlainTextEdit { background: #111613; border: 1px solid #313d36; border-radius: 8px; font-family: Consolas; font-size: 12px; padding: 8px; }
QProgressBar { background: #354039; border: 0; border-radius: 3px; max-height: 6px; }
QProgressBar::chunk { background: #91dcc0; border-radius: 3px; }
"""


def style_property(widget, key, value):
    if widget.property(key) != value:
        widget.setProperty(key, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def latest_splat(project):
    output = project / "splat"
    is_object = (project / "object-region.json").is_file()
    if is_object and scan.complete_splat(output / "object.ply"):
        return output / "object.ply", None
    pattern = "object" if is_object else "export"
    candidates = []
    for path in output.glob(f"{pattern}_*.ply"):
        if match := re.fullmatch(rf"{pattern}_(\d+)", path.stem):
            candidates.append((int(match[1]), path))
    for step, path in sorted(candidates, reverse=True):
        if scan.complete_splat(path):
            return path, step
    return None, None


def label(text="", role=""):
    value = QLabel(text)
    if role:
        value.setProperty("role", role)
    return value


def button(text, click, primary=False):
    value = QPushButton(text)
    if primary:
        value.setProperty("primary", True)
    value.clicked.connect(click)
    return value


def display_id(name):
    match = re.match(r"(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})", name)
    if not match:
        return name
    year, month, day, hour, minute = match.groups()
    return f"{day}.{month}.{year}  ·  {hour}:{minute}"


class Window(QMainWindow):
    detected = Signal(object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("MadQuest Scan 0.7")
        self.resize(1160, 780)
        self.setMinimumSize(900, 650)
        self.settings = QSettings("MadQuest", "Scan")
        self.storage = Path(self.settings.value("storage", str(scan.ROOT / "scans")))
        self.sources = [Path(p) for p in (self.settings.value("sources", [], list) or [])]
        self.remote = []
        self.connecting = False
        self.job = None
        self.job_log = None
        self.job_progress = None
        self.job_spec = None
        self.job_success = False
        self.log_offset = 0
        self.log_tail = b""
        self.started_at = 0.0
        self.stage_at = 0.0
        self.stage_key = None
        self.splat_path = None
        self.cancelled = False
        self.selection_id = None
        self.temp = tempfile.TemporaryDirectory(prefix="madquest-desktop-")
        self.detected.connect(self.device_result)
        self.build_ui()
        self.refresh_library()
        self.refresh_device()

    def build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        page = QVBoxLayout(root)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        bar = QWidget(objectName="bar")
        top = QHBoxLayout(bar)
        top.setContentsMargins(24, 12, 24, 12)
        top.setSpacing(12)
        top.addWidget(label("MadQuest Scan", "section"))
        top.addStretch()
        self.device = label("Проверяю USB…", "muted")
        top.addWidget(self.device)
        top.addWidget(button("Обновить USB", self.refresh_device))
        page.addWidget(bar)

        body = QHBoxLayout()
        body.setSpacing(0)
        page.addLayout(body, 1)
        library = QWidget(objectName="library")
        library.setFixedWidth(248)
        left = QVBoxLayout(library)
        left.setContentsMargins(16, 24, 16, 24)
        left.setSpacing(12)
        left.addWidget(label("Сканы", "section"))
        self.items = QListWidget()
        self.items.setWordWrap(True)
        self.items.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.items.currentItemChanged.connect(self.render_selection)
        left.addWidget(self.items, 1)
        self.import_button = button("Открыть папку скана…", self.add_source)
        left.addWidget(self.import_button)
        self.storage_button = button("Папка хранения…", self.change_storage)
        self.storage_button.setToolTip(str(self.storage))
        left.addWidget(self.storage_button)
        body.addWidget(library)

        detail = QWidget()
        right = QVBoxLayout(detail)
        right.setContentsMargins(24, 24, 24, 24)
        right.setSpacing(16)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(detail)
        body.addWidget(scroll, 1)
        lead = QHBoxLayout()
        lead.setSpacing(24)
        about = QVBoxLayout()
        about.setSpacing(8)
        about.addStretch()
        self.title = label("Выбери скан", "heading")
        self.title.setWordWrap(True)
        self.summary = label("", "muted")
        self.summary.setWordWrap(True)
        about.addWidget(self.title)
        about.addWidget(self.summary)
        about.addStretch()
        lead.addLayout(about, 1)
        self.preview = label("", "preview")
        self.preview.setFixedSize(304, 168)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lead.addWidget(self.preview)
        right.addLayout(lead)

        self.task = QFrame()
        self.task.setProperty("card", True)
        task = QVBoxLayout(self.task)
        task.setContentsMargins(20, 20, 20, 20)
        task.setSpacing(12)
        task.addWidget(label("Параметры обработки", "section"))
        self.options = QWidget(objectName="options")
        settings_row = QHBoxLayout(self.options)
        settings_row.setContentsMargins(0, 0, 0, 0)
        settings_row.setSpacing(12)
        self.mode = QComboBox()
        self.mode.addItem("Gaussian Splat · Brush", "splat")
        self.mode.addItem("Текстурированная сетка · Blender", "mesh")
        self.mode.currentIndexChanged.connect(self.render_selection)
        self.profile = QComboBox()
        for key, profile in PROFILES.items():
            self.profile.addItem(profile.label, key)
        self.profile.setCurrentIndex(1)
        self.profile.currentIndexChanged.connect(self.render_selection)
        for title, control in (("Результат", self.mode), ("Профиль", self.profile)):
            field = QVBoxLayout()
            field.setSpacing(4)
            field.addWidget(label(title, "muted"))
            field.addWidget(control)
            settings_row.addLayout(field, 1)
        task.addWidget(self.options)
        self.explain = label("", "muted")
        self.explain.setWordWrap(True)
        task.addWidget(self.explain)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.start = button("Собрать", self.start_processing, True)
        self.download = button("Забрать с Quest", self.download_scan, True)
        self.clean = button("Почистить на CPU", self.repair_mesh)
        actions.addWidget(self.start)
        actions.addWidget(self.download)
        actions.addWidget(self.clean)
        actions.addStretch()
        task.addLayout(actions)
        right.addWidget(self.task)

        self.job_card = QFrame()
        self.job_card.setProperty("card", True)
        work = QVBoxLayout(self.job_card)
        work.setContentsMargins(20, 20, 20, 20)
        work.setSpacing(12)
        self.stage_row = QHBoxLayout()
        self.stage_row.setSpacing(8)
        self.stage_labels = {}
        work.addLayout(self.stage_row)
        head = QHBoxLayout()
        self.status = label("", "section")
        self.status.setWordWrap(True)
        head.addWidget(self.status, 1)
        self.elapsed = label("", "number")
        head.addWidget(self.elapsed, alignment=Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        work.addLayout(head)
        self.stage_description = label("", "muted")
        self.stage_description.setWordWrap(True)
        work.addWidget(self.stage_description)
        self.metric_label = label("", "number")
        self.metric_label.setWordWrap(True)
        work.addWidget(self.metric_label)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        work.addWidget(self.progress)
        foot = QHBoxLayout()
        self.job_facts = label("", "muted")
        self.job_facts.setWordWrap(True)
        foot.addWidget(self.job_facts, 1)
        self.cancel = button("Остановить", self.cancel_job)
        foot.addWidget(self.cancel)
        work.addLayout(foot)
        self.job_card.hide()
        right.addWidget(self.job_card)

        self.results = QWidget()
        results = QVBoxLayout(self.results)
        results.setContentsMargins(0, 0, 0, 0)
        results.setSpacing(8)
        result_actions = QHBoxLayout()
        result_actions.setSpacing(8)
        self.open_splat = button("Открыть Splat", lambda: self.open_result("splat"))
        self.open_mesh = button("Открыть в Blender", lambda: self.open_result("mesh"))
        self.open_folder = button("Показать файлы", lambda: self.open_result("folder"))
        self.log_button = button("Журнал", self.toggle_log)
        self.log_button.hide()
        for action in (self.open_splat, self.open_mesh, self.open_folder):
            result_actions.addWidget(action)
        result_actions.addStretch()
        result_actions.addWidget(self.log_button)
        results.addLayout(result_actions)
        self.preview_note = label("", "muted")
        self.preview_note.setWordWrap(True)
        self.preview_note.hide()
        results.addWidget(self.preview_note)
        right.addWidget(self.results)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(400)
        self.log.setMinimumHeight(140)
        self.log.hide()
        right.addWidget(self.log, 1)
        right.addStretch()
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.update_job)

    def select_folder(self, title, initial):
        result = QFileDialog.getExistingDirectory(self, title, str(initial))
        return Path(result) if result else None

    def add_source(self):
        path = self.select_folder("Открыть папку скана", self.storage)
        if path is None:
            return
        try:
            name, _, _, _ = scan.read_scan(path)
        except (OSError, ValueError, KeyError) as error:
            QMessageBox.warning(self, "Папка скана", f"Выбери папку, где лежат scan.json и папка pairs.\n\n{error}")
            return
        if path not in self.sources:
            self.sources.append(path)
            self.settings.setValue("sources", [str(p) for p in self.sources])
        self.refresh_library(name["id"])

    def change_storage(self):
        path = self.select_folder("Куда сохранять сканы и модели", self.storage)
        if path is None:
            return
        self.storage = path
        self.storage_button.setToolTip(str(path))
        self.settings.setValue("storage", str(path))
        self.refresh_library()

    def refresh_device(self):
        if self.connecting:
            return
        self.connecting = True
        self.device.setText("Проверяю USB…")

        def detect():
            try:
                adb = scan.find_adb()
                state = scan.run_adb(adb, "get-state", capture_output=True, text=True, timeout=5).stdout.strip()
                sessions = scan.remote_sessions(adb, timeout=5) if state == "device" else None
                self.detected.emit(sessions)
            except (OSError, ValueError, subprocess.SubprocessError):
                self.detected.emit(None)

        threading.Thread(target=detect, daemon=True).start()

    def device_result(self, sessions):
        self.connecting = False
        self.remote = sessions or []
        self.device.setText("Quest подключён по USB" if sessions is not None else "Quest не подключён")
        self.refresh_library()

    def current(self):
        item = self.items.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def refresh_library(self, selected=None):
        current = self.current()
        selected = selected or (current[0] if current else None)
        local = {}
        for path in [*self.sources, *self.storage.glob("*")]:
            try:
                if (path / "scan.json").is_file() and (path / "pairs").is_dir():
                    local[scan.load_json(path / "scan.json")["id"]] = str(path)
            except (OSError, ValueError, KeyError):
                continue
        self.items.blockSignals(True)
        self.items.clear()
        for name in sorted(set(self.remote) | set(local), reverse=True):
            source = local.get(name)
            item = QListWidgetItem(f"{display_id(name)}  ·  {'ПК' if source else 'Quest'}")
            item.setSizeHint(QSize(196, 44))
            item.setData(Qt.ItemDataRole.UserRole, (name, source))
            item.setToolTip(source or name)
            self.items.addItem(item)
            if name == selected:
                self.items.setCurrentItem(item)
        if self.items.currentRow() < 0 and self.items.count():
            self.items.setCurrentRow(0)
        self.items.blockSignals(False)
        self.render_selection()

    def artifacts(self):
        item = self.current()
        if not item or not item[1]:
            return {}
        name, source = item
        parents = {self.storage, Path(source).parent}
        roots = {project for parent in parents for project in parent.glob(f"{name}-*") if project.is_dir()}
        projects = sorted(roots | {run for root in roots for run in (root / "runs").glob("*") if run.is_dir()},
                          key=lambda p: p.stat().st_mtime, reverse=True)
        files = {}
        for project in projects:
            if (project / "dense" / "fused.ply").is_file():
                files.setdefault("dense", project / "dense")
            for path in [project / "repaired" / "MadQuest Scan.blend", project / "repaired" / "room.glb",
                         project / "object.blend", project / "object.glb", project / "room.blend", project / "room.glb"]:
                if path.is_file():
                    files.setdefault("mesh", path)
            if "splat" not in files:
                candidate, _ = latest_splat(project)
                if candidate is not None:
                    files["splat"] = candidate
        files["folder"] = (files.get("splat") or files.get("mesh") or Path(source) / "scan.json").parent
        return files

    def render_selection(self):
        item = self.current()
        local = bool(item and item[1])
        busy = self.job is not None
        job_selected = bool(item and self.job_spec and item[0] == self.job_spec["id"])
        self.preview.clear()
        self.preview.setVisible(local)
        self.title.setText(display_id(item[0]) if item else "Подключи Quest")
        pairs = []
        if local:
            source = Path(item[1])
            try:
                meta, pairs, _, finished = scan.read_scan(source)
                is_object = meta.get("mode") == "object"
                if self.selection_id != item[0]:
                    self.selection_id = item[0]
                    self.mode.blockSignals(True)
                    self.mode.setCurrentIndex(1 if is_object else 0)
                    self.mode.blockSignals(False)
                self.title.setText("Скан объекта" if is_object else "Скан комнаты")
                self.summary.setText(f"{display_id(item[0])}  ·  {count(len(pairs))} стереопар\n"
                                     f"{'Съёмка завершена' if finished else 'Съёмка прервана'}")
                if pairs:
                    image = QPixmap(str(pairs[0][0] / "left.jpg"))
                    width, height = self.preview.width() - 2, self.preview.height() - 2
                    filled = image.scaled(width, height, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                          Qt.TransformationMode.SmoothTransformation)
                    self.preview.setPixmap(filled.copy((filled.width() - width) // 2, (filled.height() - height) // 2,
                                                       width, height))
            except (OSError, ValueError, KeyError):
                self.summary.setText("Не удалось прочитать скан")
        elif item:
            self.summary.setText("Скан хранится в шлеме. Скопируй его на компьютер.")
        else:
            self.summary.setText("Забери скан по USB или открой папку с уже сохранёнными кадрами.")
        self.task.setVisible(not busy)
        self.options.setVisible(local)
        self.job_card.setVisible(job_selected)
        self.log_button.setVisible(job_selected)
        if not job_selected:
            self.log.hide()
            self.log_button.setText("Журнал")
        self.items.setEnabled(not busy)
        self.start.setEnabled(local and not busy and len(pairs) >= 6)
        self.start.setVisible(local)
        self.start.setText("Собрать Splat" if self.mode.currentData() == "splat" else "Собрать сетку")
        self.download.setVisible(bool(item and not local))
        self.download.setEnabled(not busy)
        artifacts = self.artifacts()
        self.clean.setVisible(self.mode.currentData() == "mesh" and "dense" in artifacts)
        self.clean.setEnabled(not busy)
        profile = PROFILES[self.profile.currentData()]
        if local and len(pairs) >= 6:
            alignment = ""
            if profile.alignment_pair_limit is not None:
                used_pairs = min(len(pairs), profile.alignment_pair_limit)
                alignment = f"Совмещение по {used_pairs} из {len(pairs)} стереопар. "
            if self.mode.currentData() == "splat":
                self.explain.setText(f"{alignment}{count(profile.splat_steps)} шагов · до {profile.splat_resolution} px")
            else:
                self.explain.setText(f"{alignment}Карты глубины до {profile.mesh_size} px "
                                     f"из {profile.mesh_sources} соседних ракурсов. "
                                     "На выходе текстурированная сетка для Blender.")
        else:
            self.explain.setText("Для обработки нужно хотя бы шесть стереопар." if local else
                                 "Файлы будут записаны в выбранную папку хранения.")
        self.update_preview(artifacts)
        self.open_mesh.setVisible("mesh" in artifacts)
        self.open_folder.setVisible(local)
        self.import_button.setEnabled(not busy)
        self.storage_button.setEnabled(not busy)

    def update_preview(self, artifacts=None):
        item = self.current()
        previewing = bool(self.job is not None and item and self.job_spec
                          and self.job_spec["id"] == item[0] and self.job_spec["action"] == "splat")
        note = ""
        if previewing:
            profile = PROFILES[self.job_spec["profile"]]
            self.splat_path, step = latest_splat(Path(self.job_spec["destination"]))
            if self.splat_path is not None:
                saved_step = step if step is not None else profile.splat_steps
                self.open_splat.setText(f"Открыть Splat · шаг {count(saved_step)}")
                note = "Brush откроет сохранённый шаг. Обработка продолжится здесь."
            else:
                note = f"Первый Splat появится после {count(profile.splat_interval)} шагов Brush."
        else:
            if artifacts is None:
                artifacts = self.artifacts()
            self.splat_path = artifacts.get("splat")
            self.open_splat.setText("Открыть Splat")
        style_property(self.open_splat, "primary", previewing)
        self.open_splat.setVisible(self.splat_path is not None)
        self.preview_note.setText(note)
        self.preview_note.setVisible(bool(note))

    def download_scan(self):
        item = self.current()
        if item and not item[1]:
            self.start_job({"action": "pull", "id": item[0], "storage": str(self.storage)})

    def start_processing(self):
        item = self.current()
        if not item or not item[1]:
            return
        name, source = item
        mode = self.mode.currentData()
        profile = self.profile.currentData()
        suffix = "-models-preview" if PROFILES[profile].alignment_pair_limit is not None else "-models"
        base = self.storage / f"{name}{suffix}"
        project = base
        index = 2
        while project.exists() and not (project / "report.json").is_file() and any(project.iterdir()):
            project = base.with_name(f"{base.name}-{index}")
            index += 1
        first = project / "runs" / f"{mode}-{profile}"
        destination = first
        index = 2
        while destination.exists():
            destination = first.with_name(f"{first.name}-{index}")
            index += 1
        self.start_job({"action": mode, "id": name, "source": source, "project": str(project),
                        "profile": profile, "destination": str(destination)})

    def repair_mesh(self):
        item = self.current()
        dense = self.artifacts().get("dense")
        if not item or dense is None:
            return
        base = self.storage / f"{item[0]}-mesh-cpu"
        project = base
        index = 2
        while project.exists():
            project = base.with_name(f"{base.name}-{index}")
            index += 1
        self.start_job({"action": "repair", "id": item[0], "dense": str(dense), "project": str(project)})

    def start_job(self, spec):
        if self.job is not None:
            return
        scratch = Path(self.temp.name)
        filename = f"job-{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(4).hex()}"
        log_folder = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation))
        log_folder = log_folder / "MadQuest Scan" / "logs"
        try:
            log_folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            log_folder = scratch
        self.job_log = log_folder / f"{filename}.log"
        path = scratch / f"{filename}.json"
        scan.write_json(path, {**spec, "log": str(self.job_log)})
        self.cancelled = False
        self.job_spec = spec
        self.job_progress = JobProgress(spec["action"])
        self.job_success = False
        self.log_offset = 0
        self.log_tail = b""
        self.started_at = time.monotonic()
        self.stage_at = self.started_at
        self.stage_key = None
        self.log.clear()
        self.log_button.setToolTip(str(self.job_log))
        for stage in self.stage_labels.values():
            stage.hide()
            self.stage_row.removeWidget(stage)
            stage.deleteLater()
        self.stage_labels = {key: label(title) for key, title in PIPELINES[spec["action"]]}
        for stage in self.stage_labels.values():
            self.stage_row.addWidget(stage, 1)
        self.job = QProcess(self)
        self.job.finished.connect(self.job_finished)
        self.job.errorOccurred.connect(self.job_error)
        args = ["--worker", str(path)]
        if not getattr(sys, "frozen", False):
            args.insert(0, str(Path(__file__).resolve()))
        self.job.start(sys.executable, args)
        self.timer.start()
        self.show_progress()
        self.render_selection()

    def update_job(self):
        if self.job_progress is None:
            return
        if self.job_log is not None and self.job_log.is_file():
            with self.job_log.open("rb") as stream:
                stream.seek(self.log_offset)
                data = self.log_tail + stream.read()
                self.log_offset = stream.tell()
            lines = data.split(b"\n")
            self.log_tail = lines.pop()
            if lines:
                text = b"\n".join(lines).decode("utf-8", errors="replace")
                for line in text.splitlines():
                    self.job_progress.observe(line.strip())
                self.log.appendPlainText(text)
        self.show_progress()
        if self.job is not None and self.job_spec["action"] == "splat":
            self.update_preview()

    def show_progress(self):
        state = self.job_progress
        active = self.job is not None
        now = time.monotonic()
        key = state.phase, state.title
        if key != self.stage_key:
            self.stage_at = now
            self.stage_key = key
        if active:
            minutes, seconds = divmod(int(now - self.started_at), 60)
            stage_minutes, stage_seconds = divmod(int(now - self.stage_at), 60)
            self.elapsed.setText(f"Всего {minutes}:{seconds:02d} · этап {stage_minutes}:{stage_seconds:02d}")
        keys = list(self.stage_labels)
        active_index = keys.index(state.phase) if state.phase in keys else -1
        for index, stage in enumerate(self.stage_labels.values()):
            status = "done" if self.job_success or index < active_index else "pending"
            style_property(stage, "step", "active" if index == active_index and active else status)
        description = " · ".join(filter(None, (state.detail, state.metrics())))
        self.stage_description.setText(description)
        self.stage_description.setVisible(bool(description))
        self.status.setText(state.title)
        self.metric_label.setText(f"{state.counter}  {count(state.current)} / {count(state.total)}" if state.total else "")
        self.metric_label.setVisible(bool(state.total))
        self.progress.setRange(0, state.total)
        if state.total:
            self.progress.setValue(state.current)
        self.progress.setVisible(active)
        facts = "  ·  ".join(filter(None, (state.stereo, state.registered, state.backend)))
        self.job_facts.setText(facts)
        self.job_facts.setVisible(bool(facts))
        self.cancel.setVisible(active)

    def cancel_job(self):
        if self.job is None or not self.job.processId():
            return
        self.cancelled = True
        if os.name == "nt":
            subprocess.Popen(["taskkill", "/PID", str(self.job.processId()), "/T", "/F"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            self.job.kill()

    def job_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.job_finished(1)

    def job_finished(self, code, _status=None):
        self.timer.stop()
        self.update_job()
        if self.job is None:
            return
        self.job.deleteLater()
        self.job = None
        state = self.job_progress
        if self.cancelled:
            state.title = "Обработка остановлена"
        elif code == 0:
            self.job_success = True
            state.title = "Обработка завершена"
        else:
            state.title = "Обработка завершилась с ошибкой"
            state.detail = state.error or "Подробности в журнале"
        self.show_progress()
        self.refresh_library(self.job_spec["id"])

    def open_result(self, kind):
        path = self.splat_path if kind == "splat" else self.artifacts().get(kind)
        if path is None:
            return
        try:
            if kind == "splat":
                subprocess.Popen([str(brush_path()), "--with-viewer", str(path)])
            elif kind == "mesh" and path.suffix == ".blend" and (executable := blender_path()):
                subprocess.Popen([str(executable), str(path)])
            else:
                os.startfile(path)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Не удалось открыть файл", str(error))

    def toggle_log(self):
        self.log.setVisible(self.log.isHidden())
        self.log_button.setText("Скрыть журнал" if self.log.isVisible() else "Журнал")

    def closeEvent(self, event):
        if self.job is not None:
            answer = QMessageBox.question(self, "Идёт обработка", "Остановить обработку и закрыть программу?")
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.cancel_job()
            if self.job is not None:
                self.job.waitForFinished(3000)
        super().closeEvent(event)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        return run_worker(Path(sys.argv[2]))
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = Window()
    window.show()
    if len(sys.argv) == 3 and sys.argv[1] == "--preview-ui":
        QTimer.singleShot(800, lambda: (window.grab().save(sys.argv[2]), app.quit()))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

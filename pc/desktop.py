"""MadQuest Scan for Windows."""

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time

from PySide6.QtCore import QProcess, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget,
)

import scan
from desktop_worker import blender_path, brush_path, run_worker
from profiles import PROFILES


STYLE = """
QWidget { background: #171919; color: #eef0ed; font: 14px "Segoe UI"; }
QLabel { background: transparent; }
QWidget#library { background: #111313; border-right: 1px solid #2c302f; }
QWidget#bar, QFrame#task { background: #202323; border: 1px solid #323635; }
QFrame#task { border-radius: 12px; }
QFrame#task QLabel, QFrame#task QWidget#row { background: transparent; }
QLabel[role="muted"] { color: #a7afac; }
QLabel[role="accent"] { color: #83dcb9; }
QLabel[role="heading"] { font-size: 30px; font-weight: 600; }
QLabel[role="section"] { font-size: 18px; font-weight: 600; }
QLabel[role="preview"] { background: #242726; border: 1px solid #363a39; border-radius: 10px; }
QPushButton, QComboBox { border: 1px solid #3a403e; background: #282c2b; border-radius: 8px; padding: 8px 14px; min-height: 20px; }
QPushButton:hover, QComboBox:hover { background: #343a37; }
QPushButton:focus, QComboBox:focus, QListWidget:focus { border: 1px solid #83dcb9; }
QPushButton:disabled { color: #8c9390; background: #242726; border-color: #303633; }
QPushButton[primary="true"] { background: #9de3c7; color: #142a21; font-weight: 600; border-color: #9de3c7; }
QPushButton[primary="true"]:hover { background: #b6eed7; }
QPushButton[primary="true"]:disabled { background: #34443d; color: #adbeb6; border-color: #34443d; }
QListWidget { background: #111313; border: 1px solid transparent; outline: none; }
QListWidget::item { padding: 12px 10px; min-height: 34px; margin-bottom: 4px; border-radius: 7px; color: #d3dad6; }
QListWidget::item:hover { background: #212725; }
QListWidget::item:selected { background: #294239; color: #d6f5e8; }
QComboBox QAbstractItemView { background: #252927; selection-background-color: #294239; }
QPlainTextEdit { background: #111313; border: 1px solid #323635; border-radius: 7px; font-family: Consolas; font-size: 12px; padding: 8px; }
QProgressBar { background: #303633; border: 0; border-radius: 3px; max-height: 6px; }
QProgressBar::chunk { background: #83dcb9; border-radius: 3px; }
"""

STAGES = {
    "feature_extractor": "Поиск деталей на снимках", "rig_configurator": "Настройка стереокамер",
    "sequential_matcher": "Сопоставление снимков", "mapper": "Уточнение положения камер",
    "image_undistorter": "Подготовка снимков", "patch_match_stereo": "Расчёт глубины",
    "stereo_fusion": "Сборка облака точек", "delaunay_mesher": "Построение поверхности",
    "poisson_mesher": "Построение поверхности на CPU", "mesh_texturer": "Нанесение текстуры",
}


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
        self.setWindowTitle("MadQuest Scan 0.4")
        self.resize(1120, 740)
        self.setMinimumSize(900, 650)
        self.settings = QSettings("MadQuest", "Scan")
        self.storage = Path(self.settings.value("storage", str(scan.ROOT / "scans")))
        self.sources = [Path(p) for p in (self.settings.value("sources", [], list) or [])]
        self.remote = []
        self.connecting = False
        self.job = None
        self.job_log = None
        self.last_log = ""
        self.started_at = 0.0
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
        top.setContentsMargins(24, 10, 24, 10)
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
        library.setFixedWidth(296)
        left = QVBoxLayout(library)
        left.setContentsMargins(20, 24, 20, 20)
        left.setSpacing(12)
        left.addWidget(label("Сканы", "section"))
        self.items = QListWidget()
        self.items.setWordWrap(True)
        self.items.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.items.currentItemChanged.connect(self.render_selection)
        left.addWidget(self.items, 1)
        self.import_button = button("Открыть папку скана…", self.add_source)
        left.addWidget(self.import_button)
        self.storage_label = label(str(self.storage), "muted")
        self.storage_label.setWordWrap(True)
        left.addWidget(self.storage_label)
        self.storage_button = button("Папка хранения…", self.change_storage)
        left.addWidget(self.storage_button)
        body.addWidget(library)

        detail = QWidget()
        right = QVBoxLayout(detail)
        right.setContentsMargins(28, 24, 28, 24)
        right.setSpacing(16)
        body.addWidget(detail, 1)
        lead = QHBoxLayout()
        lead.setSpacing(20)
        about = QVBoxLayout()
        about.setSpacing(8)
        self.title = label("Выбери скан", "heading")
        self.title.setWordWrap(True)
        self.summary = label("", "muted")
        self.summary.setWordWrap(True)
        about.addWidget(self.title)
        about.addWidget(self.summary)
        about.addStretch()
        lead.addLayout(about, 1)
        self.preview = label("", "preview")
        self.preview.setFixedSize(224, 132)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lead.addWidget(self.preview)
        right.addLayout(lead)

        self.task = QFrame(objectName="task")
        task = QVBoxLayout(self.task)
        task.setContentsMargins(20, 16, 20, 16)
        task.setSpacing(8)
        task.addWidget(label("Обработка", "section"))
        self.mode = QComboBox()
        self.mode.addItem("Gaussian Splat · фотореалистичный просмотр", "splat")
        self.mode.addItem("Текстурированная сетка · Blender", "mesh")
        self.mode.currentIndexChanged.connect(self.render_selection)
        task.addWidget(self.mode)
        self.profile = QComboBox()
        for key, profile in PROFILES.items():
            self.profile.addItem(profile.label, key)
        self.profile.setCurrentIndex(1)
        self.profile.currentIndexChanged.connect(self.render_selection)
        task.addWidget(self.profile)
        self.explain = label("", "muted")
        self.explain.setWordWrap(True)
        task.addWidget(self.explain)
        commands = QWidget(objectName="row")
        actions = QHBoxLayout(commands)
        actions.setContentsMargins(0, 4, 0, 0)
        self.start = button("Собрать", self.start_processing, True)
        self.download = button("Забрать с Quest", self.download_scan, True)
        self.clean = button("Почистить на CPU", self.repair_mesh)
        self.cancel = button("Остановить", self.cancel_job)
        self.cancel.hide()
        actions.addWidget(self.start)
        actions.addWidget(self.download)
        actions.addWidget(self.clean)
        actions.addWidget(self.cancel)
        actions.addStretch()
        task.addWidget(commands)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.hide()
        task.addWidget(self.progress)
        self.status = label("", "accent")
        self.status.setWordWrap(True)
        task.addWidget(self.status)
        self.elapsed = label("", "muted")
        self.elapsed.hide()
        task.addWidget(self.elapsed)
        right.addWidget(self.task)

        self.results = QWidget()
        results = QHBoxLayout(self.results)
        results.setContentsMargins(0, 0, 0, 0)
        self.open_splat = button("Открыть Splat", lambda: self.open_result("splat"))
        self.open_mesh = button("Открыть в Blender", lambda: self.open_result("mesh"))
        self.open_folder = button("Показать файлы", lambda: self.open_result("folder"))
        for action in (self.open_splat, self.open_mesh, self.open_folder):
            results.addWidget(action)
        results.addStretch()
        right.addWidget(self.results)
        self.log_button = button("Журнал", self.toggle_log)
        right.addWidget(self.log_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(400)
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
        self.storage_label.setText(str(path))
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
            item.setSizeHint(QSize(210, 62))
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
            if (project / "object-region.json").is_file():
                cropped = project / "splat" / "object.ply"
                raw = [cropped] if scan.complete_splat(cropped) else []
                prefix = "object"
            else:
                raw = []
                prefix = "export"
            if "splat" not in files:
                snapshots = sorted(((int(p.stem.rsplit("_", 1)[-1]), p) for p in (project / "splat").glob(f"{prefix}_*.ply")
                                    if re.fullmatch(rf"{prefix}_\d+", p.stem)),
                                   reverse=True)
                candidate = next((p for p in raw if p.is_file()), None) or next(
                    (p for _, p in snapshots if scan.complete_splat(p)), None)
                if candidate is not None:
                    files["splat"] = candidate
        files["folder"] = (files.get("splat") or files.get("mesh") or Path(source) / "scan.json").parent
        return files

    def render_selection(self):
        item = self.current()
        local = bool(item and item[1])
        busy = self.job is not None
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
                self.summary.setText(f"{'Объект' if is_object else 'Комната'} · {len(pairs)} стереопар · "
                                     f"{'Съёмка завершена' if finished else 'Съёмка прервана'}")
                if pairs:
                    image = QPixmap(str(pairs[0][0] / "left.jpg"))
                    self.preview.setPixmap(image.scaled(self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                       Qt.TransformationMode.SmoothTransformation))
            except (OSError, ValueError, KeyError):
                self.summary.setText("Не удалось прочитать скан")
        elif item:
            self.summary.setText("Скан хранится в шлеме. Скопируй его на компьютер.")
        else:
            self.summary.setText("Забери скан по USB или открой папку с уже сохранёнными кадрами.")
        self.mode.setEnabled(local and not busy)
        self.mode.setVisible(local)
        self.profile.setEnabled(local and not busy)
        self.profile.setVisible(local)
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
            if self.mode.currentData() == "splat":
                self.explain.setText(f"{profile.splat_steps:,} шагов · до {profile.splat_resolution} px. "
                                     f"Смотреть в Brush можно с шага {profile.splat_interval:,}.".replace(",", "\u202f"))
            else:
                self.explain.setText(f"Карты глубины до {profile.mesh_size} px из {profile.mesh_sources} соседних ракурсов. "
                                     "На выходе текстурированная сетка для Blender.")
        else:
            self.explain.setText("Для обработки нужно хотя бы шесть стереопар." if local else
                                 "Файлы будут записаны в выбранную папку хранения.")
        self.open_splat.setVisible("splat" in artifacts)
        self.open_mesh.setVisible("mesh" in artifacts)
        self.open_folder.setVisible(local)
        self.import_button.setEnabled(not busy)
        self.storage_button.setEnabled(not busy)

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
        base = self.storage / f"{name}-models"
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
        self.job_log = scratch / f"job-{os.urandom(4).hex()}.log"
        path = self.job_log.with_suffix(".json")
        scan.write_json(path, {**spec, "log": str(self.job_log)})
        self.cancelled = False
        self.job_id = spec["id"]
        self.started_at = time.monotonic()
        self.last_log = ""
        self.log.clear()
        self.status.setText("Запускаю обработку…" if spec["action"] != "pull" else "Подключаюсь к Quest…")
        self.progress.setRange(0, 0)
        self.progress.show()
        self.elapsed.setText("Прошло 0:00")
        self.elapsed.show()
        self.cancel.show()
        self.job = QProcess(self)
        self.job.finished.connect(self.job_finished)
        self.job.errorOccurred.connect(self.job_error)
        args = ["--worker", str(path)]
        if not getattr(sys, "frozen", False):
            args.insert(0, str(Path(__file__).resolve()))
        self.job.start(sys.executable, args)
        self.timer.start()
        self.render_selection()

    def update_job(self):
        if self.job is not None:
            minutes, seconds = divmod(int(time.monotonic() - self.started_at), 60)
            self.elapsed.setText(f"Прошло {minutes}:{seconds:02d}")
        if self.job_log is None or not self.job_log.is_file():
            return
        with self.job_log.open("rb") as stream:
            stream.seek(max(0, self.job_log.stat().st_size - 100000))
            content = stream.read().decode("utf-8", errors="replace")
        if content == self.last_log:
            return
        self.last_log = content
        self.log.setPlainText(content)
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())
        lines = [line.strip() for line in content.splitlines() if line.strip()]
        for line in reversed(lines):
            saved = re.fullmatch(r"Splat сохранён · (\d+)/(\d+)", line)
            if saved:
                done, total = map(int, saved.groups())
                self.status.setText(f"Промежуточный Splat сохранён на шаге {done:,} из {total:,}".replace(",", "\u202f"))
                self.progress.setRange(0, total)
                self.progress.setValue(done)
                self.open_splat.setVisible("splat" in self.artifacts())
                break
            step = re.search(r"Processing view (\d+) / (\d+)", line)
            if step:
                index, total = map(int, step.groups())
                self.status.setText(f"Расчёт глубины · ракурс {index} из {total}")
                self.progress.setRange(0, total)
                self.progress.setValue(index)
                break
            if line.startswith("COLMAP · "):
                phase = STAGES.get(line.rsplit(" ", 1)[-1], "Подготовка модели")
                self.status.setText(phase)
                self.progress.setRange(0, 0)
                break
            if line.startswith(("Gaussian Splat ·", "Blender ·", "Копирование", "Ошибка:")):
                self.status.setText(line)
                self.progress.setRange(0, 0)
                break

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
        self.progress.hide()
        self.elapsed.hide()
        self.cancel.hide()
        if self.cancelled:
            self.status.setText("Обработка остановлена")
        elif code == 0:
            self.status.setText("Готово")
        else:
            errors = [line for line in self.last_log.splitlines() if line.startswith("Ошибка:")]
            self.status.setText(errors[-1] if errors else "Операция завершилась с ошибкой. Открой журнал.")
        self.refresh_library(self.job_id)

    def open_result(self, kind):
        path = self.artifacts().get(kind)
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

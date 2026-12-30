"""A window that loops the character's animations and picks up their code while it is being written.

    python -m screph_character.demos.animation_stand

Every saved file of the package is imported again. Working code replaces the performance at once.
Code with an error is only reported, and the last working performance keeps playing.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
from pathlib import Path
import sys
import time
import traceback

from PySide6.QtCore import QCoreApplication, QProcess, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QSlider, QSplitter, QStyle, QToolButton, QVBoxLayout,
                               QWidget)

PACKAGE = "screph_character"
ROOT = Path(__file__).resolve().parents[1]
SKIP = {"tests", "archive", "artifacts", "docs", "assets", "__pycache__"}
RELOADED = {"animation_stage.py", "animation_eyes.py", "animation_pictures.py"}
SPEEDS = (.1, .25, .5, 1., 1.5, 2.)
SIZES = (("25 px", .27), ("80 px", .88), ("140 px", 1.5), ("200 px", 2.2), ("300 px", 3.3))


def source_times():
    """The package without its tests and without this window, which cannot replace itself."""
    result, folders = {}, [ROOT]
    while folders:
        folder = folders.pop()
        for entry in os.scandir(folder):
            if entry.is_dir():
                if entry.name not in SKIP:
                    folders.append(Path(entry.path))
            elif entry.name.endswith(".py") and (folder.name != "demos" or entry.name in RELOADED):
                # The listing already has the time, so a look at a hundred files costs a few milliseconds.
                result[Path(entry.path)] = entry.stat().st_mtime_ns
    return result


class AnimationStand(QWidget):
    def __init__(self, picture="tomatoes", act="look:inside"):
        super().__init__()
        self.setWindowTitle(self.tr("Анимации Скрепа"))
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        self.resize(1060, 700)
        # "own" says that the person has drawn the frame, "words" keeps what was read from each picture.
        self.state = dict(speed=1., size=2.2, paused=False, picture=picture, area=(.455, .54, .165, .25), own=False, words={})
        self._reader = None
        self.stage = None
        self.act = act
        self._build()
        self._times = source_times()
        self._changed = set()
        self._load()
        self._watch = QTimer(self)
        self._watch.timeout.connect(self._look_for_changes)
        self._watch.start(300)

    def _build(self):
        layout = QVBoxLayout(self)
        self.split = QSplitter(Qt.Orientation.Horizontal, self)
        self.list = QListWidget(self.split)
        self.list.setAccessibleName(self.tr("Анимации"))
        self.list.currentItemChanged.connect(self._chosen)
        self.place = QWidget(self.split)
        QVBoxLayout(self.place).setContentsMargins(0, 0, 0, 0)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([250, 800])
        layout.addWidget(self.split, 1)
        row = QHBoxLayout()
        self.pause = QToolButton(self)
        self.pause.setCheckable(True)
        self.pause.setToolTip(self.tr("Остановить или продолжить"))
        self.pause.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPause))
        self.pause.toggled.connect(self._pause)
        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        self.slider.setRange(0, 1000)
        self.slider.setToolTip(self.tr("Перемотать сценку или жест"))
        self.slider.sliderPressed.connect(lambda: self.pause.setChecked(True))
        self.slider.sliderMoved.connect(lambda value: self.stage is not None and self.stage.seek(value / 1000))
        self.time = QLabel(self)
        self.time.setMinimumWidth(self.time.fontMetrics().horizontalAdvance("00,0 / 00,0 c"))
        self.speed = QComboBox(self)
        for value in SPEEDS:
            self.speed.addItem(f"{value:g}×".replace(".", ","), value)
        self.speed.setCurrentIndex(SPEEDS.index(1.))
        self.speed.currentIndexChanged.connect(lambda: self.state.update(speed=self.speed.currentData()))
        self.size = QComboBox(self)
        for text, value in SIZES:
            self.size.addItem(text, value)
        self.size.setCurrentIndex([value for _, value in SIZES].index(self.state["size"]))
        self.size.currentIndexChanged.connect(self._resize_figure)
        self.series = QCheckBox(self.tr("Подряд"), self)
        self.series.setToolTip(self.tr("Показывать анимации раздела по очереди"))
        top = QCheckBox(self.tr("Поверх окон"), self)
        top.setChecked(True)
        top.toggled.connect(self._keep_on_top)
        self.pictures = QComboBox(self)
        self.pictures.setToolTip(self.tr("Картинка. Рамку для сценки можно обвести мышью прямо на ней"))
        self.pictures.activated.connect(self._choose_picture)
        for widget in (self.pause, self.slider, self.time, QLabel(self.tr("Скорость"), self), self.speed,
                       QLabel(self.tr("Рост"), self), self.size, self.series, top):
            row.addWidget(widget, 1 if widget is self.slider else 0)
        above = QVBoxLayout()
        above.addWidget(self.pictures, 0, Qt.AlignmentFlag.AlignLeft)
        self.place.layout().addLayout(above)
        layout.addLayout(row)
        self.message = QLabel(self)
        self.message.setWordWrap(True)
        self.message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.message)

    # Code -----------------------------------------------------------------------------------------

    def _look_for_changes(self):
        times = source_times()
        changed = {path for path in times.keys() | self._times.keys() if times.get(path) != self._times.get(path)}
        self._times = times
        if changed:
            self._changed |= changed
        elif self._changed:  # nothing was written since the last look, the save is complete
            changed, self._changed = self._changed, set()
            for path in changed:
                if path.parent.name == "skits" and path.stem not in {"__init__", "skit", "player"} and path.exists():
                    self.act = "skit:" + path.stem
            self._load(changed)

    def _load(self, changed=()):
        """Import the package afresh. The old modules return when the new ones do not work."""
        old = {name: module for name, module in sys.modules.items()
               if name == PACKAGE or name.startswith(PACKAGE + ".")}
        for name in old:
            del sys.modules[name]
        importlib.invalidate_caches()
        stage = None
        error_text = str
        try:
            module = importlib.import_module(PACKAGE + ".demos.animation_stage")
            error_text = module.error_text
            stage = module.AnimationStage(self.state, self.place)
            keys = [act.key for act in stage.acts]
            key = self.act if self.act in keys else keys[0]
            stage.resize(self.place.size())
            stage.show()
            stage.rehearse(key)
        except Exception as error:  # noqa: BLE001 - broken code is what this window is for
            traceback.print_exc()
            if stage is not None:
                stage.close_stage()
            for name in [name for name in sys.modules if name == PACKAGE or name.startswith(PACKAGE + ".")]:
                del sys.modules[name]
            sys.modules.update(old)
            if isinstance(error, SyntaxError):
                text = f"{Path(error.filename or '?').name}:{error.lineno} — {error.msg}"
            else:
                text = error_text(error)
            self._report(text, stale=self.stage is not None)
            return
        if self.stage is not None:
            self.stage.close_stage()
        self.stage, self.act = stage, key
        self.place.layout().addWidget(stage, 1)
        stage.picture_changed.connect(self._picture_changed)
        stage.failed.connect(self._report)
        stage.advanced.connect(self._advanced)
        stage.finished_round.connect(self._next)
        self._fill()
        self._picture_changed(self.state["picture"])
        stage.play(key)
        names = ", ".join(sorted(path.name for path in changed))
        self._say(self.tr("{0} — код загружен{1}").format(time.strftime("%H:%M:%S"), f": {names}" if names else ""))

    def _report(self, text, stale=False):
        self.message.setStyleSheet("color: #ffffff; background: #a52834; padding: 6px;")
        self.message.setText(self.tr("Ошибка: {0}").format(text) + (
            "\n" + self.tr("Пока играет последний рабочий вариант.") if stale else
            "\n" + self.tr("Анимация остановлена и запустится снова после исправления кода.")))
        print("ERROR", text, flush=True)

    def _say(self, text):
        self.message.setStyleSheet("")
        self.message.setText(text)
        print(text, flush=True)

    # Controls -------------------------------------------------------------------------------------

    def _fill(self):
        with QSignalBlocker(self.list):
            self.list.clear()
            group = None
            for act in self.stage.acts:
                if act.group != group:
                    group = act.group
                    title = QListWidgetItem(group, self.list)
                    title.setFlags(Qt.ItemFlag.NoItemFlags)
                    font = title.font()
                    font.setBold(True)
                    title.setFont(font)
                item = QListWidgetItem("   " + act.label, self.list)
                item.setData(Qt.ItemDataRole.UserRole, act.key)
                if act.key == self.act:
                    self.list.setCurrentItem(item)

    def _chosen(self, item, _previous=None):
        if item is not None and item.data(Qt.ItemDataRole.UserRole):
            self.act = item.data(Qt.ItemDataRole.UserRole)
            self.pause.setChecked(False)
            self._say("")
            self.stage.play(self.act)

    def _next(self):
        if not self.series.isChecked():
            return
        group = [act.key for act in self.stage.acts
                 if act.group == next(act.group for act in self.stage.acts if act.key == self.act)]
        key = group[(group.index(self.act) + 1) % len(group)]
        for row in range(self.list.count()):
            if self.list.item(row).data(Qt.ItemDataRole.UserRole) == key:
                self.list.setCurrentRow(row)

    def _advanced(self, elapsed, seconds):
        self.slider.setEnabled(seconds > 0)
        if seconds > 0 and not self.slider.isSliderDown():
            self.slider.setValue(round(1000 * elapsed / seconds))
        text = f"{elapsed:.1f} / {seconds:.1f} c" if seconds else f"{elapsed:.1f} c"
        self.time.setText(text.replace(".", ","))

    def _pause(self, paused):
        self.state["paused"] = paused
        icon = QStyle.StandardPixmap.SP_MediaPlay if paused else QStyle.StandardPixmap.SP_MediaPause
        self.pause.setIcon(self.style().standardIcon(icon))

    def _resize_figure(self):
        self.state["size"] = self.size.currentData()
        self.stage.play(self.act)

    def _keep_on_top(self, enabled):
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
        self.show()

    def _picture_changed(self, name):
        with QSignalBlocker(self.pictures):
            self.pictures.clear()
            for picture in self.stage.pictures:
                self.pictures.addItem(QCoreApplication.translate("AnimationPictures", picture.label), picture.name)
            if self.pictures.findData(name) < 0:
                self.pictures.addItem(Path(name).name, name)
            self.pictures.addItem(self.tr("Открыть свою…"), "")
            self.pictures.setCurrentIndex(self.pictures.findData(name))
        self._read(name)

    def _choose_picture(self):
        name = self.pictures.currentData()
        if not name:
            name, _ = QFileDialog.getOpenFileName(self, self.tr("Картинка для анимаций"), "",
                                                  self.tr("Изображения") + " (*.png *.jpg *.jpeg *.bmp *.webp)")
            if not name or QPixmap(name).isNull():
                self._picture_changed(self.state["picture"])
                return
        self.stage.show_picture(name)
        if self.act.startswith("skit:"):
            self.state["own"] = True  # the chosen picture stays, whatever the skit would like to have
        self.stage.play(self.act)

    def _read(self, name):
        """Text is recognized once for a picture, in a process of its own."""
        picture = next((picture for picture in self.stage.pictures if picture.name == name), None)
        if name in self.state["words"] or self._reader is not None or picture is not None and not picture.reader:
            return
        source, model = (str(picture.source), picture.reader) if picture else (name, "rapidocr_ppocrv5_cyrillic")
        self._reader = reader = QProcess(self)
        reader.finished.connect(lambda: self._words_read(name, reader))
        reader.errorOccurred.connect(lambda: self._words_read(name, reader))
        reader.start(sys.executable, ["-X", "utf8", "-B", "-m", PACKAGE + ".demos.read_words", source, model])
        self._say(self.tr("Читаю текст на картинке…"))

    def _words_read(self, name, reader):
        if self._reader is not reader:
            return
        self._reader = None
        reader.deleteLater()
        try:
            lines = json.loads(bytes(reader.readAllStandardOutput()).decode("utf-8"))["lines"]
        except (ValueError, KeyError):
            print(bytes(reader.readAllStandardError()).decode("utf-8", "replace")[-600:], flush=True)
            self.state["words"][name] = []
            self._say(self.tr("Текст не распознан: компонент распознавания не установлен или не ответил."))
            return
        self.state["words"][name] = [(line["text"], line["score"], line["quad"]) for line in lines]
        self._say(self.tr("Прочитано строк: {0}").format(len(lines)))
        if self.state["picture"] == name:
            self.stage.play(self.act)
        elif self.stage is not None:
            self._read(self.state["picture"])

    def closeEvent(self, event):
        self._watch.stop()
        if self._reader is not None:
            reader, self._reader = self._reader, None
            reader.kill()
            reader.waitForFinished(1000)
        if self.stage is not None:
            self.stage.close_stage()
        super().closeEvent(event)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--picture", default="tomatoes", help="a name from animation_pictures.py or a file")
    parser.add_argument("--act", default="look:inside")
    parser.add_argument("--geometry", help="x,y,width,height of the window")
    arguments = parser.parse_args()
    sys.dont_write_bytecode = True
    app = QApplication(sys.argv[:1])
    stand = AnimationStand(arguments.picture, arguments.act)

    def report(kind, value, trace):
        # An error inside the figure's own paint code comes here and not to the guard of the stage.
        traceback.print_exception(kind, value, trace)
        stand._report(f"{kind.__name__}: {value}")

    sys.excepthook = report
    # Beside the chat the person writes in, without taking the keyboard from it.
    room = app.primaryScreen().availableGeometry()
    stand.resize(min(stand.width(), room.width() - 40), min(stand.height(), room.height() - 60))
    stand.move(room.right() - stand.width() - 20, room.top() + 40)
    if arguments.geometry:
        stand.setGeometry(*map(int, arguments.geometry.split(",")))
    stand.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    stand.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

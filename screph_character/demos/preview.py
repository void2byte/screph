"""Standalone character playground: drag a color onto a limb, try its commands."""
import argparse
import hashlib
import json
from pathlib import Path

from PySide6.QtCore import QMimeData, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDrag, QPalette, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from screph_character.demos.interaction_playground import InteractionArena
from screph_character import CHARACTER_NAME
from screph_character.paths import NARRATION_ROOT


class ColorChip(QPushButton):
    def __init__(self, color, parent=None):
        super().__init__(parent)
        self.color = QColor(color)
        self.setFixedSize(38, 38)
        self.setAccessibleName(self.tr("Перетащить цвет {0}").format(color))
        self.setToolTip(self.tr("Перетащите цвет на робота, чтобы перекрасить корпус"))
        self.setStyleSheet(f"background:{color};border:2px solid #ffffff;border-radius:19px;")

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton:
            mime = QMimeData(); mime.setColorData(self.color)
            drag = QDrag(self); drag.setMimeData(mime)
            pixmap = QPixmap(24, 24); pixmap.fill(self.color); drag.setPixmap(pixmap)
            drag.exec(Qt.DropAction.CopyAction)


class Playground(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(self.tr("{0} — персонаж программы Screph").format(CHARACTER_NAME))
        self.resize(940, 770)
        self.setMinimumSize(720, 680)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 26, 32, 24)
        eyebrow = QLabel(self.tr("SCREPH / ПЕРСОНАЖ"))
        eyebrow.setStyleSheet("color:#aeb3b7;font-weight:600;letter-spacing:2px;")
        layout.addWidget(eyebrow)
        title = QLabel(self.tr("{0} среди элементов интерфейса").format(CHARACTER_NAME))
        title.setStyleSheet("font-size:26px;font-weight:650;")
        layout.addWidget(title)
        caption = QLabel(self.tr("Нажмите выше или ниже — робот полетит на джетпаке. Панель можно перетащить ему навстречу."))
        caption.setWordWrap(True); caption.setStyleSheet("color:#b4c0cc;font-size:14px;")
        layout.addWidget(caption)
        self.arena = InteractionArena(self)
        self.actor = self.arena.actor
        scene_row = QHBoxLayout()
        self.scene_combo = QComboBox(self); self.scene_combo.setObjectName("robotInteractionScene")
        self.scene_combo.setAccessibleName(self.tr("Ситуация взаимодействия"))
        for key in self.arena.SCENES:
            self.scene_combo.addItem(self.arena.scene_title(key), key)
        self.scene_combo.setCurrentIndex(self.scene_combo.findData("jetpack"))
        self.scene_combo.currentIndexChanged.connect(self._select_scene)
        scene_row.addWidget(self.scene_combo, 1)
        show_all = QPushButton(self.tr("Все ситуации")); show_all.setObjectName("robotAllInteractions")
        show_all.clicked.connect(self._show_all)
        scene_row.addWidget(show_all)
        self.auto_walk = QCheckBox(self.tr("Автопрогулка")); self.auto_walk.setChecked(True)
        self.auto_walk.setObjectName("robotAutoWalk")
        self.auto_walk.toggled.connect(lambda value: setattr(self.arena, "auto_walk", value))
        self.arena.autoWalkChanged.connect(self.auto_walk.setChecked)
        scene_row.addWidget(self.auto_walk)
        self.motion_status = QLabel(self.tr("Готов")); self.motion_status.setMinimumWidth(170)
        self.arena.statusChanged.connect(self.motion_status.setText)
        self.arena.sceneChanged.connect(self._scene_changed)
        scene_row.addWidget(self.motion_status)
        layout.addLayout(scene_row)
        layout.addWidget(self.arena, 1)
        chips = QHBoxLayout()
        chips.addWidget(QLabel(self.tr("Ракурс")))
        self.facing_combo = QComboBox(self); self.facing_combo.setObjectName("robotFacingView")
        self.facing_combo.setAccessibleName(self.tr("Положение корпуса и головы"))
        for label, key in ((self.tr("Автоматически"), "auto"), (self.tr("Анфас"), "front"),
                           (self.tr("Профиль влево"), "left"), (self.tr("Профиль вправо"), "right"),
                           (self.tr("Через плечо"), "shoulder")):
            self.facing_combo.addItem(label, key)
        self.facing_combo.currentIndexChanged.connect(lambda: self.actor.set_facing(self.facing_combo.currentData()))
        chips.addWidget(self.facing_combo)
        self.power_button = QPushButton(self.tr("Выключить"), self)
        self.power_button.setObjectName("robotPower")
        self.power_button.setAccessibleName(self.tr("Включить или выключить персонажа"))
        self.power_button.setToolTip(self.tr("Включение и выключение экрана со вспышкой, полоской и белой точкой"))
        self.power_button.setMinimumHeight(34)
        self.power_button.clicked.connect(self._toggle_power)
        self.actor.powerChanged.connect(self._power_changed)
        chips.addWidget(self.power_button); chips.addStretch(1)
        for color in self.actor.palette_colors:
            chips.addWidget(ColorChip(color, self))
        layout.addLayout(chips)
        buttons = QHBoxLayout()
        callbacks = [
            (self.tr("Приветствие"), "robotWave", lambda: self.actor.wave()),
            (self.tr("Прыжок"), "robotJump", self.jump),
            (self.tr("Указать"), "robotPoint", self.point),
            (self.tr("Радость"), "robotCelebrate", lambda: self.actor.celebrate()),
            (self.tr("Палец вверх"), "robotThumb", lambda: self.actor.gesture("thumbs_up")),
            (self.tr("Победа"), "robotPeace", lambda: self.actor.gesture("peace")),
            (self.tr("Сбросить"), "robotReset", self.reset),
        ]
        for label, name, callback in callbacks:
            button = QPushButton(label); button.setObjectName(name)
            button.setMinimumHeight(34); button.clicked.connect(callback)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        emotions = QHBoxLayout()
        for text, value in [(self.tr("Спокойствие"),"friendly"),(self.tr("Радость"),"happy"),
                            (self.tr("Интерес"),"curious"),(self.tr("Удивление"),"surprised"),
                            (self.tr("Внимание"),"focused"),(self.tr("Сон"),"sleepy")]:
            button = QPushButton(text); button.setObjectName("emotion_"+value)
            button.setMinimumHeight(34)
            button.clicked.connect(lambda checked=False,name=value:self.actor.emotion(name))
            emotions.addWidget(button)
        layout.addLayout(emotions)
        self._speech_controls(layout)
        QTimer.singleShot(100, self.reset)

    def _toggle_power(self):
        enabled = self.actor.power.state in {"off", "stopping"}
        if not enabled:
            self.player.pause()
        self.actor.set_power(enabled)

    def _power_changed(self, state):
        self.power_button.setText({"on":self.tr("Выключить"), "off":self.tr("Включить"),
                                   "starting":self.tr("Включение…"), "stopping":self.tr("Выключение…")}[state])
        self.power_button.setEnabled(state in {"on", "off"})
        if state == "on":
            self.arena.set_scene(self.scene_combo.currentData())

    def _scene_changed(self, key):
        self.scene_combo.blockSignals(True)
        self.scene_combo.setCurrentIndex(self.scene_combo.findData(key))
        self.scene_combo.blockSignals(False)

    def _show_all(self):
        self.auto_walk.setChecked(False)
        self.arena.start_showcase()

    def _select_scene(self):
        self.arena.showcase.clear()
        self.arena.set_scene(self.scene_combo.currentData())

    def _speech_controls(self, layout):
        root = NARRATION_ROOT
        clips = json.loads((root / "manifest.json").read_text(encoding="utf-8"))["clips"]
        clip = next(iter(clips.values()))
        path = (root / clip["file"]).resolve(strict=True)
        if not path.is_relative_to(root.resolve()) or hashlib.sha256(path.read_bytes()).hexdigest() != clip["sha256"]:
            raise ValueError("Narration file integrity mismatch")
        self.audio_output = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio_output)
        self.actor.bind_audio(self.player, [path])
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        row = QHBoxLayout()
        play = QPushButton(self.tr("Слушать речь")); play.setObjectName("robotSpeak")
        play.clicked.connect(self.player.play)
        pause = QPushButton(self.tr("Пауза")); pause.setObjectName("robotSpeechPause")
        pause.clicked.connect(self.player.pause)
        stop = QPushButton(self.tr("Стоп")); stop.setObjectName("robotSpeechStop")
        stop.clicked.connect(self.player.stop)
        for button in (play, pause, stop):
            button.setMinimumHeight(34)
            row.addWidget(button)
        self.speech_seek = QSlider(Qt.Orientation.Horizontal)
        self.speech_seek.setObjectName("robotSpeechPosition")
        self.speech_seek.setAccessibleName(self.tr("Позиция воспроизведения речи"))
        self.speech_seek.setRange(0, round(clip["duration_seconds"] * 1000))
        self.speech_seek.setTracking(False)
        self.speech_seek.valueChanged.connect(self.player.setPosition)
        self.player.positionChanged.connect(self._speech_position)
        row.addWidget(self.speech_seek, 1)
        layout.addLayout(row)
        self.speech_status = QLabel(self.tr("Рот следует речи и закрывается в паузах. «Слушать речь» продолжает воспроизведение."))
        self.speech_status.setWordWrap(True)
        self.speech_status.setStyleSheet("color:#82929e;font-size:12px;")
        self.player.errorOccurred.connect(lambda code, message: self.speech_status.setText(message))
        layout.addWidget(self.speech_status)

    def _speech_position(self, position):
        if not self.speech_seek.isSliderDown():
            self.speech_seek.blockSignals(True)
            self.speech_seek.setValue(position)
            self.speech_seek.blockSignals(False)

    def reset(self):
        self._select_scene()
        self.actor.tint(self.actor.palette_colors[0])

    def jump(self):
        x = self.actor.width()*.78 if self.actor.robot.x() < self.actor.width()*.55 else self.actor.width()*.22
        self.actor.jump_to(QPointF(x, self.arena.floor-self.actor.FOOT_Y*self.actor.robot.scale()))

    def point(self):
        self.actor.point_at(lambda: self.actor.robot.pos()+QPointF(-100, -50)*self.actor.robot.scale())

    def closeEvent(self, event):
        self.player.stop()
        self.arena.close()
        super().closeEvent(event)


def configure_preview(app):
    app.setStyle("Fusion")
    palette = QPalette()
    for role, color in [(QPalette.Window,"#17232e"),(QPalette.WindowText,"#edf3f6"),
                        (QPalette.Base,"#17232e"),(QPalette.Text,"#edf3f6"),
                        (QPalette.Button,"#293a48"),(QPalette.ButtonText,"#edf3f6"),
                        (QPalette.Highlight,"#70d7c1")]:
        palette.setColor(role,QColor(color))
    app.setPalette(palette)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--small", action="store_true", help="Capture at the minimum supported size")
    parser.add_argument("--presentation", action="store_true", help="Show widget carrying, pushes and depth flight")
    args = parser.parse_args()
    app = QApplication([])
    configure_preview(app)
    if args.presentation:
        from screph_character.demos.presentation_playground import PresentationPlayground
        window = PresentationPlayground()
    else:
        window = Playground()
    window.show()
    if args.small:
        window.resize(window.minimumSize())
    if args.snapshot:
        def capture():
            if not window.grab().save(str(args.snapshot)):
                raise RuntimeError("Screenshot failed")
            window.close(); app.quit()
        QTimer.singleShot(1000, capture)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

"""Actual Qt controls as movable scenery; every reaction is chosen by the engine."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFrame, QLabel, QLineEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget

from screph_character.robot_actor import RobotActor


class MovablePanel(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("robotMovablePanel")
        self.setProperty("robotObstacle", True)
        self.setProperty("robotKind", "panel")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        layout = QVBoxLayout(self)
        label = QLabel(self.tr("Панель"), self)
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(label)
        self.grip = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.grip = event.position().toPoint()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.grip is not None and event.buttons() & Qt.MouseButton.LeftButton:
            target = self.pos()+event.position().toPoint()-self.grip
            self.move(max(0, min(self.parentWidget().width()-self.width(), target.x())),
                      max(0, min(self.parentWidget().height()-self.height(), target.y())))
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self.grip = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        super().mouseReleaseEvent(event)


class InteractionArena(QWidget):
    statusChanged = Signal(str)
    sceneFinished = Signal(str)
    sceneChanged = Signal(str)
    autoWalkChanged = Signal(bool)
    SCENES = ("mixed", "jetpack", "step", "hop", "detour", "duck", "brake", "bump", "stumble", "head", "blocked", "edge", "press")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("robotInteractionArena")
        self.setMinimumSize(650, 340)
        self.setAutoFillBackground(True)
        self.setAcceptDrops(True)
        self.panel = MovablePanel(self)
        self.panel.setStyleSheet("QFrame#robotMovablePanel {background:#344854;border:1px solid #71848e;border-radius:8px;}")
        self.button = QPushButton(self.tr("Кнопка"), self)
        self.button.setObjectName("robotObstacleButton")
        self.button.setStyleSheet("background:#425563;border:1px solid #aeb3b7;border-radius:6px;")
        self.button.clicked.connect(self._pressed)
        self.click_count = 0
        self.bar = QProgressBar(self)
        self.bar.setObjectName("robotLowThreshold")
        self.bar.setValue(65); self.bar.setTextVisible(False)
        self.field = QLineEdit(self.tr("Поле ввода"), self)
        self.field.setObjectName("robotOverheadField")
        self.field.setStyleSheet("background:#324753;border:1px solid #71848e;border-radius:4px;padding:3px;")
        self.obstacles = (self.panel, self.button, self.bar, self.field)
        self.actor = RobotActor(self, base_scale=1.65)
        self.actor.interactionChanged.connect(self._interaction)
        self.actor.show(); self.actor.raise_()
        self.scene_key = "mixed"
        self.scene_elapsed = 0.0
        self.triggered = False
        self.scene_running = False
        self._auto_walk = True
        self.idle_for = 0.0
        self.goal = None
        self.events = []
        self.showcase = []
        self.flight_leg = 0
        self.flight_hold = 0.0
        self._last_flight_phase = ""
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(lambda: self.advance_scene(.033))
        self.timer.start()

    @property
    def floor(self):
        return self.height()-24

    @property
    def auto_walk(self):
        return self._auto_walk

    @auto_walk.setter
    def auto_walk(self, enabled):
        enabled = bool(enabled)
        if enabled != self._auto_walk:
            self._auto_walk = enabled
            self.autoWalkChanged.emit(enabled)

    def scene_title(self, key):
        return {"mixed":self.tr("Свободная прогулка"), "step":self.tr("Перешагнуть порог"),
                "jetpack":self.tr("Джетпак: взлёт и спуск"),
                "hop":self.tr("Перепрыгнуть кнопку"), "detour":self.tr("Обойти панель"),
                "duck":self.tr("Пройти пригнувшись"), "brake":self.tr("Затормозить перед препятствием"),
                "bump":self.tr("Столкнуться с появившейся кнопкой"), "stumble":self.tr("Споткнуться о порог"),
                "head":self.tr("Удариться головой"), "blocked":self.tr("Дождаться открытия прохода"),
                "edge":self.tr("Удержаться у края"), "press":self.tr("Уступить нажатию")}[key]

    def _pressed(self):
        self.click_count += 1
        self.button.setText(self.tr("Нажатий: {0}").format(self.click_count))

    def set_scene(self, key, *, start=True):
        if key not in self.SCENES:
            raise ValueError(key)
        self.scene_key, self.scene_elapsed, self.triggered = key, 0.0, False
        self.scene_running, self.idle_for = start, 0.0
        self.flight_leg, self.flight_hold = 0, 0.0
        self._last_flight_phase = ""
        self.events.clear()
        for widget in self.obstacles:
            widget.hide()
        floor, center = self.floor, self.width()/2
        self.panel.setGeometry(round(center-85), round(floor-155), 170, 155)
        self.button.setGeometry(round(center-36), round(floor-63), 72, 63)
        self.bar.setGeometry(round(center-22), round(floor-17), 44, 17)
        self.field.setGeometry(round(center-100), round(floor-self.actor.body.height*.68-35), 200, 35)
        self.field.setText(self.tr("Поле ввода"))
        if key == "mixed":
            self.bar.move(round(self.width()*.27), round(floor-17)); self.bar.show()
            self.button.move(round(self.width()*.56), round(floor-52)); self.button.resize(68, 52); self.button.show()
            self.panel.setGeometry(round(self.width()*.75), 24, 120, 96); self.panel.show()
        elif key == "step": self.bar.show()
        elif key == "hop": self.button.show()
        elif key == "detour": self.panel.show()
        elif key == "duck": self.field.show()
        elif key == "blocked":
            self.panel.setGeometry(round(center-25), 0, 50, self.height()); self.panel.show()
        elif key == "press":
            self.button.setGeometry(129, round(floor-70), 115, 34); self.button.show()
        self.actor.world.dirty = True
        self.actor.command("idle")
        self.actor.clear_emotion()
        self.actor.place(QPointF(85, floor-self.actor.FOOT_Y*self.actor.robot.scale()))
        self.actor.raise_()
        self.goal = QPointF(self.width()-80, floor)
        if key == "jetpack":
            self.actor.place(QPointF(center, floor-self.actor.FOOT_Y*self.actor.robot.scale()))
            self.goal = QPointF(center, self.actor.body.height+22)
        if key == "edge": self.goal.setX(self.width()+90)
        if start and key != "press":
            self.actor.walk_feet_to(self.goal, speed=90 if key == "jetpack" else 185)
        self.statusChanged.emit(self.scene_title(key))
        self.sceneChanged.emit(key)
        self.update()

    def _interaction(self, action, key):
        self.events.append({"action":action, "obstacle":key, "time":round(self.scene_elapsed,3)})
        label = {"walk":self.tr("Идёт"), "step_over":self.tr("Перешагивает"),
                 "hop_over":self.tr("Перепрыгивает"), "duck_under":self.tr("Пригибается"),
                 "detour":self.tr("Обходит"), "brake":self.tr("Тормозит"),
                 "bump":self.tr("Столкновение"), "head_bump":self.tr("Ударился головой"),
                 "stumble":self.tr("Споткнулся"), "recover":self.tr("Восстанавливает равновесие"),
                 "edge_balance":self.tr("Удерживается у края"), "blocked":self.tr("Ждёт свободного пути"),
                 "yield":self.tr("Уступает нажатию"), "landing":self.tr("Приземляется"),
                 "replan":self.tr("Путь изменился"), "arrived":self.tr("Пришёл"),
                 "goal_adjusted":self.tr("Выбрал доступное место")}.get(action, "")
        if label:
            self.statusChanged.emit(label)

    def advance_scene(self, seconds):
        if not self.actor.power.powered:
            return
        self.scene_elapsed += seconds
        key, feet = self.scene_key, self.actor.motion.position
        flight_phase = self.actor.motion.frame.flight_phase
        if flight_phase and flight_phase != self._last_flight_phase:
            self._last_flight_phase = flight_phase
            self.statusChanged.emit({"ignite":self.tr("Запускает джетпак"),
                                     "accelerate":self.tr("Разгоняется"),
                                     "cruise":self.tr("Летит"),
                                     "brake":self.tr("Тормозит в полёте"),
                                     "settle":self.tr("Стабилизируется"),
                                     "hover":self.tr("Зависает")}.get(flight_phase, self.tr("Летит")))
        if key == "jetpack" and self.scene_running and not self.actor.busy:
            self.flight_hold += seconds
            if self.flight_hold > .85 and self.flight_leg == 0:
                self.flight_leg = 1
                self.goal = QPointF(self.width()/2, self.floor)
                self.actor.walk_feet_to(self.goal, speed=90)
                self.flight_hold = 0.0
                self.update()
            elif self.flight_leg == 0:
                return
        if self.scene_running and not self.triggered:
            if key in {"brake","bump","stumble","head"} and feet.x > self.width()/2-110:
                if key == "brake":
                    self.button.setGeometry(round(feet.x+self.actor.body.half_width+12), round(feet.y-65), 72, 65)
                    self.button.show()
                elif key == "bump":
                    self.button.setGeometry(round(feet.x+8), round(feet.y-self.actor.body.height*.75), 72, 60)
                    self.button.show()
                elif key == "stumble":
                    self.bar.setGeometry(round(feet.x+4), round(feet.y-9), 32, 12); self.bar.show()
                else:
                    self.field.clear()
                    self.field.setGeometry(round(feet.x-26), round(feet.y-self.actor.body.height+3), 95, 13)
                    self.field.show()
                self.triggered = True
                self.actor.raise_()
            elif key == "blocked" and self.scene_elapsed > 1.5:
                self.panel.hide(); self.triggered = True
            elif key == "press" and self.scene_elapsed > .65:
                # Exercise the actual button event path, including its normal click.
                from PySide6.QtTest import QTest
                QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
                self.triggered = True
        if self.scene_running and not self.actor.busy:
            complete = self.actor.motion.reached or key == "press" and self.triggered
            if complete and self.scene_elapsed > .8:
                self.idle_for += seconds
                if self.idle_for > .75:
                    self.scene_running = False
                    self.sceneFinished.emit(key)
            else:
                self.idle_for = 0
        elif not self.scene_running:
            self.idle_for += seconds
            if self.showcase and self.idle_for > .8:
                self.set_scene(self.showcase.pop(0))
            elif self.auto_walk and not self.showcase and self.idle_for > 2.5:
                if key == "jetpack":
                    self.set_scene("jetpack")
                    return
                destination = QPointF(85 if feet.x > self.width()/2 else self.width()-85, self.floor)
                self.actor.walk_feet_to(destination, speed=110)
                self.scene_running = True
                self.idle_for = 0

    def start_showcase(self):
        self.auto_walk = False
        self.showcase = list(self.SCENES[2:])
        self.set_scene("jetpack")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.auto_walk = False
            self.showcase.clear()
            self.scene_running = False
            self.goal = event.position()
            self.actor.walk_feet_to(self.goal, speed=150)
            self.update()
        super().mousePressEvent(event)

    def dragEnterEvent(self, event):
        event.setAccepted(event.mimeData().hasColor())

    def dropEvent(self, event):
        if event.mimeData().hasColor() and self.actor.robot.sceneBoundingRect().contains(event.position()):
            self.actor.tint(QColor(event.mimeData().colorData()))
            event.acceptProposedAction()
        else:
            event.ignore()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "actor"):
            self.actor.setGeometry(self.rect())

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#49606c"), 1, Qt.PenStyle.DashLine))
        painter.drawLine(16, self.floor, self.width()-16, self.floor)
        if self.goal is not None:
            painter.setPen(QPen(QColor("#aeb3b7"), 1.2))
            painter.drawEllipse(self.goal, 4, 4)
        painter.end()

    def close(self):
        self.timer.stop()
        self.actor.stop()
        return super().close()

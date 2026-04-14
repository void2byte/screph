from PySide6.QtCore import QObject, QPoint, QTimer, QEvent
from PySide6.QtGui import QGuiApplication


class WidgetPositioningHelper(QObject):
    """Помощник для позиционирования и удержания виджета в пределах окна-родителя.

    Возможности:
    - Размещение виджета рядом с курсором с учётом границ окна/экрана
    - Автокоррекция позиции при изменении размеров/перемещении родителя
    - Автокоррекция позиции при изменении размеров самого виджета
    """

    def __init__(self, widget, parent=None, offset: QPoint = QPoint(12, 12)):
        super().__init__(widget)
        self.widget = widget
        self.parent = parent or widget.parentWidget()
        self.offset = offset
        # Слушаем события родителя и самого виджета
        if self.parent:
            self.parent.installEventFilter(self)
        self.widget.installEventFilter(self)

    @classmethod
    def install(cls, widget, parent=None, offset: QPoint = QPoint(12, 12)):
        """Устанавливает помощник на переданный виджет и возвращает экземпляр помощника."""
        return cls(widget=widget, parent=parent, offset=offset)

    def eventFilter(self, obj, event):
        try:
            if (
                obj is self.parent
                and event
                and event.type() in (QEvent.Resize, QEvent.Move)
            ):
                QTimer.singleShot(0, self.clamp_to_parent)
            elif obj is self.widget and event and event.type() == QEvent.Resize:
                QTimer.singleShot(0, self.clamp_to_parent)
        except Exception:
            pass
        return False

    def clamp_to_parent(self):
        """Перемещает виджет так, чтобы он полностью находился внутри окна-родителя."""
        try:
            parent = self.parent or self.widget.parentWidget()
            if not parent:
                return
            x, y = self.widget.x(), self.widget.y()
            pw, ph = parent.width(), parent.height()
            ww, wh = self.widget.width(), self.widget.height()
            max_x = max(0, pw - ww)
            max_y = max(0, ph - wh)
            nx = min(max(0, x), max_x)
            ny = min(max(0, y), max_y)
            if nx != x or ny != y:
                self.widget.move(nx, ny)
        except Exception:
            pass

    @staticmethod
    def compute_safe_local_pos(
        global_pos, widget, parent=None, offset: QPoint = QPoint(12, 12)
    ):
        """Вычисляет безопасную локальную позицию (в координатах родителя),
        чтобы виджет появился рядом с курсором и не выходил за границы окна.
        Если родителя нет, выполняется кламп по экрану (глобальные координаты).
        """
        try:
            size = widget.sizeHint() if widget.sizeHint().isValid() else widget.size()
            if parent:
                lp = parent.mapFromGlobal(global_pos)
                lx = int(lp.x() + offset.x())
                ly = int(lp.y() + offset.y())
                max_x = max(0, parent.width() - size.width())
                max_y = max(0, parent.height() - size.height())
                if lx > max_x:
                    lx = max_x
                if ly > max_y:
                    ly = max_y
                if lx < 0:
                    lx = 0
                if ly < 0:
                    ly = 0
                return QPoint(lx, ly)
            # Fallback: глобальные координаты с клампом по экрану
            screen = (
                QGuiApplication.screenAt(global_pos) or QGuiApplication.primaryScreen()
            )
            srect = screen.availableGeometry() if screen else None
            gx = int(global_pos.x() + offset.x())
            gy = int(global_pos.y() + offset.y())
            if srect:
                if gx + size.width() > srect.right():
                    gx = srect.right() - size.width()
                if gy + size.height() > srect.bottom():
                    gy = srect.bottom() - size.height()
                if gx < srect.left():
                    gx = srect.left()
                if gy < srect.top():
                    gy = srect.top()
            return QPoint(gx, gy)
        except Exception:
            # В случае ошибки возвращаем исходную позицию, переведённую в координаты родителя при наличии
            try:
                return parent.mapFromGlobal(global_pos) if parent else global_pos
            except Exception:
                return global_pos

    @staticmethod
    def compute_smart_local_pos(
        global_pos, widget, parent=None, offset: QPoint = QPoint(12, 12)
    ):
        """Умный выбор стороны появления относительно курсора: справа/слева/снизу/сверху.
        Выбирает сторону, где больше доступного пространства внутри родителя. Возвращает локальные координаты.
        """
        try:
            size = widget.sizeHint() if widget.sizeHint().isValid() else widget.size()
            if parent is None:
                # Падение назад на обычный кламп по экрану
                return WidgetPositioningHelper.compute_safe_local_pos(
                    global_pos, widget, parent, offset
                )
            lp = parent.mapFromGlobal(global_pos)
            pw, ph = parent.width(), parent.height()
            ww, wh = max(1, size.width()), max(1, size.height())
            # Доступные области
            space_right = pw - lp.x() - ww
            space_left = lp.x() - ww
            space_bottom = ph - lp.y() - wh
            space_top = lp.y() - wh
            candidates = [
                (space_right, QPoint(lp.x() + offset.x(), lp.y() + offset.y())),
                (
                    space_left,
                    QPoint(max(0, lp.x() - ww - offset.x()), lp.y() + offset.y()),
                ),
                (space_bottom, QPoint(lp.x() + offset.x(), lp.y() + offset.y())),
                (
                    space_top,
                    QPoint(lp.x() + offset.x(), max(0, lp.y() - wh - offset.y())),
                ),
            ]
            # Выбираем максимальное доступное пространство
            candidates.sort(key=lambda x: x[0], reverse=True)
            pos = candidates[0][1]
            # Финальный кламп внутрь родителя
            max_x = max(0, pw - ww)
            max_y = max(0, ph - wh)
            pos.setX(min(max(0, pos.x()), max_x))
            pos.setY(min(max(0, pos.y()), max_y))
            return pos
        except Exception:
            return WidgetPositioningHelper.compute_safe_local_pos(
                global_pos, widget, parent, offset
            )

    @staticmethod
    def place_near_rect(rect, widget, parent=None, offset: QPoint = QPoint(12, 12)):
        """Вычисляет локальную позицию рядом с прямоугольником (например, границы элемента).
        Ставит виджет у правого нижнего угла rect с клампом внутри родителя.
        """
        try:
            if parent is None:
                # Для простоты: используем нижний правый угол как глобальную позицию
                global_pos = rect.bottomRight()
                return WidgetPositioningHelper.compute_safe_local_pos(
                    global_pos, widget, parent, offset
                )
            # В локальных координатах родителя
            lx = int(rect.right() + offset.x())
            ly = int(rect.bottom() + offset.y())
            size = widget.sizeHint() if widget.sizeHint().isValid() else widget.size()
            ww, wh = max(1, size.width()), max(1, size.height())
            pw, ph = parent.width(), parent.height()
            max_x = max(0, pw - ww)
            max_y = max(0, ph - wh)
            lx = min(max(0, lx), max_x)
            ly = min(max(0, ly), max_y)
            return QPoint(lx, ly)
        except Exception:
            try:
                # Если rect глобальный
                global_pos = rect.bottomRight()
                return WidgetPositioningHelper.compute_safe_local_pos(
                    global_pos, widget, parent, offset
                )
            except Exception:
                return QPoint(0, 0)

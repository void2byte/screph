"""
Глобальный фильтр событий для отключения изменения значений колесом мыши.

Решает проблему: когда пользователь скроллит интерфейс и курсор попадает
на QSpinBox, QComboBox и т.п., колесо мыши изменяет значение
виджета вместо прокрутки страницы.

Использование:
    from gui.wheel_event_filter import WheelEventFilter, apply_wheel_filter_to_app

    # Применить ко всему приложению
    app = QApplication(sys.argv)
    apply_wheel_filter_to_app(app)

    # Или к отдельному виджету
    filter = WheelEventFilter()
    widget.installEventFilter(filter)
    widget.setFocusPolicy(Qt.StrongFocus)
"""

import logging
from PySide6.QtCore import QObject, QEvent, Qt
from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QApplication, QWidget

logger = logging.getLogger(__name__)

# Типы виджетов, для которых блокируется скролл
WHEEL_BLOCKED_WIDGETS = (
    QAbstractSpinBox,  # QSpinBox, QDoubleSpinBox, QDateTimeEdit, etc.
    QComboBox,
)


class WheelEventFilter(QObject):
    """
    Фильтр событий, блокирующий изменение значений колесом мыши
    для виджетов независимо от фокуса.

    Работает для:
    - QSpinBox, QDoubleSpinBox
    - QComboBox
    - QDateTimeEdit, QTimeEdit, QDateEdit
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._blocked_count = 0

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        """
        Фильтрует события колеса мыши.

        Returns:
            True если событие заблокировано (не должно обрабатываться виджетом)
            False если событие должно быть обработано нормально
        """
        if not isinstance(obj, QObject) or not isinstance(event, QEvent):
            return False

        if event.type() == QEvent.Wheel:
            if isinstance(obj, WHEEL_BLOCKED_WIDGETS):
                event.ignore()
                self._blocked_count += 1
                if self._blocked_count % 100 == 1:
                    logger.debug(
                        f"[WheelFilter] Заблокировано {self._blocked_count} событий скролла"
                    )
                return True

        return False

    def get_blocked_count(self) -> int:
        """Возвращает количество заблокированных событий (для отладки)."""
        return self._blocked_count


def apply_wheel_filter_to_widget(
    widget: QWidget, filter_instance: WheelEventFilter = None
):
    """
    Применяет фильтр колеса мыши к виджету и всем его дочерним элементам.

    Args:
        widget: Корневой виджет
        filter_instance: Экземпляр фильтра (если None, создаётся новый)

    Returns:
        Количество виджетов, к которым применён фильтр
    """
    if filter_instance is None:
        filter_instance = WheelEventFilter(widget)

    count = 0

    # Находим все дочерние виджеты нужных типов
    for child in widget.findChildren(QWidget):
        if isinstance(child, WHEEL_BLOCKED_WIDGETS):
            child.installEventFilter(filter_instance)
            count += 1

    # Также проверяем сам виджет
    if isinstance(widget, WHEEL_BLOCKED_WIDGETS):
        widget.installEventFilter(filter_instance)
        count += 1

    logger.debug(f"[WheelFilter] Фильтр применён к {count} виджетам")
    return count


def apply_wheel_filter_to_app(app: QApplication):
    """
    Применяет глобальный фильтр ко всему приложению.

    Фильтр будет автоматически применяться ко всем новым виджетам.

    Args:
        app: Экземпляр QApplication

    Returns:
        Экземпляр глобального фильтра
    """
    global_filter = WheelEventFilter(app)
    app.installEventFilter(global_filter)

    total_count = 0
    for widget in app.allWidgets():
        if isinstance(widget, WHEEL_BLOCKED_WIDGETS):
            total_count += 1

    logger.info(
        f"[WheelFilter] Глобальный фильтр установлен. Настроено {total_count} виджетов."
    )
    return global_filter


class WheelBlockingMixin:
    """
    Mixin для виджетов, которые нужно защитить от случайного скролла.

    Использование:
        class MySpinBox(WheelBlockingMixin, QSpinBox):
            pass
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def wheelEvent(self, event):
        event.ignore()

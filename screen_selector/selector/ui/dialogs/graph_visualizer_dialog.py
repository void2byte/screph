import logging
from PySide6.QtWidgets import QDialog, QVBoxLayout, QPushButton, QSizePolicy, QFrame
import matplotlib

matplotlib.use("Qt5Agg")  # Использование бэкенда Qt5
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure

logger = logging.getLogger(__name__)


class GraphVisualizerWindow(QDialog):
    """
    Окно для визуализации графа элементов.
    """

    def __init__(self, graph_manager, parent=None):
        super().__init__(parent)
        self.graph_manager = graph_manager

        # Настройки окна
        self.setWindowTitle(self.tr("Визуализация иерархии элементов"))
        self.setGeometry(100, 100, 800, 600)
        self.setMinimumSize(400, 300)

        # Создаем основной макет
        layout = QVBoxLayout(self)

        # Создаем фигуру matplotlib и холст
        self.figure = Figure(figsize=(8, 6), dpi=100)
        self.canvas = FigureCanvas(self.figure)

        # Устанавливаем политику размера, чтобы холст расширялся при изменении размера окна
        size_policy = QSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.canvas.setSizePolicy(size_policy)

        # Создаем фрейм для холста
        frame = QFrame()
        frame_layout = QVBoxLayout(frame)
        frame_layout.addWidget(self.canvas)
        frame.setFrameShape(QFrame.Shape.StyledPanel)

        # Добавляем фрейм в макет
        layout.addWidget(frame)

        # Кнопка закрытия
        self.close_button = QPushButton()
        self.close_button.clicked.connect(self.close)
        layout.addWidget(self.close_button)

        self.retranslate_ui()

        # Отображаем граф
        self.visualize_graph()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Визуализация иерархии элементов"))
        self.close_button.setText(self.tr("Закрыть"))

    def visualize_graph(self):
        """
        Отрисовывает граф с помощью NetworkX и Matplotlib.
        """
        try:
            # Очистка фигуры
            self.figure.clear()

            # Добавляем подграфик
            ax = self.figure.add_subplot(111)

            # Визуализируем граф через метод графового менеджера
            # Вместо show=True указываем matplotlib axes для отрисовки
            self.graph_manager.visualize_graph(show=False, ax=ax)

            # Обновляем холст
            self.canvas.draw()

        except Exception as e:
            logger.error(f"Ошибка при визуализации графа: {e}")
            # Отображаем сообщение об ошибке на графике
            self.figure.clear()
            ax = self.figure.add_subplot(111)
            ax.text(
                0.5,
                0.5,
                self.tr("Ошибка визуализации:\n{}").format(str(e)),
                horizontalalignment="center",
                verticalalignment="center",
            )
            ax.axis("off")
            self.canvas.draw()

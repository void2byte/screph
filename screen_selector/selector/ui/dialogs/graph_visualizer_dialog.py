import logging
from PySide6.QtWidgets import QDialog, QVBoxLayout, QPushButton, QSizePolicy, QFrame
import matplotlib

matplotlib.use("Qt5Agg")  # Using the Qt5 backend
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure

logger = logging.getLogger(__name__)


class GraphVisualizerWindow(QDialog):
    """
    Window for visualizing the element graph.
    """

    def __init__(self, graph_manager, parent=None):
        super().__init__(parent)
        self.graph_manager = graph_manager

        # Window settings
        self.setWindowTitle(self.tr("Визуализация иерархии элементов"))
        self.setGeometry(100, 100, 800, 600)
        self.setMinimumSize(400, 300)

        # Create the main layout
        layout = QVBoxLayout(self)

        # Create the matplotlib figure and canvas
        self.figure = Figure(figsize=(8, 6), dpi=100)
        self.canvas = FigureCanvas(self.figure)

        # Set the size policy so that the canvas expands when the window is resized
        size_policy = QSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.canvas.setSizePolicy(size_policy)

        # Create a frame for the canvas
        frame = QFrame()
        frame_layout = QVBoxLayout(frame)
        frame_layout.addWidget(self.canvas)
        frame.setFrameShape(QFrame.Shape.StyledPanel)

        # Add the frame to the layout
        layout.addWidget(frame)

        # Close button
        self.close_button = QPushButton()
        self.close_button.clicked.connect(self.close)
        layout.addWidget(self.close_button)

        self.retranslate_ui()

        # Show the graph
        self.visualize_graph()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Визуализация иерархии элементов"))
        self.close_button.setText(self.tr("Закрыть"))

    def visualize_graph(self):
        """
        Draws the graph with NetworkX and Matplotlib.
        """
        try:
            # Clearing the figure
            self.figure.clear()

            # Add a subplot
            ax = self.figure.add_subplot(111)

            # Visualize the graph through the graph manager method
            # Instead of show=True, pass the matplotlib axes to draw into
            self.graph_manager.visualize_graph(show=False, ax=ax)

            # Update the canvas
            self.canvas.draw()

        except Exception as e:
            logger.error(f"Error while visualizing the graph: {e}")
            # Show the error message on the plot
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

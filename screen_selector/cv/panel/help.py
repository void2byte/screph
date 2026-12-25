"""
Help and hints for the processing workspace.

Contains:
- Help texts for parameter groups
- Hints for all widgets
- Classes for displaying hints in a ComboBox
- Hint initialization functions
"""

import logging

from ui_common.compact_icons import set_compact_icon

from PySide6.QtWidgets import (
    QToolButton,
    QStyledItemDelegate,
    QToolTip,
    QListView,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPushButton,
    QVBoxLayout,
)
from PySide6.QtCore import Qt, QEvent, QCoreApplication
from PySide6.QtGui import QHelpEvent

logger = logging.getLogger(__name__)


# =============================================================================
# Help texts for parameter groups
# =============================================================================


def get_group_help() -> dict:
    """Help for the two groups that expose contextual help in the CV panel."""
    return {
        "algo": QCoreApplication.translate(
            "CVPanelHelp",
            "1. Выберите элемент на холсте или создайте рамку вокруг нужной области.\n"
            "2. Выберите операцию в списке. Кнопки + добавляют шаги в цепочку; вкладка «Граф» открывает соединения.\n"
            "3. Настройте параметры. Нажмите на поле или наведите указатель, чтобы прочитать пояснение под формой.\n"
            "4. Нажмите «Запустить и сохранить» и сравните результат с исходным изображением.\n\n"
            "Для Canny: если границы пропадают, уменьшите пороги; если много шума — увеличьте пороги или сглаживание. Это окно можно оставить открытым во время работы.",
        ),
        "actions": QCoreApplication.translate(
            "CVPanelHelp",
            "«Запустить и сохранить» обновляет результат с текущими параметрами. Сначала оцените его на предпросмотре.\n\n"
            "«Сохранить результаты обработки» записывает маску, контуры и метрики в отдельную сессию. «Добавить как элементы» создаёт разметку на холсте. Команды экспорта записывают выбранное представление в отдельный файл.\n\n"
            "Наличие маски ещё не означает, что объект выделен правильно. Проверьте границы и лишние участки; при необходимости измените параметры и повторите расчёт.",
        ),
    }


# =============================================================================
# Hints for widgets (buttons, checkboxes, comboboxes)
# =============================================================================


def get_widget_tooltips() -> dict:
    """Returns the hints for all CVPanel widgets."""
    return {
        "mode_box": QCoreApplication.translate(
            "CVPanelHelp",
            "Построение схемы: без обработки, одна операция, цепочка или граф. Для цепочки и графа доступны отдельные блоки настройки.",
        ),
        "single_method_box": QCoreApplication.translate(
            "CVPanelHelp",
            "Выберите название операции для одиночной обработки. Если выделен блок цепочки или графа, операция заменит его после подтверждения. Флажок «Больше не спрашивать» отключает следующие подтверждения замены. Нажимайте + справа от операций, чтобы собрать цепочку. Список остаётся открытым до выхода указателя за его границы. Вкладки «Цепочка» и «Граф» переключают представление текущей схемы.",
        ),
        "preset_box": QCoreApplication.translate(
            "CVPanelHelp",
            "Выбор сохранённых наборов параметров для текущей операции. Выберите набор и нажмите «Запустить и сохранить», чтобы обновить результат. Сохранение и импорт наборов доступны рядом с выбором операции; экспорт — в дополнительных действиях.",
        ),
        "save_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Сохраняет технические результаты текущей обработки (маска, контуры, метрики) в отдельную CV‑сессию на диске. Идентификатор сессии берётся из поля «Session», а список последних сессий отображается ниже.",
        ),
        "add_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Преобразует найденные области в обычные элементы интерфейса на холсте. Режим «Polygon» создаёт полигон по контуру, «Rect» — прямоугольник по bounding‑box. Созданные элементы попадают в InfoPanel и в итоговый JSON проекта.",
        ),
        "reset_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Сбрасывает параметры текущего режима или набора параметров к исходным значениям и сразу запускает обработку с настройками по умолчанию. Сами сохранённые наборы параметров при этом не изменяются.",
        ),
        "clear_overlay_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Удаляет визуальное наложение маски и контуров (overlay) с превью и холста, не затрагивая сохранённые файлы и список масок/сегментов.",
        ),
        "pipette_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Включает режим пипетки HSV: при клике по предпросмотру берётся цвет пикселя и автоматически подставляется в диапазоны H/S/V с допусками dH/dS/dV. Если автообновление выключено, нажмите «Запустить и сохранить».",
        ),
        "export_svg_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Экспортирует текущий overlay (контуры и заливку с учётом цвета, толщины и прозрачности) в SVG‑файл для последующего редактирования в векторных редакторах.",
        ),
        "export_png_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Экспортирует текущий overlay (контуры и заливку) в растровый PNG‑файл (по умолчанию без сжатия). Удобно для вставки в отчёты и презентации.",
        ),
        "export_mask_svg_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Экспортирует бинарную маску результата (чёрно‑белое изображение) в SVG‑файл. Полезно для векторной пост‑обработки и использования в других инструментах разметки.",
        ),
        "export_mask_png_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Экспортирует бинарную маску результата в PNG (градации серого, по умолчанию без сжатия) без наложения overlay.",
        ),
        "save_to_results_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Добавляет текущую маску в серию изображений выбранного элемента InfoPanel. Не перезаписывает авто‑маску, а создаёт отдельную запись с собственным файлом и аннотацией (алгоритм и параметры). Имя файла включает ID элемента и метку времени.",
        ),
        "save_segments_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Сохраняет сегменты согласно выбранному режиму в списке справа (контуры, заливка, отдельные файлы и т.п.). Файлы привязываются к текущему элементу и добавляются в его серию изображений, PNG по умолчанию сохраняются без сжатия.",
        ),
        "add_mode_box": QCoreApplication.translate(
            "CVPanelHelp",
            "Режим геометрии для команды «Добавить как элементы»: «Многоугольник» создаёт полигоны по контурам, «Прямоугольник» — прямоугольники по их bounding‑box.",
        ),
        "export_presets_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Экспортирует все сохранённые наборы параметров в JSON‑файл для обмена или резервного копирования.",
        ),
        "import_preset_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Импортирует наборы параметров из JSON‑файла. Новые наборы добавляются к списку; текущие значения на панели не меняются до явного выбора набора и запуска обработки.",
        ),
        "save_preset_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Сохраняет текущие параметры как новый набор параметров. Имя набора запрашивается в диалоге; набор появится в выпадающем списке.",
        ),
        "recent_sessions_box": QCoreApplication.translate(
            "CVPanelHelp",
            "Список недавних CV‑сессий. Выберите ID, чтобы быстро подставить его в поле «Сессия» и сохранить новые результаты в ту же сессию.",
        ),
        "session_id_edit": QCoreApplication.translate(
            "CVPanelHelp",
            "Идентификатор CV‑сессии. Используется в именах файлов и при сохранении JSON‑результатов (save), а также попадает в список недавних сессий.",
        ),
        "show_overlay_chk": QCoreApplication.translate(
            "CVPanelHelp",
            "Показывает или скрывает наложение маски и контуров поверх исходного изображения в превью и на холсте. Не влияет на уже сохранённые файлы или маски.",
        ),
        "fill_overlay_chk": QCoreApplication.translate(
            "CVPanelHelp",
            "При включении заливает область маски выбранным цветом overlay с указанной прозрачностью (α); при выключении отображаются только контуры.",
        ),
        "pick_color_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Выбор базового цвета overlay (каналы R/G/B). Прозрачность задаётся ползунком α; настройки цвета используются для overlay и, при необходимости, для заливки сегментов.",
        ),
        "preview": QCoreApplication.translate(
            "CVPanelHelp",
            "Предпросмотр результата обработки выбранного ROI с учётом текущих параметров. При активной пипетке клик по пикселю подставит его HSV‑значения в диапазоны H/S/V.",
        ),
        "metrics_label": QCoreApplication.translate(
            "CVPanelHelp",
            "Свод метрик по результату обработки: количество контуров, площадь маски, число сегментов и другие показатели (в зависимости от режима).",
        ),
        "per_segment_color_chk": QCoreApplication.translate(
            "CVPanelHelp",
            "Включает индивидуальные цвета заливки для каждого сегмента в режимах, где поддерживается цветная заливка. Цвета задаются через «Настроить цвета…» и учитываются при сохранении сегментов.",
        ),
        "edit_segment_colors_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Открывает диалог выбора цвета для каждого сегмента при включённой опции «Цвет для каждого сегмента». Используется в режимах сохранения сегментов с заливкой.",
        ),
        "auto_recalculate_result_chk": QCoreApplication.translate(
            "CVPanelHelp",
            "Когда включено, текущая операция, цепочка или граф автоматически запускается после изменения параметров, структуры, входных данных или построения схемы. Выбор другого объекта не запускает вычисление.",
        ),
        "apply_now_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Немедленно запускает текущую операцию, цепочку или граф с текущими параметрами.",
        ),
        "auto_tune_btn": QCoreApplication.translate(
            "CVPanelHelp",
            "Автоматически подобрать параметры алгоритма через выбранный режим auto-tune.",
        ),
        "apply_to_full_image_chk": QCoreApplication.translate(
            "CVPanelHelp",
            "Всё изображение: обрабатывает весь холст целиком, а затем позволяет вырезать области из уже готовой маски. Полезно для быстрой предобработки.",
        ),
        # Eyedropper tolerances
        "dH": QCoreApplication.translate(
            "CVPanelHelp",
            "Допуск по H (Hue): расширяет диапазон оттенка на ±dH от выбранного пипеткой значения.",
        ),
        "dS": QCoreApplication.translate(
            "CVPanelHelp",
            "Допуск по S (Saturation): расширяет диапазон насыщенности на ±dS от выбранного пипеткой значения.",
        ),
        "dV": QCoreApplication.translate(
            "CVPanelHelp",
            "Допуск по V (Value): расширяет диапазон яркости на ±dV от выбранного пипеткой значения.",
        ),
    }


# =============================================================================
# Hints for segment modes and algorithms
# =============================================================================


def get_segment_mode_tooltips(parent):
    """Returns the hints for segment saving modes."""
    t1 = QCoreApplication.translate("CVPanelHelp", "Каждый сегмент (полный размер)")
    t1b = QCoreApplication.translate(
        "CVPanelHelp", "Каждый сегмент (полный размер, игнор. вложенные)"
    )
    t2 = QCoreApplication.translate("CVPanelHelp", "Все сегменты на одном изображении")
    t2b = QCoreApplication.translate(
        "CVPanelHelp", "Все сегменты на одном изображении (игнорировать вложенные)"
    )
    t3 = QCoreApplication.translate("CVPanelHelp", "Bounding-box кропы")
    t3b = QCoreApplication.translate("CVPanelHelp", "Bounding-box (игнор. вложенные)")
    t4 = QCoreApplication.translate("CVPanelHelp", "Цветная заливка сегментов")
    t7 = QCoreApplication.translate("CVPanelHelp", "Единая маска всех сегментов")
    t5 = QCoreApplication.translate("CVPanelHelp", "Маска каждого сегмента отдельно")
    return {
        t1: QCoreApplication.translate(
            "CVPanelHelp",
            "Сохраняет каждый сегмент в отдельный PNG размера исходного холста. Пиксели вне сегмента прозрачны. Имена включают ID элемента и время создания.",
        ),
        t1b: QCoreApplication.translate(
            "CVPanelHelp",
            "Сохраняет каждый сегмент по полноразмерной маске с композитингом; вложенные контуры не вычитаются.",
        ),
        t2: QCoreApplication.translate(
            "CVPanelHelp",
            "Объединяет все сегменты в один PNG исходного размера. Вне сегментов — прозрачность. Удобно для общего обзора результатов.",
        ),
        t2b: QCoreApplication.translate(
            "CVPanelHelp",
            "Единый файл: клип по маске с композитингом; вложенные контуры не создают дыр.",
        ),
        t3: QCoreApplication.translate(
            "CVPanelHelp",
            "Сохраняет кроп каждого сегмента по его bounding‑box. Файлы компактнее, удобны для последующей классификации или OCR.",
        ),
        t3b: QCoreApplication.translate(
            "CVPanelHelp",
            "Кроп по bounding-box с композитингом; вложенные контуры не создают дыр.",
        ),
        t4: QCoreApplication.translate(
            "CVPanelHelp",
            "Создаёт единое изображение: сегменты залиты цветом overlay (R, G, B, α берутся из настроек). Остальные области остаются исходными.",
        ),
        t7: QCoreApplication.translate(
            "CVPanelHelp",
            "Сохраняет одну бинарную маску для всех сегментов (градации серого).",
        ),
        t5: QCoreApplication.translate(
            "CVPanelHelp",
            "Сохраняет отдельную маску для каждого сегмента в градациях серого (255 — внутри, 0 — вне). Подходит для пост‑обработки и композитинга.",
        ),
    }


def get_algo_mode_tooltips(_parent=None):
    """Returns the hints for algorithm modes."""
    return {
        "point_prompt": QCoreApplication.translate(
            "CVPanelHelp",
            "Point prompt фиксирует один точный input scope и запускает один mask provider без повтора с другим методом или ROI.",
        ),
        "без обработки": QCoreApplication.translate(
            "CVPanelHelp",
            "Режим без обработки: ROI просто отображается без маски и контуров. Overlay очищается, авто‑сохранение маски не выполняется и новые файлы в серии изображений элемента не создаются.",
        ),
        "single_method": QCoreApplication.translate(
            "CVPanelHelp",
            "Одна операция: выберите операцию во втором списке и настройте параметры шага ниже.",
        ),
        "pipeline_linear": QCoreApplication.translate(
            "CVPanelHelp",
            "Pipeline: линейная последовательность шагов обработки. Подходит, когда нужен предсказуемый конвейер фильтров и пост‑обработки.",
        ),
        "pipeline_graph": QCoreApplication.translate(
            "CVPanelHelp",
            "Граф обработки: расширенная схема с нелинейными соединениями. Подходит для ветвлений, служебных узлов и более сложного потока данных, чем цепочка.",
        ),
        "Pipeline": QCoreApplication.translate(
            "CVPanelHelp",
            "Pipeline: линейная последовательность шагов обработки. Подходит, когда нужен предсказуемый конвейер фильтров и пост‑обработки.",
        ),
        "Edges": QCoreApplication.translate(
            "CVPanelHelp",
            'Edges (Canny): находит границы по перепадам яркости. Начните с текущих порогов, затем уменьшайте их для слабых границ или увеличивайте для уменьшения шума. Сглаживание помогает убрать мелкие детали.',
        ),
        "Color": QCoreApplication.translate(
            "CVPanelHelp",
            'Color (HSV): выделяет пиксели по диапазонам оттенка, насыщенности и яркости. Подберите цвет пипеткой, затем уточните диапазоны и очистку маски.',
        ),
        "Color-KMeans": QCoreApplication.translate(
            "CVPanelHelp",
            'Color-KMeans: группирует пиксели по цвету. Выберите число кластеров и нужный кластер, затем оцените маску на превью.',
        ),
        "Seg-GrabCut": QCoreApplication.translate(
            "CVPanelHelp",
            'Seg-GrabCut: отделяет передний план от фона. Выделите область вокруг объекта и проверьте, не захватила ли маска лишний фон.',
        ),
        "Seg-Watershed": QCoreApplication.translate(
            "CVPanelHelp",
            'Seg-Watershed: разделяет изображение на области. Проверьте границы соседних объектов и при необходимости скорректируйте параметры.',
        ),
        "Seg-Superpixels": QCoreApplication.translate(
            "CVPanelHelp",
            "Seg-Superpixels (SLIC): разбивает ROI на суперпиксели с параметрами region_size и ruler.",
        ),
        "Seg-YOLO": QCoreApplication.translate(
            "CVPanelHelp",
            "Seg-YOLO: автоматическая instance segmentation с помощью YOLOv8-seg. Распознаёт 80 классов COCO (person, car, dog и др.). Стратегии: all (все объекты), center (ближайший к центру), largest (самый большой).",
        ),
        "OmniParser": QCoreApplication.translate(
            "CVPanelHelp",
            "OmniParser: детекция UI элементов (кнопки, иконки, поля ввода) с помощью моделей от Microsoft. Поддерживает captioning для описания элементов. Требует скачивания моделей (~550 MB).",
        ),
        "Hough-Lines": QCoreApplication.translate(
            "CVPanelHelp", "Hough-Lines: ищет линейные примитивы по ROI."
        ),
        "Hough-Circles": QCoreApplication.translate(
            "CVPanelHelp",
            'Hough-Circles: ищет окружности. Настройте радиусы и минимальное расстояние между центрами, затем проверьте найденные окружности на превью.',
        ),
        "MSER": QCoreApplication.translate(
            "CVPanelHelp",
            'MSER: ищет устойчивые по яркости области. Подходит для контрастных участков; проверьте найденные регионы на превью.',
        ),
        "Connected-Components": QCoreApplication.translate(
            "CVPanelHelp",
            'Connected-Components: находит связные области на бинарном изображении. Ограничьте площадь, чтобы убрать слишком мелкие или крупные компоненты.',
        ),
        "Contours": QCoreApplication.translate(
            "CVPanelHelp",
            'Contours: извлекает контуры из входной маски или изображения. Настройте фильтры площади и формы, затем проверьте, какие контуры остались.',
        ),
        "Template-Match": QCoreApplication.translate(
            "CVPanelHelp",
            "Template Match: ищет повторяющиеся цели по шаблону. Подключите изображение к входу «Шаблон» или выберите файл шаблона.",
        ),
        "Point-Region-Grow": QCoreApplication.translate(
            "CVPanelHelp",
            "Point Region Grow: детерминированно расширяет click/point prompt по локальному сходству цвета. Требует point prompt.",
        ),
        "Shape-Analyze": QCoreApplication.translate(
            "CVPanelHelp",
            "Shape Analyze: превращает контуры или thresholded GUI-формы в кандидаты элементов с role hints.",
        ),
        "Line-Rect-Layout": QCoreApplication.translate(
            "CVPanelHelp",
            "Line / Rect Layout: находит разделители, прямоугольные контролы, поля ввода и grid-like структуру GUI.",
        ),
        "Feature-Match": QCoreApplication.translate(
            "CVPanelHelp",
            "Feature Match: сопоставляет опорное изображение с текущей областью через ORB/AKAZE/SIFT и RANSAC. Подключите опорное изображение или выберите его файл.",
        ),
        "Before-After-Diff": QCoreApplication.translate(
            "CVPanelHelp",
            "Before / After Diff: находит изменения относительно опорного изображения. Подключите его отдельным входом или выберите файл.",
        ),
        "Align-To-Reference": QCoreApplication.translate(
            "CVPanelHelp",
            "Align To Reference: выравнивает текущее изображение по опорному. Подключите опорное изображение отдельным входом или выберите файл.",
        ),
        "Target-Track-KLT": QCoreApplication.translate(
            "CVPanelHelp",
            "Target Track KLT: переносит bbox из reference-frame в текущий кадр через sparse optical flow.",
        ),
        "UI-Layout-Local": QCoreApplication.translate(
            "CVPanelHelp",
            "UI Layout (Local): локальный deterministic parser, который собирает прямоугольники, разделители, формы и OCR-boxes в кандидаты GUI-элементов.",
        ),
        "Visual-ReID": QCoreApplication.translate(
            "CVPanelHelp",
            "Visual ReID: считает локальные visual fingerprints для candidate boxes и при наличии reference hash оценивает сходство.",
        ),
    }


# =============================================================================
# Hint initialization functions
# =============================================================================


def init_cv_tooltips(panel):
    """
    Sets tooltips for all CVPanel controls.

    Args:
        panel: CVPanel
    """
    tooltips = get_widget_tooltips()

    for attr_name, tooltip_text in tooltips.items():
        try:
            widget = getattr(panel, attr_name, None)
            if widget is not None:
                glyph = widget.property("compactIconGlyph")
                if glyph:
                    set_compact_icon(
                        widget,
                        widget.accessibleName(),
                        glyph=glyph,
                        tooltip=tooltip_text,
                    )
                else:
                    widget.setToolTip(tooltip_text)
        except Exception as exc:
            logger.debug(
                "CVPanel help: failed to set tooltip for widget '%s': %s",
                attr_name,
                exc,
            )


# =============================================================================
# Classes for displaying hints in a ComboBox
# =============================================================================


class ComboToolTipListView(QListView):
    """ListView for a ComboBox with tooltip support."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.ToolTip:
            index = self.indexAt(event.pos())
            if index.isValid():
                text = index.data(Qt.ItemDataRole.ToolTipRole)
                if text:
                    QToolTip.showText(event.globalPos(), text, self)
                else:
                    QToolTip.hideText()
            else:
                QToolTip.hideText()
            return True
        return super().viewportEvent(event)


class ComboToolTipDelegate(QStyledItemDelegate):
    """Delegate for displaying tooltips in ComboBox items."""

    def helpEvent(self, event, view, option, index):
        if isinstance(event, QHelpEvent):
            text = index.data(Qt.ItemDataRole.ToolTipRole)
            if text:
                QToolTip.showText(event.globalPos(), text, view)
                return True
        return super().helpEvent(event, view, option, index)


class _CVHelpDialog(QDialog):
    """One modeless help window per CV panel; never owns processing state."""

    def __init__(self, panel):
        super().__init__(panel)
        self.setObjectName("cvContextHelp")
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.help_key = "algo"
        layout = QVBoxLayout(self)
        self.body = QLabel(self)
        self.body.setTextFormat(Qt.TextFormat.PlainText)
        self.body.setWordWrap(True)
        self.body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.body)
        self.practice_btn = QPushButton(self)
        self.practice_btn.setObjectName("cvHelpOpenEdgesPractice")
        self.practice_btn.clicked.connect(lambda: self._open_practice(panel))
        from .roles import CVPanelRole
        self.practice_btn.setVisible(getattr(panel, "panel_role", None) is CVPanelRole.MAIN_ROI)
        layout.addWidget(self.practice_btn)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def show_topic(self, key: str) -> None:
        self.help_key = key
        self.retranslate_ui()
        self.resize(self.fontMetrics().averageCharWidth() * 64, self.sizeHint().height())
        self.show()
        self.raise_()
        self.activateWindow()

    def retranslate_ui(self) -> None:
        self.setWindowTitle(QCoreApplication.translate("CVPanelHelp", "Справка"))
        self.practice_btn.setText(QCoreApplication.translate("CVPractice", "Практика CV"))
        self.body.setText(get_group_help()[self.help_key])
        self.buttons.button(QDialogButtonBox.StandardButton.Close).setText(
            QCoreApplication.translate("CVPanelHelp", "Закрыть")
        )

    def _open_practice(self, panel):
        self.hide()
        panel.open_cv_practice()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()


class HelpButton(QToolButton):
    """Contextual help that stays open while the user edits the panel."""

    def __init__(self, parent, help_key: str):
        super().__init__(parent)
        self._help_key = str(help_key or "").strip()
        self._panel = parent
        if self._help_key not in get_group_help():
            raise KeyError(f"Unknown CV help key: {self._help_key!r}")
        self.setText("?")
        self.setObjectName(f"cvHelp_{self._help_key}")
        self.setAutoRaise(True)
        self.clicked.connect(self._show_help)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        label = QCoreApplication.translate("CVPanelHelp", "Справка")
        self.setToolTip(label)
        self.setAccessibleName(label)
        dialog = getattr(self._panel, "_cv_help_dialog", None)
        if dialog is not None:
            dialog.retranslate_ui()

    def _show_help(self):
        dialog = getattr(self._panel, "_cv_help_dialog", None)
        if dialog is None:
            dialog = _CVHelpDialog(self._panel)
            self._panel._cv_help_dialog = dialog
            register = getattr(self._panel, "register_owned_dialog", None)
            if callable(register):
                register(dialog)
        dialog.show_topic(self._help_key)


class PracticeEntryButton(QPushButton):
    def __init__(self, panel):
        super().__init__(panel)
        self.setObjectName("cvOpenPractice")
        self.clicked.connect(lambda: panel.open_cv_practice())
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setText(QCoreApplication.translate("CVPractice", "Практика CV"))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()


def retranslate_help_buttons(panel) -> None:
    """Refresh every help button owned by an already-built CV panel."""

    for button in panel.findChildren(HelpButton):
        button.retranslate_ui()

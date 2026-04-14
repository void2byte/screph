"""
Справка и подсказки для CV Panel.

Содержит:
- Тексты справки для групп параметров
- Подсказки для всех виджетов
- Классы для отображения подсказок в ComboBox
- Функции инициализации подсказок
"""

import logging

from PySide6.QtWidgets import (
    QToolButton,
    QMessageBox,
    QStyledItemDelegate,
    QToolTip,
    QListView,
)
from PySide6.QtCore import Qt, QEvent, QCoreApplication
from PySide6.QtGui import QHelpEvent
from settings_modules.settings_manager import SettingsManager


logger = logging.getLogger(__name__)

def tr(text: str) -> str:
    """Обёртка для перевода строк вне классов QObject."""
    try:
        for ctx in ("CVPanel", ""):
            translated = QCoreApplication.translate(ctx, text)
            if translated != text:
                return translated
        return text
    except Exception as exc:
        logger.debug("CVPanel help: translation fallback for text=%r because: %s", text, exc)
        return text


# =============================================================================
# Тексты справки для групп параметров
# =============================================================================


def get_group_help() -> dict:
    """Возвращает справочные тексты для групп параметров."""
    return {
        "algo": tr(
            "Выбор алгоритма обработки и пресета настроек: контуры, цветовые модели, сегментация и др. Влияет на доступные параметры и результат."
        ),
        "pipeline": tr(
            "Линейный pipeline и граф методов: два отдельных блока для построения конвейера обработки. Линейный pipeline подходит для последовательных шагов, а граф методов — для ветвлений, служебных узлов и более сложного потока данных."
        ),
        "thr": tr(
            "Пороговые параметры Canny и сглаживание: регулируют чувствительность к граням и уменьшают шум перед пороговой обработкой."
        ),
        "hsv": tr(
            "Диапазоны H/S/V для маскировки по цвету: используйте пипетку для быстрого подбора значений."
        ),
        "overlay": tr(
            "Наложение маски и контуров: цвет, прозрачность (α), толщина линий. Влияет только на визуализацию."
        ),
        "morph": tr(
            "Морфология (открытие/закрытие, эрозия/дилатация): помогает чистить шум и заполнять пробелы в маске."
        ),
        "kmeans": tr(
            "Кластеризация цветов KMeans: группирует пиксели по цвету для выделения областей."
        ),
        "grabcut": tr(
            "Сегментация переднего плана (GrabCut): отделяет объект от фона на основе графовой модели."
        ),
        "superpixels": tr(
            "Суперпиксели: управляет размером и балансом цвета/пространства для сегментации."
        ),
        "hough_lines": tr(
            "Линии Хаффа: минимальная длина и максимально допустимый разрыв между сегментами линии."
        ),
        "hough_circles": tr(
            "Окружности Хаффа: разрешение и минимальная дистанция между центрами окружностей."
        ),
        "connected": tr(
            "Связные компоненты: фильтрует по площади, оставляя значимые области маски."
        ),
        "contours": tr(
            "Контуры: фильтры по площади и округлости для отбора нужных контуров."
        ),
        "session": tr(
            "ID сессии: участвует в именовании файлов и сохранении пресетов/результатов."
        ),
        "actions": tr(
            "Действия: запуск обработки, добавление элементов на холст, сохранение и экспорт."
        ),
        "pipette": tr(
            "Пипетка HSV: клик в превью подставит значения H/S/V с учётом допусков dH/dS/dV."
        ),
        "yolo_seg": tr(
            "YOLO Сегментация: автоматическая сегментация объектов с помощью предобученных моделей YOLOv8-seg. Поддерживает 80 классов COCO."
        ),
        "omniparser": tr(
            "OmniParser: детекция UI элементов (кнопки, иконки, поля ввода) с помощью моделей от Microsoft. Поддерживает captioning для описания элементов."
        ),
    }


# =============================================================================
# Подсказки для виджетов (кнопки, checkboxes, comboboxes)
# =============================================================================


def get_widget_tooltips() -> dict:
    """Возвращает подсказки для всех виджетов CVPanel."""
    return {
        "mode_box": tr(
            "Выбор верхнего режима обработки: без обработки, под курсором или одиночный метод. Линейный pipeline и граф методов настраиваются в отдельных блоках ниже и не дублируются в этом списке."
        ),
        "single_method_box": tr(
            "Выбор конкретного CV-метода для режима «Одиночный метод»: контуры, цвет, OCR, сегментация, Hough, SAM и другие."
        ),
        "preset_box": tr(
            "Выбор и применение сохранённых пресетов параметров для текущего режима. Выберите пресет и нажмите «Применить», чтобы пересчитать результат. Экспорт/импорт пресетов доступны внизу панели."
        ),
        "apply_btn": tr(
            "Запускает обработку выбранного ROI текущим алгоритмом и параметрами. Обновляет превью, overlay и метрики. Если на холсте выбран элемент, автоматически перезаписывает его актуальную CV‑маску с учётом выбранного режима и параметров."
        ),
        "save_btn": tr(
            "Сохраняет технические результаты текущей обработки (маска, контуры, метрики) в отдельную CV‑сессию на диске. Идентификатор сессии берётся из поля «Session», а список последних сессий отображается ниже."
        ),
        "add_btn": tr(
            "Преобразует найденные области в обычные элементы интерфейса на холсте. Режим «Polygon» создаёт полигон по контуру, «Rect» — прямоугольник по bounding‑box. Созданные элементы попадают в InfoPanel и в итоговый JSON проекта."
        ),
        "reset_btn": tr(
            "Сбрасывает параметры текущего режима/пресета к исходным значениям и сразу пересчитывает результат (аналог «Применить» с настройками по умолчанию). Сами сохранённые пресеты при этом не изменяются."
        ),
        "clear_overlay_btn": tr(
            "Удаляет визуальное наложение маски и контуров (overlay) с превью и холста, не затрагивая сохранённые файлы и список масок/сегментов."
        ),
        "pipette_btn": tr(
            "Включает режим пипетки HSV: при клике по превью берётся цвет пикселя и автоматически подставляется в диапазоны H/S/V с допусками dH/dS/dV. Для применения новых параметров нажмите «Применить»."
        ),
        "export_svg_btn": tr(
            "Экспортирует текущий overlay (контуры и заливку с учётом цвета, толщины и прозрачности) в SVG‑файл для последующего редактирования в векторных редакторах."
        ),
        "export_png_btn": tr(
            "Экспортирует текущий overlay (контуры и заливку) в растровый PNG‑файл (по умолчанию без сжатия). Удобно для вставки в отчёты и презентации."
        ),
        "export_mask_svg_btn": tr(
            "Экспортирует бинарную маску результата (чёрно‑белое изображение) в SVG‑файл. Полезно для векторной пост‑обработки и использования в других инструментах разметки."
        ),
        "export_mask_png_btn": tr(
            "Экспортирует бинарную маску результата в PNG (градации серого, по умолчанию без сжатия) без наложения overlay."
        ),
        "save_to_results_btn": tr(
            "Добавляет текущую маску в серию изображений выбранного элемента InfoPanel. Не перезаписывает авто‑маску, а создаёт отдельную запись с собственным файлом и аннотацией (алгоритм и параметры). Имя файла включает ID элемента и метку времени."
        ),
        "save_segments_btn": tr(
            "Сохраняет сегменты согласно выбранному режиму в списке справа (контуры, заливка, отдельные файлы и т.п.). Файлы привязываются к текущему элементу и добавляются в его серию изображений, PNG по умолчанию сохраняются без сжатия."
        ),
        "add_mode_box": tr(
            "Режим геометрии для команды «Добавить как элементы»: «Многоугольник» создаёт полигоны по контурам, «Прямоугольник» — прямоугольники по их bounding‑box."
        ),
        "export_presets_btn": tr(
            "Экспортирует все сохранённые пресеты параметров в JSON‑файл для обмена или резервного копирования."
        ),
        "import_preset_btn": tr(
            "Импортирует пресеты параметров из JSON‑файла. Новые пресеты добавляются к списку; текущие значения на панели не меняются до явного выбора пресета или нажатия «Применить»."
        ),
        "save_preset_btn": tr(
            "Сохраняет текущие параметры как новый пресет. Имя пресета запрашивается в диалоге; пресет появится в выпадающем списке."
        ),
        "recent_sessions_box": tr(
            "Список недавних CV‑сессий. Выберите ID, чтобы быстро подставить его в поле «Сессия» и сохранить новые результаты в ту же сессию."
        ),
        "session_id_edit": tr(
            "Идентификатор CV‑сессии. Используется в именах файлов и при сохранении JSON‑результатов (save), а также попадает в список недавних сессий."
        ),
        "show_overlay_chk": tr(
            "Показывает или скрывает наложение маски и контуров поверх исходного изображения в превью и на холсте. Не влияет на уже сохранённые файлы или маски."
        ),
        "fill_overlay_chk": tr(
            "При включении заливает область маски выбранным цветом overlay с указанной прозрачностью (α); при выключении отображаются только контуры."
        ),
        "pick_color_btn": tr(
            "Выбор базового цвета overlay (каналы R/G/B). Прозрачность задаётся ползунком α; настройки цвета используются для overlay и, при необходимости, для заливки сегментов."
        ),
        "preview": tr(
            "Предпросмотр результата обработки выбранного ROI с учётом текущих параметров. При активной пипетке клик по пикселю подставит его HSV‑значения в диапазоны H/S/V."
        ),
        "metrics_label": tr(
            "Свод метрик по результату обработки: количество контуров, площадь маски, число сегментов и другие показатели (в зависимости от режима)."
        ),
        "per_segment_color_chk": tr(
            "Включает индивидуальные цвета заливки для каждого сегмента в режимах, где поддерживается цветная заливка. Цвета задаются через «Настроить цвета…» и учитываются при сохранении сегментов."
        ),
        "edit_segment_colors_btn": tr(
            "Открывает диалог выбора цвета для каждого сегмента при включённой опции «Цвет для каждого сегмента». Используется в режимах сохранения сегментов с заливкой."
        ),
        "live_preview_chk": tr(
            "Когда включено, алгоритм автоматически применяется при каждом изменении параметров. Отключите для экономии ресурсов на больших изображениях."
        ),
        "apply_now_btn": tr(
            "Обновляет превью с текущими параметрами алгоритма вручную. Отображается, когда режим «Рисовка на лету» выключен."
        ),
        "auto_tune_btn": tr(
            "Автоматически подобрать параметры алгоритма на основе анализа изображения. Использует эвристики по гистограмме, цветам и краям."
        ),
        "apply_to_full_image_chk": tr(
            "Всё изображение: обрабатывает весь холст целиком, а затем позволяет вырезать области из уже готовой маски. Полезно для быстрой предобработки."
        ),
        # Допуски пипетки
        "dH": tr(
            "Допуск по H (Hue): расширяет диапазон оттенка на ±dH от выбранного пипеткой значения."
        ),
        "dS": tr(
            "Допуск по S (Saturation): расширяет диапазон насыщенности на ±dS от выбранного пипеткой значения."
        ),
        "dV": tr(
            "Допуск по V (Value): расширяет диапазон яркости на ±dV от выбранного пипеткой значения."
        ),
    }


# =============================================================================
# Подсказки для режимов сегментов и алгоритмов
# =============================================================================


def get_segment_mode_tooltips(parent):
    """Возвращает подсказки для режимов сохранения сегментов."""
    t1 = parent.tr("Каждый сегмент (полный размер)")
    t1b = parent.tr("Каждый сегмент (полный размер, игнор. вложенные)")
    t2 = parent.tr("Все сегменты на одном изображении")
    t2b = parent.tr("Все сегменты на одном изображении (игнорировать вложенные)")
    t3 = parent.tr("Bounding-box кропы")
    t3b = parent.tr("Bounding-box (игнор. вложенные)")
    t4 = parent.tr("Цветная заливка сегментов")
    t7 = parent.tr("Единая маска всех сегментов")
    t5 = parent.tr("Маска каждого сегмента отдельно")
    return {
        t1: parent.tr(
            "Сохраняет каждый сегмент в отдельный PNG размера исходного холста. Пиксели вне сегмента прозрачны. Имена включают ID элемента и время создания."
        ),
        t1b: parent.tr(
            "Сохраняет каждый сегмент по полноразмерной маске с композитингом; вложенные контуры не вычитаются."
        ),
        t2: parent.tr(
            "Объединяет все сегменты в один PNG исходного размера. Вне сегментов — прозрачность. Удобно для общего обзора результатов."
        ),
        t2b: parent.tr(
            "Единый файл: клип по маске с композитингом; вложенные контуры не создают дыр."
        ),
        t3: parent.tr(
            "Сохраняет кроп каждого сегмента по его bounding‑box. Файлы компактнее, удобны для последующей классификации или OCR."
        ),
        t3b: parent.tr(
            "Кроп по bounding-box с композитингом; вложенные контуры не создают дыр."
        ),
        t4: parent.tr(
            "Создаёт единое изображение: сегменты залиты цветом overlay (R, G, B, α берутся из настроек). Остальные области остаются исходными."
        ),
        t7: parent.tr(
            "Сохраняет одну бинарную маску для всех сегментов (градации серого)."
        ),
        t5: parent.tr(
            "Сохраняет отдельную маску для каждого сегмента в градациях серого (255 — внутри, 0 — вне). Подходит для пост‑обработки и композитинга."
        ),
    }


def get_algo_mode_tooltips(parent):
    """Возвращает подсказки для режимов алгоритмов."""
    lang = "ru_RU"
    try:
        lang = SettingsManager.instance().get_setting(
            "language", "ru_RU", expected_type=str
        )
    except Exception as exc:
        logger.debug("CVPanel help: failed to read current UI language, using ru_RU: %s", exc)
        lang = "ru_RU"
    if str(lang).startswith("en"):
        return {
            "cursor_pick": "Under cursor: temporarily samples a small ROI around the pointer, auto-selects or uses the configured method, and lets you pick the object under the cursor without switching away from the current canvas context.",
            "без обработки": "No processing mode: ROI is displayed without mask and contours. Overlay is cleared, auto-save mask is not performed and no new files are created in the element image series.",
            "single_method": "Single method: choose one concrete CV method in the secondary list and tune its parameters below.",
            "pipeline_linear": "Pipeline: runs a linear sequence of CV steps. Use it when you want a predictable ordered chain of filters and post-processing steps.",
            "pipeline_graph": "Method graph: advanced non-linear method-flow workspace. Use it for branching, utility nodes, and richer CV dataflow than the linear pipeline.",
            "Pipeline": "Pipeline: runs a linear sequence of CV steps. Use it when you want a predictable ordered chain of filters and post-processing steps.",
            "Edges": "Edges (Canny): builds binary edge map from ROI, extracts contours and shows them in overlay. On Apply mask is automatically saved as PNG for selected element, and via Save button full result (mask, contours, metrics) is written to CV session.",
            "Color": "Color (HSV): selects pixels by H/S/V ranges (with eyedropper and morphology open/close/erode/dilate), builds mask and contours from it. On Apply ROI mask is saved as separate PNG in screenshot session and added to element image series with parameter annotations.",
            "Color-KMeans": "Color-KMeans: color clustering of ROI in HSV space with k clusters. Selected cluster is converted to binary mask, cleaned with morphological operations and used for contours and overlay. Mask is automatically saved as PNG and can be written to CV session via Save.",
            "Seg-GrabCut": "Seg-GrabCut: foreground segmentation using graph model. Result is foreground (FG) mask, to which erode/dilate can be applied. Mask is used for overlay and contours and on Apply overwrites auto-mask of selected element (PNG in session directory) with mode and parameter annotations.",
            "Seg-Watershed": "Seg-Watershed: automatic segmentation via watershed (Otsu threshold, distance transform, connected components). Large foreground cluster is selected, converted to binary mask and cleaned with morphology if needed. Mask is saved as PNG auto-mask of element and can be exported separately via export commands.",
            "Seg-Superpixels": "Seg-Superpixels (SLIC): splits ROI into superpixels with region_size and ruler parameters.",
            "Seg-YOLO": "Seg-YOLO: automatic instance segmentation using YOLOv8-seg. Recognizes 80 COCO classes (person, car, dog, etc.). Strategies: all (all objects), center (closest to center), largest (biggest).",
            "OmniParser": "OmniParser: UI element detection (buttons, icons, text fields) using Microsoft models. Supports captioning for element descriptions. Requires model download (~550 MB).",
            "Hough-Lines": "Hough-Lines: searches for linear primitives in ROI.",
            "Hough-Circles": "Hough-Circles: detects circles with dp and minDist parameters. Builds circle mask and contours from it, shows result in overlay. On each Apply new circle mask overwrites PNG auto-mask of element and can be saved to CV session if needed.",
            "MSER": "MSER: searches for intensity-stable regions (MSER), draws their convex hulls in mask and extracts contours. Suitable for text/contrast region detection. MSER mask is saved as element auto-mask (PNG) and can be used for export or segment saving.",
            "Connected-Components": "Connected-Components: finds connected components on binarized image with area_min/area_max filtering. Builds component mask, contours and object count metric. On Apply component mask is saved as PNG auto-mask of element and can be saved to CV session.",
            "Contours": "Contours: does not recompute new mask, but re-extracts contours from last mask using current filtering parameters. Convenient to tweak area/circularity thresholds without rerunning algorithm. Auto-mask PNG stays same by pixels but is overwritten with updated mode annotation.",
        }
    return {
        "cursor_pick": tr(
            "Под курсором: временно обрабатывает небольшую область вокруг указателя, автоматически или вручную выбирает метод и помогает быстро выделить объект под курсором без переключения контекста."
        ),
        "без обработки": tr(
            "Режим без обработки: ROI просто отображается без маски и контуров. Overlay очищается, авто‑сохранение маски не выполняется и новые файлы в серии изображений элемента не создаются."
        ),
        "single_method": tr(
            "Одиночный метод: выберите конкретный CV‑метод во втором списке и настраивайте его параметры ниже."
        ),
        "pipeline_linear": tr(
            "Pipeline: линейная последовательность шагов обработки. Подходит, когда нужен предсказуемый конвейер фильтров и пост‑обработки."
        ),
        "pipeline_graph": tr(
            "Граф методов: расширенный workspace с нелинейным method flow. Подходит для ветвлений, служебных узлов и более сложного потока CV‑данных, чем в линейном pipeline."
        ),
        "Pipeline": tr(
            "Pipeline: линейная последовательность шагов обработки. Подходит, когда нужен предсказуемый конвейер фильтров и пост‑обработки."
        ),
        "Edges": tr(
            "Edges (Canny): строит бинарную карту границ по ROI, извлекает контуры и показывает их в overlay. При «Применить» маска автоматически сохраняется как PNG для выбранного элемента, а по кнопке «Сохранить» полный результат (маска, контуры, метрики) пишется в CV‑сессию."
        ),
        "Color": tr(
            "Color (HSV): выделяет пиксели по диапазонам H/S/V (с пипеткой и морфологией open/close/erode/dilate), строит маску и контуры по ней. При «Применить» маска ROI сохраняется как отдельный PNG в сессии скриншота и добавляется в серию изображений элемента с аннотацией параметров."
        ),
        "Color-KMeans": tr(
            "Color-KMeans: кластеризация цветов ROI в пространстве HSV с числом кластеров k. Выделенный кластер переводится в бинарную маску, очищается морфологическими операциями и используется для контуров и overlay. Маска автоматически сохраняется как PNG и может быть записана в CV‑сессию через «Сохранить»."
        ),
        "Seg-GrabCut": tr(
            "Seg-GrabCut: сегментация переднего плана по графовой модели. Результат – маска foreground (FG), к которой можно применить erode/dilate. Маска используется для overlay и контуров и при «Применить» перезаписывает авто‑маску выбранного элемента (PNG в директории сессии) с пометкой режима и параметров."
        ),
        "Seg-Watershed": tr(
            "Seg-Watershed: автоматическая сегментация через watershed (Otsu‑порог, distance transform, connected components). Выбирается крупный foreground‑кластер, превращается в бинарную маску и при необходимости чистится морфологией. Маска сохраняется как PNG авто‑маска элемента и может быть экспортирована отдельно через команды экспорта."
        ),
        "Seg-Superpixels": tr(
            "Seg-Superpixels (SLIC): разбивает ROI на суперпиксели с параметрами region_size и ruler."
        ),
        "Seg-YOLO": tr(
            "Seg-YOLO: автоматическая instance segmentation с помощью YOLOv8-seg. Распознаёт 80 классов COCO (person, car, dog и др.). Стратегии: all (все объекты), center (ближайший к центру), largest (самый большой)."
        ),
        "OmniParser": tr(
            "OmniParser: детекция UI элементов (кнопки, иконки, поля ввода) с помощью моделей от Microsoft. Поддерживает captioning для описания элементов. Требует скачивания моделей (~550 MB)."
        ),
        "Hough-Lines": tr("Hough-Lines: ищет линейные примитивы по ROI."),
        "Hough-Circles": tr(
            "Hough-Circles: детектирует окружности с параметрами dp и minDist. Формирует маску окружностей и контуры по ней, отображает результат в overlay. При каждом «Применить» новая маска окружностей перезаписывает PNG авто‑маски элемента и при необходимости сохраняется в CV‑сессию."
        ),
        "MSER": tr(
            "MSER: ищет устойчивые по интенсивности регионы (MSER), рисует их выпуклые оболочки в маске и извлекает контуры. Подходит для поиска текстовых/контрастных областей. Маска MSER сохраняется как авто‑маска элемента (PNG) и может быть дополнительно использована при экспорте или сохранении сегментов."
        ),
        "Connected-Components": tr(
            "Connected-Components: находит связные компоненты на бинаризованном изображении с фильтрацией по площади (area_min/area_max). Строит маску компонент, контуры и метрику количества объектов. При «Применить» маска компонент сохраняется как PNG авто‑маска элемента и может быть сохранена в CV‑сессию."
        ),
        "Contours": tr(
            "Contours: не пересчитывает новую маску, а заново извлекает контуры из последней полученной маски с учётом параметров фильтрации. Удобно менять пороги по площади/круглости без повторного запуска алгоритма. При этом авто‑маска PNG остаётся прежней по пикселям, но перезаписывается с актуальной аннотацией режима."
        ),
    }


# =============================================================================
# Функции инициализации подсказок
# =============================================================================


def init_cv_tooltips(panel):
    """
    Устанавливает тултипы для всех элементов управления CVPanel.

    Args:
        panel: CVPanel
    """
    tooltips = get_widget_tooltips()

    for attr_name, tooltip_text in tooltips.items():
        try:
            widget = getattr(panel, attr_name, None)
            if widget is not None:
                widget.setToolTip(tooltip_text)
        except Exception as exc:
            logger.debug(
                "CVPanel help: failed to set tooltip for widget '%s': %s",
                attr_name,
                exc,
            )


# =============================================================================
# Классы для отображения подсказок в ComboBox
# =============================================================================


class ComboToolTipListView(QListView):
    """ListView для ComboBox с поддержкой тултипов."""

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
    """Делегат для отображения тултипов в элементах ComboBox."""

    def helpEvent(self, event, view, option, index):
        if isinstance(event, QHelpEvent):
            text = index.data(Qt.ItemDataRole.ToolTipRole)
            if text:
                QToolTip.showText(event.globalPos(), text, view)
                return True
        return super().helpEvent(event, view, option, index)


class HelpButton(QToolButton):
    """Кнопка справки (?) с всплывающим диалогом."""

    def __init__(self, parent, help_text: str):
        super().__init__(parent)
        self._help_text = help_text or ""
        self.setText("?")
        self.setToolTip(parent.tr("Справка"))
        self.setAutoRaise(True)
        self.clicked.connect(self._show_help)

    def _show_help(self):
        QMessageBox.information(
            self.parent(), self.parent().tr("Справка"), self._help_text
        )

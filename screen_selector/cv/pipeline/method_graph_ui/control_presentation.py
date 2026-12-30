"""Translation of built-in control labels without rewriting authored titles."""
from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

_TITLES = {
    "collect_detections": QT_TRANSLATE_NOOP("CVGraphControl", "Собрать объекты"),
    "place_roi_masks": QT_TRANSLATE_NOOP("CVGraphControl", "Разместить маски ROI"),
    "nested_correction": QT_TRANSLATE_NOOP("CVGraphControl", "Коррекция вложенной схемой"),
    "bounded_repeat": QT_TRANSLATE_NOOP("CVGraphControl", "Три повтора обработки"),
    "roi_objects": QT_TRANSLATE_NOOP("CVGraphControl", "YOLO → обработка каждого объекта"),
    "graph_subgraph": QT_TRANSLATE_NOOP("CVGraphControl", "Вложенная схема"),
    "roi_map": QT_TRANSLATE_NOOP("CVGraphControl", "Для каждого объекта"),
    "graph_repeat": QT_TRANSLATE_NOOP("CVGraphControl", "Повторять обработку"),
    "graph_input": QT_TRANSLATE_NOOP("CVGraphControl", "Вход вложенной схемы"),
    "mask_combine": QT_TRANSLATE_NOOP("CVGraphControl", "Операции с масками"),
    "merge_image": QT_TRANSLATE_NOOP("CVGraphControl", "Среднее изображений"),
    "merge_mask": QT_TRANSLATE_NOOP("CVGraphControl", "Максимум масок"),
    "image_blend": QT_TRANSLATE_NOOP("CVGraphControl", "Смешать изображения"),
    "extract_value": QT_TRANSLATE_NOOP("CVGraphControl", "Извлечь значение"),
    "mask_intersection": QT_TRANSLATE_NOOP("CVGraphControl", "Пересечение двух масок"),
    "image_blend_compare": QT_TRANSLATE_NOOP("CVGraphControl", "Смешивание с обработанным изображением"),
    "condition_mask": QT_TRANSLATE_NOOP("CVGraphControl", "Площадь маски: условие"),
    "condition_contours": QT_TRANSLATE_NOOP("CVGraphControl", "Число контуров: условие"),
    "condition_detections": QT_TRANSLATE_NOOP("CVGraphControl", "Число объектов: условие"),
    "condition_elements": QT_TRANSLATE_NOOP("CVGraphControl", "Число элементов: условие"),
    "condition_text": QT_TRANSLATE_NOOP("CVGraphControl", "Текст: условие"),
    "condition_value": QT_TRANSLATE_NOOP("CVGraphControl", "Данные: условие"),
    "logic_boolean": QT_TRANSLATE_NOOP("CVGraphControl", "Логика: И / ИЛИ / XOR / НЕ"),
    "if_image": QT_TRANSLATE_NOOP("CVGraphControl", "Выбор по условию: изображение"),
    "if_mask": QT_TRANSLATE_NOOP("CVGraphControl", "Выбор по условию: маска"),
    "if_contours": QT_TRANSLATE_NOOP("CVGraphControl", "Выбор по условию: контуры"),
    "if_detections": QT_TRANSLATE_NOOP("CVGraphControl", "Выбор по условию: объекты"),
    "if_elements": QT_TRANSLATE_NOOP("CVGraphControl", "Выбор по условию: элементы"),
    "if_text": QT_TRANSLATE_NOOP("CVGraphControl", "Выбор по условию: текст"),
    "if_values": QT_TRANSLATE_NOOP("CVGraphControl", "Выбор по условию: данные"),
    "mask_coverage_choice": QT_TRANSLATE_NOOP("CVGraphControl", "Выбор маски по площади"),
    "filter_detections": QT_TRANSLATE_NOOP("CVGraphControl", "Фильтр объектов"),
    "filter_yolo_objects": QT_TRANSLATE_NOOP("CVGraphControl", "YOLO → отбор объектов"),
}

_TEXTS = (
    QT_TRANSLATE_NOOP("CVGraphControl", "Для НЕ нужен только вход a. Для И, ИЛИ и XOR подключите a и b."),
    QT_TRANSLATE_NOOP("CVGraphControl", "Выполняется при обработке последовательности кадров."),
    QT_TRANSLATE_NOOP("CVGraphControl", "Этот тип пока недоступен при обработке последовательности кадров."),
    QT_TRANSLATE_NOOP("CVGraphControl", "Подключите один из двух входов. Для mask нужна маска, для image — изображение."),
    QT_TRANSLATE_NOOP("CVGraphControl", "Служебные порты metrics и artifacts не передаются в обычный выход покадрового графа."),
    QT_TRANSLATE_NOOP("CVGraphControl", "Подключите одно или несколько изображений к одному входу. У всех изображений одинаковый вес."),
    QT_TRANSLATE_NOOP("CVGraphControl", "Подключите одну или несколько масок к одному входу. В каждом пикселе сохраняется наибольшее значение."),
    QT_TRANSLATE_NOOP("CVGraphControl", "Гамма-коррекция как вложенная схема с вынесенным параметром. Откройте тело схемы для редактирования. Модели не нужны."),
    QT_TRANSLATE_NOOP("CVGraphControl", "Три последовательных вызова схемы коррекции. Лимит повторов и времени настраивается; условие остановки доступно после добавления выхода values."),
    QT_TRANSLATE_NOOP("CVGraphControl", "YOLO → десять объектов → границы и их доля внутри каждой области. Нужна локальная модель YOLO; результат содержит ID, область, статус и выходы каждого объекта."),
    QT_TRANSLATE_NOOP("CVGraphControl", "Вложенная схема с закреплённой версией, явным интерфейсом и ограничениями выполнения."),
    QT_TRANSLATE_NOOP("CVGraphControl", "Объединение, пересечение, A минус B или XOR. Обе маски обязательны; источник и координаты должны совпадать."),
    QT_TRANSLATE_NOOP("CVGraphControl", "Смешивает изображения A и B с заданной долей B. Оба входа обязательны; размеры, формат и координаты должны совпадать."),
    QT_TRANSLATE_NOOP("CVGraphControl", "Извлекает одиночное значение по пути к полю. 0, false и null сохраняются; отсутствующее поле и неверный тип — ошибки."),
    QT_TRANSLATE_NOOP("CVGraphControl", "Canny и адаптивный порог → пересечение масок. Можно выбрать объединение, вычитание A минус B или XOR. Модели не нужны."),
    QT_TRANSLATE_NOOP("CVGraphControl", "Исходное изображение A смешивается с гамма-коррекцией B. Настройте долю B от 0 до 100 %. Модели не нужны."),
    QT_TRANSLATE_NOOP("CVGraphControl", "YOLO → фильтр уверенности → десять самых уверенных объектов. Классы и площадь рамки настраиваются в фильтре. Нужна локальная модель сегментации."),
    QT_TRANSLATE_NOOP("CVGraphControl", "Canny → площадь маски → выбор: Canny или адаптивный порог. Вторая ветвь выполняется только при недостаточной площади; значение площади доступно в результате."),
    QT_TRANSLATE_NOOP("CVGraphControl", "Сравнивает результат CV. Отсутствующий или некорректный вход останавливает этот узел с ошибкой."),
    QT_TRANSLATE_NOOP("CVGraphControl", "Вычисляет выбранную ветвь. Отсутствующее условие или выбранный результат останавливает этот узел с ошибкой."),
    QT_TRANSLATE_NOOP(
        "CVGraphControl", "Сохраняет порядок входов и происхождение объектов, включая совпадающие рамки."),
    QT_TRANSLATE_NOOP(
        "CVGraphControl", "Возвращает маски объектов на родительское изображение по геометрии выбранного выхода."),
)


def control_text(text: str) -> str:
    return QCoreApplication.translate("CVGraphControl", text) if text in _TEXTS else text


def control_title(node_type: str, title: str) -> str:
    source = _TITLES.get(node_type)
    return QCoreApplication.translate("CVGraphControl", source) if source == title else title


def control_category(label: str) -> str:
    if label == "Вложенные схемы и ROI":
        return QCoreApplication.translate("CVGraphControl", "Вложенные схемы и ROI")
    if label == "Условия и выбор":
        return QCoreApplication.translate("CVGraphControl", "Условия и выбор")
    if label == "Маски и изображения":
        return QCoreApplication.translate("CVGraphControl", "Маски и изображения")
    if label == "Данные":
        return QCoreApplication.translate("CVGraphControl", "Данные")
    return label

"""Task-oriented, presentation-only facts owned by CV operation descriptors.

These descriptions do not change method availability, ports, or execution.
The picker translates source text; Russian and English task aliases are searchable.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CVOperationDiscovery:
    aliases: tuple[str, ...] = ()
    purpose: str = ""
    result: str = ""
    limitation: str = ""


# A small task index for existing operations. Keep claims tied to their actual
# inputs and CVResult payloads; a detection or mask is not saved markup.
_DISCOVERY = {
    'ai_request': CVOperationDiscovery(
        aliases=('VLM request', 'vision language model', 'describe image', 'мультимодальная модель',
                 'описать изображение', 'сравнить снимки', 'модель общего назначения'),
        purpose='Попросить модель общего назначения с поддержкой изображений описать область или сравнить снимки.',
        result='Текстовый ответ или выбор объектов из подключённых входов.',
        limitation='Для передачи изображений и масок выберите модель с поддержкой изображений и разрешите отправку.',
    ),
    'gui_circular_progress': CVOperationDiscovery(
        aliases=('circular progress', 'module activity', 'кольцевой прогресс', 'активность модуля', 'дуга'),
        purpose='Измерить локальный контраст светлой или зелёной дуги круглого индикатора интерфейса.',
        result='Признак активности, численный контраст по лучам и маска положительных отсчётов.',
        limitation='Только GUI Automation. Отсутствие дуги даёт неопределённое состояние: при сбросе цикла активный индикатор тоже может не иметь дуги.',
    ),
    'filter_detections': CVOperationDiscovery(
        aliases=('filter detections', 'confidence', 'top k', 'sort objects', 'фильтр объектов', 'классы', 'уверенность', 'площадь рамки'),
        purpose='Отобрать найденные объекты по классу, уверенности и площади рамки; упорядочить и ограничить список.',
        result='Записи выбранных объектов с исходными идентификаторами, рамками и метаданными.',
        limitation='Нужен список объектов с рамками. Площадь считается в пикселях входа; фильтр не изменяет маски и не создаёт идентификаторы треков.',
    ),
    'image_lighting': CVOperationDiscovery(
        aliases=('lighting', 'tone', 'levels', 'brightness', 'contrast', 'gamma', 'clahe', 'освещение', 'тон', 'уровни', 'яркость', 'контраст', 'резкость'),
        purpose='Подготовить тон и контраст изображения с большим интерактивным просмотром в одиночной операции.',
        result='Изображение после воспроизводимой коррекции уровней, тона, локального контраста и деталей.',
        limitation='8-битные изображения; не восстанавливает утраченные детали. Полноэкранный редактор доступен для одиночной операции; в схеме используются числовые параметры.',
    ),
    'layout_regions': CVOperationDiscovery(
        aliases=('layout boundaries', 'semantic regions', 'separator regions', 'области по разделителям'),
        purpose='Построить именованные области по фактически обнаруженным границам и относительным правилам.',
        result='Именованные рамки, маска, выбранные кандидаты и диагностика отсутствующих или неоднозначных границ.',
        limitation='Нужны входные layout-элементы. Текстовые якоря только ограничивают выбор границ; координаты текста не заменяют границы.',
    ),
    'depth_estimation': CVOperationDiscovery(
        aliases=('depth map', 'monocular depth', 'карта глубины', 'глубина', 'расстояние'),
        purpose='Оценить глубину по изображению или открыть готовую численную карту.',
        result='Численные значения, маска валидности и цветное превью.',
        limitation='Относительная глубина не имеет масштаба в метрах. Нужна локальная модель или совмещённая карта.',
    ),
    'template_match': CVOperationDiscovery(
        aliases=('find template', 'find icon', 'найти образец', 'найти иконку', 'поиск шаблона'),
        purpose='Найти похожие участки по образцу изображения.',
        result='Рамки совпадений и маска.',
        limitation='Нужен образец; изменение вида или масштаба может снизить точность.',
    ),
    'feature_match': CVOperationDiscovery(
        aliases=('find reference', 'match features', 'найти по признакам', 'найти объект по фото'),
        purpose='Найти область по локальным признакам эталона.',
        result='Рамки совпадений и показатели сопоставления.',
        limitation='Нужен эталон с достаточным числом различимых признаков.',
    ),
    'before_after_diff': CVOperationDiscovery(
        aliases=('what changed', 'compare images', 'что изменилось', 'найти изменения', 'сравнить до после'),
        purpose='Сравнить текущий кадр с изображением «до».',
        result='Маска различий, контуры и рамки изменений.',
        limitation='Нужен снимок «до»; смещение может выглядеть как изменение. Выравнивание настраивается отдельно.',
    ),
    'align_to_reference': CVOperationDiscovery(
        aliases=('align images', 'register image', 'совместить изображения', 'выровнять по эталону'),
        purpose='Совместить текущее изображение с эталоном.',
        result='Выровненное изображение и матрица преобразования.',
        limitation='Нужен эталон; выбранная модель преобразования может не описать сложную деформацию.',
    ),
    'connected_components': CVOperationDiscovery(
        aliases=('count objects', 'count blobs', 'посчитать объекты', 'подсчитать пятна', 'связные компоненты'),
        purpose='Выделить и подсчитать связные области маски или изображения.',
        result='Маска, контуры и число принятых областей.',
        limitation='Касания объектов и качество порога влияют на число областей.',
    ),
    'contours_detect': CVOperationDiscovery(
        aliases=('find outlines', 'find contours', 'найти контуры', 'границы объектов'),
        purpose='Найти границы на изображении.',
        result='Контуры и показатели фильтрации.',
        limitation='Чувствителен к шуму и параметрам выделения границ.',
    ),
    'extract_contours': CVOperationDiscovery(
        aliases=('mask to contours', 'контуры из маски', 'извлечь контуры'),
        purpose='Извлечь контуры из подготовленной маски или изображения.',
        result='Контуры.',
        limitation='Для изображения предварительно выполняется выделение границ; результат зависит от порогов.',
    ),
    'morph': CVOperationDiscovery(
        aliases=('clean mask', 'remove specks', 'очистить маску', 'убрать шум маски', 'морфология'),
        purpose='Очистить или расширить области бинарной маски.',
        result='Изменённая маска.',
        limitation='Нужна входная маска; крупное ядро может удалить мелкие детали.',
    ),
    'hsv_mask': CVOperationDiscovery(
        aliases=('select color', 'color threshold', 'выделить по цвету', 'цветовая маска'),
        purpose='Выделить пиксели в заданном диапазоне HSV.',
        result='Маска и контуры выделенных областей.',
        limitation='Освещение и оттенки влияют на пороги; диапазон задаётся вручную.',
    ),
    'kmeans_mask': CVOperationDiscovery(
        aliases=('cluster colors', 'group colors', 'сгруппировать цвета', 'маска по кластерам'),
        purpose='Сгруппировать цвета и выделить выбранный кластер.',
        result='Маска выбранного кластера и контуры.',
        limitation='Цветовой кластер не обязательно совпадает с нужным объектом.',
    ),
    'text_ocr': CVOperationDiscovery(
        aliases=('read text', 'recognize text', 'прочитать текст', 'распознать надпись', 'ocr'),
        purpose='Распознать текст на изображении.',
        result='Текст и сведения распознавания.',
        limitation='Нужен настроенный OCR-движок; качество зависит от размера и чёткости текста.',
    ),
    'text_anchor_region': CVOperationDiscovery(
        aliases=('find region by text', 'text anchor', 'найти область по надписи', 'текстовый якорь'),
        purpose='Найти границы области по видимым текстовым якорям на каждом новом кадре.',
        result='Рамка области и, по выбору, распознанный текст внутри неё.',
        limitation='Нужен настроенный OCR-движок и однозначно распознаваемые надписи; отсутствие или повтор якоря не даёт область.',
    ),
    'preprocess_grayscale': CVOperationDiscovery(
        aliases=('gray', 'grey', 'bw', 'black white', 'monochrome', 'luma', 'серый', 'чб'),
        purpose='Преобразовать изображение в оттенки серого.',
        result='Изображение в оттенках серого.',
        limitation='Цветовые различия будут потеряны.',
    ),
    'preprocess_brightness_contrast': CVOperationDiscovery(
        aliases=('brightness', 'contrast', 'bright', 'dark', 'exposure', 'alpha', 'beta', 'яркость', 'контраст'),
        purpose='Изменить общую яркость и контраст.',
        result='Скорректированное изображение.',
        limitation='Слишком сильная коррекция может потерять детали в светах или тенях.',
    ),
    'preprocess_gamma': CVOperationDiscovery(
        aliases=('gamma', 'shadows', 'highlights', 'lighten', 'darken', 'гамма', 'светлее', 'темнее'),
        purpose='Осветлить или затемнить полутона через гамма-коррекцию.',
        result='Изображение после гамма-коррекции.',
        limitation='Не восстанавливает детали, отсутствующие в исходном изображении.',
    ),
    'preprocess_clahe': CVOperationDiscovery(
        aliases=('clahe', 'local contrast', 'histogram', 'equalize', 'adaptive contrast', 'ocr contrast', 'локальный контраст'),
        purpose='Усилить локальный контраст.',
        result='Изображение с изменённым локальным контрастом.',
        limitation='Может усилить шум вместе с полезными деталями.',
    ),
    'preprocess_gaussian_blur': CVOperationDiscovery(
        aliases=('gaussian', 'blur', 'smooth', 'denoise', 'noise', 'размытие', 'сглаживание'),
        purpose='Сгладить изображение гауссовым размытием.',
        result='Размытое изображение.',
        limitation='Слишком сильное размытие скрывает мелкие границы.',
    ),
    'preprocess_median_blur': CVOperationDiscovery(
        aliases=('median', 'speckle', 'salt pepper', 'impulse noise', 'dots', 'remove dots', 'медианный', 'точки'),
        purpose='Сгладить точечный шум медианным фильтром.',
        result='Сглаженное изображение.',
        limitation='Мелкие детали размером с ядро фильтра могут исчезнуть.',
    ),
    'preprocess_resize': CVOperationDiscovery(
        aliases=('resize', 'scale', 'upscale', 'downscale', 'fit width', 'fit box', 'ocr scale', 'размер', 'масштаб'),
        purpose='Изменить размер изображения.',
        result='Изображение нового размера.',
        limitation='Масштабирование не добавляет исходных деталей и меняет координаты.',
    ),
    'preprocess_crop_pad': CVOperationDiscovery(
        aliases=('crop', 'pad', 'padding', 'margin', 'trim', 'inset', 'border', 'обрезка', 'поля'),
        purpose='Обрезать изображение или добавить поля.',
        result='Изображение с новыми границами.',
        limitation='Обрезанные пиксели недоступны следующим шагам; координаты меняются.',
    ),
    'preprocess_rotate': CVOperationDiscovery(
        aliases=('rotate', 'rotation', 'angle', 'tilt', 'поворот', 'угол'),
        purpose='Повернуть изображение на заданный угол.',
        result='Повёрнутое изображение.',
        limitation='После поворота края могут быть обрезаны или дополнены; координаты меняются.',
    ),
    'preprocess_deskew': CVOperationDiscovery(
        aliases=('deskew', 'straighten', 'skew', 'tilt', 'ocr deskew', 'выравнивание', 'наклон'),
        purpose='Оценить наклон и выпрямить изображение.',
        result='Выпрямленное изображение.',
        limitation='Оценка наклона может ошибаться при слабых или неоднозначных границах.',
    ),
}


def operation_discovery(step_type: str) -> CVOperationDiscovery:
    return _DISCOVERY.get(str(step_type or ""), CVOperationDiscovery())

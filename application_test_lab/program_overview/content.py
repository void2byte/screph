"""Architecture-led orientation; concrete workflows live in the task chapters."""
from PySide6.QtCore import QT_TRANSLATE_NOOP
from ..demo_scenes import scene
from ..lighting_demo.content import SCENES as LIGHTING_SCENES


# This is a copied, already authored project, not a recording of its creation.
SCENES = (
    scene("workspace", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проект поиска детали"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В проекте сохранены исходное изображение, область поиска, образец детали и результаты обработки. По этим данным программа должна найти деталь после перемещения и вернуть пустой результат, если её нет.")),
    scene("capture", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Источник и выбранный кадр"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Захват получает изображения из окна, камеры, файла или потока. На таймлайне выбирается кадр для работы. Область захвата ограничивает входные пиксели, а область обработки — расчёт внутри уже полученного изображения.")),
    scene("canvas", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Область поиска и образец"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Большая рамка задаёт область поиска, меньшая — образец детали. Указатель покажет выбор назначения создаваемого объекта. Форма рамки задаётся отдельно: одинаковые прямоугольники могут представлять элемент, признак или область датасета."),
          ),
    scene("relations", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Дерево, граф и связи"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Дерево и граф показывают одну разметку с разных сторон. Связи задают отношения между объектами. Область-контейнер хранит состав группы, а временный выбор позволяет одновременно перемещать или изменять несколько рамок."),
          ),
    scene("processing", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Расчёт и сохранённая маска"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выберите область или всё изображение, затем операцию либо схему из шагов. Кнопка пересчёта получает результат для текущих параметров. Маску нужно сравнить с исходником; сохранённый результат останется связан с объектом и запуском обработки."),
          ),
    *LIGHTING_SCENES,
    scene("features", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Признаки объекта"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Характерная часть детали может стать отдельным признаком: фрагментом изображения, контуром или другой геометрией. В панели можно проверить его владельца и исходные данные. Это помогает описать, чем искомый объект отличается от похожих.")),
    scene("inspector", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверка исходника и результата"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Инспектор показывает исходное изображение и распределение его яркости. Гистограмма помогает оценить светлые и тёмные участки перед выбором обработки. Вкладки переключают доступные способы анализа; указатель покажет их расположение.")),
    scene("sequences", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Последовательности кадров"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В этом разделе работают с последовательностями кадров. Начните с записи или импорта кадров, затем выберите последовательность для анализа движения и изменений во времени.")),
    scene("datasets", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Подготовка датасета"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Первый шаг здесь — создать или выбрать датасет. Затем добавьте изображения, классы и разметку, проверьте примеры. Подготовленный набор можно использовать независимо от текущего кадра Canvas.")),
    scene("training", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Обучение и оценка качества"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Для настройки обучения сначала выберите подготовленный датасет. Затем задайте тип задачи, параметры и вычислительную среду. После обучения оцените ошибки на проверочных примерах и подготовьте исправления данных для следующей версии.")),
    scene("agent", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Задача агенту и проверка изменений"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Перед отправкой задачи агенту проверьте модель и контекст. Кнопка изображения добавляет текущий кадр, если это разрешено настройками. Например, можно попросить предложить классы и рамки; полученные предложения нужно проверить перед применением.")),
    scene("code", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Из проекта в программу"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Здесь открыта рабочая копия проекта и его JSON. Изображения, разметка, правила и материалы обработки дают агенту контекст для создания программы. Генерация и проверка на исходном, смещённом и пустом кадрах показаны в отдельной демонстрации Screph Code.")),
    scene("runtime", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Запуск и проверка"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Здесь выбирают цель запуска и источник изображения, затем проверяют их готовность. Для автоматизации потребуется также средство ввода. После запуска сверяйте найденный объект, координаты и выполненное действие с ожидаемым результатом.")),
    scene("voice", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Две голосовые команды"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Голосовое описание заполняет текст выбранного объекта. Голосовая задача обращается к агенту. Указатель покажет обе команды; перед записью выберите нужное назначение, а после распознавания проверьте полученный текст."),
          ),
    scene("help", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Справка и практические маршруты"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В справке можно найти порядок действий, ограничения и требования к компонентам. Практические демонстрации показывают отдельные задачи: создание проекта, обработку изображения, подготовку датасета и работу с кодом.")),
    scene("conclusion", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Следующий шаг"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Для поиска детали продолжите созданием проекта на Canvas и передачей в Screph Code. Для обработки фотографии начните с практики Canny, цвета или порога. Сохраняйте проект вместе с результатами, чтобы вернуться к проверенному состоянию.")),
)

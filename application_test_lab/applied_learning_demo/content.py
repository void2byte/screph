"""Photograph classification through the existing Learning owners."""
from PySide6.QtCore import QT_TRANSLATE_NOOP
from ..demo_scenes import scene

TITLE = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Цветы: от разметки до проверки модели")
DESCRIPTION = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверяем классы фотографий Flowers mini, выполняем одну CPU-эпоху и запускаем полученный кандидат на изображении в Проверке модели.")
INTRO_SPEECH = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем фотографии цветов, проверим разметку и подготовим короткий эксперимент. Затем выполним одну эпоху обучения и проверим полученную модель на изображении. Метрики и ответ будут получены во время этого запуска.")

SCENES = (
    scene("applied-learning.flowers", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Фотографии и классы"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Flowers mini содержит 300 фотографий и пять классов цветов. Откроем учебный набор как редактируемый датасет и выберем фотографию ромашки."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем учебный набор из трёхсот фотографий. В нём пять классов цветов. Выберем фотографию ромашки и проверим назначенный класс.")),
    scene("applied-learning.label", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверить назначение класса"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Снимем класс у выбранной фотографии и назначим «Daisy» кнопкой разметки. Изменение сохраняется в датасете; проверим его перед обучением."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Снимем назначенный класс, затем выберем класс ромашки кнопкой разметки. Проверим, что фотография снова имеет правильный класс и изменение сохранено.")),
    scene("applied-learning.agent", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Объяснение эксперимента"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Посмотрим записанное объяснение агента: какие данные и параметры нужны для короткого эксперимента. Настройки применим в панели обучения."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Посмотрим ранее записанный ответ агента о подготовке короткого эксперимента. Затем зададим параметры в панели обучения.")),
    scene("applied-learning.recipe", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Одна эпоха на CPU"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выберем MobileNetV3 Small без предобученных весов: CPU, одна эпоха, пакет 4 и размер изображения 64. Проверим выбранную ML-среду перед запуском."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выберем модель без предобученных весов. Зададим процессор, одну эпоху, пакет из четырёх изображений и размер шестьдесят четыре. Проверим среду обучения.")),
    scene("applied-learning.preview", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверить подготовленные изображения"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Начало обучения фиксирует версию датасета и показывает предпросмотр подготовки. Проверим изображения, подтвердим продолжение и дождёмся завершения настоящего запуска."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Начнём обучение. Программа зафиксирует версию датасета и покажет подготовленные изображения. Подтвердим продолжение и дождёмся окончания одной эпохи.")),
    scene("applied-learning.candidate", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Запуск, метрики и кандидат"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверим завершённый запуск в истории, его метрики и сохранённые веса. Одна эпоха показывает рабочий цикл; качество модели оценивают по отдельной проверке."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Посмотрим завершённый запуск, полученные метрики и сохранённые веса кандидата. Короткое обучение показывает рабочий цикл. Качество модели требует отдельной проверки.")),
    scene("applied-learning.runtime", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Ответ кандидата на фотографии"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем кандидата в Проверке модели, выберем фотографию и запустим обработку. Посмотрим ответ модели на этом изображении."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем полученный кандидат в Проверке модели. Выберем фотографию, подключим цель и запустим обработку. Посмотрим ответ модели и завершение обработки изображения.")),
)

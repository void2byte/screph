"""Paired authored captions and speech for workspace settings and local help."""
from PySide6.QtCore import QT_TRANSLATE_NOOP
from ..demo_scenes import scene

TITLE = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Рабочее окружение и помощь")
DESCRIPTION = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "На фотографии контрольного листа проверяем расположение настроек рабочего окружения, открываем историю, данные и приватность, затем находим статью встроенной справки. Голосовой раздел показывает выбранный распознаватель и готовность без записи с микрофона.")
INTRO_SPEECH = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем контрольный лист и пройдём по настройкам рабочего окружения. Затем проверим историю, данные и приватность, голосовой раздел и встроенную справку.")

SCENES = (
    scene("workspace.source", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Контрольный лист"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открываем фотографию контрольного листа как рабочий исходник."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем фотографию контрольного листа. Для работы с такими изображениями проверим настройки программы и расположение справки.")),
    scene("workspace.hotkeys", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Горячие клавиши"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Поиск и список действий помогают проверить назначенные сочетания клавиш."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В горячих клавишах есть поиск и список действий. Здесь проверяют назначенные сочетания для работы с изображением. Сейчас показываем их расположение.")),
    scene("workspace.tray", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Настройки трея"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Показываем запуск при входе в Windows и начальное окно. Папка снимков находится в разделе файлов, доступном через связанные настройки."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В главном окне слева выбирают раздел, а справа открывают его настройки.")),
    scene("workspace.input", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Эмуляция ввода"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выбранный способ ввода относится к программам автоматизации. Просматриваем настройки подключения."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Для программ автоматизации здесь выбирают способ ввода и настраивают подключение. В этой сцене просматриваем текущий выбор; действие на устройстве не выполняется.")),
    scene("workspace.logging", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Логирование"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Уровень логирования определяет подробность диагностических сообщений."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Уровень логирования определяет подробность сообщений при диагностике ошибок. Покажем его расположение, чтобы к настройке можно было вернуться после сбоя.")),
    scene("workspace.authoring", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Настройки разметки"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Вкладки разметки объединяют выделение, семантику, интерфейс, файлы и форматы."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Настройки разметки объединяют выделение, семантику, интерфейс, файлы и форматы. Минимальный размер выделения помогает настроить работу с небольшими областями контрольного листа.")),
    scene("workspace.training", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Настройки обучения"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Исполнитель и жизненный цикл задают способ запуска задач обучения."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В настройках обучения выбирают исполнителя и жизненный цикл процесса. Это настройки запуска задач; само обучение показано в отдельном маршруте на фотографиях цветов.")),
    scene("workspace.history", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "История настроек"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открываем историю настроек через меню Инструменты. Изменения и контрольные точки доступны для просмотра."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Откроем историю настроек через меню Инструменты. Здесь можно просмотреть изменения и контрольные точки перед решением о восстановлении настроек.")),
    scene("workspace.privacy", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Данные и приватность"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открываем список областей данных. Проверка наличия и очистка запускаются отдельными действиями."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В меню Инструменты откроем Данные и приватность. Список описывает области хранения данных. Проверка наличия и очистка запускаются отдельными кнопками; сейчас знакомимся со списком.")),
    scene("workspace.voice", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Готовность голосового описания"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Показываем выбранный способ голосового ввода и его готовность. Распознавание требует подготовленной среды и источника звука."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Посмотрим выбранный способ голосового ввода и его готовность. Для распознавания нужна подготовленная среда и источник звука. Эта сцена показывает настройки; распознавание не запускается.")),
    scene("workspace.help", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Статья о захвате"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открываем руководство по захвату в дереве встроенной справки."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Во встроенной справке откроем руководство по захвату. Эта статья объясняет источники изображений и работу с кадрами. Статья выбирается в дереве разделов.")),
    scene("workspace.return", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Возвращение к изображению"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Возвращаемся к контрольному листу. Настройки и справка доступны для дальнейшей работы."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Вернёмся к контрольному листу. Теперь можно продолжить разметку или обработку изображения и открыть нужную настройку либо статью справки.")),
)

"""Russian narration for the contextual feedback demonstration."""

from PySide6.QtCore import QT_TRANSLATE_NOOP

SCENARIO_ID = "demo.context-feedback"
TITLE = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Обратная связь с контекстом")
INTRO = QT_TRANSLATE_NOOP(
    "ApplicationTestLabCatalog",
    "Кнопка в шапке открывает выбор объектов. Ссылки на них входят прямо в сообщение: можно уточнить контекст каждой, описать улучшение или воспроизводимую ошибку и вернуться к работе.",
)
DESCRIPTIONS = (
    ("entry", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Быстрый вход"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Нажимаем кнопку обратной связи в шапке. Программа предлагает выбрать нужные части интерфейса, не закрывая рабочее окно.")),
    ("pick", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Несколько объектов"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Отмечаем два элемента интерфейса. Каждый становится отдельным наблюдением: их можно описать и проверить независимо.")),
    ("proposal", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Предложение по улучшению"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В черновике описываем неудобство и желаемое поведение. Ссылки на выбранные элементы остаются внутри фразы именно там, где стоял курсор.")),
    ("metadata", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Контекст каждой ссылки"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Контекстное меню ссылки показывает, что сохранено для элемента, включая его размер в момент выбора. Отключаем положение у одной ссылки и проверяем, что сведения второй не меняются.")),
    ("repick", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Добавить из чата"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Из открытого чата снова запускаем выбор. Новая ссылка возвращается в тот же черновик к сохранённой позиции курсора; второй чат не появляется.")),
    ("bug", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сообщение об ошибке"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Для ошибки записываем точные шаги, ожидаемый и фактический результат. Так проблему можно воспроизвести, а приложенный объект указывает на место сбоя.")),
    ("return", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Вернуться к работе"),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Перед отправкой сообщение можно проверить. Закрываем учебный черновик и продолжаем работу с тем же окном и исходным выбором.")),
)

# Composer examples are translated as UI content; references remain rich-text
# anchors inserted by the actual support editor.
PROPOSAL_PREFIX = QT_TRANSLATE_NOOP(
    "ApplicationTestLabCatalog", "Предложение: поиск настройки и переход в раздел через "
)
PROPOSAL_AFTER_LINKS = QT_TRANSLATE_NOOP(
    "ApplicationTestLabCatalog",
    ". Сейчас после выбора результата трудно понять, какой раздел открыт, и запрос теряется. "
    "Было бы удобнее сохранить запрос и явно подсветить выбранный раздел. "
    "Дополнительно проверьте также "
)
PROPOSAL_INSERTION_TAIL = QT_TRANSLATE_NOOP(
    "ApplicationTestLabCatalog", " при повторном поиске."
)
BUG_TEMPLATE = QT_TRANSLATE_NOOP(
    "ApplicationTestLabCatalog",
    "Учебный пример сообщения об ошибке. Шаги: 1. Открыть настройки. "
    "2. Найти нужный раздел. 3. Нажать кнопку справки {reference}. "
    "Ожидается: справка открывается рядом с кнопкой. "
    "Фактически: в описываемом случае окно справки не появилось. "
    "Условия: повторить после возврата из найденного раздела; приложить версию приложения и снимок экрана."
)

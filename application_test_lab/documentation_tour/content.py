"""Short visible and spoken Russian descriptions of documentation surfaces."""
from PySide6.QtCore import QT_TRANSLATE_NOOP

from ..demo_scenes import scene


SCENES = (
    scene("main-window", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Главное окно"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В главном окне слева выбирают раздел, а справа открывают его настройки."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В главном окне слева выбирают раздел, а справа открывают его настройки.")),
    scene("program-modes", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Режимы программы"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Режим работы выбирают в общих настройках. Здесь же видно состояние открытого Canvas."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Режим работы выбирают в общих настройках. Здесь же видно состояние открытого Canvas.")),
    scene("simplified-mode", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Упрощённый режим"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Переключатель «Упрощённый режим» находится в общих настройках. Включим его. Программа пропускает повторные подтверждения обычных действий и автоматически применяет настроенную обработку. После выбора области на канвасе панель компьютерного зрения открывается и увеличивается. Параметры и результат остаются доступны для проверки и изменения."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Переключатель «Упрощённый режим» находится в общих настройках. Включим его. Программа пропускает повторные подтверждения обычных действий и автоматически применяет настроенную обработку. После выбора области на канвасе панель компьютерного зрения открывается и увеличивается. Параметры и результат остаются доступны для проверки и изменения.")),
    scene("manual-control", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Вернуться к ручному управлению"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Чтобы снова управлять этапами вручную, снимите галочку «Упрощённый режим». Настроенные операции и их параметры сохраняются. Режим применяется сразу; включать и выключать его можно по ходу работы."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Чтобы снова управлять этапами вручную, снимите галочку «Упрощённый режим». Настроенные операции и их параметры сохраняются. Режим применяется сразу; включать и выключать его можно по ходу работы.")),
    scene("settings", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Навигация по настройкам"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Список слева открывает разделы настроек. Поиск помогает найти нужный параметр."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Список слева открывает разделы настроек. Поиск помогает найти нужный параметр.")),
    scene("projects", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Менеджер проектов"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Менеджер показывает учебный проект. Его можно выбрать и открыть для работы на Canvas."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Менеджер показывает учебный проект. Его можно выбрать и открыть для работы на Canvas.")),
    scene("history", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "История изменений Canvas"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "После перемещения учебной рамки история показывает доступные состояния. Из неё можно вернуться к прежнему положению."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "После перемещения учебной рамки история показывает доступные состояния. Из неё можно вернуться к прежнему положению.")),
    scene("processing-graph", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Граф обработки"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Узлы графа задают входное изображение и операции обработки. Линии показывают, как данные переходят между ними."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Узлы графа задают входное изображение и операции обработки. Линии показывают, как данные переходят между ними.")),
)

"""Visible and spoken text of the film about work through MCP.

Program surfaces (Agent settings, the window which connects an agent, the MCP
indicator and its menu, Canvas, the request journal) are shown in the real
application. Only the multi-agent work and the merge use the scheme page; its
scene ids are ``PAGE_SCENES``. Russian speech spells Latin product names in
Cyrillic where the speech model would read them letter by letter.
"""
from PySide6.QtCore import QT_TRANSLATE_NOOP

from ..demo_scenes import scene

SCENARIO_ID = "demo.mcp-practice"
PAGE_SCENES = ("instances", "branch", "preview", "merge", "result")
TITLE = QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Работа через MCP: внешний агент и несколько агентов")
INTRO = QT_TRANSLATE_NOOP(
    "ApplicationTestLabCatalog",
    "Внешний агент подключается к Screph через MCP, открывает задачу, размечает учебный снимок и сохраняет "
    "проект; меню индикатора MCP переключает показ его действий. Затем схема объясняет работу нескольких "
    "агентов в своих ветках и слияние результата.")
INTRO_SPEECH = QT_TRANSLATE_NOOP(
    "ApplicationTestLabCatalog",
    "Внешний агент, например Кодекс или Клод Код, может работать в Скреп через MCP. Посмотрим, как агент "
    "подключается и выполняет задачу, а затем как несколько агентов работают над одним проектом и сводят результат.")

SCENES = (
    scene("connection", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Где подключить"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Настройки → Агенты → «Подключить агента…»: одна команда подключения для Claude Code, Codex и другого MCP-клиента."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Локальный MCP запускается вместе с программой. Для Кодекс Десктоп эта кнопка готовит рабочую папку и инструкцию. Для другого MCP-клиента можно скопировать команду подключения.")),
    scene("agent_connected", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Агент подключился"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Агент подключается к этому экземпляру по его файлу подключения. Он появляется в списке окна «Агенты», которое открывает кнопка в шапке Selector. Роль агента играет сценарный MCP-клиент с заранее заданными вызовами."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Агент подключается к этому экземпляру по его файлу подключения. Здесь роль агента играет сценарный MCP-клиент с заранее заданными вызовами, сами вызовы настоящие. Кнопка «Агенты» в шапке селектора открывает окно со всеми агентами. Наш агент уже в списке.")),
    scene("task", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Задача"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Агент открывает учебный снимок и создаёт задачу. Строка агента в окне «Агенты» показывает, чем он занят; в меню этого окна включаем полную визуализацию действий."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Агент открывает учебный снимок и создаёт задачу. В окне «Агенты» строка агента показывает, чем он занят. В меню этого окна включим полную визуализацию, чтобы каждое действие агента было видно до конца.")),
    scene("canvas_actions", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Действия на Canvas"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Агент отмечает деталь и ориентир и задаёт описание ориентира. Операции выполняет владелец Canvas с обычной проверкой и отменой."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Агент отмечает деталь и ориентир. Каждую операцию выполняет владелец, здесь канвас, с обычной проверкой и отменой. Рамки остаются редактируемыми объектами проекта, а описание ориентира видно в информационной панели.")),
    scene("display_modes", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Режимы показа"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Агент отмечает решётку и уточняет описание детали в полной визуализации. Меню окна «Агенты» также предлагает режим без визуализации и оптимизированный режим по умолчанию."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Агент отмечает решётку и уточняет описание детали, и каждое действие видно до конца. В том же меню есть режим без визуализации, где виден только результат, и оптимизированный режим по умолчанию. Он показывает действия, но не задерживает агента.")),
    scene("receipts", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Квитанции и сохранение"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Изменение считается применённым только по квитанции владельца. При неизвестном исходе агент проверяет статус и не повторяет операцию. Сохранение записывает проект в рабочую папку задачи; об этом сообщает строка состояния."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Рамки и описания агент считает применёнными только после квитанции владельца. Если исход вызова неизвестен, агент проверяет статус и не повторяет операцию. Сохранение записывает проект в рабочую папку задачи, об этом сообщает строка состояния.")),
    scene("open_scheme", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Несколько агентов"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Работу нескольких агентов над одним проектом объясняет схема из меню окна «Агенты»."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Когда над одним проектом работают несколько агентов, порядок их работы объясняет схема. Она открывается из того же меню.")),
    scene("instances", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Свои экземпляры"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "У каждого агента свой экземпляр Screph со своими настройками и автосохранением, свой клон проекта и своя ветка. Сообщения агенты передают вне Screph."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Каждый агент запускает свой экземпляр Скреп со своими настройками и автосохранением и работает в своём клоне проекта и своей ветке. Скреп не передаёт сообщения между агентами, они договариваются вне программы.")),
    scene("branch", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Работа в ветке"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Save записывает проект в клон агента, команда веток проекта фиксирует изменения, ветка отправляется в общий репозиторий."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Задача агента открыта с папкой результата в его клоне, поэтому сохранение записывает проект прямо туда. Изменения фиксирует команда веток проекта, а ветка отправляется в общий репозиторий.")),
    scene("preview", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Предпросмотр слияния"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Назначенный агент получает ветки и запрашивает отчёт слияния: добавленные и изменённые объекты, перенумерация и конфликты, без записи."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Назначенный агент получает ветки и запрашивает предварительный отчёт слияния. Отчёт показывает добавленные и изменённые объекты, перенумерацию и конфликты, ничего не записывая.")),
    scene("merge", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Слияние"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проект сохранён, задача завершена, документ освобождён. Команда веток сливает проект, конфликты решаются по объектам, результат открывается заново и фиксируется в main."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Перед слиянием проект сохранён, задача завершена и документ освобождён. Команда веток сливает проект, конфликты решаются по отдельным объектам. Агент открывает результат заново, проверяет его и фиксирует мейн.")),
    scene("result", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Результат"),
          QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Потребителям публикуется только main без .git. Дальше с проектом работает Screph Code или другой агентный инструмент."),
          speech_text=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Потребителям публикуется только мейн, без служебных файлов гита. Дальше с результатом работает Скреп Код или другой агентный инструмент, который обрабатывает проект Скреп.")),
)

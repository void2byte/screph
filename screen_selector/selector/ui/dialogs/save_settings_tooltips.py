from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, Qt
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QLayout, QWidget

from screen_selector.selector.ui.shell.tooltip_manager import (
    build_learning_tooltip_html,
)

TOOLTIP_WIDTH = 430


@dataclass(frozen=True)
class TooltipCopy:
    summary: str
    details: str = ""


def _tooltip(copy: TooltipCopy) -> str:
    details = QCoreApplication.translate('SaveSettingsTooltips', copy.details) if copy.details else None
    return build_learning_tooltip_html(
        QCoreApplication.translate('SaveSettingsTooltips', copy.summary),
        details=details,
        width=TOOLTIP_WIDTH,
    )


_AGENT_CONTENT_COPY = TooltipCopy(
    QT_TRANSLATE_NOOP(
        "SaveSettingsTooltips",
        "Управляет составом экспериментальной AI-проекции, не меняя canonical.",
    ),
    QT_TRANSLATE_NOOP(
        "SaveSettingsTooltips",
        "Отключённые данные не удаляются: точный canonical и связанные JSON "
        "остаются в content-addressed архиве, а coverage в agent_context.json "
        "явно сообщает агенту, что было исключено или усечено.",
    ),
)


CONTROL_TOOLTIPS: dict[str, TooltipCopy] = {
    "ros_settings_button": TooltipCopy(
        QT_TRANSLATE_NOOP("SaveSettingsTooltips", "Настройте вход и выход будущего узла ROS для текущего проекта."),
        QT_TRANSLATE_NOOP("SaveSettingsTooltips", "Доступно и для общего проекта до первого сохранения. Настройки относятся к текущему Canvas; выбор типа сохраняемой программы не меняется."),
    ),
    "target_combo": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Выберите, какой набор файлов Screph создаст рядом с project.json.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "JSON в корне результата ссылается на исходный проект Screph с разметкой. "
            "Этот список выбирает файлы конечной программы: main.py и "
            "AGENT_INSTRUCTIONS.md с инструкциями кодовому агенту. "
            "GUI-инструменты Screph Automate и PyAutoGUI доступны в Общем режиме "
            "и режиме GUI-автоматизации для программ мыши и клавиатуры. "
            "Они не исполняют промышленное управление, SLAM или управление БПЛА. "
            "ROS 2 создаёт Python-пакет из сохранённых расчётов CV в поставке «Код». "
            "Источник можно подключить позднее к входу изображений средствами ROS. "
            "Общий проект передаёт агенту задачу и аннотации без заранее выбранного типа программы. "
            "При нескольких расчётах перед экспортом выберите обработку по умолчанию. "
            "Несовместимый сохранённый выбор требует явной замены. "
            'От выбора также зависит, что откроет команда "Открыть результат".',
        ),
    ),
    "code_tool_combo": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Выберите редактор или кодового агента, который получит проектный контекст.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "После сохранения Screph публикует неизменяемый Agent Handoff v2 из "
            "канонического project.json и передаёт выбранному инструменту task, index, "
            "проверенные ресурсы и AGENT_INSTRUCTIONS.md. Для подпроекта окно кода "
            "открывается на уровне корня текущего проекта, чтобы агент видел и общий "
            "workspace, и папку подпроекта. Настройки конкретного backend находятся "
            "в глобальных настройках IDE-интеграций.",
        ),
    ),
    "open_code_tool_checkbox": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Открывать выбранный инструмент кода сразу после успешного сохранения.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Когда включено, Screph сначала записывает project.json и runtime-файлы, "
            "потом открывает или переиспользует подходящее окно редактора и отправляет "
            "ему контекст. Когда выключено, сохранение только создаёт файлы; открыть "
            "результат или отправить контекст можно позже вручную. Пункт «Только сохранить» "
            "в меню Save всегда сохраняет без открытия Code, независимо от этого флажка.",
        ),
    ),
    "auto_start_code_agent_checkbox": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Запускать агента после передачи проекта в Code.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "В управляемом Screph запуске агент получает изображения, области, описания, "
            "результаты обработки и инструкции проекта. Если выключить, задача остаётся "
            "черновиком. Во внешнем редакторе отправка может потребовать ручного действия. "
            "Этот флажок сам по себе не открывает Code при сохранении.",
        ),
    ),
    "scope_combo": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Определите, куда будет записан следующий результат сохранения.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Текущий проект обновляет уже открытый JSON. Подпроект создаёт отдельную "
            "папку внутри текущего корня и сохраняет туда собственный JSON и runtime-файлы; "
            "окно кода при этом открывается на уровне корня проекта. Режим вопроса "
            "показывает выбор каждый раз и полезен, если вы часто чередуете основной "
            "проект и экспериментальные подпроекты.",
        ),
    ),
    "feature_output_mode_combo": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Выберите, насколько подробной будет проекция visual features для агентов.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Это не удаляет данные из канонического project.json: внутренний проект "
            "остаётся полным источником правды. Профиль управляет тем, как признаки "
            "показываются в projection/export и в контексте для codegen/LLM. Новичку "
            "обычно стоит оставить Full. Compact нужен для короткого JSON, Automation "
            "оставляет поля для клика, поиска и runtime-скриптов, LLM делает описание "
            "понятнее агенту, Debug добавляет диагностический слой.",
        ),
    ),
    "feature_coordinate_space_combo": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Выберите систему координат для признаков в projection/export.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Screph хранит исходные признаки относительно сырого скриншота. Здесь "
            "выбирается производное представление для потребителя JSON: canvas редактора, "
            "физический экран, DPI-aware логический экран или окно приложения. Если "
            "не уверены, оставьте Screenshot: это самый прямой и воспроизводимый вариант.",
        ),
    ),
    "feature_include_assets_checkbox": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Включать ссылки на crop, mask и preview-файлы признаков в projection/export.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Assets дают агенту и человеку визуальные фрагменты: область признака, "
            "маску или превью. Они особенно полезны для pattern matching и проверки, "
            "что выбран правильный участок экрана. Если выключить, контекст станет "
            "легче, но визуальных подсказок для агента будет меньше.",
        ),
    ),
    "feature_include_summary_checkbox": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Добавлять краткую человекочитаемую сводку по visual features.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Сводка объясняет назначение признака, выбранные цвета, геометрию и "
            "важные параметры без чтения всего JSON. Оставьте включённой, если "
            "проект будет читать LLM-агент или другой человек. Выключайте только "
            "когда нужен максимально короткий машинный payload.",
        ),
    ),
    "preview_label": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Проверьте, что именно создаст выбранный save profile.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            'Предпросмотр показывает список файлов, цель команды "Открыть результат", '
            "инструмент кода после сохранения и короткую сводку feature output profile. "
            "Если результат не похож на ожидаемый, поменяйте настройки выше до нажатия "
            '"Применить и сохранить".',
        ),
    ),
    "apply_button": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Применить профиль без немедленной записи файлов.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Диалог закроется, а выбранные значения станут активным save profile "
            "для следующих сохранений проекта. Используйте это, когда хотите настроить "
            "поведение заранее и сохранить позже обычной командой.",
        ),
    ),
    "apply_and_save_button": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Применить профиль и сразу выполнить сохранение проекта.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Screph валидирует выделения, записывает канонический JSON, создаёт "
            "runtime-файлы выбранной цели и затем, если включено, открывает инструмент "
            "кода с правильным workspace. Это самый быстрый путь, когда настройки "
            "уже проверены в предпросмотре.",
        ),
    ),
    "cancel_button": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Закрыть окно и оставить текущий save profile без изменений.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Изменения, сделанные в этом окне, не будут применены. Уже сохранённые "
            "файлы проекта и активный профиль останутся такими же, как до открытия "
            "диалога.",
        ),
    ),
    "feature_group": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Настройте, как visual features будут выглядеть для экспорта и агентов.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Visual features - это выбранные области, шаблоны, цвета, точки клика "
            "и другие признаки изображения. Канонический проект хранит их полно, "
            "а этот блок выбирает удобную projection/export-проекцию: компактную, "
            "runtime-oriented, LLM-friendly или диагностическую. Для первого проекта "
            "оставьте Full, Screenshot, все форматы цвета, crop-файлы и сводку.",
        ),
    ),
    "agent_documents_enabled_checkbox": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Включить экспериментальный post-save адаптер AI-документов.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "После публикации canonical адаптер читает уже готовый проект, "
            "архивирует точные JSON-байты по SHA-256 и создаёт отдельный "
            "agent_context.json. Производители project.json, CV manifest и "
            "других документов не вызываются и не изменяются адаптером.",
        ),
    ),
    "agent_documents_handoff_checkbox": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Использовать сокращённый agent_context в стартовом Agent Handoff.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Task и transport остаются стартовыми, а полный canonical, index и "
            "generation manifest проверяются и остаются рядом как on-demand "
            "источники. Если флажок выключен, адаптер всё равно создаёт архив и "
            "проекцию для измерений, но handoff работает в обычном режиме.",
        ),
    ),
    "agent_documents_detail_combo": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Выберите глубину полей внутри включённых разделов.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Compact оставляет идентификаторы, человеческие описания и основные "
            "связи. Balanced добавляет OCR, visual series и полезные сводки. Audit "
            "включает properties и расширенные поля для сравнения с canonical.",
        ),
    ),
    "agent_archive_json_checkbox": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Архивировать JSON-документы, на которые ссылается canonical.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Canonical архивируется всегда. Этот флажок дополнительно сохраняет "
            "точные CV manifests, tree modules, temporal/sequence и другие JSON, "
            "если безопасные ссылки на них найдены внутри каталога проекта.",
        ),
    ),
    "agent_pretty_print_checkbox": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Добавить отступы и переносы строк в agent_context.json.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Форматирование удобно для ручного просмотра, но увеличивает размер "
            "файла. Компактная сериализация сохраняет те же данные и лучше подходит "
            "для измерения объёма передаваемого контекста.",
        ),
    ),
    "agent_max_entities_spin": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Ограничить число объектов в каждом смысловом разделе.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Если элементов, признаков или ресурсов больше лимита, проекция явно "
            "запишет source/included counts и путь усечения в coverage. Полные "
            "объекты останутся доступны в архивном canonical.",
        ),
    ),
    "agent_max_text_spin": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Ограничить длину одного текстового значения в проекции.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Ограничение применяется к описаниям и вложенным текстовым полям. "
            "Каждое усечение перечисляется в coverage.truncated_fields; исходный "
            "текст не меняется и доступен через archive_ref.",
        ),
    ),
    "agent_include_geometry_checkbox": _AGENT_CONTENT_COPY,
    "agent_include_relations_checkbox": _AGENT_CONTENT_COPY,
    "agent_include_resources_checkbox": _AGENT_CONTENT_COPY,
    "agent_include_cv_checkbox": _AGENT_CONTENT_COPY,
    "agent_include_capture_checkbox": _AGENT_CONTENT_COPY,
    "agent_include_ui_state_checkbox": _AGENT_CONTENT_COPY,
    "agent_include_diagnostics_checkbox": _AGENT_CONTENT_COPY,
    "agent_include_empty_checkbox": _AGENT_CONTENT_COPY,
    "agent_experiment_group": _AGENT_CONTENT_COPY,
    "agent_contents_group": _AGENT_CONTENT_COPY,
    "agent_limits_group": _AGENT_CONTENT_COPY,
    "agent_documents_intro_label": _AGENT_CONTENT_COPY,
    "python_environment_enabled_checkbox": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Подготавливать готовую изолированную Python-среду после сохранения проекта.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Screph создаёт контракт .screph/python-environment.json и стандартную "
            "точку входа .venv. Существующая пользовательская .venv не перезаписывается. "
            "Среда приложения Screph также не изменяется.",
        ),
    ),
    "python_environment_manager_combo": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Выберите способ создания среды; Auto предпочитает uv.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Оба backend создают общий централизованный версионированный "
            "runtime-профиль один раз. "
            "Локальная .venv проекта содержит только overlay для пакетов, добавленных "
            "агентом. uv предпочтителен для разрешения и кэширования проектных "
            "добавлений; venv остаётся детерминированным резервным backend.",
        ),
    ),
    "python_environment_python_version_edit": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Точная версия Python для общего runtime-профиля, например 3.12.10.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Если подходящий интерпретатор не найден, Screph предложит загрузить "
            "управляемый Python или выбрать существующий python.exe. Python "
            "хранится один раз над каталогом проектов, а не копируется целиком "
            "в каждый проект.",
        ),
    ),
    "python_environment_missing_action_combo": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Определяет, что делать, когда Python или общий профиль пакетов отсутствует.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Режим «Спрашивать» показывает диалог с вариантами установки, выбора "
            "существующего Python и отмены. Автоустановка использует сеть только "
            "когда отдельно включён доступ к сети.",
        ),
    ),
    "python_environment_versions_group": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Настройте точные версии базовых CV-, automation- и ML-пакетов.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Версии входят в идентификатор общего неизменяемого профиля. Поэтому "
            "изменение PyAutoGUI или другого пакета создаёт новый профиль и не "
            "перезаписывает среду уже сохранённых проектов.",
        ),
    ),
    "python_environment_create_pyproject_checkbox": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Создавать pyproject.toml, а для backend uv — и воспроизводимый uv.lock, "
            "если их ещё нет.",
        )
    ),
    "python_environment_create_requirements_checkbox": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Экспортировать requirements.txt для инструментов без поддержки uv.",
        )
    ),
    "python_environment_sync_checkbox": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Сразу создать общий профиль и синхронизировать проектный overlay, "
            "чтобы проект можно было запускать.",
        )
    ),
    "python_environment_allow_network_checkbox": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Разрешать загрузку пакетов, которых ещё нет в общем кэше.",
        )
    ),
    "python_environment_target_dependencies_checkbox": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Добавлять базовые библиотеки выбранной цели: CV или автоматизации.",
        )
    ),
    "python_environment_ml_dependencies_checkbox": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Добавлять тяжёлый ML-стек только проектам, которым он действительно нужен.",
        ),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Первая подготовка может скачать несколько гигабайт. При uv содержимое "
            "пакетов затем повторно используется другими проектами через общий кэш.",
        ),
    ),
    "python_environment_timeout_spin": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Максимальное время подготовки зависимостей после сохранения.",
        )
    ),
    "python_environment_storage_label": TooltipCopy(
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "Проекты изолированы по версиям, а одинаковые пакеты используют общее хранилище.",
        )
    ),
    "agent_archive_note_label": _AGENT_CONTENT_COPY,
}


COLOR_TOOLTIPS: dict[str, TooltipCopy] = {
    "rgb": TooltipCopy(
        QT_TRANSLATE_NOOP("SaveSettingsTooltips", "Сохранять цвет как RGB."),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "RGB хранит красный, зелёный и синий каналы. Это удобный формат для "
            "Python, OpenCV, скриншотных библиотек и прямого сравнения пикселей.",
        ),
    ),
    "hex": TooltipCopy(
        QT_TRANSLATE_NOOP("SaveSettingsTooltips", "Сохранять цвет как HEX."),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "HEX выглядит как #RRGGBB. Его легко читать глазами, вставлять в "
            "документацию, CSS и промпты для агента, когда нужно быстро узнать "
            "примерный цвет.",
        ),
    ),
    "hsv": TooltipCopy(
        QT_TRANSLATE_NOOP("SaveSettingsTooltips", "Сохранять цвет как HSV."),
        QT_TRANSLATE_NOOP(
            "SaveSettingsTooltips",
            "HSV разделяет оттенок, насыщенность и яркость. Он полезен для поиска "
            "элементов по цвету, когда освещение, тени или сглаживание немного "
            "меняют RGB-значения.",
        ),
    ),
}


COMBO_ITEM_TOOLTIPS: dict[str, dict[str, TooltipCopy]] = {
    "target_combo": {
        "internal": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Сохранить только канонический JSON проекта Screph.",
            ),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Минимальный вариант для анализа, отладки и ручной передачи проекта. "
                "Screph добавляет локализованный AGENT_INSTRUCTIONS.md, но не создаёт "
                "main.py или runtime-библиотеки. "
                'Команда "Открыть результат" откроет папку проекта.',
            ),
        ),
        "screph_cv": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Сохранить проект для встроенной CV-среды Screph.",
            ),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                'Канонический project.json остаётся источником правды. Screph добавляет локализованный AGENT_INSTRUCTIONS.md для активного режима, а команда "Открыть результат" возвращает во встроенную рабочую область обработки. Внешние automation-скрипты не создаются.',
            ),
        ),
        "screph_automate": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Создать проект для Screph Automate.",
            ),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Рекомендуемый профиль для встроенного automation-runtime Screph. "
                "Помимо project.json создаёт main.py и полный локализованный "
                'AGENT_INSTRUCTIONS.md. "Открыть результат" '
                "ведёт в Automation Manager. Сценарий использует установленный "
                "automation_runtime, включая Arduino-эмуляцию ввода.",
            ),
        ),
        "ros2": TooltipCopy(
            QT_TRANSLATE_NOOP("SaveSettingsTooltips", "Экспортировать самостоятельный Python-пакет ROS 2."),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Требуется поставка CV «Код» и сохранённый расчёт. Пакет подписывается "
                "на изображения и публикует результаты обработки. ROS и модель при "
                "экспорте не запускаются. Несколько расчётов перечислены в ROS_PACKAGE.md; "
                "обработка по умолчанию выбирается перед экспортом и может быть изменена параметром узла. "
                "Этот же пакет можно открыть в Code. "
                "Исполнение требует отдельной среды ROS 2, обычная .venv не создаётся.",
            ),
        ),
        "pyautogui": TooltipCopy(
            QT_TRANSLATE_NOOP("SaveSettingsTooltips", "Создать проект PyAutoGUI."),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Подходит, если итоговый сценарий должен быть обычным Python-скриптом "
                "на PyAutoGUI. Screph создаёт project.json, main.py и полный "
                'локализованный AGENT_INSTRUCTIONS.md. "Открыть результат" откроет main.py.',
            ),
        ),
    },
    "code_tool_combo": {
        "none": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Не открывать редактор и не отправлять контекст автоматически.",
            ),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Выберите это, если хотите только сохранить файлы или открыть их "
                "самостоятельно. Сам project.json и runtime-файлы всё равно будут "
                "созданы выбранной целью сохранения.",
            ),
        ),
        "codegen": TooltipCopy(
            QT_TRANSLATE_NOOP("SaveSettingsTooltips", "Открыть Screph Code."),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Встроенный codegen-инструмент Screph, если он доступен в этой сборке. "
                "Он получает сохранённый проект, инструкции агента и профиль runtime без "
                "перехода во внешний редактор.",
            ),
        ),
        "pearai": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips", "Открыть PearAI с контекстом проекта."
            ),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Screph открывает PearAI в workspace проекта и передаёт JSON и инструкции агента "
                "через протокол IDE-интеграции. Уже открытое окно переиспользуется "
                "только если оно относится к тому же workspace.",
            ),
        ),
        "codex_vscode": TooltipCopy(
            QT_TRANSLATE_NOOP("SaveSettingsTooltips", "Открыть Codex в VS Code."),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Screph открывает VS Code с Codex-расширением в правильном workspace "
                "и передаёт запрос через атомарный request-файл. Для подпроекта "
                "workspace будет корнем основного проекта, а контекст укажет на "
                "сохранённый подпроект.",
            ),
        ),
        "trae": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips", "Отправить контекст в выбранное окно Trae."
            ),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Trae-интеграция работает через выбранное внешнее окно. Screph "
                "передаёт в промпт пути к сохранённому проекту, JSON, инструкциям агента и "
                "root workspace; само окно Trae должно быть готово принять ввод.",
            ),
        ),
    },
    "scope_combo": {
        "current_project": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips", "Сохранять в текущий открытый проект."
            ),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Обычный режим продолжения работы: Screph обновляет текущий project.json "
                "и пересоздаёт runtime-файлы рядом с ним. Используйте, когда не нужно "
                "создавать отдельную экспериментальную папку.",
            ),
        ),
        "subproject": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips", "Создавать подпроект внутри текущего корня."
            ),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Screph спросит имя и создаст отдельную папку внутри текущего проекта. "
                "Это удобно для вариантов, тестов и задач агента. Редактор кода "
                "открывается на уровне корня, чтобы не потерять общие файлы проекта.",
            ),
        ),
        "ask_each_time": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips", "Каждый раз спрашивать, куда сохранять."
            ),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Перед каждым сохранением Screph покажет выбор: обновить текущий "
                "проект или создать подпроект. Это самый безопасный режим, когда "
                "вы ещё настраиваете workflow и не хотите случайно перезаписать "
                "не тот результат.",
            ),
        ),
    },
    "feature_output_mode_combo": {
        "compact": TooltipCopy(
            QT_TRANSLATE_NOOP("SaveSettingsTooltips", "Компактная проекция признаков."),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Оставляет основные идентификаторы, геометрию, точку, цвет, diff и "
                "ссылки на assets. Подходит для короткого контекста, когда агенту "
                "не нужны все служебные поля.",
            ),
        ),
        "full": TooltipCopy(
            QT_TRANSLATE_NOOP("SaveSettingsTooltips", "Полная проекция признаков."),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Лучший выбор по умолчанию. Показывает признаки максимально близко "
                "к внутренней модели Screph: геометрию, цвета, summary, pattern/grid, "
                "assets и связи, если они есть.",
            ),
        ),
        "automation": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips", "Проекция для runtime-автоматизации."
            ),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Сохраняет то, что нужно сценарию: target point, target offset, "
                "pattern/grid, diff, геометрию, цвета, assets и связь с элементом. "
                "Используйте для кода, который будет искать признак и кликать.",
            ),
        ),
        "llm": TooltipCopy(
            QT_TRANSLATE_NOOP("SaveSettingsTooltips", "Проекция для LLM-агентов."),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Формат делает JSON читабельнее для агента: имя, tags, описание, "
                "компактная геометрия, цвета, summary и важные ссылки. Подходит, "
                "когда агент должен объяснить или сгенерировать код по проекту.",
            ),
        ),
        "debug": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips", "Диагностическая проекция признаков."
            ),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Похожа на Full, но помечает projection как debug и может включать "
                "дополнительные поля для диагностики. Используйте при проверке "
                "serializer/projection или странного поведения признаков.",
            ),
        ),
    },
    "feature_coordinate_space_combo": {
        "screenshot_raw_px": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Координаты в пикселях исходного скриншота.",
            ),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Самый надёжный режим: origin в левом верхнем углу скриншота, "
                "единицы - px. Используйте его, если потребитель JSON сам умеет "
                "перевести точки в экран или окно.",
            ),
        ),
        "canvas_logical_px": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips", "Координаты canvas внутри редактора Screph."
            ),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Координаты пересчитываются в логическое пространство canvas. Это "
                "нужно для UI-preview и инструментов Screph, которые работают с "
                "отмасштабированным представлением скриншота.",
            ),
        ),
        "screen_physical_px": TooltipCopy(
            QT_TRANSLATE_NOOP("SaveSettingsTooltips", "Физические координаты экрана."),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Координаты пересчитываются к реальным пикселям монитора с учётом "
                "capture_origin. Подходит для низкоуровневой автоматизации, где "
                "клик выполняется в физических пикселях.",
            ),
        ),
        "screen_logical_px": TooltipCopy(
            QT_TRANSLATE_NOOP("SaveSettingsTooltips", "Логические координаты экрана."),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Координаты пересчитываются в DPI-aware логическое пространство экрана. "
                "Используйте для библиотек или UI-API, которые скрывают масштабирование "
                "Windows и ожидают логические координаты.",
            ),
        ),
        "window_logical_px": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips", "Логические координаты окна приложения."
            ),
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Координаты становятся относительными к окну приложения: сначала "
                "raw screenshot переводится в screen logical, затем вычитается origin "
                "окна. Полезно, когда сценарий работает внутри конкретного окна.",
            ),
        ),
    },
    "agent_documents_detail_combo": {
        "compact": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Минимум смысловых полей для короткого контекста.",
            )
        ),
        "balanced": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Сбалансированная проекция для обычной работы агента.",
            )
        ),
        "audit": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Расширенная проекция для анализа потерь информации.",
            )
        ),
    },
    "python_environment_manager_combo": {
        "auto": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Использовать uv, а при его отсутствии — стандартный venv.",
            )
        ),
        "uv": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Требовать uv и централизованное хранилище изолированных сред.",
            )
        ),
        "venv": TooltipCopy(
            QT_TRANSLATE_NOOP(
                "SaveSettingsTooltips",
                "Использовать стандартный venv для overlay и общий неизменяемый "
                "runtime-профиль для baseline-пакетов.",
            )
        ),
    },
}


COLOR_ROW_TOOLTIP = TooltipCopy(
    QT_TRANSLATE_NOOP(
        "SaveSettingsTooltips",
        "Выберите, какие представления цвета попадут в projection/export.",
    ),
    QT_TRANSLATE_NOOP(
        "SaveSettingsTooltips",
        "Можно оставить несколько форматов сразу. Это немного увеличивает JSON, "
        "зато агент сможет выбрать удобный способ: RGB для кода, HEX для чтения "
        "человеком, HSV для устойчивого поиска по оттенку. Для первого проекта "
        "оставьте все три.",
    ),
)


def _set_widget_tooltip(widget: QWidget | None, tooltip: str) -> None:
    if widget is None:
        return
    widget.setToolTip(tooltip)
    label = _form_label_for_widget(widget)
    if label is not None:
        label.setToolTip(tooltip)


def _form_label_for_widget(widget: QWidget) -> QLabel | None:
    parent = widget.parentWidget()
    while parent is not None:
        layout = parent.layout()
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(widget)
            return label if isinstance(label, QLabel) else None
        parent = parent.parentWidget()
    return None


def _apply_combo_item_tooltips(
    combo: QComboBox, item_tooltips: dict[str, TooltipCopy]
) -> None:
    for index in range(combo.count()):
        key = str(combo.itemData(index) or "").strip()
        copy = item_tooltips.get(key)
        if copy is None:
            continue
        combo.setItemData(index, _tooltip(copy), Qt.ItemDataRole.ToolTipRole)


def _layout_contains_any_widget(layout: QLayout | None, widgets: set[QWidget]) -> bool:
    if layout is None:
        return False
    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item is None:
            continue
        widget = item.widget()
        if widget in widgets:
            return True
        if _layout_contains_any_widget(item.layout(), widgets):
            return True
    return False


def _apply_color_row_label_tooltip(dialog) -> None:
    widgets = {
        checkbox
        for checkbox in getattr(dialog, "feature_color_format_checkboxes", {}).values()
        if isinstance(checkbox, QWidget)
    }
    if not widgets:
        return
    tooltip = _tooltip(COLOR_ROW_TOOLTIP)
    for layout in dialog.findChildren(QFormLayout):
        for row in range(layout.rowCount()):
            field_item = layout.itemAt(row, QFormLayout.ItemRole.FieldRole)
            if field_item is None or not _layout_contains_any_widget(
                field_item.layout(),
                widgets,
            ):
                continue
            label_item = layout.itemAt(row, QFormLayout.ItemRole.LabelRole)
            label = label_item.widget() if label_item is not None else None
            if isinstance(label, QLabel):
                label.setToolTip(tooltip)


def apply_save_settings_tooltips(dialog) -> None:
    for attr_name, copy in CONTROL_TOOLTIPS.items():
        widget = getattr(dialog, attr_name, None)
        if isinstance(widget, QWidget):
            _set_widget_tooltip(widget, _tooltip(copy))

    for key, checkbox in getattr(dialog, "feature_color_format_checkboxes", {}).items():
        copy = COLOR_TOOLTIPS.get(str(key or "").strip())
        if copy is None:
            continue
        _set_widget_tooltip(checkbox, _tooltip(copy))

    for attr_name, item_tooltips in COMBO_ITEM_TOOLTIPS.items():
        combo = getattr(dialog, attr_name, None)
        if isinstance(combo, QComboBox):
            _apply_combo_item_tooltips(combo, item_tooltips)

    _apply_color_row_label_tooltip(dialog)

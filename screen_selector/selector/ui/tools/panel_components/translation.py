"""Translation.

The panel argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication
from screph_process.platform_support import supports_screen_capture
from screen_selector.capture.platform_messages import screen_capture_unavailable_message

from screen_selector.selector.ui.relation_type_presenter import (
    relation_type_description,
    relation_type_label,
)
from .shortcuts import command_display

if TYPE_CHECKING:
    from ..panel import ToolsPanel


def retranslate_ui(panel: ToolsPanel) -> None:
    width = panel._tooltip_width()
    palette_key = command_display(panel, "canvas.palette.open") or "—"
    previous_key = command_display(panel, "canvas.tool.previous") or "—"
    panel.modes_group.setTitle(
        ""
    )
    panel.modes_heading.setText(
        QCoreApplication.translate("ToolsPanel", "Инструменты")
    )
    modes_help = QCoreApplication.translate(
        "ToolsPanel",
        "В этом блоке выберите инструмент редактирования, назначение «Создать» "
        "и форму области.\n"
        "Открыть палитру у курсора на холсте: {palette} или Shift+правая "
        "кнопка мыши. Вернуться к предыдущему инструменту: {previous}.\n"
        "В открытой палитре колесо мыши меняет назначение, а клавиши 1–6 "
        "выбирают закреплённые инструменты. Сочетания можно изменить в "
        "разделе «Горячие клавиши»."
    ).format(palette=palette_key, previous=previous_key)
    panel.modes_group.setToolTip(panel._tooltip_html(modes_help, width))
    panel.modes_group.setAccessibleDescription(modes_help)
    for edge_type, action in panel.relation_type_actions.items():
        action.setText(relation_type_label(edge_type))
        action.setToolTip(
            panel._tooltip_html(
                relation_type_description(edge_type),
                width,
                details=(
                    QCoreApplication.translate(
                        "ToolsPanel",
                        "Протяните связь от источника к цели. Направление "
                        "задаётся направлением жеста.",
                    )
                ),
            )
        )
    select_button = panel.mode_buttons.get("select")
    if select_button is not None:
        select_button.setToolTip(
            panel._tooltip_html(
                QCoreApplication.translate(
                    "ToolsPanel", "Выбор и перемещение объектов."
                ),
                width,
                details=QCoreApplication.translate(
                    "ToolsPanel",
                    "Рамка выбирает все объекты, полностью попавшие внутрь неё.",
                ),
            )
        )
    relation_button = panel.mode_buttons.get("relation")
    if relation_button is not None:
        relation_button.setToolTip(
            panel._tooltip_html(
                QCoreApplication.translate(
                    "ToolsPanel", "Создание направленной связи между объектами."
                ),
                width,
                details=QCoreApplication.translate(
                    "ToolsPanel",
                    "Нажмите основную часть кнопки, затем протяните связь от "
                    "источника к цели. Стрелка открывает выбор типа: "
                    "«Иерархия» или «Ассоциация».",
                ),
            )
        )
    panel.creation_intent_label.setText(
        QCoreApplication.translate("ToolsPanel", "Создать")
    )
    panel.actions_group.setTitle(QCoreApplication.translate("ToolsPanel", "Действия"))
    panel.view_group.setTitle(QCoreApplication.translate("ToolsPanel", "Просмотр"))
    panel.project_group.setTitle(QCoreApplication.translate("ToolsPanel", "Проект"))

    panel._set_mode_button_content(
        "universal",
        text=QCoreApplication.translate("ToolsPanel", "Универсальный инструмент"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Выбор, перемещение, размер и связи одним инструментом."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Клик — выбрать, движение с зажатой левой кнопкой — переместить. "
            "Наведите на границу или вершину для изменения размера. "
            "Ручка связи у выбранной области начинает связь, клик по цели "
            "завершает её; Esc отменяет. "
            "Меню «Параметры» открывает геометрию, правку вершин, привязки и связи. "
            "Повторное нажатие сохраняет универсальный режим; Shift+Q возвращает "
            "предыдущий инструмент.",
        ),
    )
    panel._set_mode_button_content(
        "select",
        text=QCoreApplication.translate("ToolsPanel", "Выбрать"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Выбор и перемещение объектов."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Клик выбирает объект. Для перемещения ведите мышь с зажатой "
            "левой кнопкой. Перетаскивание участника набора перемещает весь набор. "
            "Ctrl+клик добавляет или убирает объект, Shift+клик добавляет. "
            "Протяните рамку по пустому месту, чтобы выбрать объекты, "
            "полностью попавшие внутрь неё.",
        ),
    )
    panel._set_mode_button_content(
        "navigate",
        text=QCoreApplication.translate("ToolsPanel", "Рука"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Перемещение холста без выбора объектов."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Удерживайте левую кнопку мыши и перемещайте холст. Этот режим "
            "не выбирает и не создаёт объекты.",
        ),
    )
    panel._set_mode_button_content(
        "create",
        text=QCoreApplication.translate("ToolsPanel", "▭ Элемент"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Создание прямоугольного элемента."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Тип создаваемого объекта выбирается в списке «Создать»: элемент, "
            "область-контейнер или признак.",
        ),
    )
    panel._set_mode_button_content(
        "create_ellipse",
        text=QCoreApplication.translate("ToolsPanel", "◯ Эллипс"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Создание эллиптического элемента или признака."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Выберите назначение «элемент» или «признак», затем протяните "
            "эллиптическую область на изображении.",
        ),
    )
    panel._set_mode_button_content(
        "create_polygon",
        text=QCoreApplication.translate("ToolsPanel", "⬠ Полигон"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Создание элемента или признака по вершинам."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Назначение выбирается в списке «Создать». Ставьте точки по контуру "
            "объекта и завершите полигон двойным кликом.",
        ),
    )
    panel._set_mode_button_content(
        "create_lasso",
        text=QCoreApplication.translate("ToolsPanel", "✏️ Лассо"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Свободное рисование контура элемента или признака."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Выберите назначение «элемент» или «признак», затем обведите нужный "
            "контур удержанием кнопки мыши. Для выбора обычного или магнитного "
            "варианта нажмите стрелку справа на кнопке «Лассо».",
        ),
    )
    panel._set_mode_button_content(
        "create_selection_area",
        text=QCoreApplication.translate("ToolsPanel", "□ Область"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Создание области-контейнера без собственного изображения."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Используйте этот режим для областей без собственного изображения: "
            "полностью попавшие внутрь элементы автоматически становятся "
            "дочерними. Контейнер не создаёт отдельный снимок, шаблон или "
            "представление ряда изображений.",
        ),
    )
    panel._set_mode_button_content(
        "create_magnetic_lasso",
        text=QCoreApplication.translate("ToolsPanel", "🧲 Магнитное лассо"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Контур автоматически притягивается к границам объекта."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Кликните у границы и ведите курсор без удержания кнопки. Клик "
            "ставит опорную точку; двойной клик или Enter завершает контур. "
            "Del удаляет последнюю точку, [ и ] меняют ширину поиска края.",
        ),
    )
    panel._set_mode_button_content(
        "create_selection_area_ellipse",
        text=QCoreApplication.translate("ToolsPanel", "◯ Область"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Создание эллиптической области-контейнера без собственного изображения."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Выберите в списке «Область-контейнер», затем используйте кнопку «Эллипс» "
            "для области без собственного изображения.",
        ),
    )
    panel._set_mode_button_content(
        "create_selection_area_polygon",
        text=QCoreApplication.translate("ToolsPanel", "⬠ Область"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Создание многоугольной области-контейнера без собственного изображения."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Выберите в списке «Область-контейнер», затем используйте кнопку «Полигон» "
            "для области сложной формы.",
        ),
    )
    panel._set_mode_button_content(
        "create_selection_area_lasso",
        text=QCoreApplication.translate("ToolsPanel", "✏ Область"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Создание свободного контура области-контейнера."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Выберите в списке «Область-контейнер», затем используйте кнопку «Лассо» "
            "для произвольного контура контейнера.",
        ),
    )
    panel._set_mode_button_content(
        "create_selection_area_magnetic_lasso",
        text=QCoreApplication.translate("ToolsPanel", "🧲 Магнитная область"),
        summary=QCoreApplication.translate(
            "ToolsPanel",
            "Контейнер без собственного изображения, притягивающийся к контрастным границам.",
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Выберите «Область-контейнер», затем магнитное лассо в меню кнопки. "
            "Кликните у края, ведите курсор и завершите двойным кликом или Enter.",
        ),
    )
    for mode_name, text in (
        (
            "create_dataset_area",
            QCoreApplication.translate("ToolsPanel", "▭ В датасет"),
        ),
        (
            "create_dataset_area_ellipse",
            QCoreApplication.translate("ToolsPanel", "◯ В датасет"),
        ),
        (
            "create_dataset_area_polygon",
            QCoreApplication.translate("ToolsPanel", "⬠ В датасет"),
        ),
        (
            "create_dataset_area_lasso",
            QCoreApplication.translate("ToolsPanel", "✏ В датасет"),
        ),
        (
            "create_dataset_area_magnetic_lasso",
            QCoreApplication.translate("ToolsPanel", "🧲 В датасет"),
        ),
    ):
        panel._set_mode_button_content(
            mode_name,
            text=text,
            summary=QCoreApplication.translate(
                "ToolsPanel",
                "Добавить полный текущий кадр, а область сохранить как готовую разметку.",
            ),
            width=width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "После завершения области выберите существующий датасет или "
                "откройте полный мастер создания нового. В датасет попадает "
                "полный исходный кадр; выделенная область становится его "
                "разметкой. Отмена оставляет элемент на Canvas.",
            ),
        )
    for mode_name, text in (
        (
            "create_roi_dataset_area",
            QCoreApplication.translate("ToolsPanel", "▭ Область → датасет"),
        ),
        (
            "create_roi_dataset_area_ellipse",
            QCoreApplication.translate("ToolsPanel", "◯ Область → датасет"),
        ),
        (
            "create_roi_dataset_area_polygon",
            QCoreApplication.translate("ToolsPanel", "⬠ Область → датасет"),
        ),
        (
            "create_roi_dataset_area_lasso",
            QCoreApplication.translate("ToolsPanel", "✏ Область → датасет"),
        ),
        (
            "create_roi_dataset_area_magnetic_lasso",
            QCoreApplication.translate("ToolsPanel", "🧲 Область → датасет"),
        ),
    ):
        panel._set_mode_button_content(
            mode_name,
            text=text,
            summary=QCoreApplication.translate(
                "ToolsPanel",
                "Создать область, обработать её в разделе «Компьютерное зрение» и добавить результат.",
            ),
            width=width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "После завершения откроется раздел «Компьютерное зрение». Screph предложит "
                "датасет только после успешного сохранения канонического "
                "результата обработки.",
            ),
        )
    panel._set_mode_button_content(
        "move",
        text=QCoreApplication.translate("ToolsPanel", "Переместить"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Перемещение выбранного объекта без смены его формы."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Выберите элемент или признак и перетащите его на новое место. "
            "Используйте после неточного выделения или когда фон обновился, "
            "а смысл объекта остался прежним.",
        ),
    )
    panel._set_mode_button_content(
        "resize",
        text=QCoreApplication.translate("ToolsPanel", "Контур / размер"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Правка размеров, вершин и границ выбранного объекта."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "В этом режиме удобно уточнять прямоугольники, эллипсы, полигоны и "
            "контуры после первичного выделения. Меняется геометрия уже "
            "существующей записи, а не создаётся новый объект.",
        ),
    )
    panel._set_mode_button_content(
        "relation",
        text=QCoreApplication.translate("ToolsPanel", "Связи"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Создание направленных связей между объектами."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Выберите стрелкой тип связи. Иерархия назначает источник родителем "
            "цели; ассоциация фиксирует смысловую связь без владения. Затем "
            "протяните линию от источника к цели.",
        ),
    )
    panel._set_mode_button_content(
        "pick_pixel",
        text=QCoreApplication.translate("ToolsPanel", "Пиксель"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Фиксация признака по одному пикселю изображения."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Кликните по точке, цвет или состояние которой важно для сценария: "
            "индикатор, граница, маркер выбранности. В result JSON сохраняются "
            "координаты, цвет и контекст базового изображения.",
        ),
    )
    panel._set_mode_button_content(
        "create_feature_region",
        text=QCoreApplication.translate("ToolsPanel", "Область"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Создание признака по прямоугольной области пикселей."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Выделяйте небольшую область, когда важен не один цвет, а локальный "
            "вид фрагмента: текстура, цветовая группа, часть кнопки или иконки. "
            "Мелкие данные пишутся прямо в JSON, крупные артефакты сохраняются "
            "файлом со ссылкой.",
        ),
    )
    panel._set_mode_button_content(
        "create_feature_ellipse",
        text=QCoreApplication.translate("ToolsPanel", "Эллипс-признак"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Создание признака по эллиптической области пикселей."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Режим запускается кнопкой «Эллипс», когда в списке «Создать» "
            "выбрано назначение «Признак · Область».",
        ),
    )
    panel._set_mode_button_content(
        "capture_pattern",
        text=QCoreApplication.translate("ToolsPanel", "Шаблон"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Сохранение фрагмента как визуального шаблона."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Используйте для объектов, которые потом проще искать по похожему "
            "изображению: иконка, логотип, уникальный маркер. Шаблон хранится как "
            "артефакт проекта, а JSON получает ссылку и метаданные.",
        ),
    )
    panel._set_mode_button_content(
        "set_feature_target",
        text=QCoreApplication.translate("ToolsPanel", "Цель"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Назначение целевой точки для выбранного признака."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Цель показывает, куда должен кликнуть или на что должен навестись "
            "сценарий после распознавания признака. Это особенно полезно, когда "
            "визуальный маркер и рабочая точка действия находятся не в одном месте.",
        ),
    )
    panel._set_mode_button_content(
        "create_region_grid",
        text=QCoreApplication.translate("ToolsPanel", "Сетка"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Разбиение области на сетку простых цветовых признаков."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Сетка помогает описывать состояние участка без тяжёлого CV: "
            "распределение цветов, пустые и заполненные зоны, грубая форма. "
            "Подходит для стабильных UI-индикаторов и простых визуальных проверок.",
        ),
    )
    panel._set_mode_button_content(
        "create_feature_polygon",
        text=QCoreApplication.translate("ToolsPanel", "Полиг."),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Создание признака-области по вершинам полигона."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Выбирайте этот режим для не прямоугольных фрагментов изображения, "
            "когда лишний фон ухудшает описание признака. В JSON сохраняется "
            "форма области и компактные данные признака.",
        ),
    )
    panel._set_mode_button_content(
        "create_feature_lasso",
        text=QCoreApplication.translate("ToolsPanel", "Лассо"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Создание признака-области свободным контуром."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Обведите только полезные пиксели, если признак имеет сложную форму. "
            "Это снижает шум вокруг объекта и даёт AI-агенту более точный "
            "визуальный контекст.",
        ),
    )
    panel._set_mode_button_content(
        "create_feature_magnetic_lasso",
        text=QCoreApplication.translate("ToolsPanel", "🧲 Магнитный признак"),
        summary=QCoreApplication.translate(
            "ToolsPanel", "Создание признака-области по автоматически найденному краю."
        ),
        width=width,
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Подходит для сложного объекта с заметным контрастом относительно "
            "фона. Клики уточняют путь вручную; двойной клик или Enter завершает.",
        ),
    )

    panel.magnetic_lasso_options_menu.setTitle(
        QCoreApplication.translate("ToolsPanel", "Параметры магнитного лассо")
    )
    panel.magnetic_lasso_width_spin.setPrefix(
        QCoreApplication.translate("ToolsPanel", "Ширина: ")
    )
    panel.magnetic_lasso_contrast_spin.setPrefix(
        QCoreApplication.translate("ToolsPanel", "Контраст: ")
    )
    panel.magnetic_lasso_frequency_spin.setPrefix(
        QCoreApplication.translate("ToolsPanel", "Частота: ")
    )

    panel._refresh_creation_intent_content(width)
    panel._sync_creation_controls()

    panel.delete_btn.setText(QCoreApplication.translate("ToolsPanel", "Удалить (Del)"))
    panel.delete_btn.setToolTip(
        panel._tooltip_html(
            QCoreApplication.translate(
                "ToolsPanel", "Удаление выбранного элемента или признака."
            ),
            width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "Команда убирает объект из текущего проекта и из данных, которые "
                "пойдут в result JSON при следующем сохранении. Используйте Del для "
                "быстрой очистки ошибочных выделений.",
            ),
        )
    )

    set_compact_icon(
        panel.update_bg_button,
        QCoreApplication.translate("ToolsPanel", "Снимок экрана (F5)"),
        glyph="camera",
        tooltip=panel._tooltip_html(
            QCoreApplication.translate(
                "ToolsPanel", "Добавление нового снимка экрана на таймлайн."
            ),
            width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "Сделайте новый снимок, если интерфейс изменился, но вы продолжаете "
                "размечать тот же проект. Полные изображения, из которых получены "
                "признаки или области, сохраняются как контекст результата.",
            ),
        ),
    )

    set_compact_icon(
        panel.voice_annotate_btn,
        QCoreApplication.translate(
            "ToolsPanel", "Голосовая аннотация выбранного объекта"
        ),
        glyph="mic-note",
        tooltip=panel._tooltip_html(
            QCoreApplication.translate(
                "ToolsPanel", "Голосовое описание выбранного объекта."
            ),
            width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "Запишите назначение элемента, ожидаемое действие или смысл признака. "
                "Такие описания особенно важны для последующей генерации кода AI-агентом.",
            ),
        ),
    )

    voice_key = command_display(panel, "canvas.agent.voice_task")
    voice_label = QCoreApplication.translate("ToolsPanel", "Голос → AI")
    panel.agent_voice_task_btn.setText(f"{voice_label} ({voice_key})" if voice_key else voice_label)
    panel.agent_voice_task_btn.setToolTip(
        panel._tooltip_html(
            QCoreApplication.translate("ToolsPanel", "Голосовое задание ИИ-агенту."),
            width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "Опишите задачу свободной фразой, например: удалить рамки с диагональю "
                "меньше 10 пикселей. Текст появится в поле сообщения агенту, "
                "отправите его вы.\nКлавиша на холсте: {key}. Повторное нажатие заканчивает запись.",
            ).format(key=voice_key or "—"),
        )
    )
    from ui_common.icons import set_icon_text

    set_icon_text(panel.semantic_review_confirm_btn, "", glyph="check")
    set_icon_text(panel.semantic_review_reject_btn, "", glyph="close")
    panel._update_semantic_review_tooltips(width)

    set_compact_icon(
        panel.magnifier_btn,
        QCoreApplication.translate("ToolsPanel", "Лупа"),
        glyph="search",
        tooltip=panel._tooltip_html(
            QCoreApplication.translate(
                "ToolsPanel", "Показ или скрытие экранной лупы."
            ),
            width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "Лупа помогает точно выбирать пиксели, границы и маленькие элементы. "
                "Используйте вместе с режимами пикселя, области и правки вершин.",
            ),
        ),
    )
    panel._refresh_mag_spoiler_label()
    if hasattr(panel, "_mag_mode_combo"):
        panel._mag_mode_combo.setItemText(
            0, QCoreApplication.translate("ToolsPanel", "Контекст 31×31")
        )
        panel._mag_mode_combo.setItemText(
            1, QCoreApplication.translate("ToolsPanel", "Детали 15×15")
        )
        panel._mag_mode_combo.setItemText(
            2, QCoreApplication.translate("ToolsPanel", "Значения 9×9")
        )
    if hasattr(panel, "_mag_grid_check"):
        panel._mag_grid_check.setText(QCoreApplication.translate("ToolsPanel", "Сетка"))
    if hasattr(panel, "_mag_cross_check"):
        panel._mag_cross_check.setText(
            QCoreApplication.translate("ToolsPanel", "Перекрестие")
        )
    if hasattr(panel, "_mag_frames_check"):
        panel._mag_frames_check.setText(
            QCoreApplication.translate(
                "ToolsPanel", "Рамки объектов и создаваемой области"
            )
        )

    panel.zoom_plus_btn.setToolTip(
        panel._tooltip_html(
            QCoreApplication.translate("ToolsPanel", "Увеличение масштаба холста."),
            width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "Увеличивайте масштаб для точного попадания по мелким деталям. "
                "Это меняет только просмотр, координаты объектов сохраняются в "
                "исходной системе изображения.",
            ),
        )
    )
    panel.zoom_reset_btn.setText("100%")
    panel.zoom_reset_btn.setToolTip(
        panel._tooltip_html(
            QCoreApplication.translate("ToolsPanel", "Сброс масштаба холста до 100%."),
            width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "Возвращает просмотр к натуральному размеру изображения. Полезно "
                "после детальной правки, чтобы снова оценить расположение объектов "
                "на всём экране.",
            ),
        )
    )
    panel.zoom_minus_btn.setToolTip(
        panel._tooltip_html(
            QCoreApplication.translate("ToolsPanel", "Уменьшение масштаба холста."),
            width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "Уменьшайте масштаб, чтобы видеть больше контекста вокруг элементов "
                "и проверять, как выделения связаны друг с другом.",
            ),
        )
    )
    set_compact_icon(
        panel.zoom_fit_btn,
        QCoreApplication.translate("ToolsPanel", "Вписать изображение"),
        glyph="fit",
        tooltip=QCoreApplication.translate(
            "ToolsPanel", "Показать изображение целиком в окне Canvas."
        ),
    )

    refresh_fullscreen_action(panel)

    set_compact_icon(
        panel.new_project_btn,
        QCoreApplication.translate("ToolsPanel", "Новый проект"),
        glyph="file-add",
        tooltip=panel._tooltip_html(
            QCoreApplication.translate(
                "ToolsPanel", "Создание пустого проекта без снимка экрана."
            ),
            width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "Используйте, когда начинаете разметку другого экрана или состояния "
                "приложения. Текущий результат стоит сохранить перед созданием нового "
                "проекта, если он ещё нужен.",
            ),
        ),
    )

    panel.new_project_btn.setEnabled(True)
    panel.update_bg_button.setEnabled(supports_screen_capture())
    panel.capture_screenshot_shortcut.setEnabled(supports_screen_capture())
    if not supports_screen_capture():
        set_compact_icon(
            panel.update_bg_button,
            QCoreApplication.translate("ToolsPanel", "Снимок экрана (F5)"),
            glyph="camera",
            tooltip=QCoreApplication.translate(
                "ToolsPanel", "{reason} Откройте изображение или проект из файла."
            ).format(reason=screen_capture_unavailable_message()),
        )

    panel.clear_project_btn.setText(
        QCoreApplication.translate("ToolsPanel", "Очистить проект…")
    )
    panel.clear_project_btn.setAccessibleName(
        QCoreApplication.translate("ToolsPanel", "Очистить текущий проект")
    )
    panel.clear_project_btn.setToolTip(
        panel._tooltip_html(
            QCoreApplication.translate(
                "ToolsPanel",
                "Очистка проекта с подтверждением: только разметка или всё вместе с изображением и таймлайном.",
            ),
            width,
        )
    )

    panel._refresh_save_profile_widgets()
    panel.save_only_action.setText(QCoreApplication.translate("ToolsPanel", "Только сохранить"))
    panel.save_only_action.setToolTip(QCoreApplication.translate(
        "ToolsPanel", "Сохранить проект выбранного типа без открытия Code и запуска агента."))
    panel.save_profile_summary_btn.setToolTip(
        panel._tooltip_html(
            QCoreApplication.translate(
                "ToolsPanel",
                "Компактная сводка текущих настроек сохранения. Нажмите, чтобы открыть отдельное окно настроек.",
            ),
            width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "Сводка показывает, куда и в каком режиме будет записан результат. "
                "Проверьте её перед сохранением, если меняли target, editor или "
                "область сохранения.",
            ),
        )
    )
    panel.save_profile_change_btn.setToolTip(
        panel._tooltip_html(
            QCoreApplication.translate(
                "ToolsPanel",
                "Открывает отдельное окно, где можно изменить target, редактор, действие после save и область сохранения.",
            ),
            width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "Здесь настраивается не содержимое разметки, а маршрут результата: "
                "куда писать JSON и артефакты, что открыть после сохранения и какой "
                "инструмент использовать для кода.",
            ),
        )
    )

    panel.open_result_btn.setText(
        QCoreApplication.translate("ToolsPanel", "Открыть результат")
    )
    panel.open_result_btn.setToolTip(
        panel._tooltip_html(
            QCoreApplication.translate(
                "ToolsPanel",
                "Открывает результат, связанный с текущим профилем: Automation Manager, main.py или папку проекта.",
            ),
            width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "Кнопка ведёт туда, где удобнее продолжить работу после сохранения: "
                "посмотреть JSON, открыть проектную папку или перейти к инструменту "
                "автоматизации.",
            ),
        )
    )

    panel._refresh_code_tool_widget()

    set_compact_icon(
        panel.load_btn,
        QCoreApplication.translate("ToolsPanel", "Открыть проект"),
        glyph="folder-open",
        tooltip=panel._tooltip_html(
            QCoreApplication.translate(
                "ToolsPanel", "Открыть сохранённый проект или рабочую папку."
            ),
            width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "Кнопка открывает список проектов. Стрелка рядом показывает "
                "недавние проекты, рабочие папки и выбор файла.",
            ),
        ),
    )

    set_compact_icon(
        panel.settings_btn,
        QCoreApplication.translate("ToolsPanel", "Настройки"),
        glyph="settings",
        tooltip=panel._tooltip_html(
            QCoreApplication.translate("ToolsPanel", "Открытие настроек селектора."),
            width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "В настройках меняются размеры выделений, стиль рамок, поведение "
                "лупы, сохранение файлов и параметры подсказок.",
            ),
        ),
    )

    set_compact_icon(
        panel.project_folder_btn,
        QCoreApplication.translate("ToolsPanel", "Папка проекта"),
        glyph="folder-external",
        tooltip=panel._tooltip_html(
            QCoreApplication.translate(
                "ToolsPanel", "Открытие папки текущего проекта."
            ),
            width,
            details=QCoreApplication.translate(
                "ToolsPanel",
                "Папка содержит result JSON и связанные артефакты: изображения, "
                "вырезки, CV-данные и дополнительные файлы, которые слишком велики "
                "для записи прямо в JSON.",
            ),
        ),
    )

    for widget, command in (
        (panel.magnifier_btn, "selector.magnifier.toggle"),
        (panel.load_btn, "project.manager.open"),
    ):
        shortcut = panel.shortcut_service.display(command)
        if shortcut:
            tooltip = widget.toolTip() + f" ({shortcut})"
            widget.setToolTip(tooltip)
            widget.setAccessibleDescription(tooltip)
    panel._refresh_project_state()
    from .compact import refresh as refresh_compact_controls
    from .presentation import fit_button_captions

    fit_button_captions(panel)
    refresh_compact_controls(panel)
    panel.refresh_scroll_content_size()
    panel.mode_display_changed.emit(panel._current_mode_name)


def refresh_fullscreen_action(panel: ToolsPanel) -> None:
    """Project the window owner's current fullscreen action and shortcut."""
    active = bool(getattr(panel.window(), "is_true_fullscreen", False))
    label = (
        QCoreApplication.translate("ToolsPanel", "Выйти из полного экрана")
        if active else QCoreApplication.translate("ToolsPanel", "Полный экран")
    )
    shortcut = panel.shortcut_service.display("selector.fullscreen.toggle")
    tooltip = panel._tooltip_html(
        label + (f" ({shortcut})" if shortcut else ""),
        panel._tooltip_width(),
        details=QCoreApplication.translate(
            "ToolsPanel",
            "Полноэкранный режим освобождает место для точной разметки больших "
            "скриншотов. Повторное нажатие возвращает обычное окно.",
        ),
    )
    set_compact_icon(panel.fullscreen_btn, label, glyph="fullscreen", tooltip=tooltip)

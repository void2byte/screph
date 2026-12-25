"""Automatic new-ROI delegation checkbox; the standard Agent owns the chat UI."""
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QCheckBox


def create_new_region_control(panel):
    from .ui import _settings_manager_for_panel
    checkbox = QCheckBox(panel)
    checkbox.setObjectName("CVAutoTuneNewRegions")
    settings = _settings_manager_for_panel(panel)
    checkbox.setChecked(bool(settings.get_setting("cv.autotune.new_regions.enabled", False)))
    checkbox.toggled.connect(lambda value: settings.set_setting("cv.autotune.new_regions.enabled", value))
    panel.auto_tune_new_regions_chk = checkbox
    panel.mode_box.currentIndexChanged.connect(lambda _index: retranslate_new_region_control(panel))
    retranslate_new_region_control(panel)
    return checkbox


def retranslate_new_region_control(panel):
    checkbox = getattr(panel, "auto_tune_new_regions_chk", None)
    if checkbox is None:
        return
    checkbox.setText(QCoreApplication.translate("NewRegionCVPrompt", "Настраивать новые рамки с ИИ"))
    from screen_selector.cv.panel.constants import get_current_algo_ui_mode
    supported = get_current_algo_ui_mode(panel) in {"single_method", "no_processing"}
    checkbox.setEnabled(supported)
    checkbox.setToolTip(QCoreApplication.translate("NewRegionCVPrompt", "Для каждой новой рамки агент выбирает операцию и параметры. Повторение использует уже готовую схему и не обращается к модели. После основной аннотации открывается чат агента. Сообщение или отправка только изображения настраиваются под шестерёнкой. Результат сохраняется в исходной рамке, даже если выбрана другая.") if supported else QCoreApplication.translate("NewRegionCVPrompt", "Автоподбор новых рамок доступен для отдельной операции или режима «Без обработки». Цепочка и граф остаются без изменений."))

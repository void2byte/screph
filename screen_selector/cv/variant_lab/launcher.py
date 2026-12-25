"""Processing-panel entrypoint for operations, processing chains, and graphs."""

from ui_common import notifications

from PySide6.QtCore import QCoreApplication


def open_variant_lab(panel):
    from ..panel.constants import (get_current_algo_ui_mode, get_current_single_method_key,
                                   UI_MODE_SINGLE_METHOD, UI_MODE_PIPELINE_LINEAR, set_current_algo_ui_mode)
    workspace = getattr(panel, "pipeline_editor", None)
    lab = getattr(workspace, "variant_lab", None)
    try:
        if lab is None:
            raise ValueError(QCoreApplication.translate("VariantLabWidget", "Сравнение вариантов недоступно."))
        selected_method = None
        if get_current_algo_ui_mode(panel) == UI_MODE_SINGLE_METHOD:
            from ..methods.core.registry import get_method
            from ..settings_access import cv_app_mode_for_panel
            method = get_method(get_current_single_method_key(panel), cv_mode=cv_app_mode_for_panel(panel, context="VariantLab"))
            if method is None or not method.step_type:
                raise ValueError(QCoreApplication.translate("VariantLabWidget", "Эта операция не поддерживает выполнение в цепочке."))
            selected_method = (method.step_type, panel.method_params_editor.get_params())
        lab.enable()
        if selected_method is not None:
            lab.start_single_method(*selected_method)
            set_current_algo_ui_mode(panel, UI_MODE_PIPELINE_LINEAR)
        workspace.show()
        stage = getattr(panel, "pipeline_stage", None)
        if stage is not None:
            stage.show()
        lab.toggle.setFocus()
        return lab
    except Exception as exc:
        notifications.warning(panel, QCoreApplication.translate("VariantLabWidget", "Варианты"), str(exc))
        return None

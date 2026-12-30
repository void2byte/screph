"""Shared CV action for frame menus on Canvas and in InfoPanel."""

from PySide6.QtCore import QCoreApplication


def add_deferred_compute_action(menu, main_window, element_id: str):
    controller = getattr(main_window, "deferred_cv_binding", None)
    if controller is None or not controller.has_binding(element_id):
        return None
    state_for = getattr(controller, "state_for", None)
    label_for = getattr(controller, "action_label_for", None)
    state = state_for(element_id) if callable(state_for) else None
    label = label_for(element_id) if callable(label_for) else QCoreApplication.translate("DeferredCVBinding", "Рассчитать и применить CV")
    action = menu.addAction(label)
    action.setObjectName("calculateAndApplyDeferredCV")
    if getattr(state, "action_key", "compute") == "save":
        action.triggered.connect(lambda _checked=False: controller.save_ready_result(element_id))
    else:
        action.triggered.connect(lambda _checked=False: controller.run(element_id))
    if getattr(state, "state", None) is not None and str(state.state) == "running":
        action.setEnabled(False)
    return action


def open_deferred_binding_in_cv_panel(main_window, element_id: str) -> bool:
    """Select the object so the panel restores its method, then show the panel.

    An explicit command from the object's menu. Frame clicks on the shared
    Timeline deliberately do not switch tabs: Dataset and Sequence tabs
    choose their own Timeline lanes and follow the playhead only while active.
    """
    controller = getattr(main_window, "deferred_cv_binding", None)
    if controller is None or not controller.has_binding(element_id):
        return False
    canvas = main_window.canvas_controller
    subject = getattr(canvas, "selection_subject", None)
    if str(getattr(subject, "id", "") or "") != str(element_id):
        canvas.select_element_on_canvas(element_id)
    main_window.capture_bridge.show_cv_panel()
    return True


def add_open_cv_binding_action(menu, main_window, element_id: str):
    controller = getattr(main_window, "deferred_cv_binding", None)
    if controller is None or not controller.has_binding(element_id):
        return None
    on_canvas = getattr(main_window, "canvas_cv_settings", None)
    if on_canvas is not None and on_canvas.shown:
        action = menu.addAction(
            QCoreApplication.translate("DeferredCVBinding", "Показать обработку на канвасе")
        )
        action.setObjectName("showDeferredCVOnCanvas")
        action.setToolTip(QCoreApplication.translate(
            "DeferredCVBinding", "Выбрать объект и показать настройки его обработки рядом с ним",
        ))
        action.triggered.connect(lambda _checked=False: on_canvas.open_for(element_id))
    else:
        action = menu.addAction(
            QCoreApplication.translate("DeferredCVBinding", "Открыть обработку в CV-панели")
        )
        action.setObjectName("openDeferredCVInPanel")
        action.setToolTip(QCoreApplication.translate(
            "DeferredCVBinding",
            "Выбрать объект и показать его настроенный метод или схему на вкладке обработки",
        ))
        action.triggered.connect(
            lambda _checked=False: open_deferred_binding_in_cv_panel(main_window, element_id)
        )
    if on_canvas is not None:
        toggle = menu.addAction(
            QCoreApplication.translate("DeferredCVBinding", "Показывать на канвасе")
        )
        toggle.setObjectName("cvSettingsOnCanvas")
        toggle.setCheckable(True)
        toggle.setChecked(on_canvas.shown)
        toggle.setToolTip(QCoreApplication.translate(
            "DeferredCVBinding",
            "Показывать настройки обработки выбранного объекта рядом с ним поверх изображения",
        ))

        def show_on_canvas(checked: bool) -> None:
            on_canvas.set_shown(checked)
            if checked:
                on_canvas.open_for(element_id)

        toggle.triggered.connect(show_on_canvas)
    return action

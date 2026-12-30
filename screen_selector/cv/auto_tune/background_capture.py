"""GUI-thread admission: freeze pixels, parameters and provider before waiting."""

from copy import deepcopy
from dataclasses import replace
from types import MappingProxyType
from uuid import uuid4

import numpy as np
from PySide6.QtCore import QCoreApplication

from llm.core.adapters.cv import CVLiteLLMClient
from llm.core.profiles import LLMProfileService
from vision.auto_tune.base import AutoTuner
from vision.auto_tune.config import AutoTuneConfig, TuningMode
from screen_selector.cv.async_ops.processing import readonly_image_snapshot
from screen_selector.cv.methods.core.registry import get_method
from screen_selector.cv.panel.constants import get_current_algo_mode_key, get_current_algo_ui_mode
from screen_selector.cv.settings_access import cv_method_catalog_mode_for_panel
from screen_selector.selector.application.background_cv_target import (
    element_processing_identity, element_source_identity, project_identity,
    validate_background_target,
)
from .background_contracts import BackgroundCVInput, BackgroundCVTarget, canonical_json


def editor_identity(panel):
    return canonical_json({"mode": get_current_algo_mode_key(panel),
                           "ui_mode": get_current_algo_ui_mode(panel),
                           "params": panel.method_params_editor.get_params()})


def capture_background_input(panel, *, allow_no_processing=False, require_vlm=False,
                             agent_authoring=False):
    from .ui import (get_auto_tuner, prepare_tuning_images,
                     _AUTO_TUNE_SUPPORTED_MODES, _settings_manager_for_panel)
    from screen_selector.cv.pipeline.authoring_scope import active_authoring_scope
    from screen_selector.program_mode_runtime import program_mode_projection_error
    from vision.sam.lifecycle import sam_settings_owner_key
    from screen_selector.selector.application.camera_calibration_source import calibration_binding_for_panel

    # A person reads these reasons in the panel of the agent, in its chat and beside automatic tuning.
    if program_mode_projection_error(panel):
        raise ValueError(QCoreApplication.translate(
            "CVROIChat", "Режим программы не восстановлен. Выберите его заново и повторите."))
    if active_authoring_scope(panel) is not None:
        raise ValueError(QCoreApplication.translate(
            "CVROIChat", "Открыты «Варианты» или «Проверка на кадрах». Выключите их и повторите."))
    if get_current_algo_ui_mode(panel) != "single_method" and not (
        allow_no_processing and get_current_algo_ui_mode(panel) == "no_processing"
    ):
        raise ValueError(QCoreApplication.translate(
            "CVROIChat", "Агент обработки не работает с цепочкой и графом. Выберите в списке «Операция» пункт "
            "«Без обработки», а после него, если нужно, одну операцию."))
    if panel.apply_to_full_image_chk.isChecked():
        raise ValueError(QCoreApplication.translate(
            "CVROIChat", "Включено «Всё изображение». Снимите этот флажок, выберите рамку и повторите."))
    ports = panel.context_ports
    if callable(ports.prepare_saved_input):
        ports.prepare_saved_input(panel)
    context = panel.current_selection_context_token()
    if not context.element_id:
        raise ValueError(QCoreApplication.translate(
            "CVROIChat", "Рамка не выбрана. Выберите рамку на изображении и повторите."))
    if not context.source_ref:
        raise ValueError(QCoreApplication.translate(
            "CVROIChat", "Источник рамки ещё не сохранён. Сохраните проект и повторите."))
    if getattr(panel, "_selection_context_status", "") == "editing":
        raise ValueError(QCoreApplication.translate(
            "CVROIChat", "Завершите изменение рамки и повторите."))
    mw = panel.mw
    element = mw.selection_manager.get_element_by_id(context.element_id)
    if element is None:
        raise ValueError(QCoreApplication.translate(
            "CVROIChat", "Выбранной рамки больше нет. Выберите другую рамку и повторите."))
    snapshot = ports.input.capture_selected_roi(panel)
    if snapshot is None or snapshot.presentation_id:
        raise ValueError(QCoreApplication.translate(
            "CVROIChat", "Не удалось взять исходное изображение рамки. Покажите на холсте исходное изображение, "
            "выберите рамку и повторите."))
    canonical = mw.canvas_controller.image_source.image.copy()
    if canonical.isNull():
        raise ValueError(QCoreApplication.translate(
            "CVROIChat", "Исходное изображение недоступно. Откройте его на холсте и повторите."))
    analysis, request, _ = prepare_tuning_images(panel)
    images = []
    total = canonical.sizeInBytes()
    for original in (snapshot.image, analysis, request):
        if (not isinstance(original, np.ndarray) or original.dtype != np.uint8
                or original.ndim not in {2, 3}
                or not 0 < original.shape[0] * original.shape[1] <= 24_000_000):
            raise ValueError(QCoreApplication.translate(
                "CVROIChat", "Изображение рамки не подходит: в нём может быть до 24 млн точек. "
                "Уменьшите рамку и повторите."))
        total += original.nbytes
        images.append(readonly_image_snapshot(original))
    if total > 128 * 1024 * 1024:
        raise ValueError(QCoreApplication.translate(
            "CVROIChat", "Изображение вместе с рамкой занимает больше 128 МБ. Уменьшите рамку или само изображение "
            "и повторите."))
    snapshot = replace(snapshot, image=images[0])
    mode = get_current_algo_mode_key(panel)
    catalog = cv_method_catalog_mode_for_panel(panel)
    if catalog is None:
        raise ValueError("CV catalog is unavailable")
    schemas, defaults = {}, {}
    for key in sorted(_AUTO_TUNE_SUPPORTED_MODES):
        method = get_method(key, cv_mode=catalog)
        if method is not None:
            schemas[key] = tuple(method.get_params_schema(panel) or ())
            defaults[key] = dict(method.get_default_params(panel) or {})
    if mode not in schemas and not allow_no_processing:
        raise ValueError("Operation does not support background tuning")
    tuner = None if agent_authoring else get_auto_tuner(panel)
    if tuner is None and not agent_authoring:
        raise ValueError("AutoTuner is unavailable")
    config = AutoTuneConfig() if agent_authoring else deepcopy(tuner.config)
    if require_vlm:
        config.mode = TuningMode.LLM_ONLY
        config.llm.enabled = True
    settings = _settings_manager_for_panel(panel)
    # Replay/recording hosts inject a provider into the ordinary AutoTuner.
    # Retain that exact provider. Production transport freezes its resolved route.
    provider = getattr(tuner, "_bound_provider", None)
    route = getattr(provider, "frozen_route", None)
    if not agent_authoring and config.mode is TuningMode.LLM_ONLY and provider is None:
        route = deepcopy(LLMProfileService(settings).resolve_profile_and_model(feature="cv"))
        if not route[0].enabled or not route[1]:
            raise ValueError("Configure an enabled CV model first")
        provider = CVLiteLLMClient(config.llm, settings_manager=settings, frozen_route=route)
    frozen_tuner = AutoTuner(config, settings_manager=settings, provider=provider)
    parallel_limit = (1 if route and route[0].kind == "direct"
                      and str(route[1]).lower().startswith(("ollama/", "lm_studio/", "local/")) else 4)
    generation, project_ref, session_path = project_identity(mw)
    if not session_path:
        raise ValueError("CV result session is unavailable")
    target = BackgroundCVTarget(
        uuid4().hex, element.id, element.uuid_val, generation, project_ref,
        session_path, canonical_json(context.to_dict()),
        canonical_json(element.geometry_v1.to_payload()), element_source_identity(element),
        element_processing_identity(element), editor_identity(panel),
    )
    validate_background_target(mw, target)
    if panel.current_selection_context_token() != context:
        raise ValueError("ROI changed during admission")
    calibration = calibration_binding_for_panel(panel, input_snapshot=snapshot)
    return BackgroundCVInput(
        target, snapshot, canonical, images[1], images[2], mode,
        canonical_json(panel.method_params_editor.get_params()),
        canonical_json(ports.settings.worker_snapshot()), catalog.value,
        MappingProxyType(schemas), canonical_json(defaults), frozen_tuner, config,
        sam_settings_owner_key(ports.settings.parameter_store),
        canonical_json(calibration) if calibration else "",
        parallel_limit,
    )

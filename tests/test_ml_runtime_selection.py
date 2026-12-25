"""A missing ML runtime cannot silently select the desktop interpreter."""

import pytest

from runtime.ml.model_target import MODEL_RUNTIME_TARGET_ID, ImageModelRuntimeTargetProvider
from runtime.workbench import (
    RuntimeCatalogContext, RuntimeTargetCatalog, RunInspectionController,
    WorkbenchLifecycle, WorkbenchTargetUnavailableError,
)
from runtime.sources import SourceKind
from test_image_model_runtime_target import _bound_model, _source


@pytest.mark.parametrize("default_catalog", [False, True])
def test_model_preview_without_selected_runtime_cannot_open(
    tmp_path, monkeypatch, qt_application, qtbot, default_catalog,
):
    from PySide6.QtCore import QCoreApplication, QEvent
    from runtime.ml.streaming_inference import session as session_module
    from runtime.workbench.composition import build_default_runtime_target_catalog
    from runtime.workbench.ui import RunInspectionWindow

    monkeypatch.setattr(
        session_module, "PersistentStreamingInferenceSession",
        lambda *_args, **_kwargs: pytest.fail("unselected ML worker was constructed"),
    )
    runtime_ref, configuration = _bound_model(tmp_path, "classification.single_label.v1")
    catalog = (
        build_default_runtime_target_catalog(image_model_runtime_ref=runtime_ref)
        if default_catalog else RuntimeTargetCatalog((
            ImageModelRuntimeTargetProvider(runtime_ref=runtime_ref),
        ))
    )
    context = RuntimeCatalogContext(
        program_mode="general", project_id=runtime_ref.project_id,
        project_revision=runtime_ref.project_revision,
        source=_source(SourceKind.CURRENT_IMAGE),
        target_configurations={MODEL_RUNTIME_TARGET_ID: configuration},
    )
    controller = RunInspectionController(catalog, context)
    controller.select_target(MODEL_RUNTIME_TARGET_ID)
    descriptor = catalog.descriptor(MODEL_RUNTIME_TARGET_ID, context)
    assert descriptor.available and not descriptor.ready
    assert descriptor.blocking_reason == "image_model_runtime_not_configured"
    with pytest.raises(WorkbenchTargetUnavailableError, match="runtime_not_configured"):
        controller.open_selected(configuration=configuration)

    window = RunInspectionWindow(controller)
    try:
        assert not window.attach_button.isEnabled()
        assert "ML" in window.target_status.text()
        assert "runtime_not_configured" not in window.target_status.text()
        monkeypatch.setattr(window, "tr", lambda text: "translated: " + text)
        QCoreApplication.sendEvent(window, QEvent(QEvent.Type.LanguageChange))
        assert window.target_status.text().startswith("translated: ")
        assert window.target_list.currentItem().toolTip() == window.target_status.text()
    finally:
        window.close()
        qtbot.waitUntil(lambda: window._close_owner.is_stopped()
                        and controller.state.lifecycle is WorkbenchLifecycle.CLOSED)
        assert not window.isVisible()
        window.deleteLater()
        qt_application.processEvents()

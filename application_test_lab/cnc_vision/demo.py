"""Presentation around the already verified workflow; no CNC implementation."""
import json
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton, QComboBox


def document(module=False, locale='ru-RU'):
    from application_test_lab.narration_locales import narration_locale
    from hashlib import sha256
    locale = narration_locale(locale)
    stem = 'module-speech' if module else 'speech'
    root = Path(__file__).resolve().parents[2] / 'experiments/cnc_vision'
    source = json.loads((root / f'{stem}.json').read_text(encoding='utf-8'))
    if locale == 'ru-RU':
        return source
    translated = json.loads((root / f'{stem}.{locale}.json').read_text(encoding='utf-8'))
    if translated.get('locale') != locale:
        raise ValueError('CNC screenplay locale mismatch')
    for key, row in translated['scenes'].items():
        for field in ('visual', 'speech'):
            digest = sha256(source['scenes'][key][field].encode('utf-8')).hexdigest()
            if row.get('source_' + field + '_sha256') != digest:
                raise ValueError(f'CNC translation is stale: {key}/{field}')
    return translated


def scene_rows(values):
    from .localization import locales
    _ui, speech = locales(values)
    if values.get('module_cycle'):
        rows=document(True, speech)['scenes']
        integration={'module_intro','module_submode','module_roles','module_host','module_stop'}
        legacy={'module_intro','module_nesting','module_manual','module_host','module_stop'}
        if values.get('integration_only') and not integration <= rows.keys():
            raise ValueError('The historical integration chapter has no complete localized screenplay')
        return [row for key,row in rows.items() if key in integration] if values.get('integration_only') else [row for key,row in rows.items() if key not in legacy]
    prefix = "table_" if values.get("table_only") else "calibration_" if values.get("calibration_only") else None
    rows = document(locale=speech)["scenes"]
    if prefix:
        return [row for key, row in rows.items() if key.startswith(prefix)]
    if speech != 'ru-RU':
        raise ValueError('Localized narration is available for the CNC module and calibration chapters')
    if values.get("automatic_cycle"):
        return [row for key, row in rows.items() if key in {"source", "processing", "code"}
                or (key.startswith("auto_") and key not in {"auto_axis", "auto_native_apply"}
                    and (not key.startswith("auto_batch_") or values.get("batch_cycle"))
                    and (not key.startswith("auto_industrial_") or values.get("industrial_runtime")))]
    return [row for key, row in rows.items() if not key.startswith(("table_", "calibration_", "auto_"))]


def prepare_narration(identity, values, *, cancelled=lambda: False):
    import os
    from application_test_lab.narration import narration_asset
    from . import DEMO_ID, CAMERA_DEMO_ID, MODULE_DEMO_ID
    if identity not in (DEMO_ID, CAMERA_DEMO_ID, MODULE_DEMO_ID) or os.environ.get("SCREPH_CNC_VISION_EXPERIMENTS") != "1":
        raise ValueError("Unsupported CNC narration route")
    if identity == CAMERA_DEMO_ID:
        values = {**values, "calibration_only": True}
    if identity == MODULE_DEMO_ID:
        values = {**values, 'module_cycle': True}
    root = Path(values["narration_asset_root"]).resolve(strict=True)
    for row in scene_rows(values):
        if cancelled():
            raise RuntimeError("CNC narration preparation cancelled")
        from .localization import locales
        narration_asset(row["speech"], root, locale=locales(values)[1])
    return str(root / "manifest.json")


def setup(ex, sources):
    from application_test_lab.guided_tour.clock import ActiveClock
    from application_test_lab.guided_tour.recording import TourRecording
    from .popup_presentation import ProcessingPresentation
    from application_test_lab.narration import DemoNarration, narration_asset, normalized_text
    record_video = ex.parameters.get("record_video", True)
    prior = json.loads(Path(ex.parameters["verified_report"]).read_text(encoding="utf-8"))
    if prior.get("status") != "passed" or prior.get("shutdown_status") != "passed":
        raise ValueError("The complete functional workflow must pass before recording")
    evidence = prior["results"][0]["evidence"]
    source_key = 'module_sources' if ex.parameters.get('module_cycle') else 'source_hashes'
    program_matches = evidence.get(source_key) == sources
    host_matches = evidence.get("host_source_hashes", {}) == ex.final_evidence.get("host_source_hashes", {})
    if record_video and not program_matches:
        raise ValueError("Recording requires a successful functional check of these exact program bytes")
    if record_video and not host_matches:
        raise ValueError("Recording requires a successful functional check of these exact host bytes")
    if record_video and evidence.get('localization') != ex.final_evidence.get('localization'):
        raise ValueError('Recording requires qualification of this interface language and these translation bytes')
    flags = ex.final_evidence.get("workflow_flags", {})
    if any(enabled and not evidence.get("workflow_flags", {}).get(key) for key, enabled in flags.items()):
        raise ValueError("The requested chapter was not covered by the functional pass")
    ex.clock, ex.host = ActiveClock(), ex.selector
    ex.presentation = ProcessingPresentation(ex, ex.host)
    ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
    ex.timing = ex.presentation.timing
    original_geometry = ex.selector.saveGeometry()
    ex.defer(ex.selector.restoreGeometry, original_geometry)
    ex.selector.showMaximized()
    ex.timer.setInterval(25)
    # Keep the recorder below the camera/UI workload on the shared workstation.
    # Measured frame times remain intact; freshness checks are never relaxed.
    ex.recording = TourRecording(ex, video=record_video, viewport=(1920, 1080), fps=3)
    ex.defer(ex.recording.close)
    texts = {normalized_text(item["speech"]) for item in scene_rows(ex.parameters)}
    root = Path(ex.parameters["narration_asset_root"])
    from .localization import locales
    ui_locale, speech_locale = locales(ex.parameters)
    for text in texts:
        narration_asset(text, root, locale=speech_locale)
    def resolve(text, locale):
        if locale != speech_locale or normalized_text(text) not in texts:
            raise ValueError("Unexpected CNC narration")
        return text
    ex.demo_narration = DemoNarration(ex, asset_directory=root, text_resolver=resolve)
    ex.defer(ex.demo_narration.stop)
    ex.final_evidence.update(functional_report=ex.parameters["verified_report"],
        functional_bytes_match=program_matches and host_matches, record_video=record_video,
        presentation_mode="recording" if record_video else "live_preview",
        movie_manifest=str(ex.output / "movie.json"))
    if ex.parameters.get('vision_first') or ex.parameters.get('calibration_only') or ex.parameters.get('table_only'):
        # Start on the real controls or calibration target, not a spoken title card.
        return
    from application_test_lab.guided_tour.introduction import DemoIntroduction
    intro = ('module_intro' if ex.parameters.get('module_cycle') else "table_intro" if ex.parameters.get("table_only") else "calibration_intro"
             if ex.parameters.get("calibration_only") else "auto_intro"
             if ex.parameters.get("automatic_cycle") else "introduction")
    dialog = DemoIntroduction(document(ex.parameters.get('module_cycle'), ui_locale)["scenes"][intro]["visual"], "", ex.selector)
    dialog.cancel_button.clicked.connect(ex.cancel)
    dialog.show()
    yield ex.settle()
    yield from begin(ex, intro, dialog)
    yield from finish(ex)
    ex.set_host(ex.selector)
    dialog.close()
    dialog.deleteLater()


def begin(ex, key, host, *, target=None, activate=True):
    if not hasattr(ex, "recording"):
        return
    yield from finish(ex)
    from .popup_presentation import popup_for
    popup=popup_for(target,host) if target is not None else None
    # Retain the cursor on an already open native catalogue across its short
    # explanatory beats; reparenting it between beats can close the popup.
    if popup is None or ex.host is not host:
        ex.set_host(host)
    if activate:
        host.raise_()
        host.activateWindow()
    if target is not None:
        from application_test_lab.guided_tour.visibility import reveal_target,clipped_rect
        if popup is not None:
            if clipped_rect(target,popup,allow_disabled=True).isEmpty():
                raise RuntimeError('Catalogue is not visible for narration')
        else:
            yield from reveal_target(ex.presentation, target, allow_disabled=True)
    from .localization import locales
    ui_locale, speech_locale = locales(ex.parameters)
    row = document(ex.parameters.get('module_cycle'), ui_locale)["scenes"][key]
    speech = document(ex.parameters.get('module_cycle'), speech_locale)["scenes"][key]['speech']
    ex.presentation.present(row["visual"], "")
    ex.overlay.badge.setText(row["visual"])
    ex.recording.start_step({"id": key}, speech, record=True)
    ex.demo_scene = {"id": key, "start": ex.clock.elapsed()}
    from application_test_lab.narration import start_speaking
    start_speaking(ex, speech)


def parameter_setup(ex,role):
    """Keep only method selection silent; parameter entry has narration."""
    if not hasattr(ex,'recording'):
        return
    yield from finish(ex)
    ex.set_host(ex.selector)
    ex.recording.start_step({'id':'cv_'+role+'_setup'},'',record=True)
    ex.demo_scene = {"id": 'cv_'+role+'_setup', "start": ex.clock.elapsed()}


def agent_entry(ex, host):
    launcher = ex.panel.processing_agent_controls.launcher
    if launcher.objectName() != "CVAgentOpen":
        raise AssertionError("The processing agent entry is unavailable")
    ex.set_host(host)
    yield from ex.presentation.point(launcher, allow_disabled=True)
    from .presentation import show
    yield from show(ex, "cv_agent_hint", host, [launcher])
    ex.final_evidence["agent_entry_preview"] = {
        "control": launcher.objectName(), "caption": launcher.text(),
        "visible": launcher.isVisible(), "enabled": launcher.isEnabled(),
        "interaction": "pointer_only", "request_submitted": False,
    }
    from .screenshots import capture
    capture(ex, host, ex.output / "cnc-processing-agent-entry.png")
    editor=ex.panel.method_params_editor._widgets['h_min']
    editor=editor.primary_widget() if hasattr(editor,'primary_widget') else editor
    yield from show(ex, "cv_agent_adjust", host, [editor, ex.panel.apply_now_btn])


def finish(ex):
    if not hasattr(ex, "recording"):
        return
    def ready():
        if ex.demo_narration.error:
            raise RuntimeError(ex.demo_narration.error)
        return not ex.demo_narration.busy
    yield ex.wait(ready, "Речь текущей сцены завершена", 60)
    ex.recording.end_step()
    ex.demo_scene = None


def draw(ex, bounds):
    from application_test_lab.guided_tour.steps_canvas import CanvasSteps
    class Drag(CanvasSteps):
        def __init__(self):
            for key in ("scene", "selector", "panel", "cursor", "overlay", "timing", "parameters", "host"):
                setattr(self, key, getattr(ex, key))
            self.panel_focus = ex.presentation.panel_focus
        def _settle(self, seconds):
            return ex.settle(seconds)
        def _wait(self, predicate, label, seconds):
            return ex.wait(predicate, label, seconds)
    intent = ex.selector.findChild(QComboBox, "ToolsPanelCreationIntentCombo")
    yield from ex.presentation.choose(intent, "element")
    rectangle = ex.selector.findChild(QAbstractButton, "ToolsPanelShapeButton_rect")
    if not rectangle.isChecked():
        yield from ex.presentation.click(rectangle)
    # The Canvas widget can be larger than its scroll viewport. Fit after
    # restoring the presentation dock, so the entire animated ROI is visible.
    yield from ex.presentation.panel_focus.restore()
    ex.selector.fit_image_action.trigger()
    yield ex.settle()
    before = set(ex.canvas.elements_map)
    yield from Drag()._drag(bounds[:2], bounds[2:])
    added = set(ex.canvas.elements_map)-before
    if len(added) != 1:
        raise AssertionError("Presented gesture did not create exactly one region")
    return ex.scene.subject("ordinary", next(iter(added)))


def code_reply(ex, workspace, recording):
    if not hasattr(ex, "recording"):
        return
    # Replay the genuine final completion for these executable bytes. Earlier
    # creation/refinement answers remain intact in the delivered transcript archive.
    displayed = recording
    if not displayed.get("success") or not displayed.get("native_turn_id"):
        raise ValueError("A genuine successful creation reply is required")
    from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file
    from application_test_lab.recorded_agent_demo.code_chat import present_code_reply
    from PySide6.QtTest import QTest
    window = open_codegen_workspace_file(workspace, workspace / "main.py", settings_manager=ex.selector.settings_manager)
    from shiboken6 import isValid
    ex.defer(lambda: window.close() if isValid(window) else None)
    window.showMaximized()
    widget = window.codegen_widget
    yield ex.wait(lambda: widget.chat_input.isEnabled(), "Code ready for recorded reply", 20)
    previous = widget.chat_history_controller.identity.conversation_id
    widget.chat_history_popup.popup(widget.chat_history_btn.mapToGlobal(widget.chat_history_btn.rect().bottomLeft()))
    yield ex.wait(widget.chat_history_panel.new_button.isVisible, "New replay conversation action", 5)
    QTest.mouseClick(widget.chat_history_panel.new_button, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: widget.chat_history_controller.identity.conversation_id != previous, "Isolated replay dialog", 5)
    label = present_code_reply(widget, prompt=displayed["prompt"], answer=displayed["answer"], model=displayed["model"])
    ex.final_evidence["recorded_reply"] = {"native_turn_id": displayed["native_turn_id"], "label": label,
        "latest_program_turn_id": recording["native_turn_id"],
        "kind": "latest_completion_answer",
        "new_model_request": False}
    yield from begin(ex, "code", window)
    yield from finish(ex)
    ex.set_host(ex.selector)
    window.close()


def export_view(ex):
    if not hasattr(ex, "recording"):
        return
    from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file
    path = Path(ex.final_evidence["ncstudio_export"]["file"])
    window = open_codegen_workspace_file(ex.output, path, settings_manager=ex.selector.settings_manager)
    from shiboken6 import isValid
    ex.defer(lambda: window.close() if isValid(window) else None)
    window.showMaximized()
    yield ex.settle()
    yield from begin(ex, "export", window)
    yield from finish(ex)
    ex.set_host(ex.selector)
    window.close()

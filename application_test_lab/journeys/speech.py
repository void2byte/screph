"""SAPI recording → configured speech session → Selector annotation consumer."""

import sys
from PySide6.QtCore import QProcess, QProcessEnvironment

from .base import PrerequisiteUnavailable
from .speech_audio import PHRASE, SAPI_SCRIPT, PCMCaptureFactory, word_error_rate


def recognition(ex):
    from voice_control.screph_integration.session_runtime import ScrephVoiceSessionRuntime
    from screen_selector.selector.integrations.voice.voice_annotation_adapter import VoiceAnnotationHandler
    if sys.platform != "win32":
        raise PrerequisiteUnavailable("This speech fixture requires Windows SAPI Russian TTS")
    provider = ex.parameters.get("provider", "configured")
    if provider == "configured":
        provider = ex.selector.settings_manager.get_setting("voice_recognition.recognizer_type")
    else:
        ex.preserve_setting("voice_recognition.recognizer_type", provider)
    if provider == "chatgpt":
        from llm.core.chatgpt import get_chatgpt_service
        from .llm_services import worker
        state = yield from worker(ex, lambda: get_chatgpt_service(ex.selector.settings_manager).refresh(
            cancelled=lambda: ex.cancel_requested), operation="llm.account_refresh")
        ex.context.model_budget.observe_account(state)
        if not state.authenticated:
            raise PrerequisiteUnavailable(f"ChatGPT account unavailable: {state.error_code or state.status}")
        if not state.usage_available:
            raise PrerequisiteUnavailable("ChatGPT included/credit usage is denied or unavailable; no audio was sent")
    if provider == "vosk":
        ex.preserve_setting("voice_recognition.vosk.mode", "batch")
    capture = PCMCaptureFactory(ex.output / "spoken.wav")
    runtime = ScrephVoiceSessionRuntime(ex.selector.settings_manager, capture_factory=capture)
    ex.defer(runtime.close)
    mode = ex.selector.settings_manager.get_setting(f"voice_recognition.{provider}.mode")
    availability = runtime.get_quick_selection_availability().get(mode, {})
    if not availability["available"]:
        raise PrerequisiteUnavailable(str(availability.get("reason") or f"{provider} model/runtime is unavailable"))
    process = QProcess(ex)
    environment = QProcessEnvironment.systemEnvironment()
    environment.insert("SCREPH_SYNTHETIC_VOICE_PATH", str(capture.path))
    environment.insert("SCREPH_SYNTHETIC_VOICE_TEXT", PHRASE)
    process.setProcessEnvironment(environment)
    process.start("powershell.exe", ["-NoProfile", "-NonInteractive", "-Command", SAPI_SCRIPT])
    ex.defer(process.kill)
    yield ex.wait(lambda: process.state() == QProcess.ProcessState.NotRunning, "SAPI finished the test recording", 35)
    if process.exitCode() or not capture.path.is_file():
        raise PrerequisiteUnavailable("Installed Russian SAPI voice is unavailable")
    handler = VoiceAnnotationHandler(ex.selector, ex.selector.settings_manager,
        q_object_parent=ex, voice_session_runtime=runtime)
    handler.annotation_updated.connect(ex.selector.ui_manager._on_voice_annotation_handler_updated)
    updates = []
    handler.annotation_updated.connect(lambda identity, text: updates.append((identity, text)))
    ex.defer(handler.cleanup_resources)
    subject = ex.scene.add("ordinary", (40, 40, 170, 140))
    ex.scene.click(100, 90)
    with ex.performance.measure("speech.audio_to_annotation"):
        handler.start_annotation(ex.scene.frame(subject), ex.scene.view.mapToGlobal(ex.scene.point(100, 90)))
        yield ex.wait(lambda: capture.finished.is_set() or not handler.has_active_session(), "Real audio reached the recognizer", 65)
        handler.finalize_annotation()
        yield ex.wait(lambda: bool(updates), "Recognized text was committed through the annotation consumer", 65)
    actual = ex.canvas.elements_map[subject.id].description_human
    error = word_error_rate(PHRASE, actual)
    ex.check("Real speech matches the synthetic utterance", PHRASE, actual, matches=error <= 0.34)
    ex.check("One terminal event updates one frame", 1, len(updates), matches=len(updates) == 1 and updates[0][0] == subject.id)
    ex.final_evidence.update(provider=provider, capture="Windows SAPI PCM", microphone=False,
                             transcript=actual, word_error_rate=error)

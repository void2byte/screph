"""Screph composition adapter for the portable voice session service."""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
import time

from utils.app_paths import get_runtime_file
from voice_control.runtime_paths import configure_voice_runtime_paths
from voice_control.provider_usage import ProviderUsageStore
from voice_control.runtime_settings import (
    GoogleRecognizerRuntimeSettings,
    OpenAIRecognizerRuntimeSettings,
    VoiceRecognizerRuntimeState,
    VoiceStreamingRuntimeSettings,
    VoskRecognizerRuntimeSettings,
    YandexRecognizerRuntimeSettings,
)
from voice_control.session import (
    AudioFormat,
    VoiceCapabilityReadiness,
    VoiceSessionMode,
    VoiceSessionRequest,
    VoiceSessionService,
    provider_settings_value,
)
from voice_control.session.adapters.google import GoogleProviderFactory
from voice_control.session.contracts import SessionTerminal
from voice_control.session.adapters.openai import OpenAIProviderFactory
from voice_control.session.adapters.vosk import VoskProviderFactory
from voice_control.session.adapters.yandex import YandexProviderFactory
from voice_control.screph_integration.chatgpt_voice import ChatGPTVoiceProviderFactory
from voice_control.screph_integration.waveform_capture import (
    WaveformCaptureFactory,
)
from voice_control.utils.vosk_paths import find_vosk_model_layout_issues
from voice_control.utils.litellm_transcription_usage import (
    LiteLLMTranscriptionUsageEvent,
    LiteLLMTranscriptionUsageStore,
)
from voice_control.screph_integration.settings_adapter import (
    ensure_screph_voice_settings_adapter,
)


_MAX_RECORDING_DURATION_SECONDS = 3600
logger = logging.getLogger(__name__)


class ScrephVoiceSessionRuntime:
    """Binds Screph settings to immutable portable session requests."""

    # Screph surfaces correlate and consume SessionTerminal themselves. This
    # keeps embedded presenters (including the settings test tab) reusable
    # after "Finish" instead of applying the popup annotation hide policy.
    owns_terminal_result = True

    def __init__(self, settings_manager, *, capture_factory=None) -> None:
        if settings_manager is None:
            raise ValueError("ScrephVoiceSessionRuntime requires settings_manager")
        configure_voice_runtime_paths(
            runtime_root=get_runtime_file(),
            model_root=get_runtime_file("model"),
        )
        self.settings_adapter = ensure_screph_voice_settings_adapter(
            settings_manager
        )
        litellm_usage = LiteLLMTranscriptionUsageStore()
        self._chatgpt_factory = ChatGPTVoiceProviderFactory(self.settings_adapter.backend)
        self._provider_factories = (
            VoskProviderFactory(),
            YandexProviderFactory(),
            GoogleProviderFactory(),
            OpenAIProviderFactory(
                litellm_usage_sink=lambda event: litellm_usage.append(
                    LiteLLMTranscriptionUsageEvent(timestamp=time.time(), **event)
                ),
            ),
            self._chatgpt_factory,
        )
        self._capture_factory = capture_factory if capture_factory is not None else WaveformCaptureFactory()
        self.service = VoiceSessionService(
            capture_factory=self._capture_factory,
            provider_factories=self._provider_factories,
            batch_spool_directory=get_runtime_file(
                "voice_control",
                "audio_spool",
            ),
        )
        self.provider_usage_store = ProviderUsageStore()

    def is_enabled(self) -> bool:
        """All configured providers use the portable session runtime."""

        return True

    def start_session(
        self,
        *,
        consumer_request_id: str,
        device_id: str | None = None,
    ):
        settings_snapshot = self.settings_adapter.capture_snapshot()
        selection = VoiceRecognizerRuntimeState.load(settings_snapshot)
        provider_options: dict[str, object] = {}
        language = "ru"
        sample_rate_hz = 16_000
        max_duration_seconds = 300
        mode = (
            VoiceSessionMode.LIVE
            if selection.is_streaming_selected()
            else VoiceSessionMode.BATCH
        )

        if selection.recognizer_type == "chatgpt":
            self._chatgpt_factory.prepare()
            sample_rate_hz = 24_000
            mode = VoiceSessionMode.LIVE
            max_duration_seconds = _read_positive_int(
                settings_snapshot, "voice_recognition.chatgpt.max_duration", 300,
            )
        elif selection.recognizer_type == "vosk":
            vosk = VoskRecognizerRuntimeSettings.load(settings_snapshot)
            provider_options = {
                "model_path": vosk.model_path,
                "punctuation_enabled": False,
                "punctuation_model_path": "",
            }
            language = vosk.language
            sample_rate_hz = vosk.sample_rate
            mode = (
                VoiceSessionMode.LIVE
                if vosk.mode == "streaming"
                else VoiceSessionMode.BATCH
            )
            max_duration_seconds = _read_positive_int(
                settings_snapshot,
                "voice_recognition.vosk.max_duration",
                300,
            )
        elif selection.recognizer_type == "google":
            google = GoogleRecognizerRuntimeSettings.load(settings_snapshot)
            streaming = VoiceStreamingRuntimeSettings.load(settings_snapshot)
            provider_options = {
                "google_credentials_path": google.google_credentials_path,
                "model": google.model,
                "interim_results": streaming.interim_results,
                "single_utterance": streaming.single_utterance,
            }
            language = google.language
            sample_rate_hz = max(8_000, google.sample_rate)
            mode = (
                VoiceSessionMode.LIVE
                if google.mode == "streaming"
                else VoiceSessionMode.BATCH
            )
            max_duration_seconds = _read_positive_int(
                settings_snapshot,
                "voice_recognition.google.max_duration",
                300,
            )
        elif selection.recognizer_type == "yandex":
            yandex = YandexRecognizerRuntimeSettings.load(settings_snapshot)
            provider_options = {
                "api_key": yandex.api_key,
                "iam_token": yandex.iam_token,
                "folder_id": yandex.folder_id,
                "model": yandex.model,
            }
            language = yandex.language_code
            sample_rate_hz = max(8_000, yandex.sample_rate_hertz)
            mode = (
                VoiceSessionMode.LIVE
                if yandex.mode == "streaming"
                else VoiceSessionMode.BATCH
            )
            max_duration_seconds = min(
                300,
                _read_positive_int(
                    settings_snapshot,
                    "voice_recognition.yandex.max_duration",
                    300,
                ),
            )
        elif selection.recognizer_type == "openai":
            openai = OpenAIRecognizerRuntimeSettings.load(settings_snapshot)
            from voice_control.utils.openai_speech import is_openai_transcription_model

            uses_openai_endpoint = is_openai_transcription_model(openai.model)
            provider_options = {
                "route": "openai" if uses_openai_endpoint else "litellm",
                "api_key": openai.api_key,
                "model": openai.model,
                "provider_api_key": openai.provider_api_key,
                "api_base": openai.api_base,
                "api_version": openai.api_version,
                "custom_llm_provider": openai.custom_llm_provider,
                "max_retries": openai.max_retries,
                "realtime_model": openai.realtime_model,
                "delay": openai.realtime_delay,
                "languages": openai.realtime_languages,
                "prompt": openai.realtime_prompt,
                "keywords": openai.realtime_keywords,
                "final_review": openai.realtime_final_review,
                "final_review_model": openai.realtime_final_model,
            }
            language = openai.language
            mode = (
                VoiceSessionMode.LIVE
                if openai.mode == "streaming"
                else VoiceSessionMode.BATCH
            )
            sample_rate_hz = (
                24_000 if mode is VoiceSessionMode.LIVE else 16_000
            )
            max_duration_seconds = _read_positive_int(
                settings_snapshot,
                "voice_recognition.openai.max_duration",
                300,
            )

        audio_format = AudioFormat(
            sample_rate_hz=sample_rate_hz,
            channels=1,
            sample_width_bytes=2,
        )
        request = VoiceSessionRequest(
            consumer_request_id=consumer_request_id,
            provider_id=selection.recognizer_type,
            mode=mode,
            language=language,
            device_id=device_id,
            audio_format=audio_format,
            provider_options=provider_options,
            max_audio_bytes=(
                max_duration_seconds * audio_format.bytes_per_second
            ),
        )
        from llm.core.execution_policy import execution_policy_for_dispatch
        policy = execution_policy_for_dispatch()
        if policy is None:
            return self._track_usage(self.service.start_session(request))
        from dataclasses import replace
        ticket = policy.admit_audio(selection.recognizer_type)
        request = replace(request, max_audio_bytes=min(request.max_audio_bytes,
                          ticket.audio_seconds * audio_format.bytes_per_second))
        try:
            handle = self.service.start_session(request)
        except BaseException:
            ticket.close()
            raise
        ticket.watch(handle)
        return self._track_usage(handle)

    def _track_usage(self, handle):
        # Replay includes terminal events from sessions that end immediately.
        store = self.provider_usage_store

        def record_terminal(event):
            if not isinstance(event, SessionTerminal):
                return
            try:
                store.record(event)
            except Exception:
                # Local counters are auxiliary; a damaged or unwritable file
                # must not turn a completed voice session into a failure.
                logger.warning("Could not update local voice usage", exc_info=True)

        handle.subscribe(record_terminal)
        return handle

    def get_waveform_buffer(self, session_id: str):
        """Return the bounded PCM tail for the active presenter session."""

        return self._capture_factory.get_waveform_buffer(session_id)

    @property
    def capability_descriptors(self):
        return tuple(
            descriptor
            for factory in self._provider_factories
            for descriptor in factory.capability_descriptors
        )

    def probe_capability_readiness(
        self,
        provider_id: str | None = None,
    ) -> tuple[VoiceCapabilityReadiness, ...]:
        """Read passive evidence, optionally for one provider only."""

        if provider_id and provider_id != "vosk":
            descriptors = tuple(
                item for item in self.capability_descriptors
                if item.provider_id == provider_id
            )
            if not descriptors:
                return ()
            if provider_id == "chatgpt":
                return (self._chatgpt_readiness(),)
            try:
                settings_snapshot = self.settings_adapter.capture_snapshot()
            except Exception as exc:
                return _block_available_readiness(
                    tuple(VoiceCapabilityReadiness(
                        capability_id=item.capability_id,
                        available=True,
                        code="ready",
                    ) for item in descriptors),
                    code="settings_probe_failed",
                    reason=(
                        "Could not capture voice settings for readiness: "
                        f"{type(exc).__name__}."
                    ),
                )
            return _cloud_provider_readiness(
                descriptors, settings_snapshot=settings_snapshot,
            )

        from capability_registry.contracts import (
            CapabilityState,
            ProbeRequest,
        )
        from capability_registry.providers.voice_runtime import (
            VoiceRuntimePassiveProvider,
        )

        snapshots = {
            snapshot.capability_id: snapshot
            for snapshot in VoiceRuntimePassiveProvider().probe(ProbeRequest())
        }

        vosk_descriptors = tuple(
            descriptor
            for descriptor in self.capability_descriptors
            if descriptor.provider_id == "vosk"
        )
        readiness: list[VoiceCapabilityReadiness] = []
        for descriptor in vosk_descriptors:
            snapshot = snapshots.get(descriptor.capability_id)
            if snapshot is None:
                readiness.append(
                    VoiceCapabilityReadiness(
                        capability_id=descriptor.capability_id,
                        available=False,
                        code="readiness_unavailable",
                        reason="Voice capability readiness is unavailable.",
                    )
                )
                continue
            fresh = snapshot.is_fresh()
            state_available = snapshot.state in {
                CapabilityState.READY,
                CapabilityState.DEGRADED,
            }
            available = state_available and fresh and not snapshot.incomplete
            blocker = next(
                (
                    item
                    for item in snapshot.blockers
                    if str(item.message or "").strip()
                ),
                None,
            )
            if snapshot.incomplete:
                code = "readiness_incomplete"
                reason = "Voice capability readiness is incomplete."
            elif not fresh:
                code = "readiness_stale"
                reason = "Voice capability readiness is stale."
            elif snapshot.state is CapabilityState.READY:
                code = "ready"
                reason = ""
            elif snapshot.state is CapabilityState.DEGRADED:
                code = "degraded"
                reason = ""
            else:
                code = str(
                    getattr(blocker, "code", "")
                    or f"capability_{snapshot.state.value}"
                )
                reason = (
                    str(blocker.message)
                    if blocker is not None
                    else f"Voice capability is {snapshot.state.value}."
                )
            readiness.append(
                VoiceCapabilityReadiness(
                    capability_id=descriptor.capability_id,
                    available=available,
                    code=code,
                    reason=reason,
                    stale=not fresh,
                )
            )
        readiness_result = _apply_in_process_dependency_readiness(
            tuple(readiness)
        )
        try:
            settings_snapshot = self.settings_adapter.capture_snapshot()
        except Exception as exc:
            return _block_available_readiness(
                tuple(
                    VoiceCapabilityReadiness(
                        capability_id=descriptor.capability_id,
                        available=True,
                        code="ready",
                    )
                    for descriptor in (
                        vosk_descriptors
                        if provider_id == "vosk"
                        else self.capability_descriptors
                    )
                ),
                code="settings_probe_failed",
                reason=(
                    "Could not capture voice settings for readiness: "
                    f"{type(exc).__name__}."
                ),
            )
        else:
            vosk_readiness = _apply_selected_vosk_model_readiness(
                readiness_result,
                settings_snapshot=settings_snapshot,
            )
        if provider_id == "vosk":
            return vosk_readiness
        return (
            *vosk_readiness,
            self._chatgpt_readiness(),
            *_cloud_provider_readiness(
                self.capability_descriptors,
                settings_snapshot=settings_snapshot,
            ),
        )

    def _chatgpt_readiness(self):
        from llm.core.chatgpt import get_chatgpt_service

        account = get_chatgpt_service(self.settings_adapter.backend)
        executable = account.executable
        if not executable or not Path(executable).is_file():
            code, reason = "runtime_missing", "Install Codex or select its executable in Model connections."
        elif not _dependency_available("PySide6.QtWebEngineCore"):
            code, reason = "runtime_missing", "ChatGPT voice requires Qt WebEngine."
        elif not _dependency_available("pyaudio"):
            code, reason = "runtime_missing", "ChatGPT voice requires PyAudio capture."
        elif account.snapshot.status in {"signed_out", "login_pending", "error"}:
            code, reason = "login_required", "Sign in to ChatGPT in Model connections."
        elif account.snapshot.status != "ready":
            code, reason = "account_unchecked", "ChatGPT account status has not been checked yet."
        else:
            # Account refresh does not prove entitlement or a voice connection.
            code, reason = "voice_unchecked", "Account connected; voice dictation has not been tested."
        return VoiceCapabilityReadiness(
            capability_id="voice.chatgpt.live", available=code == "voice_unchecked", code=code, reason=reason,
        )

    def get_quick_selection_availability(self) -> dict[str, dict[str, object]]:
        """Project readiness into the current provider's batch/live selector."""

        settings_snapshot = self.settings_adapter.capture_snapshot()
        selection = VoiceRecognizerRuntimeState.load(settings_snapshot)
        readiness_by_capability = {
            item.capability_id: item
            for item in self.probe_capability_readiness(selection.recognizer_type)
        }
        return {
            provider_settings_value(
                descriptor.provider_id,
                descriptor.mode,
            ): readiness_by_capability[
                descriptor.capability_id
            ].to_selection_entry()
            for descriptor in self.capability_descriptors
            if descriptor.provider_id == selection.recognizer_type
        }

    def close(self) -> None:
        self.service.close()


def _read_positive_int(settings_manager, key: str, default: int) -> int:
    getter = getattr(settings_manager, "get_setting", None)
    if not callable(getter):
        return default
    try:
        value = getter(key, default, expected_type=int)
    except TypeError:
        value = getter(key, default)
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return min(_MAX_RECORDING_DURATION_SECONDS, max(1, parsed))


def _apply_selected_vosk_model_readiness(
    readiness: tuple[VoiceCapabilityReadiness, ...],
    *,
    settings_snapshot,
) -> tuple[VoiceCapabilityReadiness, ...]:
    """Do not advertise a mode whose configured model directory is absent."""

    if not any(item.available for item in readiness):
        return readiness
    try:
        model_path_text = str(
            VoskRecognizerRuntimeSettings.load(settings_snapshot).model_path
            or ""
        ).strip()
    except Exception as exc:
        return _block_available_readiness(
            readiness,
            code="model_path_probe_failed",
            reason=(
                "Could not resolve the configured Vosk model directory: "
                f"{type(exc).__name__}."
            ),
        )
    if not model_path_text:
        return _block_available_readiness(
            readiness,
            code="model_path_unconfigured",
            reason="Vosk model path is not configured.",
        )

    model_path = Path(model_path_text).expanduser()
    try:
        model_available = model_path.is_dir()
    except OSError as exc:
        return _block_available_readiness(
            readiness,
            code="model_path_probe_failed",
            reason=(
                "Could not inspect the configured Vosk model directory: "
                f"{type(exc).__name__}."
            ),
        )
    if not model_available:
        return _block_available_readiness(
            readiness,
            code="model_asset_missing",
            reason=f"Configured Vosk model directory is missing: {model_path}",
        )
    try:
        layout_issues = find_vosk_model_layout_issues(model_path)
    except OSError as exc:
        return _block_available_readiness(
            readiness,
            code="model_path_probe_failed",
            reason=(
                "Could not inspect the configured Vosk model files: "
                f"{type(exc).__name__}."
            ),
        )
    if layout_issues:
        return _block_available_readiness(
            readiness,
            code="model_asset_incomplete",
            reason=(
                "Configured Vosk model directory is incomplete; missing: "
                + ", ".join(layout_issues)
            ),
        )
    return readiness


def _apply_in_process_dependency_readiness(
    readiness: tuple[VoiceCapabilityReadiness, ...],
) -> tuple[VoiceCapabilityReadiness, ...]:
    """Confirm dependencies are importable where the adapter will run."""

    if not any(item.available for item in readiness):
        return readiness
    try:
        vosk_spec = importlib.util.find_spec("vosk")
        pyaudio_spec = importlib.util.find_spec("pyaudio")
    except Exception as exc:
        return _block_available_readiness(
            readiness,
            code="runtime_probe_failed",
            reason=(
                "Could not inspect local voice runtime dependencies: "
                f"{type(exc).__name__}."
            ),
        )
    if vosk_spec is None:
        return _block_available_readiness(
            readiness,
            code="runtime_dependency_missing",
            reason="Vosk is not importable in the current Screph runtime.",
        )
    if pyaudio_spec is None:
        return _block_available_readiness(
            readiness,
            code="audio_capture_dependency_missing",
            reason="PyAudio is not importable in the current Screph runtime.",
        )
    return readiness


def _cloud_provider_readiness(
    descriptors,
    *,
    settings_snapshot,
) -> tuple[VoiceCapabilityReadiness, ...]:
    provider_ids = {item.provider_id for item in descriptors}
    checks = {}
    if "google" in provider_ids:
        google = GoogleRecognizerRuntimeSettings.load(settings_snapshot)
        checks["google"] = lambda _mode: _google_readiness(google)
    if "yandex" in provider_ids:
        yandex = YandexRecognizerRuntimeSettings.load(settings_snapshot)
        checks["yandex"] = lambda _mode: _yandex_readiness(yandex)
    if "openai" in provider_ids:
        openai = OpenAIRecognizerRuntimeSettings.load(settings_snapshot)
        checks["openai"] = lambda mode: _openai_readiness(openai, mode=mode)
    return tuple(
        VoiceCapabilityReadiness(
            capability_id=descriptor.capability_id,
            available=check[0],
            code=check[1],
            reason=check[2],
        )
        for descriptor in descriptors
        if descriptor.provider_id in checks
        for check in (checks[descriptor.provider_id](descriptor.mode),)
    )


def _dependency_available(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except Exception:
        return False


def _google_readiness(
    settings: GoogleRecognizerRuntimeSettings,
) -> tuple[bool, str, str]:
    if not _dependency_available("pyaudio"):
        return False, "audio_capture_dependency_missing", "PyAudio is unavailable."
    if not _dependency_available("google.cloud.speech"):
        return (
            False,
            "runtime_dependency_missing",
            "google-cloud-speech is unavailable.",
        )
    credentials_path = Path(settings.google_credentials_path).expanduser()
    if (
        not settings.google_credentials_path
        or not credentials_path.is_file()
    ):
        return (
            False,
            "credentials_missing",
            "Google service-account credentials JSON is not configured.",
        )
    return True, "ready", ""


def _yandex_readiness(
    settings: YandexRecognizerRuntimeSettings,
) -> tuple[bool, str, str]:
    if not _dependency_available("pyaudio"):
        return False, "audio_capture_dependency_missing", "PyAudio is unavailable."
    if not _dependency_available("yandex.cloud.ai.stt.v3.stt_pb2"):
        return (
            False,
            "runtime_dependency_missing",
            "Yandex SpeechKit SDK is unavailable.",
        )
    if not settings.has_required_local_credentials():
        return (
            False,
            "credentials_missing",
            "Yandex API key or IAM token is not configured.",
        )
    if settings.requires_folder_id():
        return (
            False,
            "folder_id_missing",
            "Yandex folder ID is required for IAM authentication.",
        )
    return True, "ready", ""


def _openai_readiness(
    settings: OpenAIRecognizerRuntimeSettings,
    *,
    mode: VoiceSessionMode,
) -> tuple[bool, str, str]:
    from voice_control.utils.openai_speech import is_openai_transcription_model

    if not _dependency_available("pyaudio"):
        return False, "audio_capture_dependency_missing", "PyAudio is unavailable."
    if not is_openai_transcription_model(settings.model):
        if mode is VoiceSessionMode.LIVE:
            return False, "mode_unsupported", "External LiteLLM transcription supports Batch only."
        if not _dependency_available("litellm"):
            return False, "runtime_dependency_missing", "LiteLLM is unavailable."
        from voice_control.utils.litellm_provider_validation import validate_litellm_provider_settings

        validation = validate_litellm_provider_settings(
            model_id=settings.model,
            custom_llm_provider=settings.custom_llm_provider,
            api_base=settings.api_base,
            api_version=settings.api_version,
            has_resolved_provider_key=bool(settings.provider_api_key),
        )
        if not validation.is_valid:
            return False, "provider_config_invalid", "; ".join(validation.errors)
        return True, "ready", ""
    if not _dependency_available("openai"):
        return False, "runtime_dependency_missing", "OpenAI SDK is unavailable."
    if mode is VoiceSessionMode.LIVE and not _dependency_available(
        "websockets.sync.client"
    ):
        return (
            False,
            "runtime_dependency_missing",
            "websockets sync client is unavailable.",
        )
    if not settings.api_key:
        return False, "credentials_missing", "OpenAI API key is not configured."
    return True, "ready", ""


def _block_available_readiness(
    readiness: tuple[VoiceCapabilityReadiness, ...],
    *,
    code: str,
    reason: str,
) -> tuple[VoiceCapabilityReadiness, ...]:
    return tuple(
        (
            VoiceCapabilityReadiness(
                capability_id=item.capability_id,
                available=False,
                code=code,
                reason=reason,
                stale=item.stale,
            )
            if item.available
            else item
        )
        for item in readiness
    )


__all__ = [
    "ScrephVoiceSessionRuntime",
]

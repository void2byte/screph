"""Qt-free quick-selection state for qualified voice capabilities."""

from __future__ import annotations

from dataclasses import dataclass

from .contracts import (
    AudioFormat,
    VoiceCapabilityDescriptor,
    VoiceSessionMode,
)


VOSK_PROVIDER_ID = "vosk"
VOSK_BATCH_CAPABILITY_ID = "voice.vosk.batch"
VOSK_LIVE_CAPABILITY_ID = "voice.vosk.live"
VOSK_BATCH_SETTING = "batch"
VOSK_LIVE_SETTING = "streaming"
VOSK_CAPABILITY_DESCRIPTORS = (
    VoiceCapabilityDescriptor(
        capability_id=VOSK_LIVE_CAPABILITY_ID,
        provider_id=VOSK_PROVIDER_ID,
        mode=VoiceSessionMode.LIVE,
        transport="local",
        supports_interim=True,
        default_audio_format=AudioFormat(
            encoding="pcm_s16le",
            sample_rate_hz=16_000,
            channels=1,
            sample_width_bytes=2,
        ),
        sample_rate_configurable=True,
        requires_model_asset=True,
        maturity="experimental",
    ),
    VoiceCapabilityDescriptor(
        capability_id=VOSK_BATCH_CAPABILITY_ID,
        provider_id=VOSK_PROVIDER_ID,
        mode=VoiceSessionMode.BATCH,
        transport="local",
        supports_interim=False,
        default_audio_format=AudioFormat(
            encoding="pcm_s16le",
            sample_rate_hz=16_000,
            channels=1,
            sample_width_bytes=2,
        ),
        sample_rate_configurable=True,
        requires_model_asset=True,
        maturity="experimental",
    ),
)


class VoiceQuickSelectionError(ValueError):
    """Raised when a requested quick-selection option cannot be used."""


@dataclass(frozen=True, slots=True)
class VoiceQuickSelectionOption:
    provider_id: str
    mode: VoiceSessionMode
    capability_id: str
    settings_value: str
    transport: str = "local"
    available: bool = True
    unavailable_reason: str = ""

    def __post_init__(self) -> None:
        provider_id = str(self.provider_id or "").strip().lower()
        settings_value = str(self.settings_value or "").strip().lower()
        capability_id = str(self.capability_id or "").strip().lower()
        transport = str(self.transport or "").strip().lower()
        mode = (
            self.mode
            if isinstance(self.mode, VoiceSessionMode)
            else VoiceSessionMode(str(self.mode))
        )
        if not provider_id:
            raise ValueError("provider_id must not be empty")
        if not settings_value:
            raise ValueError("settings_value must not be empty")
        if not capability_id:
            raise ValueError("capability_id must not be empty")
        if transport not in {"local", "cloud"}:
            raise ValueError(f"Unsupported voice transport: {transport}")
        reason = str(self.unavailable_reason or "").strip()
        if not self.available and not reason:
            raise ValueError("Unavailable selection option requires a reason")
        object.__setattr__(self, "provider_id", provider_id)
        object.__setattr__(self, "settings_value", settings_value)
        object.__setattr__(self, "capability_id", capability_id)
        object.__setattr__(self, "transport", transport)
        object.__setattr__(self, "mode", mode)
        object.__setattr__(self, "unavailable_reason", reason)


@dataclass(frozen=True, slots=True)
class VoiceQuickSelectionState:
    options: tuple[VoiceQuickSelectionOption, ...]
    effective_mode: VoiceSessionMode
    pending_mode: VoiceSessionMode | None = None

    def __post_init__(self) -> None:
        options = tuple(self.options)
        if not options:
            raise ValueError("Voice quick selection requires at least one option")
        modes = [option.mode for option in options]
        if len(set(modes)) != len(modes):
            raise ValueError("Voice quick selection option modes must be unique")
        effective_mode = _as_session_mode(self.effective_mode)
        pending_mode = (
            None
            if self.pending_mode is None
            else _as_session_mode(self.pending_mode)
        )
        if effective_mode not in modes:
            raise ValueError("Effective voice mode is not present in options")
        if pending_mode is not None and pending_mode not in modes:
            raise ValueError("Pending voice mode is not present in options")
        if pending_mode is effective_mode:
            pending_mode = None
        object.__setattr__(self, "options", options)
        object.__setattr__(self, "effective_mode", effective_mode)
        object.__setattr__(self, "pending_mode", pending_mode)

    @property
    def effective_option(self) -> VoiceQuickSelectionOption:
        return self.option_for_mode(self.effective_mode)

    @property
    def pending_option(self) -> VoiceQuickSelectionOption | None:
        if self.pending_mode is None:
            return None
        return self.option_for_mode(self.pending_mode)

    @property
    def requested_option(self) -> VoiceQuickSelectionOption:
        return self.pending_option or self.effective_option

    def option_for_mode(
        self,
        mode: VoiceSessionMode | str,
    ) -> VoiceQuickSelectionOption:
        normalized = _as_session_mode(mode)
        for option in self.options:
            if option.mode is normalized:
                return option
        raise VoiceQuickSelectionError(f"Unsupported voice mode: {normalized.value}")

    def option_for_setting(self, value: object) -> VoiceQuickSelectionOption:
        normalized = str(value or "").strip().lower()
        for option in self.options:
            if option.settings_value == normalized:
                return option
        raise VoiceQuickSelectionError(
            f"Unsupported voice mode setting: {normalized or '<empty>'}"
        )

    def select(
        self,
        settings_value: object,
        *,
        session_active: bool,
    ) -> "VoiceQuickSelectionState":
        option = self.option_for_setting(settings_value)
        if not option.available:
            raise VoiceQuickSelectionError(option.unavailable_reason)
        if session_active:
            return VoiceQuickSelectionState(
                options=self.options,
                effective_mode=self.effective_mode,
                pending_mode=option.mode,
            )
        return VoiceQuickSelectionState(
            options=self.options,
            effective_mode=option.mode,
        )

    def settle_pending(self) -> "VoiceQuickSelectionState":
        return VoiceQuickSelectionState(
            options=self.options,
            effective_mode=self.pending_mode or self.effective_mode,
        )


def build_vosk_quick_selection_state(
    *,
    effective_setting: object,
    pending_setting: object | None = None,
    batch_available: bool = True,
    live_available: bool = True,
    batch_unavailable_reason: str = "",
    live_unavailable_reason: str = "",
) -> VoiceQuickSelectionState:
    effective_mode = vosk_session_mode(effective_setting)
    pending_mode = (
        None
        if pending_setting is None
        else vosk_session_mode(pending_setting)
    )
    availability = {
        VoiceSessionMode.BATCH: (
            bool(batch_available),
            str(batch_unavailable_reason or ""),
        ),
        VoiceSessionMode.LIVE: (
            bool(live_available),
            str(live_unavailable_reason or ""),
        ),
    }
    return VoiceQuickSelectionState(
        options=tuple(
            VoiceQuickSelectionOption(
                provider_id=descriptor.provider_id,
                mode=descriptor.mode,
                capability_id=descriptor.capability_id,
                settings_value=vosk_settings_value(descriptor.mode),
                transport=descriptor.transport,
                available=availability[descriptor.mode][0],
                unavailable_reason=availability[descriptor.mode][1],
            )
            for descriptor in VOSK_CAPABILITY_DESCRIPTORS
        ),
        effective_mode=effective_mode,
        pending_mode=pending_mode,
    )


def build_provider_quick_selection_state(
    *,
    provider_id: str,
    descriptors: tuple[VoiceCapabilityDescriptor, ...],
    effective_setting: object,
    pending_setting: object | None = None,
    availability: dict[str, dict[str, object]] | None = None,
) -> VoiceQuickSelectionState:
    """Build the same batch/live selector for any configured provider."""

    normalized_provider = str(provider_id or "").strip().lower()
    provider_descriptors = tuple(
        descriptor
        for descriptor in descriptors
        if descriptor.provider_id == normalized_provider
    )
    if not provider_descriptors:
        raise VoiceQuickSelectionError(
            f"No voice capabilities registered for {normalized_provider}"
        )
    effective_mode = provider_session_mode(
        normalized_provider,
        effective_setting,
    )
    pending_mode = (
        None
        if pending_setting is None
        else provider_session_mode(normalized_provider, pending_setting)
    )
    readiness = availability or {}
    return VoiceQuickSelectionState(
        options=tuple(
            VoiceQuickSelectionOption(
                provider_id=descriptor.provider_id,
                mode=descriptor.mode,
                capability_id=descriptor.capability_id,
                settings_value=provider_settings_value(
                    normalized_provider,
                    descriptor.mode,
                ),
                transport=descriptor.transport,
                available=bool(
                    (
                        readiness.get(
                            provider_settings_value(
                                normalized_provider,
                                descriptor.mode,
                            ),
                            {},
                        )
                    ).get("available", False)
                ),
                unavailable_reason=str(
                    (
                        readiness.get(
                            provider_settings_value(
                                normalized_provider,
                                descriptor.mode,
                            ),
                            {},
                        )
                    ).get("reason")
                    or f"{descriptor.capability_id} is unavailable."
                ),
            )
            for descriptor in provider_descriptors
        ),
        effective_mode=effective_mode,
        pending_mode=pending_mode,
    )


def provider_session_mode(
    provider_id: str,
    value: object,
) -> VoiceSessionMode:
    normalized = str(value or "").strip().lower()
    if normalized in {"streaming", VoiceSessionMode.LIVE.value}:
        return VoiceSessionMode.LIVE
    if normalized in {"batch", "sdk", "async"}:
        return VoiceSessionMode.BATCH
    if str(provider_id or "").strip().lower() == VOSK_PROVIDER_ID:
        return vosk_session_mode(normalized)
    return VoiceSessionMode.BATCH


def provider_settings_value(
    provider_id: str,
    mode: VoiceSessionMode | str,
) -> str:
    normalized_provider = str(provider_id or "").strip().lower()
    normalized_mode = _as_session_mode(mode)
    if normalized_mode is VoiceSessionMode.LIVE:
        return "streaming"
    if normalized_provider in {"yandex", "google"}:
        return "sdk"
    return "batch"


def provider_selection_settings_payload(
    provider_id: str,
    mode: VoiceSessionMode | str,
) -> dict[str, object]:
    normalized_provider = str(provider_id or "").strip().lower()
    return {
        "voice_recognition": {
            "recognizer_type": normalized_provider,
            normalized_provider: {
                "mode": provider_settings_value(
                    normalized_provider,
                    mode,
                )
            },
        }
    }


def vosk_session_mode(value: object) -> VoiceSessionMode:
    normalized = str(value or "").strip().lower()
    if normalized in {VOSK_LIVE_SETTING, VoiceSessionMode.LIVE.value}:
        return VoiceSessionMode.LIVE
    if normalized in {VOSK_BATCH_SETTING, VoiceSessionMode.BATCH.value}:
        return VoiceSessionMode.BATCH
    return VoiceSessionMode.LIVE


def vosk_settings_value(mode: VoiceSessionMode | str) -> str:
    return (
        VOSK_LIVE_SETTING
        if _as_session_mode(mode) is VoiceSessionMode.LIVE
        else VOSK_BATCH_SETTING
    )


def vosk_selection_settings_payload(
    mode: VoiceSessionMode | str,
) -> dict[str, object]:
    return {
        "voice_recognition": {
            "recognizer_type": VOSK_PROVIDER_ID,
            "vosk": {"mode": vosk_settings_value(mode)},
        }
    }


def _as_session_mode(value: VoiceSessionMode | str) -> VoiceSessionMode:
    if isinstance(value, VoiceSessionMode):
        return value
    normalized = str(value or "").strip().lower()
    if normalized == VOSK_LIVE_SETTING:
        return VoiceSessionMode.LIVE
    return VoiceSessionMode(normalized)


__all__ = [
    "VOSK_BATCH_CAPABILITY_ID",
    "VOSK_BATCH_SETTING",
    "VOSK_CAPABILITY_DESCRIPTORS",
    "VOSK_LIVE_CAPABILITY_ID",
    "VOSK_LIVE_SETTING",
    "VOSK_PROVIDER_ID",
    "VoiceQuickSelectionError",
    "VoiceQuickSelectionOption",
    "VoiceQuickSelectionState",
    "build_provider_quick_selection_state",
    "build_vosk_quick_selection_state",
    "provider_selection_settings_payload",
    "provider_session_mode",
    "provider_settings_value",
    "vosk_selection_settings_payload",
    "vosk_session_mode",
    "vosk_settings_value",
]

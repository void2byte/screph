"""Owner constraints for settings whose controls persist dependent values."""

from settings_core.stores import get_nested
from .agent_settings import AgentSettingError

MODE = "cv.autotune.mode"
ENABLED = "cv.autotune.llm.enabled"
GLOBAL = "cv.autotune.llm.use_global_generation_params"
GENERATION = ("cv.autotune.llm.temperature", "cv.autotune.llm.max_tokens")


def validate_autotune_coherence(service, patch):
    keys = (MODE, ENABLED, GLOBAL, *GENERATION)
    affected = {
        key
        for key in keys
        if any(key == parent or key.startswith(parent + ".") for parent in patch)
    }
    if not affected:
        return

    def effective(key):
        spec = service.registry.get(key)
        if spec is None:
            return None
        if key in patch:
            return patch[key]
        for parent, value in patch.items():
            if key.startswith(parent + "."):
                missing = object()
                child = get_nested(value, key[len(parent) + 1 :], missing)
                return spec.default_value() if child is missing else child
        return service.read(key)["value"]

    if affected & {MODE, ENABLED} and all(
        service.registry.get(key) is not None for key in (MODE, ENABLED)
    ):
        if effective(ENABLED) != (effective(MODE) != "heuristic"):
            raise AgentSettingError("dependent_settings_required")
    if affected & {GLOBAL, *GENERATION} and all(
        service.registry.get(key) is not None for key in (GLOBAL, *GENERATION)
    ):
        if not effective(GLOBAL) and any(
            effective(key) is not None for key in GENERATION
        ):
            raise AgentSettingError("dependent_settings_required")


def coherence_metadata(key, registry):
    """Explain joint mutation requirements without reading any stored values."""
    rules = []
    for name, related, expression in (
        (
            "autotune_mode_enabled",
            (MODE, ENABLED),
            "cv.autotune.llm.enabled == (cv.autotune.mode != 'heuristic')",
        ),
        (
            "autotune_generation_enabled",
            (GLOBAL, *GENERATION),
            "use_global_generation_params == false implies temperature == null and max_tokens == null",
        ),
    ):
        if any(key == item or item.startswith(key + ".") for item in related) and all(
            registry.get(item) is not None for item in related
        ):
            rules.append(
                {
                    "id": name,
                    "related_settings": list(related),
                    "expression": expression,
                    "requires_coherent_joint_patch": True,
                }
            )
    return (
        {
            "constraints": rules,
            "related_settings": sorted(
                {item for rule in rules for item in rule["related_settings"]}
            ),
        }
        if rules
        else {}
    )


IMMUTABLE_SETTINGS = {
    # What code and which interface changes the program starts with is trust that only the
    # person gives. An agent could otherwise connect its own folder as a trusted plugin.
    "application_plugins.connections": "permission_preference_requires_user_ui",
    "application_plugins.view_adjustments": "permission_preference_requires_user_ui",
    # Seeing a launch configuration or a model endpoint grants no right to redirect it.
    "codex_agent.opencodex.base_url": "permission_preference_requires_user_ui",
    "ros_integration.python_executable": "permission_preference_requires_user_ui",
    "ros_integration.screph_executable": "permission_preference_requires_user_ui",
    "ros_integration.screph_arguments": "permission_preference_requires_user_ui",
    "ros_integration.project_path": "permission_preference_requires_user_ui",
    "ros_integration.node_input": "permission_preference_requires_user_ui",
    "capture.scope.window_hint": "window_choice_requires_capture_owner",
    # Who may reach this computer over the network is the user's decision.
    "cv.ocr.server.bind_address": "network_exposure_requires_user",
    "cv.ocr.server.port": "network_exposure_requires_user",
    "cv.ocr.server.allowed_clients": "network_exposure_requires_user",
    "cv.ocr.server.projects": "network_exposure_requires_user",
    "cv.ocr.server.autostart": "network_exposure_requires_user",
    "voice_recognition.google.use_backend": "native_google_owner_disables_backend",
    "voice_recognition.yandex.use_backend": "native_yandex_owner_disables_backend",
    "voice_recognition.vosk.punctuation_enabled": "signed_punctuation_adapter_required",
    "voice_recognition.vosk.punctuation_model_path": "signed_punctuation_adapter_required",
    "voice_recognition.streaming.interim_results": "google_owner_has_no_interim_control",
}


def mutation_metadata(key, registry):
    # The registry accepts a key with spaces around it, so compare the registered spelling.
    spec = registry.get(key)
    key = key if spec is None else spec.key
    if key == "codex_agent.permission_mode":
        return {
            "editable": False,
            "editability_reason": "permission_preference_requires_user_ui",
        }
    reason = IMMUTABLE_SETTINGS.get(key)
    if reason:
        return {"editable": False, "editability_reason": reason}
    protected = [
        item
        for item in IMMUTABLE_SETTINGS
        if item.startswith(key + ".") and registry.get(item) is not None
    ]
    if protected:
        return {
            "editable": False,
            "editability_reason": "contains_owner_controlled_preference",
            "owner_controlled_settings": protected,
        }
    return {"editable": True}


def validate_owner_controlled_settings(service, patch):
    if any(
        not mutation_metadata(key, service.registry)["editable"]
        for key in patch
        if key != "codex_agent.permission_mode"
    ):
        raise AgentSettingError("owner_controlled_preference")

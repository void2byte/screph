"""Import connection configuration into disposable settings, never secrets."""

import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from .reports import write_document

PROFILE_FIELDS = {"id", "label", "kind", "model", "api_base", "timeout_seconds", "retry_count", "enabled"}
VOICE_FIELDS = {"mode", "model", "language", "language_code", "sample_rate", "sample_rate_hertz",
                "max_duration", "realtime_model", "realtime_delay", "realtime_languages",
                "realtime_final_review", "realtime_final_model", "model_path",
                "audio_format", "auth_method", "google_credentials_path", "use_separate_key",
                "custom_llm_provider", "api_base", "api_version", "folder_id"}

def default_model_config_root():
    from utils.app_paths import get_runtime_data_dir
    return Path(os.environ.get("SCREPH_TEST_MODEL_SOURCE") or get_runtime_data_dir()).resolve()


def _load(path):
    if not path.exists():
        return {}
    if path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("Model configuration is too large")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Model configuration must be an object")
    return value


def prepare_model_access(source_root, config_root):
    source_root, config_root = Path(source_root).resolve(), Path(config_root).resolve()
    if source_root == config_root or source_root.is_relative_to(config_root):
        raise ValueError("Test settings must be separate from the model account source")
    source = _load(source_root / "settings_modules/settings.json")
    target_path = config_root / "settings_modules/settings.json"
    target = _load(target_path)
    llm = source.get("llm") or {}
    profiles = {}
    for identity, raw in (llm.get("profiles") or {}).items():
        profile = {key: value for key, value in raw.items() if key in PROFILE_FIELDS}
        endpoint = str(profile.get("api_base") or "")
        if endpoint and (urlsplit(endpoint).username is not None or urlsplit(endpoint).query):
            raise ValueError("Store provider authentication in secure storage, not in an endpoint URL")
        profiles[identity] = profile
    roles = {role: {key: value for key, value in raw.items() if key in {"profile_id", "model_id"}}
             for role, raw in (llm.get("roles") or {}).items()
             if role in {"agent", "test", "cv", "codegen", "semantic_selection", "model_training"}}
    from settings_core.stores import deep_merge
    target["llm"] = target.get("llm") or {}
    deep_merge(target["llm"], {"profiles": profiles, "roles": roles})
    # Native coding has a separate provider route. Preserve it alongside the
    # role selections; importing only the LLM role would silently select
    # ChatGPT instead of the user's OpenCodex connection.
    codex_preferences = source.get("codex_agent") or {}
    native = {key: codex_preferences[key] for key in ("source",) if key in codex_preferences}
    proxy = codex_preferences.get("opencodex") or {}
    if proxy:
        from runtime.agent_hosts.opencodex.settings import normalize_url
        native["opencodex"] = {key: proxy[key] for key in ("mode", "base_url") if key in proxy}
        if "base_url" in native["opencodex"]:
            native["opencodex"]["base_url"] = normalize_url(native["opencodex"]["base_url"])
    deep_merge(target.setdefault("codex_agent", {}), native)
    if "model" in (source.get("codex_cli") or {}):
        target.setdefault("codex_cli", {})["model"] = source["codex_cli"]["model"]
    if "agent_backend" in (source.get("codegen") or {}):
        target.setdefault("codegen", {})["agent_backend"] = source["codegen"]["agent_backend"]
    voice = source.get("voice_recognition") or {}
    selected = voice.get("recognizer_type")
    voice_target = {"recognizer_type": selected} if selected else {}
    for provider in ("vosk", "openai", "google", "yandex", "chatgpt"):
        values = {key: value for key, value in (voice.get(provider) or {}).items() if key in VOICE_FIELDS}
        endpoint = str(values.get("api_base") or "")
        if endpoint and (urlsplit(endpoint).username is not None or urlsplit(endpoint).query):
            raise ValueError("Store speech authentication in secure storage, not in an endpoint URL")
        if provider == "vosk" and values.get("model_path"):
            candidate = Path(os.path.expandvars(values["model_path"])).expanduser()
            if not candidate.is_absolute():
                parts = list(candidate.parts)
                for prefix in ("ScrephData", "model"):
                    if parts and parts[0] == prefix:
                        parts.pop(0)
                candidate = source_root / "model" / Path(*parts)
            values["model_path"] = str(candidate.resolve())
        voice_target[provider] = values
    target["voice_recognition"] = target.get("voice_recognition") or {}
    deep_merge(target["voice_recognition"], voice_target)
    # Resolve the source installation to an explicit executable. The child keeps
    # its own mutable dependency policy and does not copy runtime packages.
    runtime = ((source.get("runtime_dependencies") or {}).get("components") or {}).get("codex.runtime")
    if isinstance(runtime, dict):
        runtime = {key: value for key, value in runtime.items()
                   if key in {"enabled", "selected_source", "custom_path"}}
        if runtime.get("selected_source") == "local":
            from runtime.dependencies.codex import managed_executable
            runtime.update(selected_source="custom", custom_path=str(managed_executable(source_root / "deps/codex")))
        components = target.setdefault("runtime_dependencies", {}).setdefault("components", {})
        components.setdefault("codex.runtime", {})
        deep_merge(components["codex.runtime"], runtime)
    write_document(target_path, target)
    return {"source_exists": bool(source), "profiles": len(profiles),
            "models_preserved": True,
            "secret_access": "system-keyring", "chatgpt_home": str(source_root / "llm/chatgpt/codex")}


def initialize_model_access():
    """Run inside the child after config-root selection, before UI composition."""
    from settings_modules.settings_manager import SettingsManager
    from utils.app_paths import get_runtime_data_dir
    source = os.environ.get("SCREPH_TEST_MODEL_SOURCE", "")
    if not source:
        return
    settings = SettingsManager.instance()
    settings.flush_pending_save()
    prepare_model_access(source, get_runtime_data_dir())
    settings.reload_if_changed()

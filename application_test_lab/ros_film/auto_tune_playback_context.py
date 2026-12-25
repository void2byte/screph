"""Verified recording settings scoped to the CV auto-tune owner, never persisted."""
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path

from llm.core.contracts import LLMProfile
from vision.auto_tune.config import AutoTuneConfig, _settings_values
from .auto_tune_runtime import FORMAT, MAX_JSON, canonical, digest, read_bounded, safe_profile

CONTEXT_FORMAT = "screph.ros-film.cv-playback-context.v1"
_ABSENT = object()


def _recording(directory, manifest_sha256, *, recover=False):
    raw = read_bounded(Path(directory) / ("response.json" if recover else "recording.json"), MAX_JSON)
    if not manifest_sha256 or sha256(raw).hexdigest() != manifest_sha256:
        raise ValueError("Playback context requires the pinned original CV recording")
    document = json.loads(raw)
    if document.get("format") != FORMAT:
        raise ValueError("Unsupported CV recording")
    return document


def _origin_contract(document):
    return {"binding_sha256": digest(document["binding"]),
            "request_sha256": digest(document["request"]),
            "response_text_sha256": sha256(document["origin"]["response_text"].encode("utf-8")).hexdigest()}


def _validate(context, document):
    if context.get("format") != CONTEXT_FORMAT or context["origin"] != _origin_contract(document):
        raise ValueError("Playback context does not belong to this recorded request and response")
    owner = AutoTuneConfig.from_dict(context["owner_config"])
    if owner.to_dict() != context["owner_config"] or digest(owner.to_dict()) != document["binding"]["owner_config_sha256"]:
        raise ValueError("Playback owner configuration differs from the captured configuration")
    effective = deepcopy(owner)
    effective.analyze_colors = False
    effective.llm.retry_count = 0
    if effective.to_dict() != document["binding"]["effective_config"]:
        raise ValueError("Playback effective CV configuration differs from the captured request")
    profile = LLMProfile(**context["profile"])
    if profile.kind != "chatgpt" or profile.api_base is not None:
        raise ValueError("Playback profile must be credential-free ChatGPT metadata")
    if safe_profile(profile, context["model"]) != document["binding"]["route"]:
        raise ValueError("Playback profile metadata differs from its captured fingerprint")
    system = context["combined_system_prompt"]
    extra = str(owner.llm.custom_prompt or "").strip()
    merged = f"{system}\n\nAdditional instructions:\n{extra}" if extra else system
    if merged != document["request"]["system_prompt"]:
        raise ValueError("Playback system instructions differ from the captured request")
    return owner, profile


def write_playback_context(directory, *, manifest_sha256, owner_config, profile, model, recover=False):
    """Add a verified sidecar; the original response and recording are read-only."""
    directory = Path(directory)
    document = _recording(directory, manifest_sha256, recover=recover)
    system = document["request"]["system_prompt"]
    extra = str(owner_config.llm.custom_prompt or "").strip()
    if extra:
        suffix = "\n\nAdditional instructions:\n" + extra
        if not system.endswith(suffix):
            raise ValueError("Captured system instructions do not contain the reviewed config suffix")
        system = system[:-len(suffix)]
    context = {"format": CONTEXT_FORMAT, "origin": _origin_contract(document),
        "owner_config": owner_config.to_dict(), "profile": asdict(profile),
        "model": model, "combined_system_prompt": system}
    _validate(context, document)
    raw = canonical(context)
    if len(raw) > MAX_JSON:
        raise ValueError("Playback context exceeds its size limit")
    path = directory / "playback_context.json"
    with path.open("xb") as stream:
        stream.write(raw)
    return {"file": path.name, "sha256": sha256(raw).hexdigest(), "bytes": len(raw)}


class PlaybackSettings:
    """Owner-local writes; unrelated settings are read through the original host."""
    def __init__(self, base, values):
        self.base, self.values = base, deepcopy(values)

    def get_setting(self, key, default=None, **kwargs):
        if key in self.values:
            return deepcopy(self.values[key])
        return self.base.get_setting(key, default, **kwargs)

    def set_setting(self, key, value, **kwargs):
        if not (key.startswith("cv.") or key.startswith("llm.roles.cv.") or key == "llm.profiles"):
            raise ValueError("CV playback cannot write another owner's settings")
        self.values[key] = deepcopy(value)
        return True


class CVPlaybackContextScope:
    def __init__(self, panel, directory, *, manifest_sha256, context_sha256, recover=False):
        self.panel = panel
        document = _recording(directory, manifest_sha256, recover=recover)
        raw = read_bounded(Path(directory) / "playback_context.json", MAX_JSON)
        if not context_sha256 or sha256(raw).hexdigest() != context_sha256:
            raise ValueError("Playback context integrity mismatch")
        context = json.loads(raw)
        self.config, self.profile = _validate(context, document)
        values = dict(_settings_values(self.config))
        values.update({"llm.profiles": {self.profile.id: asdict(self.profile)},
            "llm.roles.cv.profile_id": self.profile.id, "llm.roles.cv.model_id": context["model"],
            "cv.prompts.combined": context["combined_system_prompt"]})
        self.values = values
        self.installed = False

    def install(self):
        from screen_selector.cv.auto_tune.ui import _settings_manager_for_panel
        if self.installed:
            raise ValueError("Playback context is already installed")
        if not self.cleanup_ready():
            raise ValueError("Playback context requires an idle CV owner")
        self.previous = getattr(self.panel, "auto_tune_settings_manager", _ABSENT)
        self.old_cache = {name: getattr(self.panel, name, _ABSENT) for name in
            ("_auto_tuner", "_auto_tune_config_signature", "_auto_tune_model_catalog_signature",
             "_auto_tune_model_catalog_checked_at", "_auto_tune_model_catalog_rows")}
        self.settings = PlaybackSettings(_settings_manager_for_panel(self.panel), self.values)
        self.panel.auto_tune_settings_manager = self.settings
        self.installed = True
        return self

    def cleanup_ready(self):
        from screen_selector.cv.auto_tune.llm_dialog import LLMProgressDialog
        if self.panel.context_ports.jobs.is_running:
            return False
        background = getattr(self.panel, "background_auto_tune", None)
        if background is not None and background.is_running:
            return False
        dispatcher = getattr(self.panel, "_auto_tune_request_dispatcher", None)
        if dispatcher and (dispatcher.active_count or dispatcher.queued_count):
            return False
        provider = getattr(getattr(self.panel, "_auto_tuner", None), "_bound_provider", None)
        if getattr(provider, "busy", False) or getattr(getattr(provider, "runtime", None), "in_flight", False):
            return False
        for dialog in self.panel.findChildren(LLMProgressDialog):
            thread = getattr(dialog, "_thread", None)
            if thread is not None and thread.isRunning():
                return False
        return True

    def close(self):
        if not self.installed:
            return
        if not self.cleanup_ready():
            raise RuntimeError("Drain CV work before restoring the playback settings context")
        for name, value in {"auto_tune_settings_manager": self.previous, **self.old_cache}.items():
            if value is _ABSENT:
                if hasattr(self.panel, name):
                    delattr(self.panel, name)
            else:
                setattr(self.panel, name, value)
        self.installed = False

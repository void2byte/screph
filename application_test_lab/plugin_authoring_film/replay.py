"""Exact native Code recording and guarded offline file application for this film.

This is an explicit Lab input, not a model backend. Reading/applying a recording
cannot create a worker or fall back to a model. The connected plugin and CV still
execute afresh through their ordinary owners.
"""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from uuid import uuid4

FORMAT = "screph.plugin-authoring-film.recording.v2"
MAX_BYTES = 32 * 1024 * 1024
MAX_FILE_BYTES = 4 * 1024 * 1024


def _hash(raw):
    return sha256(raw).hexdigest()


def _safe_path(root, relative):
    if not isinstance(relative, str):
        raise ValueError("Unsafe recorded file path")
    parts = PurePosixPath(relative)
    if (not relative or "\\" in relative or ":" in relative
            or parts.is_absolute() or any(p in {"", ".", ".."} for p in relative.split("/"))):
        raise ValueError("Unsafe recorded file path")
    root = Path(root).resolve(strict=True)
    path = root
    for part in parts.parts:
        path /= part
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ValueError("Recorded path crosses a filesystem link")
    if not path.resolve().is_relative_to(root):
        raise ValueError("Recorded path escapes its workspace")
    return path


def _allowed(relative):
    path = PurePosixPath(relative)
    return relative == "AUTHORING_REPORT.md" or (
        len(path.parts) >= 2 and path.parts[0] == "plugin_src" and path.suffix == ".py")


def _bounded(path):
    if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("Recording requires bounded regular files")
    raw = path.read_bytes()
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("Recorded file exceeds bound")
    return raw


def workspace_snapshot(root):
    """Freeze sources and hash protected scaffold/CDK; do not follow links."""
    from application_plugins.manifest import checked_root
    root = checked_root(root)
    sources, protected = {}, {}
    paths = [root / name for name in ("screph-plugin.json", "AGENTS.md", "UI_TASK.md", "README.md",
                                    "authoring.json", "CDK_GUIDE.md")]
    paths += list((root / "cdk").rglob("*")) + list((root / "plugin_src").rglob("*"))
    if (root / "AUTHORING_REPORT.md").exists():
        paths.append(root / "AUTHORING_REPORT.md")
    for path in sorted(paths):
        relative = path.relative_to(root).as_posix()
        _safe_path(root, relative)
        if "__pycache__" in path.relative_to(root).parts or path.is_dir():
            continue
        raw = _bounded(path)
        if relative.startswith("plugin_src/") and not _allowed(relative):
            raise ValueError("Only Python source is supported in recorded plugin_src")
        if _allowed(relative):
            text = raw.decode("utf-8")
            if "\x00" in text:
                raise ValueError("Recorded sources must be UTF-8 text without NUL")
            sources[relative] = {"text": text, "sha256": _hash(raw)}
        else:
            protected[relative] = _hash(raw)
    if "screph-plugin.json" not in protected or "plugin_src/plugin.py" not in sources:
        raise ValueError("Recording requires the genuine prepared plugin scaffold")
    return {"sources": sources, "protected": protected}


class NativeCapture:
    """One explicit recorder, attached before the real composer is submitted."""
    def __init__(self, root, *, locale, output=None, version=None):
        from application_plugins.manifest import checked_root
        self.root = checked_root(root)
        if locale not in {"ru-RU", "en-US", "zh-CN"}:
            raise ValueError("Unsupported native authoring locale")
        self.locale = locale
        metadata = json.loads(_bounded(self.root / "authoring.json"))
        if metadata != {"format": "screph.plugin-authoring.v1", "locale": locale}:
            raise ValueError("Native request locale differs from the actual prepared workspace")
        self.before = workspace_snapshot(self.root)
        self.native = None
        if (output is None) != (version is None) or (version is not None and version not in {"v1", "v2"}):
            raise ValueError("Native input persistence requires an output and authoring phase")
        self.input_path = Path(output) / (version + "-native-input.json") if output is not None else None

    def __call__(self, envelope):
        if self.native is not None:
            raise ValueError("A native authoring recording may contain only one request")
        if envelope.get("provider_source") != "chatgpt" or envelope.get("has_native_history") is not False:
            raise ValueError("Native film capture requires a fresh ChatGPT conversation")
        raw = json.dumps(envelope, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
        if len(raw) > MAX_BYTES:
            raise ValueError("Native input exceeds recording bound")
        if self.input_path is not None:
            self.input_path.parent.mkdir(parents=True, exist_ok=True)
            with self.input_path.open("xb") as stream:
                stream.write(raw)
            if self.input_path.read_bytes() != raw:
                raise ValueError("Native input recording read-back failed before dispatch")
        self.native = json.loads(raw)

    def publish(self, output, *, version, payload, saved_model, saved_profile_id):
        if self.native is None:
            raise ValueError("The actual native request was not captured")
        # Preserve the exact completed result before filesystem/postcondition
        # validation. A later recording error must not lose a paid native turn.
        output = Path(output)
        output.mkdir(parents=True, exist_ok=True)
        recorded_at = datetime.now(timezone.utc).isoformat()
        terminal = {"format": "screph.plugin-authoring-film.native-result.v1",
                    "version": version, "authoring_locale": self.locale,
                    "recorded_at": recorded_at, "plugin_path": str(self.root),
                    "saved_model": saved_model, "saved_profile_id": saved_profile_id,
                    "native_input": self.native, "result": payload, "before": self.before}
        terminal_raw = json.dumps(terminal, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
        if len(terminal_raw) > MAX_BYTES:
            raise ValueError("Native result exceeds recording bound")
        terminal_path = output / (version + "-native-result.json")
        with terminal_path.open("xb") as stream:
            stream.write(terminal_raw)
        if terminal_path.read_bytes() != terminal_raw:
            raise ValueError("Native result read-back failed")
        from application_plugins.manifest import read_manifest
        manifest = read_manifest(self.root)
        recording = {"format": FORMAT, "version": version, "authoring_locale": self.locale,
            "recorded_at": recorded_at,
            "identity": {"plugin_path": str(self.root), "plugin_id": manifest.id,
                         "manifest_sha256": manifest.sha256},
            "saved_model": saved_model, "saved_profile_id": saved_profile_id,
            "native_input": self.native, "result": payload,
            "before": self.before, "after": workspace_snapshot(self.root)}
        _validate(recording)
        target = output / (version + "-authoring-recording.json")
        raw = json.dumps(recording, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
        if len(raw) > MAX_BYTES:
            raise ValueError("Native authoring recording exceeds bound")
        with target.open("xb") as stream:
            stream.write(raw)
        if target.read_bytes() != raw:
            raise ValueError("Recording read-back failed")
        return {"path": str(target.resolve()), "sha256": _hash(raw), "model_requests": 1,
                "plugin_id": manifest.id, "plugin_path": str(self.root)}


def _validate(data):
    if not isinstance(data, dict) or data.get("format") != FORMAT or data.get("version") not in {"v1", "v2"}:
        raise ValueError("Unsupported native authoring recording")
    if data.get("authoring_locale") not in {"ru-RU", "en-US", "zh-CN"}:
        raise ValueError("Native recording requires its original authoring locale")
    identity, native, result = data["identity"], data["native_input"], data["result"]
    from .artifact_language import require_text_language
    require_text_language(native.get("composer_prompt", ""), data["authoring_locale"], "native composer")
    require_text_language(result.get("text", ""), data["authoring_locale"], "native response")
    if (not Path(identity["plugin_path"]).is_absolute() or not identity["plugin_id"]
            or len(identity["manifest_sha256"]) != 64 or not data.get("recorded_at")):
        raise ValueError("Recorded plugin identity is incomplete")
    if (set(native) != {"prompt", "system_instructions", "native_inputs", "model", "provider_source",
                        "request_id", "has_native_history", "composer_prompt"}
            or native["model"] != data["saved_model"] or native["provider_source"] != "chatgpt"
            or native["has_native_history"] is not False
            or not all(isinstance(native[k], str) and native[k] for k in
                       ("prompt", "system_instructions", "request_id", "composer_prompt"))):
        raise ValueError("Recording requires exact fresh native ChatGPT inputs")
    recovery, metrics = result.get("recovery", {}), result.get("llm_metrics", {})
    usage = metrics.get("usage", {})
    if (not result.get("text") or result.get("runtime_backend") != "codex"
            or result.get("request_id") != native["request_id"]
            or metrics.get("model") != data["saved_model"]
            or not recovery.get("native_thread_id") or not recovery.get("native_turn_id")
            or not usage.get("usage_complete") or int(usage.get("total_tokens") or 0) <= 0
            or result.get("pending_action_requests")):
        raise ValueError("Recording lacks a complete successful native Code result")
    if any(item.get("tool_name") == "screph_command" for item in result.get("timeline", [])):
        raise ValueError("Shell mutations cannot be replayed from a file journal")
    before, after = data["before"], data["after"]
    if (before["protected"] != after["protected"]
            or before["protected"].get("screph-plugin.json") != identity["manifest_sha256"]):
        raise ValueError("Native turn changed the protected plugin scaffold")
    for snapshot in (before, after):
        if len(snapshot["sources"]) > 64:
            raise ValueError("Too many recorded source files")
        for relative, item in snapshot["sources"].items():
            # Validate lexical paths even before binding a live workspace.
            path = PurePosixPath(relative)
            if (not _allowed(relative) or "\\" in relative or ":" in relative
                    or path.is_absolute() or any(p in {"", ".", ".."} for p in relative.split("/"))):
                raise ValueError("Invalid recorded source path")
            raw = item["text"].encode("utf-8")
            if len(raw) > MAX_FILE_BYTES or b"\0" in raw or _hash(raw) != item["sha256"]:
                raise ValueError("Recorded source integrity mismatch")
    if set(before["sources"]) - set(after["sources"]):
        raise ValueError("Recorded source deletion is unsupported")
    expected = {p for p, item in after["sources"].items() if before["sources"].get(p) != item}
    observed = set()
    for item in result.get("workspace_changes", []):
        path = Path(item["path"])
        if not path.is_absolute():
            raise ValueError("Native change lacks an absolute workspace path")
        try:
            relative = path.relative_to(Path(identity["plugin_path"])).as_posix()
        except ValueError as error:
            raise ValueError("Native change escaped the recorded plugin") from error
        if relative in observed or relative not in expected or item.get("change_status") != "applied":
            raise ValueError("Native journal differs from the recorded source changes")
        old, new = before["sources"].get(relative), after["sources"][relative]
        if (item.get("before_exists") is not (old is not None) or item.get("after_exists") is not True
                or item.get("before_text") != (old["text"] if old else "")
                or item.get("after_text") != new["text"]):
            raise ValueError("Native journal before/after bytes differ from source snapshots")
        observed.add(relative)
    if not expected or expected != observed:
        raise ValueError("Native journal does not explain every source mutation")
    return data


def load_recording(path, expected_sha256):
    path = Path(path)
    if not path.is_absolute() or len(expected_sha256) != 64 or path.is_symlink():
        raise ValueError("Select the exact authoring recording and SHA-256")
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("Authoring recording unavailable or exceeds bound")
    raw = path.read_bytes()
    if len(raw) > MAX_BYTES or _hash(raw) != expected_sha256:
        raise ValueError("Authoring recording SHA-256 mismatch")
    return _validate(json.loads(raw))


def selected_recording(parameters):
    path, digest = str(parameters.get("agent_recording", "")), str(parameters.get("agent_recording_sha256", ""))
    if bool(path) != bool(digest):
        raise ValueError("Replay requires both an authoring recording and its SHA-256")
    recording = load_recording(path, digest) if path else None
    if recording is not None and recording["authoring_locale"] != parameters.get("narration_locale", "ru-RU"):
        raise ValueError("The film requires a native Agent recording in its own language")
    return recording


def verify_workspace(recording, root, *, stage="before"):
    """Guard used by replay and the closed-process coordinator before archiving."""
    _validate(recording)
    from application_plugins.manifest import read_manifest
    manifest = read_manifest(root)
    root = manifest.root
    if str(root) != recording["identity"]["plugin_path"]:
        raise ValueError("Replay requires the exact recorded personal plugin path")
    if manifest.id != recording["identity"]["plugin_id"]:
        raise ValueError("Replay cannot substitute the recorded plugin identity")
    if json.loads(_bounded(root / "authoring.json")).get("locale") != recording["authoring_locale"]:
        raise ValueError("Replay cannot substitute the original authoring language")
    if stage not in {"before", "after"} or workspace_snapshot(root) != recording[stage]:
        raise ValueError("Personal workspace differs from the recorded " + stage + " snapshot")
    return True


def apply_recording(recording, root, *, dirty_buffer_guards=(), should_stop=None):
    """Use current guarded Code file tools and journal; no native result injection."""
    from ide_interaction.codegen.agent_core.workspace_tools import WorkspaceToolService
    from ide_interaction.codegen.agent_core.workspace_recovery import WorkspaceChangeJournal
    verify_workspace(recording, root)
    request_id = "recorded-" + uuid4().hex
    tools = WorkspaceToolService(workspace_root=Path(root), dirty_buffer_guards=dirty_buffer_guards,
                                 should_stop=should_stop)
    journal = WorkspaceChangeJournal(Path(root), request_id=request_id)
    try:
        for relative, new in sorted(recording["after"]["sources"].items()):
            old = recording["before"]["sources"].get(relative)
            if old == new:
                continue
            _safe_path(root, relative)
            command = ({"command": "create", "file_text": new["text"]} if old is None else
                       {"command": "str_replace", "old_str": old["text"], "new_str": new["text"]})
            # Replacing an empty existing file is an insertion, preserving the
            # public file tool's exact-one-match contract.
            if old is not None and not old["text"]:
                command = {"command": "insert", "insert_line": 0, "new_str": new["text"]}
            result = tools.execute({"tool": "file", "path": relative, **command})
            journal.record_observation(tool_name="screph_file", observation=SimpleNamespace(**result.data))
            if result.is_error:
                raise ValueError("Recorded Code apply failed: " + result.text)
        verify_workspace(recording, root, stage="after")
    except Exception as error:
        rollback = journal.rollback()
        raise ValueError(f"Recorded Code apply failed; rollback={rollback.as_payload()}: {error}") from error
    return {"request_id": request_id, "workspace_changes": journal.applied_payload(),
            "mode": "recorded", "model_requests": 0, "native_dispatch": False,
            "recorded_native_thread_id": recording["result"]["recovery"]["native_thread_id"],
            "recorded_native_turn_id": recording["result"]["recovery"]["native_turn_id"]}

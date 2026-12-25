"""
Module for managing application settings (new version).
Full migration to dot notation for keys, added compatibility with expected_type,
is_dirty()/save_settings() methods, a singleton and an explicit reset of obsolete structures.
"""

import os
import logging
import copy
import locale
import threading
from contextlib import contextmanager
from typing import Dict, Any, Optional, Type

from settings_core import (
    FallbackPolicy, JsonSettingsStore, SettingsService, SettingsValidationError,
)
from settings_core.access_boundary import CommitOutcome
from settings_core.service import UNSET as SETTINGS_SERVICE_UNSET
from settings_core.stores import MISSING, deep_merge, get_nested, set_nested
from settings_modules.settings_fallback_notifier import (
    report_settings_default_fallback,
    report_settings_persistence_failure,
)
from settings_modules.settings_registry import (
    build_settings_registry,
    provider_defaults,
)
from utils.app_paths import get_runtime_file
from utils.runtime_detection import is_packaged_runtime
from settings_modules.change_history import (
    CentralSettingsHistoryStore, current_settings_change, settings_change,
)
from settings_modules.settings_history_contracts import (
    SettingsHistoryError, restored_settings_change,
)
from settings_modules.settings_patch import (
    SettingsPatchConflictError, merge_settings_revisions, prepare_settings_patch,
    prepare_settings_write, validate_settings_changes,
    clone_settings_value, settings_values_equal,
)

# Set up the logger
logger = logging.getLogger(__name__)

# Path to the settings file
DEFAULT_SETTINGS_PATH = os.fspath(get_runtime_file("settings_modules", "settings.json"))

# Default settings (updated)
DEFAULT_SETTINGS: Dict[str, Any] = {
    "vision": {
        "images_dir": os.fspath(get_runtime_file("vision", "images")),
        "confidence_threshold": 0.7,
    },
    "logging": {
        "crash_reports": {
            "enabled": True,
            "native_enabled": True,
            "all_threads": True,
            "session_log_enabled": True,
            "keep_reports": 10,
            "offer_send_on_startup": True,
            "last_prompted_session_id": "",
        }
    },
}


_NO_DEFAULT = object()


def _same_owner(left: tuple, right: tuple) -> bool:
    return left[0] is right[0] and left[1] == right[1]


def _keys_overlap(left: str, right: str) -> bool:
    return left == right or left.startswith(right + ".") or right.startswith(left + ".")


def _same_value(left: Any, right: Any) -> bool:
    if left is MISSING or right is MISSING:
        return left is right
    return settings_values_equal(left, right)


def _put_nested(data: Dict[str, Any], key: str, value: Any) -> None:
    """Set a dotted key, or remove it when the value is ``MISSING``."""
    if value is not MISSING:
        set_nested(data, key, clone_settings_value(value))
        return
    parts = key.split(".")
    node = data
    for part in parts[:-1]:
        node = node.get(part) if isinstance(node, dict) else None
        if not isinstance(node, dict):
            return
    node.pop(parts[-1], None)


def _changed_setting_keys(registry, before: Any, after: Any, key: str = "") -> list:
    """Keys whose values differ, at the granularity of the revision merge.

    A registered setting is one value; unregistered sections are compared
    per entry, as ``merge_settings_revisions`` does.
    """
    if settings_values_equal(before, after):
        return []
    if ((not key or registry.get(key) is None) and isinstance(after, dict)
            and (before is MISSING or isinstance(before, dict))):
        before = {} if before is MISSING else before
        keys = []
        for part in sorted(set(before) | set(after), key=str):
            path = f"{key}.{part}" if key else str(part)
            keys.extend(_changed_setting_keys(
                registry, before.get(part, MISSING), after.get(part, MISSING), path,
            ))
        return keys
    return [key]


class SettingsManager:
    _instance: Optional["SettingsManager"] = None

    @staticmethod
    def instance() -> "SettingsManager":
        if SettingsManager._instance is None:
            SettingsManager._instance = SettingsManager()
        return SettingsManager._instance

    def __init__(self, settings_file: Optional[str] = None):
        if hasattr(self, "_initialized") and self._initialized:
            return
        self._initialized = True
        self.settings_path = settings_file or DEFAULT_SETTINGS_PATH
        self._is_default_settings_file = self.settings_path == DEFAULT_SETTINGS_PATH
        self.settings: Dict[str, Any] = {}
        self._last_saved_snapshot: Dict[str, Any] = {}
        self._save_timer: Optional[threading.Timer] = None
        self._save_lock = threading.RLock()
        self._pending_settings: Optional[Dict[str, Any]] = None
        self._save_generation = 0
        self._persisted_generation = 0
        self._settings_mtime: Optional[float] = None
        self._last_load_succeeded = False
        # ``one_commit`` of one thread; its values are published when it ends.
        self._commit_scope: Optional[Dict[str, Any]] = None
        # Active values that are not durable yet, with the operation that set
        # them: setting key -> ((attribution, thread), value). See
        # ``_record_unpublished``.
        self._unpublished: Dict[str, tuple] = {}
        self._settings_registry = build_settings_registry(
            default_log_to_file=is_packaged_runtime(module_globals=globals())
        )
        self._settings_service = SettingsService(
            self._settings_registry,
            CentralSettingsHistoryStore(JsonSettingsStore(self.settings_path), self),
            auto_load=False,
            strict_unknown_keys=False,
        )
        self.settings = self.load_settings()
        self._sync_settings_service()

    # ----------------------------
    # Helper methods
    # ----------------------------
    @staticmethod
    def _normalize_key(key: str) -> str:
        # Support both a/b/c and a.b.c, normalize to dot notation
        return key.replace("/", ".")

    @staticmethod
    def _get_nested(target: Dict[str, Any], path: str) -> tuple[bool, Any]:
        current: Any = target
        for part in path.split("."):
            if not isinstance(current, dict) or part not in current:
                return False, None
            current = current[part]
        return True, current

    @staticmethod
    def _set_nested(target: Dict[str, Any], path: str, value: Any) -> None:
        parts = path.split(".")
        current = target
        for part in parts[:-1]:
            if part not in current or not isinstance(current[part], dict):
                current[part] = {}
            current = current[part]
        current[parts[-1]] = value

    @staticmethod
    def _detect_os_language() -> str:
        candidates = []
        try:
            candidates.append(locale.getlocale()[0])
        except Exception:
            pass
        candidates.extend(
            os.environ.get(name)
            for name in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE")
        )

        for lang in candidates:
            lang_str = str(lang or "").strip().lower()
            if not lang_str or lang_str in {"c", "posix"}:
                continue
            if lang_str.startswith("ru"):
                return "ru_RU"
            if lang_str.startswith("zh"):
                return "zh_CN"
        return "en_US"

    def _get_settings_mtime(self) -> Optional[float]:
        try:
            if os.path.exists(self.settings_path):
                return os.path.getmtime(self.settings_path)
        except Exception:
            return None
        return None

    def _apply_runtime_defaults(
        self, settings: Dict[str, Any], is_new_file: bool
    ) -> None:
        try:
            lang_code = self._detect_os_language()
        except Exception:
            lang_code = "en_US"

        if is_new_file:
            settings["language"] = lang_code
        else:
            if "language" not in settings:
                settings["language"] = lang_code

    def _default_settings_template(self) -> Dict[str, Any]:
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        deep_merge(settings, provider_defaults(self._settings_registry))
        return settings

    def _sync_settings_service(self) -> None:
        self._settings_service._data = self.settings

    def _is_provider_key(self, key: str) -> bool:
        return self._settings_registry.get(key) is not None

    def _drop_unsupported_legacy_structures(self, settings: Dict[str, Any], notices) -> bool:
        """Drop legacy settings that are intentionally not imported on dev builds."""
        modified = False
        if "recognizers" in settings:
            del settings["recognizers"]
            modified = True
            notices.append(dict(
                key="settings.legacy.recognizers", message=(
                    "The legacy recognition settings block is no longer imported. "
                    "Default voice provider settings will be used."
                ),
                details="Legacy key removed: recognizers",
            ))
        if "secure" in settings:
            del settings["secure"]
            modified = True
            notices.append(dict(
                key="settings.legacy.secure",
                message=(
                    "The legacy secure.* block is no longer stored in the regular "
                    "settings file. Secrets must be saved again in secure storage."
                ),
                details="Legacy key removed: secure",
            ))
        vr = settings.get("voice_recognition")
        if isinstance(vr, dict) and vr.get("recognizer_type") == "google_web":
            vr["recognizer_type"] = "vosk"
            modified = True
            notices.append(dict(
                key="settings.legacy.voice_recognition.recognizer_type",
                message=(
                    "The legacy recognition type is no longer supported. "
                    "The default recognizer will be used."
                ),
                details="voice_recognition.recognizer_type: google_web -> vosk",
            ))
        cv_panel = settings.get("cv_panel")
        if isinstance(cv_panel, dict):
            for key, fallback in (
                ("apply_to_full_image", False),
                ("per_segment_color", False),
            ):
                if key in cv_panel and cv_panel.get(key) is None:
                    cv_panel[key] = fallback
                    modified = True
                    notices.append(dict(
                        key=f"settings.legacy.cv_panel.{key}",
                        message=(
                            "The legacy null value for this CV panel setting is no "
                            "longer supported. The default value will be used."
                        ),
                        details=f"cv_panel.{key}: None -> {fallback!r}",
                    ))
        return modified

    def _update_missing_settings(self, settings: Dict[str, Any], notices, *,
                                 report_missing: bool = True) -> bool:
        modified = False
        missing_keys: list[str] = []

        def update_dict(
            target: Dict[str, Any],
            source: Dict[str, Any],
            prefix: str = "",
        ):
            nonlocal modified
            for key, value in source.items():
                dotted_key = f"{prefix}.{key}" if prefix else key
                if key not in target:
                    target[key] = copy.deepcopy(value)
                    spec = self._settings_registry.get(dotted_key)
                    # A whole group is missing after an update that brought its settings.
                    specs = (spec,) if spec is not None else self._settings_registry.descendants(dotted_key)
                    if not specs or any(item.fallback_policy != FallbackPolicy.IGNORE_MISSING for item in specs):
                        missing_keys.append(dotted_key)
                    modified = True
                elif isinstance(value, dict) and isinstance(target.get(key), dict):
                    update_dict(target[key], value, dotted_key)

        if self._drop_unsupported_legacy_structures(settings, notices):
            modified = True
        update_dict(settings, self._default_settings_template())
        # A first run has no file to be incomplete: defaults are the baseline.
        if missing_keys and report_missing:
            shown_keys = missing_keys[:20]
            more_count = len(missing_keys) - len(shown_keys)
            details = "\n".join(shown_keys)
            if more_count > 0:
                details += f"\n... and {more_count} more"
            notices.append(dict(
                key="settings.missing_defaults",
                message=(
                    "The settings file was incomplete. "
                    "Missing values were restored from defaults."
                ),
                details=details,
            ))
        return modified

    def _report_default_fallback(
        self,
        *,
        key: str,
        message: str,
        details: str = "",
    ) -> None:
        report_settings_default_fallback(
            key=key,
            message=message,
            details=details,
        )

    def _report_load_failure(self, error):
        self._last_load_succeeded = False
        self._settings_service.mark_load_failed(error)
        self._report_default_fallback(
            key="settings.load",
            message=(
                "Failed to load the settings file. Last accepted values "
                "or ordinary defaults remain active."
            ),
            details=f"File: {self.settings_path}\nError: {error}",
        )

    # ----------------------------
    # Public API
    # ----------------------------
    def load_settings(self) -> Dict[str, Any]:
        with self._save_lock:
            prepared = None
            persisted_snapshot = None
            notices = []

            def prepare(persisted):
                nonlocal prepared, persisted_snapshot
                persisted_snapshot = copy.deepcopy(persisted)
                candidate = copy.deepcopy(persisted)
                is_new_file = not os.path.exists(self.settings_path)
                self._update_missing_settings(
                    candidate, notices, report_missing=not is_new_file,
                )
                self._apply_runtime_defaults(candidate, is_new_file=is_new_file)
                prepared = candidate
                return prepared

            try:
                with settings_change(actor="system", label="Settings bootstrap baseline"):
                    committed = self._settings_service.store.commit(
                        prepare, publish=self._persist,
                    )
            except Exception as exc:
                if prepared is None:
                    self._report_load_failure(exc)
                    if self._settings_service.has_accepted_load:
                        return self.settings
                    return self._default_settings_template()
                # Reading succeeded; failure to publish normalized defaults
                # does not make the accepted persisted preferences unavailable.
                # A load replaces the session state: nothing earlier is pending.
                self._unpublished = {}
                self.settings = prepared
                self._settings_service.accept_loaded(prepared)
                self._sync_settings_service()
                self._last_saved_snapshot = persisted_snapshot
                self._settings_mtime = self._get_settings_mtime()
                self._last_load_succeeded = True
                report_settings_persistence_failure(
                    key="settings.save",
                    message=(
                        "Failed to save settings. The loaded values remain active "
                        "for the current session."
                    ),
                    details=f"File: {self.settings_path}\nError: {exc}",
                )
                for notice in notices:
                    self._report_default_fallback(**notice)
                return self.settings
            self._unpublished = {}
            self._adopt_committed(committed)
            self._last_load_succeeded = True
            for notice in notices:
                self._report_default_fallback(**notice)
            return self.settings

    def _persist(self, settings: Dict[str, Any]) -> None:
        self._settings_service.store.save(settings)
        self._settings_mtime = self._get_settings_mtime()

    def _adopt_committed(self, settings: Dict[str, Any]) -> None:
        """Take a durable revision; values it left unpublished stay active."""
        active = clone_settings_value(settings)
        for key, (_owner, value) in self._unpublished.items():
            _put_nested(active, key, value)
        self.settings = active
        self._settings_service.accept_loaded(self.settings)
        self._sync_settings_service()
        self._last_saved_snapshot = clone_settings_value(settings)
        self._settings_mtime = self._get_settings_mtime()

    # ----------------------------
    # Ownership of unpublished values
    # ----------------------------
    @staticmethod
    def _write_owner() -> tuple:
        """The operation that writes now: its history attribution and thread."""
        return (current_settings_change(), threading.get_ident())

    def _record_unpublished(self, owner: tuple) -> None:
        """Attribute every active value that differs from the saved revision.

        Every durable path merges the whole session state. A value keeps the
        operation that set it until it is published, also when its own
        publication failed; a value changed since it was recorded belongs to
        ``owner``, the operation writing now. Values equal to the saved
        revision leave the record.
        """
        record = {}
        for key in _changed_setting_keys(
            self._settings_registry, self._last_saved_snapshot, self.settings,
        ):
            value = get_nested(self.settings, key, MISSING)
            entry = self._unpublished.get(key)
            if entry is not None and _same_value(entry[1], value):
                record[key] = entry
            else:
                record[key] = (
                    owner,
                    value if value is MISSING else clone_settings_value(value),
                )
        self._unpublished = record

    def _session_view(self, owner: tuple, *, taken=()) -> Dict[str, Any]:
        """Active settings without the unpublished values of other operations.

        ``taken`` keys are written by ``owner`` itself, whatever their record.
        """
        foreign = [
            key for key, (entry_owner, _value) in self._unpublished.items()
            if not _same_owner(entry_owner, owner)
            and not any(_keys_overlap(key, own) for own in taken)
        ]
        if not foreign:
            return self.settings
        view = clone_settings_value(self.settings)
        for key in foreign:
            _put_nested(view, key, get_nested(self._last_saved_snapshot, key, MISSING))
        return view

    def _publish_others(self, owner: tuple) -> None:
        """Publish other operations' pending values first, each under its own attribution.

        A group whose publication fails stays active and recorded: the write
        of ``owner`` leaves it out (``_session_view``) and a later publication
        retries it.
        """
        groups = []
        for key, (entry_owner, _value) in self._unpublished.items():
            if _same_owner(entry_owner, owner):
                continue
            for group_owner, keys in groups:
                if _same_owner(group_owner, entry_owner):
                    keys.append(key)
                    break
            else:
                groups.append((entry_owner, [key]))
        for group_owner, keys in groups:
            explicit = tuple(
                key for key in keys if self._unpublished[key][1] is not MISSING
            )
            try:
                with restored_settings_change(group_owner[0]):
                    committed = self._commit_settings(
                        self._session_view(group_owner), explicit_keys=explicit,
                    )
            except Exception as exc:
                logger.warning(
                    "Settings of another operation stay unpublished and will be retried: %s: %s",
                    ", ".join(keys), exc,
                )
                continue
            for key in keys:
                self._unpublished.pop(key, None)
            self._adopt_committed(committed)

    def _publish_session(self, *, explicit_keys=()) -> None:
        """Durably publish the active values of the operation that writes now.

        Pending values of other operations are published before it under
        their own attribution or, when that fails, left out of its record.
        Raises when its own publication fails; its values then stay active
        and recorded as its own.
        """
        owner = self._write_owner()
        self._record_unpublished(owner)
        self._publish_others(owner)
        committed = self._commit_settings(
            self._session_view(owner), explicit_keys=explicit_keys,
        )
        self._drop_unpublished(owner)
        self._adopt_committed(committed)

    def _drop_unpublished(self, owner: tuple, taken=()) -> None:
        self._unpublished = {
            key: entry for key, entry in self._unpublished.items()
            if not _same_owner(entry[0], owner)
            and not any(_keys_overlap(key, own) for own in taken)
        }

    def _commit_settings(self, settings, *, explicit_keys=()):
        self._settings_service.ensure_writable()
        return self._settings_service.store.commit(
            lambda persisted: prepare_settings_write(
                self._settings_registry, self._last_saved_snapshot,
                settings, persisted, explicit_keys=explicit_keys,
            ),
            publish=self._persist,
        )

    @contextmanager
    def one_commit(self):
        """Publish every ``set_setting`` of one user action as a single commit.

        Inside the scope a value is validated and becomes active for readers
        at once, exactly as with a plain ``set_setting``. The durable part of
        a write (merge with the file, history record, fsync) happens once,
        when the outermost scope of the thread ends, also after an exception
        in the action. Each key still wins a concurrent edit of the same key.
        The yielded outcome tells afterwards whether that publication was
        saved; a failed one is reported like any failed settings save.

        A write is not deferred when it comes from another thread or carries
        another history attribution than the scope: it commits at once. What
        the scope has set so far is published just before it as the scope's
        own record (``_publish_others``); if that fails, those values stay
        active, the foreign record leaves them out, and the scope's end
        retries them. ``outcome.saved`` reports the scope's last publication.
        """
        thread = threading.get_ident()
        with self._save_lock:
            scope = self._commit_scope
            if scope is None:
                scope = self._commit_scope = {
                    "thread": thread, "depth": 1,
                    "attribution": current_settings_change(),
                    "outcome": CommitOutcome(),
                }
            elif scope["thread"] == thread:
                scope["depth"] += 1
            else:
                scope = None  # another thread owns the scope; write directly
        outcome = scope["outcome"] if scope is not None else CommitOutcome()
        try:
            yield outcome
        finally:
            if scope is not None:
                with self._save_lock:
                    scope["depth"] -= 1
                    if scope["depth"] == 0:
                        self._commit_scope = None
                        with restored_settings_change(scope["attribution"]):
                            outcome.saved = self._publish_own_unpublished()

    def _defers_commit(self, key: str) -> bool:
        scope = self._commit_scope
        if (scope is None or scope["thread"] != threading.get_ident()
                or scope["attribution"] is not current_settings_change()):
            return False
        self._record_unpublished(self._write_owner())
        return True

    def _publish_own_unpublished(self) -> bool:
        """Publish what the writing operation still holds unpublished (scope end)."""
        owner = self._write_owner()
        self._record_unpublished(owner)
        keys = tuple(
            key for key, (entry_owner, _value) in self._unpublished.items()
            if _same_owner(entry_owner, owner)
        )
        if not keys:
            # Nothing left: published by an earlier write or set back.
            return True
        try:
            self._publish_session(explicit_keys=tuple(
                key for key in keys if self._unpublished[key][1] is not MISSING
            ))
            return True
        except Exception as exc:
            logger.exception("Error while saving settings %s", ", ".join(keys))
            report_settings_persistence_failure(
                key=f"settings.save.{keys[0]}",
                message=(
                    "Failed to save settings. The changes are active only "
                    "for the current session."
                ),
                details=f"Keys: {', '.join(keys)}\nFile: {self.settings_path}\nError: {exc}",
            )
            return False

    def is_dirty(self) -> bool:
        return not settings_values_equal(self.settings, self._last_saved_snapshot)

    def update_settings(self, new_settings: Dict[str, Any]) -> bool:
        with self._save_lock:
            return self._update_settings_locked(new_settings)

    def apply_settings_patch(
        self, patch: Dict[str, Any], expected_values: Dict[str, Any]
    ) -> bool:
        """Persist an explicit draft before publishing its values to readers.

        Keys are flat registered public user preferences. Concurrent edits to
        unrelated keys survive; overlapping edits raise a typed conflict.
        Unlike immediate setters, a failed save never activates draft values.
        """
        with self._save_lock:
            if not patch:
                if expected_values:
                    raise ValueError("Expected values without a settings patch")
                return True
            # The draft's commit merges the session state; pending values of
            # another operation are published first as its own record.
            owner = self._write_owner()
            self._record_unpublished(owner)
            self._publish_others(owner)
            session = self._session_view(owner, taken=tuple(patch))
            store = self._settings_service.store
            try:
                self._settings_service.ensure_writable()
                persisted = store.load()
                with store.checked_write(persisted):
                    def prepare(current):
                        candidate = merge_settings_revisions(
                            self._settings_registry, self._last_saved_snapshot,
                            session, current,
                        )
                        return prepare_settings_patch(
                            self._settings_registry, candidate, patch, expected_values,
                        )

                    candidate = store.commit(prepare, publish=self._persist)
                    # The store has durably accepted the entire candidate.
                    # Cancel a superseded pending save only after that success.
                    if self._save_timer is not None:
                        self._save_timer.cancel()
                        self._save_timer = None
                    self._pending_settings = None
                    self._drop_unpublished(owner, taken=tuple(patch))
                    self._adopt_committed(candidate)
                    self._save_generation += 1
                    self._persisted_generation = self._save_generation
                return True
            except SettingsHistoryError as exc:
                if str(exc) == "settings.history.owner_state_stale":
                    raise SettingsPatchConflictError(patch) from exc
                logger.exception("Failed to save the settings draft")
            except (ValueError, KeyError):
                raise
            except Exception:
                logger.exception("Failed to save the settings draft")
            report_settings_persistence_failure(
                key="settings.apply_draft",
                message=(
                    "Failed to save the settings draft. "
                    "The draft has not been applied; retry saving."
                ),
                details=f"File: {self.settings_path}",
            )
            return False

    def _update_settings_locked(self, new_settings: Dict[str, Any]) -> bool:
        try:
            candidate = copy.deepcopy(self.settings)
            deep_merge(candidate, new_settings)
            self.settings = validate_settings_changes(
                self._settings_registry, self.settings, candidate,
            )
            self._sync_settings_service()
            logger.info(f"Updating settings: {list(new_settings.keys())}")
            return self.save_settings()
        except Exception as e:
            logger.error(f"Error while updating settings: {e}")
            return False

    def reload_if_changed(self) -> bool:
        with self._save_lock:
            try:
                current_mtime = self._get_settings_mtime()
                if current_mtime is None:
                    return False
                if (self._settings_service.load_error is not None
                        or self._settings_mtime is None
                        or current_mtime != self._settings_mtime):
                    if self._settings_service.has_accepted_load and self.is_dirty():
                        return self._reload_dirty_settings()
                    self.load_settings()
                    return self._last_load_succeeded
                return False
            except Exception as e:
                logger.error(f"Error while checking whether settings changed: {e}")
                return False

    def _reload_dirty_settings(self) -> bool:
        """Refresh the disk baseline while keeping unpublished local intent."""
        try:
            with self._settings_service.store.read_transaction() as persisted:
                try:
                    merged = merge_settings_revisions(
                        self._settings_registry, self._last_saved_snapshot,
                        self.settings, persisted,
                    )
                except SettingsPatchConflictError:
                    # The file is readable again. Retain both original local
                    # intent and its baseline so an explicit setter can resolve
                    # the conflicting key through the normal commit boundary.
                    self._settings_service.accept_loaded(self.settings)
                    self._sync_settings_service()
                    return False
                self.settings = merged
                self._settings_service.accept_loaded(merged)
                self._sync_settings_service()
                self._last_saved_snapshot = copy.deepcopy(persisted)
                self._settings_mtime = self._get_settings_mtime()
                self._last_load_succeeded = True
                return True
        except Exception as exc:
            self._report_load_failure(exc)
            return False

    def save_settings(self, settings: Optional[Dict[str, Any]] = None) -> bool:
        try:
            with self._save_lock:
                if settings is not None:
                    self.settings = validate_settings_changes(
                        self._settings_registry, self.settings, settings,
                    )
                    self._sync_settings_service()
                return self._schedule_persist()
        except Exception as e:
            logger.error(f"Error while saving settings: {e}")
            return False

    def _schedule_persist(self) -> bool:
        with self._save_lock:
            self._pending_settings = copy.deepcopy(self.settings)
            if self._save_timer is not None:
                self._save_timer.cancel()
                self._save_timer = None
            self._save_generation += 1
            return self._flush_pending_save_locked()

    def _flush_pending_save_locked(self) -> bool:
        pending = self._pending_settings
        generation = self._save_generation
        self._pending_settings = None
        self._save_timer = None
        if pending is None:
            return True
        try:
            # ``pending`` is the session state scheduled under this lock; the
            # session is published with each value under its own operation.
            self._publish_session()
            self._persisted_generation = generation
            logger.info(f"Settings saved: {self.settings_path}")
            return True
        except Exception as e:
            logger.exception("Error while saving settings")
            report_settings_persistence_failure(
                key="settings.save",
                message=(
                    "Failed to save settings. The changes are active only for "
                    "the current session."
                ),
                details=f"File: {self.settings_path}\nError: {e}",
            )
            return False

    def _flush_pending_save(self) -> bool:
        with self._save_lock:
            return self._flush_pending_save_locked()

    def flush_pending_save(self) -> bool:
        with self._save_lock:
            if self._save_timer is not None:
                self._save_timer.cancel()
                self._save_timer = None
            return self._flush_pending_save_locked()

    def get_setting(
        self,
        key: str,
        default: Optional[Any] = _NO_DEFAULT,
        expected_type: Optional[Type[Any]] = None,
    ) -> Optional[Any]:
        try:
            norm = self._normalize_key(key)
            if self._is_provider_key(norm):
                self._sync_settings_service()
                service_default = (
                    SETTINGS_SERVICE_UNSET if default is _NO_DEFAULT else default
                )
                return self._settings_service.get(
                    norm,
                    service_default,
                    expected_type=expected_type,
                )
            found, value = self._get_nested(self.settings, norm)
            if not found:
                return None if default is _NO_DEFAULT else default
            if expected_type is not None:
                try:
                    if expected_type is bool:
                        if isinstance(value, bool):
                            return value
                        if isinstance(value, (int, float)):
                            return bool(value)
                        if isinstance(value, str):
                            trimmed = value.strip()
                            low = trimmed.lower()
                            # First, attempt to parse any numeric string (e.g. "42" -> True, "0" -> False)
                            try:
                                numeric_val = int(trimmed)
                                return bool(numeric_val)
                            except Exception:
                                pass
                            if low in ("true", "yes", "on"):
                                return True
                            if low in ("false", "no", "off"):
                                return False
                            self._report_default_fallback(
                                key=f"settings.value.{norm}",
                                message=(
                                    "The setting has an invalid type. "
                                    "The default value will be used."
                                ),
                                details=(
                                    f"Key: {norm}\n"
                                    f"Expected type: bool\n"
                                    f"Value: {value!r}\n"
                                    "Default value: "
                                    f"{None if default is _NO_DEFAULT else default!r}"
                                ),
                            )
                            return None if default is _NO_DEFAULT else default
                    return expected_type(value)
                except Exception as e:
                    self._report_default_fallback(
                        key=f"settings.value.{norm}",
                        message=(
                            "The setting could not be converted to the expected type. "
                            "The default value will be used."
                        ),
                        details=(
                            f"Key: {norm}\n"
                            f"Expected type: {expected_type.__name__}\n"
                            f"Value: {value!r}\n"
                            "Default value: "
                            f"{None if default is _NO_DEFAULT else default!r}\n"
                            f"Error: {e}"
                        ),
                    )
                    return None if default is _NO_DEFAULT else default
            return value
        except SettingsValidationError:
            # The typed service has already applied the provider's fallback
            # policy. A FAIL_CLOSED rejection must reach the runtime consumer.
            raise
        except Exception as e:
            logger.exception("Error while getting key '%s'", key)
            self._report_default_fallback(
                key=f"settings.get.{key}",
                message=(
                    "Failed to read the setting. "
                    "The default value will be used."
                ),
                details=(
                    f"Key: {key}\n"
                    "Default value: "
                    f"{None if default is _NO_DEFAULT else default!r}\n"
                    f"Error: {e}"
                ),
            )
            return None if default is _NO_DEFAULT else default

    def get_all_settings(self) -> Dict[str, Any]:
        return copy.deepcopy(self.settings)

    def set_setting(self, key: str, value: Any) -> bool:
        with self._save_lock:
            return self._set_setting_locked(key, value)

    def _set_setting_locked(self, key: str, value: Any) -> bool:
        try:
            norm = self._normalize_key(key)
            spec = self._settings_registry.get(norm)
            validated = clone_settings_value(spec.validate(value) if spec else value)
            if self._is_redundant_write(norm, validated):
                return True
            candidate = clone_settings_value(self.settings)
            self._set_nested(candidate, norm, validated)
            self.settings = validate_settings_changes(
                self._settings_registry, self.settings, candidate,
            )
            self._sync_settings_service()
        except Exception as e:
            logger.error(f"Error while setting '{key}': {e}")
            return False
        if self._defers_commit(norm):
            return True
        try:
            self._publish_session(explicit_keys=(norm,))
            return True
        except Exception as exc:
            logger.exception("Error while saving setting '%s'", key)
            report_settings_persistence_failure(
                key=f"settings.save.{norm}",
                message=(
                    "Failed to save a setting. The change is active only "
                    "for the current session."
                ),
                details=f"Key: {norm}\nFile: {self.settings_path}\nError: {exc}",
            )
            return False

    def _is_redundant_write(self, key: str, validated: Any) -> bool:
        """Whether committing an unchanged value would rewrite identical state.

        Panels re-save normalized values on ordinary navigation. A full commit
        is skipped only when it could not publish anything: nothing is pending
        in this session and the file is the revision this manager last saw.
        """
        current = get_nested(self.settings, key, MISSING)
        if current is MISSING or not settings_values_equal(current, validated):
            return False
        if self._settings_service.load_error is not None:
            return False
        if self._settings_mtime is None or self._get_settings_mtime() != self._settings_mtime:
            return False
        return not self.is_dirty()

    def reset_to_defaults(self) -> bool:
        with self._save_lock:
            # The reset replaces every active value; pending values of other
            # operations are superseded, not published.
            self._unpublished = {}
            self.settings = self._default_settings_template()
            self._sync_settings_service()
            try:
                with settings_change(actor="user", label="Explicit settings reset"):
                    try:
                        committed = self._settings_service.store.reset(
                            self.settings, publish=self._persist,
                        )
                    except Exception:
                        # The defaults stay active for the session as this
                        # reset's own values; a later publication retries
                        # them under its attribution, not another author's.
                        self._record_unpublished(self._write_owner())
                        raise
                self._adopt_committed(committed)
                return True
            except Exception as exc:
                report_settings_persistence_failure(
                    key="settings.reset",
                    message="Failed to reset settings. The changes are active only for this session.",
                    details=f"File: {self.settings_path}\nError: {exc}",
                )
                return False

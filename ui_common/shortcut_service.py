"""One effective keyboard binding map, shared by UI and real command owners."""

from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal, Qt
from PySide6.QtGui import QAction, QKeySequence, QShortcut

from settings_core.issues import SettingsIssue, report_settings_issue
from .keyboard_keys import key_combinations
from .shortcut_settings import GLOBAL_SHORTCUTS_ENABLED_KEY, SHORTCUT_BINDINGS_KEY


@dataclass(frozen=True)
class ShortcutDefinition:
    action_id: str
    default: str
    scopes: tuple[str, ...]
    any_modifiers: bool = False
    supported_sequences: tuple[str, ...] = ()


@dataclass(frozen=True)
class BindingIssue:
    action_ids: tuple[str, ...]
    reason: str
    sequence: str = ""


def normalize_sequence(value):
    if not isinstance(value, str):
        raise ValueError("A shortcut must be text")
    if not value:
        return ""
    sequence = QKeySequence.fromString(value, QKeySequence.SequenceFormat.PortableText)
    if sequence.count() != 1:
        raise ValueError("Use one key combination")
    key = sequence[0].key()
    if key in {
        Qt.Key.Key_unknown,
        Qt.Key.Key_Shift,
        Qt.Key.Key_Control,
        Qt.Key.Key_Alt,
        Qt.Key.Key_Meta,
        0,
    }:
        raise ValueError("A shortcut needs a non-modifier key")
    return sequence.toString(QKeySequence.SequenceFormat.PortableText)


def scopes_overlap(left, right):
    """Scopes are paths: a window overlaps its focused child, not its sibling."""
    return any(
        a == b
        or a == "application"
        or b == "application"
        or a == "global"
        or b == "global"
        or a.startswith(b + ".")
        or b.startswith(a + ".")
        for a in left
        for b in right
    )


def event_sequences(event):
    """Portable sequences ``event`` types: the layout's own key, then the Latin key of the same physical key."""
    return tuple(
        QKeySequence(combination).toString(QKeySequence.SequenceFormat.PortableText)
        for combination in key_combinations(event)
    )


class ShortcutService(QObject):
    changed = Signal()

    def __init__(self, settings_manager, definitions, *, reserved=(), parent=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        definitions = tuple(definitions)
        self.definitions = {item.action_id: item for item in definitions}
        if len(self.definitions) != len(definitions):
            raise ValueError("Duplicate keyboard command IDs")
        self.reserved = tuple(reserved)
        self.defaults = {
            key: normalize_sequence(item.default)
            for key, item in self.definitions.items()
        }
        self._bindings = dict(self.defaults)
        _, default_issues = self.validate(self.defaults)
        if default_issues:
            raise ValueError(f"Conflicting command defaults: {default_issues}")
        self.persistence_failed = False
        self.global_enabled = True
        self.load_issues = ()
        self.reload()

    def validate(self, bindings):
        normalized, issues = {}, []
        for action_id in bindings.keys() - self.definitions.keys():
            issues.append(BindingIssue((action_id,), "unknown"))
        for action_id in self.definitions:
            try:
                normalized[action_id] = normalize_sequence(
                    bindings.get(action_id, self.defaults[action_id])
                )
            except ValueError:
                issues.append(BindingIssue((action_id,), "invalid"))
        active = [
            (self.definitions[key], sequence)
            for key, sequence in normalized.items()
            if sequence
        ]
        for i, (definition, sequence) in enumerate(active):
            combination = QKeySequence(sequence)[0]
            if definition.supported_sequences and sequence not in {
                normalize_sequence(value) for value in definition.supported_sequences
            }:
                issues.append(BindingIssue((definition.action_id,), "unsupported", sequence))
            if definition.scopes in (("selector",), ("application",)) and not (
                combination.keyboardModifiers()
                & (
                    Qt.KeyboardModifier.ControlModifier
                    | Qt.KeyboardModifier.AltModifier
                    | Qt.KeyboardModifier.MetaModifier
                )
                or Qt.Key.Key_F1 <= combination.key() <= Qt.Key.Key_F35
            ):
                issues.append(
                    BindingIssue((definition.action_id,), "invalid", sequence)
                )
            for other, other_sequence in active[i + 1 :]:
                if sequence == other_sequence and scopes_overlap(
                    definition.scopes, other.scopes
                ):
                    issues.append(
                        BindingIssue(
                            (definition.action_id, other.action_id),
                            "conflict",
                            sequence,
                        )
                    )
            for other in self.reserved:
                same_key = sequence == normalize_sequence(other.default)
                if other.any_modifiers:
                    same_key = combination.key() == QKeySequence(other.default)[0].key()
                if same_key and scopes_overlap(definition.scopes, other.scopes):
                    issues.append(
                        BindingIssue(
                            (definition.action_id, other.action_id),
                            "reserved",
                            sequence,
                        )
                    )
        return normalized, tuple(issues)

    def reload(self):
        overrides = self.settings_manager.get_setting(
            SHORTCUT_BINDINGS_KEY, {}, expected_type=dict
        )
        candidate = dict(self.defaults)
        candidate.update(overrides)
        normalized, issues = self.validate(candidate)
        # A command added by an update does not take a key the user has already given to another one.
        yielding = {action_id for issue in issues if issue.reason == "conflict"
                    for action_id in issue.action_ids if action_id not in overrides}
        if yielding:
            normalized, issues = self.validate({**candidate, **dict.fromkeys(yielding, "")})
        self.load_issues = issues
        if issues:
            report_settings_issue(
                SettingsIssue(
                    key=SHORTCUT_BINDINGS_KEY,
                    owner="ui_common.shortcuts",
                    reason="invalid_keyboard_bindings",
                    message="Invalid keyboard overrides; using command defaults.",
                    details="; ".join(
                        f"{issue.reason}: {', '.join(issue.action_ids)}"
                        for issue in issues
                    ),
                    fallback_value=self.defaults,
                )
            )
            normalized = dict(self.defaults)
        enabled = self.settings_manager.get_setting(
            GLOBAL_SHORTCUTS_ENABLED_KEY, True, expected_type=bool
        )
        changed = normalized != self._bindings or enabled != self.global_enabled
        self.global_enabled = enabled
        self._bindings = normalized
        if changed:
            self.changed.emit()
        return changed

    def bindings(self):
        return dict(self._bindings)

    def sequence(self, action_id):
        return self._bindings[action_id]

    def display(self, action_id):
        return QKeySequence.fromString(
            self.sequence(action_id), QKeySequence.SequenceFormat.PortableText
        ).toString(QKeySequence.SequenceFormat.NativeText)

    def matches(self, action_id, event):
        """Whether ``event`` types the binding, also under a non-Latin keyboard layout."""
        value = self.sequence(action_id)
        return bool(value) and value in event_sequences(event)

    def apply(self, bindings, *, global_enabled=None):
        normalized, issues = self.validate(bindings)
        if issues:
            return False, issues
        overrides = {
            key: value
            for key, value in normalized.items()
            if value != self.defaults[key]
        }
        if global_enabled is not None and type(global_enabled) is not bool:
            return False, (BindingIssue((), "invalid_enabled"),)
        saved = self.settings_manager.set_setting(SHORTCUT_BINDINGS_KEY, overrides)
        if global_enabled is not None:
            enabled_saved = self.settings_manager.set_setting(
                GLOBAL_SHORTCUTS_ENABLED_KEY, global_enabled
            )
            saved = bool(saved and enabled_saved)
        # SettingsManager deliberately retains valid changes in memory if disk
        # publication fails. Follow its actual state and disclose that failure.
        previous_failure = self.persistence_failed
        self.persistence_failed = not saved
        changed = self.reload()
        if previous_failure != self.persistence_failed and not changed:
            self.changed.emit()
        return bool(saved), ()

    def bind(self, target, action_id):
        if action_id not in self.definitions:
            raise KeyError(action_id)
        if "global" in self.definitions[action_id].scopes:
            raise ValueError("Global shortcuts must be registered by the OS owner")
        binding = _QtBinding(self, target, action_id)
        binding.refresh()
        return binding


class _QtBinding(QObject):
    """Target-owned receiver automatically disconnects with the QAction/widget."""

    def __init__(self, service, target, action_id):
        super().__init__(target)
        self._service = service
        self._target = target
        self._action_id = action_id
        service.changed.connect(self.refresh)

    def refresh(self):
        sequence = QKeySequence.fromString(
            self._service.sequence(self._action_id),
            QKeySequence.SequenceFormat.PortableText,
        )
        if isinstance(self._target, QAction):
            self._target.setShortcut(sequence)
        elif isinstance(self._target, QShortcut):
            self._target.setKey(sequence)
        else:
            raise TypeError("Shortcut binding target must be a QAction or QShortcut")

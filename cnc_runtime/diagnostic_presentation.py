"""CNC diagnostic presentation. Domain and IPC values remain language independent."""
import re
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QLabel
from .ui_sources import SOURCES

_DIAGNOSTICS = frozenset(SOURCES["CNCDiagnostics"])
_TEMPLATES = []
for _source in sorted(_DIAGNOSTICS):
    _tokens = list(re.finditer(r"%[1-9]\d*|%d", _source))
    if _tokens:
        _position = 0
        _parts = []
        for _token in _tokens:
            _parts.extend((re.escape(_source[_position:_token.start()]), r"([^\n]*)"))
            _position = _token.end()
        _parts.append(re.escape(_source[_position:]))
        _TEMPLATES.append((re.compile("".join(_parts)), _source, [x.group() for x in _tokens]))
_PREFIXES = tuple(sorted((s for s in _DIAGNOSTICS if s.endswith((": ", "=", " ")) and s.strip()), key=len, reverse=True))
_SUFFIXES = tuple(sorted((s for s in _DIAGNOSTICS if s.startswith(("; ", ": ", " "))), key=len, reverse=True))


def diagnostic_text(value, *, _depth=0):
    """Format only known diagnostics and their explicit composition boundaries.

    Unknown native errors, paths, IDs and user text are retained verbatim. There
    is no word replacement inside arbitrary text or inside a dynamic payload.
    """
    source = str(value)
    if source == "pending_fresh":
        source = "Ожидается свежий кадр для проверки показанной траектории"
    if source in _DIAGNOSTICS:
        return QCoreApplication.translate("CNCDiagnostics", source)
    if source.strip() in _DIAGNOSTICS:
        stripped = source.strip()
        return source[:len(source)-len(source.lstrip())] + QCoreApplication.translate("CNCDiagnostics", stripped) + source[len(source.rstrip()):]
    if _depth > 12:
        return source
    for pattern, template, tokens in _TEMPLATES:
        match = pattern.fullmatch(source)
        if match:
            translated = QCoreApplication.translate("CNCDiagnostics", template)
            values = dict(zip(tokens, match.groups()))
            return re.sub(r"%[1-9]\d*|%d", lambda token: values[token.group()], translated)
    counted = re.fullmatch(r"(.+) \(×(\d+)\)", source)
    if counted:
        return diagnostic_text(counted[1], _depth=_depth+1) + " (×" + counted[2] + ")"
    line = re.fullmatch(r"Строка (\d+)(: .+)", source)
    if line:
        return QCoreApplication.translate("CNCDiagnostics", "Строка ") + line[1] + diagnostic_text(line[2], _depth=_depth+1)
    for prefix in _PREFIXES:
        if source.startswith(prefix):
            return QCoreApplication.translate("CNCDiagnostics", prefix) + diagnostic_text(source[len(prefix):], _depth=_depth+1)
    for suffix in _SUFFIXES:
        if source.endswith(suffix):
            return diagnostic_text(source[:-len(suffix)], _depth=_depth+1) + QCoreApplication.translate("CNCDiagnostics", suffix)
    for separator in ("\n", "; ", ", "):
        if separator in source:
            pieces = source.split(separator)
            converted = [diagnostic_text(piece, _depth=_depth+1) for piece in pieces]
            changed = any(a != b for a, b in zip(pieces, converted))
            known = all(not piece.strip() or piece in _DIAGNOSTICS or piece != text
                        for piece, text in zip(pieces, converted))
            if changed and (separator == "\n" or known):
                return separator.join(converted)
    return source


def diagnostic_document(value):
    """Localize explanatory values in a read-only copy, never protocol keys."""
    if isinstance(value, dict):
        return {key: (diagnostic_text(item) if key in {"reason", "error", "status", "summary"} and isinstance(item, str)
                      else [diagnostic_text(x) for x in item] if key == "warnings" and isinstance(item, list)
                      else diagnostic_document(item) if isinstance(item, (dict, list)) else item)
                for key, item in value.items()}
    if isinstance(value, list):
        return [diagnostic_document(item) for item in value]
    return value


class DiagnosticLabel(QLabel):
    """Retain a source diagnostic so LanguageChange never changes domain state."""
    def __init__(self, *args, **kwargs):
        self.source_text = ""
        super().__init__(*args, **kwargs)

    def setText(self, text):
        self.source_text = str(text)
        super().setText(diagnostic_text(self.source_text))

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            super().setText(diagnostic_text(self.source_text))
        super().changeEvent(event)

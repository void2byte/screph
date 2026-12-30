from __future__ import annotations

import os
from dataclasses import dataclass
from collections.abc import Callable, Iterable
from html import escape
from pathlib import Path
from urllib.parse import unquote, urlparse

from PySide6.QtCore import QT_TRANSLATE_NOOP, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from ui_common.agent_chat.controls import ChatIconButton


def _plain_tooltip_html(text: str) -> str:
    safe_text = escape(str(text or ""), quote=False).replace("\n", "<br>")
    return f"<qt>{safe_text}</qt>"


@dataclass(frozen=True)
class _ReviewedAttachment:
    """The queued lexical path and approval travel together, never via resolve."""
    path: Path
    sha256: str


class ChatAttachmentController:
    """Owns pending chat attachments, stale detection, and attachment chips."""

    def __init__(
        self,
        *,
        parent: QWidget,
        bar: QWidget,
        layout: QHBoxLayout,
        translate: Callable[[str], str],
        set_status: Callable[..., None],
    ) -> None:
        self._parent = parent
        self._bar = bar
        self._layout = layout
        self._translate = translate
        self._set_status = set_status
        self._paths: list[Path] = []
        self._signatures: dict[str, str] = {}
        self._reviewed: dict[str, _ReviewedAttachment] = {}
        self._last_consumed_stale_paths: tuple[Path, ...] = ()

    @property
    def pending_count(self) -> int:
        return len(self._paths)

    @property
    def pending_paths(self) -> tuple[Path, ...]:
        return tuple(self._paths)

    @property
    def last_consumed_stale_paths(self) -> tuple[Path, ...]:
        return self._last_consumed_stale_paths

    def initialize(self) -> None:
        self.refresh()

    def add_paths(self, paths: Iterable[object]) -> tuple[Path, ...]:
        normalized: list[Path] = []
        normalized_keys: set[str] = set()
        for raw in paths or ():
            path = self.normalize_path(str(raw))
            if path is None or not path.exists():
                continue
            key = self.path_key(path)
            if key in normalized_keys:
                continue
            normalized_keys.add(key)
            normalized.append(path)
        if not normalized:
            return ()

        existing_keys = {self.path_key(path) for path in self._paths}
        added: list[Path] = []
        for path in normalized:
            key = self.path_key(path)
            if key in existing_keys:
                continue
            self._paths.append(path)
            existing_keys.add(key)
            signature = self.attachment_signature(path)
            if signature:
                self._signatures[key] = signature
            added.append(path)
        if not added:
            return ()

        self.refresh()
        self._set_status(
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Добавлены файлы: "))
            + ", ".join(path.name for path in added[:8]),
            color="gray",
        )
        return tuple(added)

    def consume(self) -> list[Path]:
        paths = list(self._paths)
        stale: list[Path] = []
        for path in paths:
            key = self.path_key(path)
            before = self._signatures.get(key)
            current = self.attachment_signature(path)
            if before and current and before != current:
                stale.append(path)
        self._last_consumed_stale_paths = tuple(stale)
        self._paths = []
        self._signatures = {}
        self.refresh()
        return paths

    def add_reviewed_paths(self, paths, *, expected_sha256):
        """Queue already worker-verified context; no file content is read here."""
        import re
        paths = tuple(Path(path) for path in paths)
        for path in paths:
            digest = expected_sha256.get(str(Path(path)))
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError("code_reviewed_attachment_digest_required")
        added = self.add_paths(paths)
        pending = {self.path_key(path) for path in self._paths}
        if any(self.path_key(Path(path)) not in pending for path in paths):
            for path in added:
                self.remove(path)
            raise ValueError("code_reviewed_attachment_unavailable")
        for path in paths:
            self._reviewed[self.path_key(path)] = _ReviewedAttachment(
                path, expected_sha256[str(path)])
        return added

    def expected_hashes_for(self, paths):
        # Looking up authority through resolve() would silently turn an approved
        # row into an ordinary attachment when a parent is redirected before Send.
        return {str(Path(path)): row.sha256 for path in paths
                if (row := self._reviewed.get(self.path_key(Path(path)))) is not None}

    def remove(self, path: Path) -> None:
        key = self.path_key(path)
        self._paths = [
            candidate
            for candidate in self._paths
            if self.path_key(candidate) != key
        ]
        self._signatures.pop(key, None)
        self._reviewed.pop(key, None)
        self.refresh()

    def refresh(self) -> None:
        while True:
            item = self._layout.takeAt(0)
            if item is None:
                break
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        if not self._paths:
            self._bar.setVisible(False)
            return
        self._bar.setVisible(True)
        for path in self._paths:
            self._layout.addWidget(self._build_chip(path), 0)
        self._layout.addStretch(1)

    def _build_chip(self, path: Path) -> QWidget:
        chip = QWidget(self._parent)
        chip.setObjectName("codegenAttachmentChip")
        chip_layout = QHBoxLayout(chip)
        chip_layout.setContentsMargins(8, 3, 6, 3)
        chip_layout.setSpacing(6)

        full_path = os.fspath(path)
        shown = QFontMetrics(self._parent.font()).elidedText(
            full_path,
            Qt.TextElideMode.ElideMiddle,
            260,
        )
        key = self.path_key(path)
        before = self._signatures.get(key)
        current = self.attachment_signature(path)
        stale = bool(before and current and before != current)

        label = QLabel(chip)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(shown + (self._translate("  ⚠ stale") if stale else ""))
        label.setToolTip(_plain_tooltip_html(full_path))
        label.setStyleSheet(
            "font-size: 11px; color: #d97706;"
            if stale
            else "font-size: 11px; color: palette(window-text);"
        )
        chip_layout.addWidget(label, 1)

        button = ChatIconButton("close", chip)
        button.setObjectName("codegenRemoveAttachment")
        button.set_label(self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Убрать вложение")))
        button.setAccessibleDescription(full_path)
        button.clicked.connect(
            lambda _checked=False, selected=path: self.remove(selected)
        )
        chip_layout.addWidget(button, 0)
        chip.setStyleSheet(
            "QWidget#codegenAttachmentChip{background-color:palette(alternate-base); "
            "border:1px solid palette(mid); border-radius:12px;}"
        )
        return chip

    @staticmethod
    def normalize_path(raw: str) -> Path | None:
        value = str(raw or "").strip().strip('"')
        if not value:
            return None
        if value.lower().startswith("file:"):
            parsed = urlparse(value)
            if parsed.scheme.lower() == "file":
                value = unquote(parsed.path or "")
                if value.startswith("/") and len(value) >= 3 and value[2] == ":":
                    value = value[1:]
        path = Path(value)
        return Path(os.path.abspath(path))

    @staticmethod
    def path_key(path: Path) -> str:
        # Pure lexical identity: disk/link state must never alter an approval key.
        return os.path.normcase(os.path.abspath(os.fspath(path)))

    @staticmethod
    def attachment_signature(path: Path) -> str | None:
        try:
            stat = Path(path).stat()
        except OSError:
            return None
        return f"{int(stat.st_size)}:{int(stat.st_mtime_ns)}"

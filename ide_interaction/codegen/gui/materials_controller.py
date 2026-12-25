from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from html import escape
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtGui import QColor, QPalette, QTextCursor
from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP
from PySide6.QtWidgets import QApplication, QListWidgetItem, QWidget

from ui_common.palette import html_palette_tokens, mix_color, semantic_html_colors

from ..target_files import resolve_codegen_target_profile


@dataclass
class MaterialsState:
    counter: int = 0
    ids: list[str] = field(default_factory=list)
    materials: dict[str, dict[str, Any]] = field(default_factory=dict)
    draft_id: str | None = None


@dataclass(frozen=True)
class MaterialsView:
    materials_list: Any
    material_preview: Any
    material_open_button: Any
    material_delete_button: Any
    changes_list: Any
    change_preview: Any
    change_recovery_label: Any
    change_open_button: Any
    change_copy_button: Any
    changes_summary: Any


@dataclass(frozen=True)
class MaterialsPorts:
    get_project_json: Callable[[], Path | None]
    get_output_dir: Callable[[], Path | None]
    get_current_file: Callable[[], Path | None]
    get_guide_paths: Callable[[], tuple[Path, ...]]
    show_editor_diff: Callable[..., None]
    set_editor_text: Callable[..., None]
    clear_current_file: Callable[[], None]
    set_current_file_display: Callable[..., None]
    show_code_tab: Callable[[], None]
    show_changes_tab: Callable[[], None]
    save_state: Callable[[], None]


class CodegenMaterialsController:
    """Owns generated materials and the durable workspace-change presentation."""

    def __init__(
        self,
        *,
        parent: QWidget,
        translate: Callable[[str], str],
        view: MaterialsView,
        ports: MaterialsPorts,
    ) -> None:
        self._parent = parent
        self._translate = translate
        self._view = view
        self._ports = ports
        self.state = MaterialsState()

    def initialize(self) -> None:
        self._view.materials_list.currentRowChanged.connect(
            self._on_material_row_changed
        )
        self._view.changes_list.currentRowChanged.connect(
            self._on_change_row_changed
        )
        self.refresh()

    def persisted_materials(self) -> list[dict[str, Any]]:
        return [
            dict(material)
            for material_id in self.state.ids
            for material in [self.state.materials.get(material_id)]
            if isinstance(material, dict) and not bool(material.get("is_draft"))
        ]

    def restore(self, materials: tuple[dict, ...] | list[dict]) -> None:
        self.state = MaterialsState()
        for raw in materials:
            if not isinstance(raw, dict):
                continue
            material = dict(raw)
            material_id = str(material.get("id") or "").strip()
            if not material_id:
                continue
            material["kind"] = self.normalize_kind(str(material.get("kind") or ""))
            material["op"] = self.normalize_op(str(material.get("op") or ""))
            self.state.materials[material_id] = material
            self.state.ids.append(material_id)
            if material_id.startswith("m"):
                try:
                    self.state.counter = max(
                        self.state.counter, int(material_id[1:])
                    )
                except ValueError:
                    pass
        initial_id = self.state.ids[0] if self.state.ids else None
        self.refresh(
            select_material_id=initial_id,
            select_change_id=initial_id,
        )

    def material_title(self, material_id: str) -> str:
        material = self.state.materials.get(str(material_id)) or {}
        return str(material.get("title") or material_id)

    def selected_material_id(self) -> Optional[str]:
        return self._selected_id(
            row=self._view.materials_list.currentRow(),
            visible_ids=self._material_ids(),
        )

    def selected_change_id(self) -> Optional[str]:
        return self._selected_id(
            row=self._view.changes_list.currentRow(),
            visible_ids=self._change_ids(),
        )

    @staticmethod
    def _selected_id(*, row: int, visible_ids: list[str]) -> Optional[str]:
        index = int(row)
        if index < 0 or index >= len(visible_ids):
            return None
        return visible_ids[index]

    def open_selected_change(self) -> None:
        material_id = self.selected_change_id()
        material = self.state.materials.get(str(material_id))
        if not self._is_change(material):
            return
        if material.get("file_operation"):
            return
        before_text = str(material.get("before_text") or "")
        after_text = str(material.get("after_text") or material.get("text") or "")
        path_text = str(material.get("file_path") or "").strip()
        target = Path(path_text) if path_text else None
        self._ports.show_editor_diff(
            original_text=before_text,
            modified_text=after_text,
            file_path=target,
            title=str(material.get("title") or material_id),
        )
        if target is not None:
            label = self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Сравнение: {path}')).format(path=target)
            color = "#4ec9b0"
        else:
            label = self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Сравнение: {title}')).format(
                title=str(material.get("title") or material_id)
            )
            color = "orange"
        self._ports.set_current_file_display(label, color=color)
        self._ports.show_code_tab()

    def open_selected_material(self) -> None:
        material_id = self.selected_material_id()
        material = self.state.materials.get(str(material_id))
        if not isinstance(material, dict):
            return
        self._ports.set_editor_text(
            str(material.get("text") or ""),
            file_path=None,
            clean=False,
        )
        self._ports.clear_current_file()
        self._ports.set_current_file_display(
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Материал: ')) + self.material_title(str(material_id)),
            color="orange",
        )
        self._ports.show_code_tab()

    def delete_selected(self) -> None:
        material_id = self.selected_material_id()
        if not material_id:
            return
        if material_id in self.state.ids:
            self.state.ids.remove(material_id)
        self.state.materials.pop(material_id, None)
        if self.state.draft_id == material_id:
            self.state.draft_id = None
        if not self.state.ids:
            self._view.material_preview.setPlainText("")
        self.refresh()
        self._ports.save_state()

    def infer_title(
        self,
        *,
        kind: str,
        text: str,
        is_draft: bool,
        op: str,
        fallback: str,
    ) -> str:
        normalized_kind = self.normalize_kind(kind)
        normalized_op = self.normalize_op(op)
        low = (text or "").strip().lower()
        if "begin patch" in low or "diff --git" in low or "\n@@ " in low:
            base = "diff"
        elif normalized_kind in {"code", "python"}:
            profile = resolve_codegen_target_profile(
                project_json_path=self._ports.get_project_json(),
                output_dir=self._ports.get_output_dir(),
                current_file=self._ports.get_current_file(),
                guide_paths=list(self._ports.get_guide_paths()),
            )
            if normalized_op in {"build", "review_changes"}:
                base = profile.primary_filename
            else:
                base = (
                    "main.py"
                    if (
                        "__main__" in low
                        or "def main" in low
                        or "automation_runtime" in low
                        or "inputemulationlibrary" in low
                    )
                    else "code.py"
                )
        else:
            base = fallback or "material"
        if is_draft:
            return f"{base} (draft)"
        if normalized_op == "review_changes":
            return self._translate("{base} (review)").format(base=base)
        return base

    @staticmethod
    def normalize_kind(kind: str) -> str:
        return str(kind or "").strip().lower()

    @staticmethod
    def normalize_op(op: str) -> str:
        return str(op or "").strip().lower()

    def _auto_rename(self, material_id: str) -> None:
        material = self.state.materials.get(str(material_id))
        if not isinstance(material, dict):
            return
        if self._is_change(material):
            return
        current_title = str(material.get("title") or "")
        suggested = self.infer_title(
            kind=str(material.get("kind") or ""),
            text=str(material.get("text") or ""),
            is_draft=bool(material.get("is_draft")),
            op=str(material.get("op") or ""),
            fallback=current_title or self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Материал')),
        )
        if suggested and suggested != current_title:
            material["title"] = suggested

    def _is_change(self, material: object) -> bool:
        return (
            isinstance(material, dict)
            and self.normalize_kind(str(material.get("kind") or "")) == "change"
        )

    def _material_ids(self) -> list[str]:
        return [
            material_id
            for material_id in self.state.ids
            if not self._is_change(self.state.materials.get(material_id))
        ]

    def _change_ids(self) -> list[str]:
        return [
            material_id
            for material_id in self.state.ids
            if self._is_change(self.state.materials.get(material_id))
        ]

    def refresh(
        self,
        *,
        select_material_id: Optional[str] = None,
        select_change_id: Optional[str] = None,
    ) -> None:
        self._refresh_materials(select_id=select_material_id)
        self._refresh_changes(select_id=select_change_id)

    def _on_material_row_changed(self, row: int) -> None:
        visible_ids = self._material_ids()
        if 0 <= int(row) < len(visible_ids):
            self._show_material(visible_ids[int(row)])

    def _on_change_row_changed(self, row: int) -> None:
        visible_ids = self._change_ids()
        if 0 <= int(row) < len(visible_ids):
            self._show_change(visible_ids[int(row)])
            return
        self._set_changes_summary("")
        self._set_recovery_reason()
        self._view.change_preview.setPlainText("")

    def _show_material(self, material_id: str) -> None:
        material = self.state.materials.get(str(material_id))
        if isinstance(material, dict):
            self._view.material_preview.setPlainText(str(material.get("text") or ""))

    def _show_change(self, material_id: str) -> None:
        material = self.state.materials.get(str(material_id))
        if not self._is_change(material):
            return
        self._view.change_open_button.setEnabled(not bool(material.get("file_operation")))
        self._set_recovery_reason(material)
        try:
            self._view.change_preview.setHtml(self._build_diff_html(material))
        except Exception:
            self._view.change_preview.setPlainText(
                self.build_diff(
                    str(material.get("before_text") or ""),
                    str(material.get("after_text") or ""),
                )
            )
        self._set_changes_summary(self._format_change_summary(material))

    def build_diff(self, before_text: str, after_text: str) -> str:
        diff_text = "\n".join(
            difflib.unified_diff(
                str(before_text or "").splitlines(),
                str(after_text or "").splitlines(),
                fromfile="before",
                tofile="after",
                lineterm="",
            )
        )
        return diff_text or self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '(изменений нет)'))

    @staticmethod
    def _line_stats(material: dict) -> tuple[int, int, int]:
        if material.get("file_operation"):
            return 0, 0, 0
        added = removed = hunks = 0
        for line in str(material.get("text") or "").splitlines():
            if line.startswith("@@"):
                hunks += 1
            elif line.startswith("+") and not line.startswith("+++"):
                added += 1
            elif line.startswith("-") and not line.startswith("---"):
                removed += 1
        return added, removed, hunks

    def _stats_chip(self, material: dict) -> str:
        added, removed, _hunks = self._line_stats(material)
        return " ".join(
            [
                value
                for value in (
                    f"+{added}" if added else "",
                    f"-{removed}" if removed else "",
                )
                if value
            ]
        )

    def _build_diff_html(self, material: dict) -> str:
        palette = self._parent.palette()
        colors = html_palette_tokens(palette)
        base = QColor(palette.color(QPalette.ColorRole.Base))

        def semantic_line(accent: str) -> tuple[str, str]:
            accent_color = QColor(accent)
            strength = 0.18 if base.lightnessF() < 0.5 else 0.10
            return mix_color(base, accent_color, strength).name(), accent_color.name()

        rows: list[str] = []
        for line in str(material.get("text") or "").splitlines():
            background = colors["base"]
            color = colors["text"]
            weight = "400"
            if line.startswith("@@"):
                background, color = semantic_line("#d97706")
                weight = "700"
            elif line.startswith("+++") or line.startswith("---"):
                background, color = semantic_line("#3b82f6")
            elif line.startswith("+"):
                background, color = semantic_line("#16a34a")
            elif line.startswith("-"):
                background, color = semantic_line("#dc2626")
            rows.append(
                "<div style='white-space: pre; font-family: Consolas, monospace; "
                f"font-size: 12px; color: {color}; background-color: {background}; "
                f"font-weight: {weight};'>{escape(line, quote=False)}</div>"
            )
        if not rows:
            rows.append(
                "<div style='white-space: pre; font-family: Consolas, monospace; "
                f"font-size: 12px; color: {colors['muted']}'>"
                + escape(self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '(изменений нет)')), quote=False)
                + "</div>"
            )
        # Header/path use the native summary; only code and technical details
        # share this horizontally scrollable document.
        details = str(material.get("recovery_error") or "")
        details_html = ""
        if details:
            caption = QCoreApplication.translate("CodegenMaterialsController", "Технические подробности:")
            details_html = "<p>" + escape(caption) + "</p><pre>" + escape(details) + "</pre>"
        return (
            f"<div style='background-color: {colors['base']}; color: {colors['text']}; "
            "font-family: Consolas, monospace;'>"
            + details_html + "".join(rows) + "</div>"
        )

    def _set_recovery_reason(self, material: dict | None = None) -> None:
        label = self._view.change_recovery_label
        # Technical details remain intact in the diff; they cannot widen the reason.
        reason = self.recovery_description({
            "recovery_reason": (material or {}).get("recovery_reason", "")
        })
        label.setText(reason)
        label.setAccessibleName(reason)
        palette = label.palette()
        _, _, foreground = semantic_html_colors(self._parent.palette(), "#dc2626")
        palette.setColor(QPalette.ColorRole.WindowText, QColor(foreground))
        label.setPalette(palette)
        label.setVisible(bool(reason))

    def recovery_description(self, material: dict) -> str:
        """Translate typed reasons at render time; retain raw technical details."""
        reason = str(material.get("recovery_reason") or "")
        details = str(material.get("recovery_error") or "")
        if reason == "history_discontinuous":
            explanation = QCoreApplication.translate(
                "CodegenMaterialsController",
                "Между правками агента файл изменён извне. Совокупное сравнение включает "
                "внешние изменения; автоматический откат и Undo в истории для этого файла заблокированы.",
            )
            if details:
                label = QCoreApplication.translate("CodegenMaterialsController", "Технические подробности:")
                return explanation + "\n" + label + "\n" + details
            return explanation
        return details

    def retranslate_ui(self) -> None:
        self.refresh(
            select_material_id=self.selected_material_id(),
            select_change_id=self.selected_change_id(),
        )

    def _display_status(self, status: str) -> str:
        if status == "history_conflict":
            return QCoreApplication.translate("CodegenMaterialsController", "Разрыв истории")
        if status == "failed":
            return QCoreApplication.translate("CodegenMaterialsController", "Не выполнено")
        labels = {
            "preview": "proposed",
            "applied": "applied",
            "discarded": "discarded",
            "generated": "generated",
            "updated": "updated",
            "rolled_back": "rolled back",
            "rollback_conflict": "rollback conflict",
            "rollback_failed": "rollback failed",
        }
        value = str(status or "").strip().lower()
        return self._translate(labels[value]) if value in labels else value

    def _display_source(self, source: str) -> str:
        value = self.normalize_op(source)
        if value == "file_explorer":
            return QCoreApplication.translate("CodegenMaterialsController", "Проводник")
        labels = {
            "build": "builder",
            "review_changes": "review",
            "builder_agent": "builder",
        }
        return self._translate(labels[value]) if value in labels else value

    def _row_title(self, material: dict) -> str:
        title = str(
            material.get("title")
            or material.get("id")
            or self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Изменение'))
        ).strip()
        status = self._display_status(str(material.get("change_status") or ""))
        stats = self._stats_chip(material)
        return " · ".join(value for value in (title, status, stats) if value)

    def _format_change_summary(self, material: dict) -> str:
        title = str(
            material.get("title")
            or material.get("id")
            or self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Изменение'))
        ).strip()
        status = self._display_status(str(material.get("change_status") or ""))
        file_path = str(material.get("file_path") or "").strip()
        source = self._display_source(
            str(material.get("change_source") or material.get("op") or "")
        )
        before_text = str(material.get("before_text") or "")
        after_text = str(material.get("after_text") or "")
        added, removed, hunks = self._line_stats(material)
        chips = [value for value in (title, status, source, file_path) if value]
        if material.get("file_operation"):
            return " | ".join(chips)
        chips.append(
            self._translate("lines: {before} -> {after}").format(
                before=len(before_text.splitlines()) if before_text else 0,
                after=len(after_text.splitlines()) if after_text else 0,
            )
        )
        if added or removed:
            chips.append(f"+{added} -{removed}")
        if hunks:
            chips.append(self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'блоков: {count}')).format(count=hunks))
        return " | ".join(chips)

    def _set_changes_summary(self, text: str) -> None:
        self._view.changes_summary.setPlainText(
            str(text or "").strip()
            or self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Выберите изменение для просмотра.'))
        )
        self._view.changes_summary.setStyleSheet("color: #888;")
        self._view.changes_summary.setAccessibleName(self._view.changes_summary.toPlainText())

    def add(
        self,
        *,
        title: str,
        kind: str,
        text: str,
        op: str = "",
        is_draft: bool = False,
        metadata: Optional[dict[str, object]] = None,
    ) -> str:
        self.state.counter += 1
        material_id = f"m{self.state.counter}"
        payload: dict[str, Any] = {
            "id": material_id,
            "title": str(title or ""),
            "kind": self.normalize_kind(kind),
            "text": str(text or ""),
            "is_draft": bool(is_draft),
            "op": self.normalize_op(op),
        }
        if isinstance(metadata, dict):
            payload.update({str(key): value for key, value in metadata.items()})
        self.state.materials[material_id] = payload
        self.state.ids.insert(0, material_id)
        self._auto_rename(material_id)
        is_change = self._is_change(payload)
        self.refresh(
            select_material_id=None if is_change else material_id,
            select_change_id=material_id if is_change else None,
        )
        self._ports.save_state()
        return material_id

    def add_change(
        self,
        *,
        title: str,
        before_text: str,
        after_text: str,
        file_path: Path | str | None,
        change_status: str,
        change_source: str,
        reveal: bool = False,
        before_exists: bool = True,
        after_exists: bool = True,
        request_id: str = "",
        recovery_error: str = "",
        recovery_reason: str = "",
    ) -> str:
        path_text = str(Path(file_path)) if file_path is not None else ""
        material_id = self.add(
            title=title,
            kind="change",
            text=self.build_diff(before_text, after_text),
            op=change_source,
            metadata={
                "before_text": str(before_text or ""),
                "after_text": str(after_text or ""),
                "file_path": path_text,
                "change_status": str(change_status or ""),
                "change_source": str(change_source or ""),
                "before_exists": bool(before_exists),
                "after_exists": bool(after_exists),
                "request_id": str(request_id or ""),
                "recovery_error": str(recovery_error or ""),
                "recovery_reason": str(recovery_reason or ""),
            },
        )
        if reveal:
            self._ports.show_changes_tab()
        return material_id

    def update_change(
        self,
        material_id: str,
        *,
        title: Optional[str] = None,
        before_text: Optional[str] = None,
        after_text: Optional[str] = None,
        file_path: Path | str | None = None,
        change_status: Optional[str] = None,
        change_source: Optional[str] = None,
        reveal: bool = False,
    ) -> None:
        material = self.state.materials.get(str(material_id))
        if not self._is_change(material):
            return
        updates = {
            "title": title,
            "before_text": before_text,
            "after_text": after_text,
            "change_status": change_status,
            "change_source": change_source,
        }
        for key, value in updates.items():
            if value is not None:
                material[key] = str(value or "")
        if file_path is not None:
            material["file_path"] = str(Path(file_path))
        material["text"] = self.build_diff(
            str(material.get("before_text") or ""),
            str(material.get("after_text") or ""),
        )
        self.refresh(select_change_id=str(material_id))
        self._ports.save_state()
        if reveal:
            self._ports.show_changes_tab()

    def _refresh_materials(self, *, select_id: Optional[str] = None) -> None:
        visible_ids = self._material_ids()
        selected = select_id
        self._view.materials_list.blockSignals(True)
        self._view.materials_list.clear()
        for material_id in visible_ids:
            self._view.materials_list.addItem(self.material_title(material_id))
        if select_id in visible_ids:
            self._view.materials_list.setCurrentRow(visible_ids.index(select_id))
        elif visible_ids:
            selected = visible_ids[0]
        self._view.materials_list.blockSignals(False)
        self._view.material_open_button.setEnabled(bool(visible_ids))
        self._view.material_delete_button.setEnabled(bool(visible_ids))
        if not visible_ids:
            self._view.material_preview.setPlainText("")
        if selected in visible_ids:
            self._show_material(str(selected))

    def _refresh_changes(self, *, select_id: Optional[str] = None) -> None:
        visible_ids = self._change_ids()
        selected = select_id
        self._view.changes_list.blockSignals(True)
        self._view.changes_list.clear()
        for material_id in visible_ids:
            material = self.state.materials.get(material_id) or {}
            item = QListWidgetItem(self._row_title(material))
            item.setToolTip(self._format_change_summary(material))
            self._view.changes_list.addItem(item)
        if select_id in visible_ids:
            self._view.changes_list.setCurrentRow(visible_ids.index(select_id))
        elif visible_ids:
            selected = visible_ids[0]
        self._view.changes_list.blockSignals(False)
        self._view.change_open_button.setEnabled(bool(visible_ids))
        self._view.change_copy_button.setEnabled(bool(visible_ids))
        if not visible_ids:
            self._set_changes_summary("")
            self._set_recovery_reason()
            self._view.change_preview.setPlainText("")
            return
        if selected in visible_ids:
            self._show_change(str(selected))

    def begin_draft(self, *, kind: str, op: str) -> None:
        material_id = self.add(
            title=self.infer_title(
                kind=kind,
                text="",
                is_draft=True,
                op=op,
                fallback=self._translate("Draft"),
            ),
            kind=kind,
            text="",
            op=op,
            is_draft=True,
        )
        self.state.draft_id = material_id
        self._view.material_preview.setPlainText("")

    def append_to_draft(self, delta: str) -> None:
        if not delta or not self.state.draft_id:
            return
        material = self.state.materials.get(self.state.draft_id)
        if isinstance(material, dict):
            material["text"] = str(material.get("text") or "") + str(delta)
        self._view.material_preview.moveCursor(QTextCursor.MoveOperation.End)
        self._view.material_preview.insertPlainText(delta)
        self._view.material_preview.moveCursor(QTextCursor.MoveOperation.End)

    def finalize_draft(
        self, *, final_text: str, title: Optional[str] = None
    ) -> None:
        material_id = self.state.draft_id
        if not material_id:
            return
        material = self.state.materials.get(material_id)
        if isinstance(material, dict):
            material["text"] = str(final_text or "")
            material["is_draft"] = False
            if title is not None:
                material["title"] = str(title or "")
            self._auto_rename(material_id)
        self.refresh(select_material_id=material_id)
        self._show_material(material_id)
        self._ports.save_state()

    def copy_selected_change_diff(self) -> None:
        material_id = self.selected_change_id()
        material = self.state.materials.get(str(material_id))
        if not self._is_change(material):
            return
        diff_text = str(material.get("text") or "")
        if diff_text.strip():
            QApplication.clipboard().setText(diff_text)


__all__ = [
    "CodegenMaterialsController",
    "MaterialsPorts",
    "MaterialsState",
    "MaterialsView",
]

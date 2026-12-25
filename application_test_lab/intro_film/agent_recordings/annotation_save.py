"""Existing modal gesture owner and genuine Selector Save publication."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLineEdit

from application_test_lab.applied_cv_demo.canvas_workflow import CoinProjectSave
from application_test_lab.guided_tour.video_import import _ModalClick
from application_test_lab.guided_tour.recording import image_digest
from screen_selector.selector.persistence.project_location import resolve_project_location
from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
from .annotation_contract import inert_regions


class AnnotationProjectSave(CoinProjectSave):
    def run(self, *, output, ids, expected_regions):
        ex, handler = self.ex, self.ex.selector.action_handler
        original = handler.get_save_profile()
        profile = replace(original, open_code_tool_after_save=False,
            result_project=replace(original.result_project,
                agent_documents=replace(original.result_project.agent_documents, enabled=False),
                python_environment=replace(original.result_project.python_environment,
                    enabled=False, allow_network=False, sync_dependencies=False)))
        handler.set_save_profile(profile, persist_user_settings=False)
        handler.default_save_dir = str(output / "projects")
        pixels = image_digest(ex.canvas.image_source.image)
        self.expecting = True
        QApplication.instance().installEventFilter(self)
        self.click = _ModalClick(self, ex.selector.tools_panel.save_btn)
        yield ex.wait(lambda: bool(self.error) or self.dialog is not None, "Открыт диалог сохранения рамок", 15)
        self.check()
        ex.set_host(self.dialog)
        editor = self.dialog.findChild(QLineEdit)
        yield from ex.presentation.click(editor)
        editor.selectAll()
        editor.insert("film_banana_people")
        accept = self.dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        connection = accept.clicked.connect(lambda: ex.set_host(ex.selector), Qt.ConnectionType.DirectConnection)
        try:
            yield from ex.presentation.click(accept)
        finally:
            QObject.disconnect(connection)
        yield ex.wait(lambda: bool(self.error) or self.click.done, "Selector сохранил реальные рамки", 90)
        self.check()
        entry = Path(ex.canvas.current_project_file_path).resolve(strict=True)
        if not entry.is_relative_to(output.resolve()):
            raise ValueError("Annotation save escaped the managed recording output")
        canonical = resolve_project_location(entry).canonical_path
        package = ProjectPackageReader().read(str(entry))
        if not package.ok or package.payload.get("json_role") != "canonical_project":
            raise ValueError("Annotation Save did not publish a canonical project")
        by_id = {str(row["id"]): row for row in package.payload["gui_elements"]}
        actual = inert_regions([by_id[identity] for identity in ids])
        if actual != expected_regions or image_digest(ex.canvas.image_source.image) != pixels:
            raise ValueError("Save changed the actual reviewed geometry or source")
        files = []
        for path in sorted(entry.parent.rglob("*")):
            if path.is_symlink(): raise ValueError("Project closure cannot contain symlinks")
            if path.is_file():
                files.append({"file": path.relative_to(output).as_posix(),
                    "sha256": sha256(path.read_bytes()).hexdigest(), "size_bytes": path.stat().st_size})
        return {"entry_file": entry.relative_to(output).as_posix(),
                "canonical_file": canonical.relative_to(output).as_posix(),
                "canonical_sha256": sha256(canonical.read_bytes()).hexdigest(),
                "pixel_sha256": pixels, "files": files}

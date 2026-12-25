"""Visible Save dialog, actual Selector publication, canonical read-back."""
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QApplication, QAbstractButton, QDialogButtonBox, QLineEdit

from application_test_lab.applied_cv_demo.canvas_workflow import CoinProjectSave
from application_test_lab.guided_tour.video_import import _ModalClick
from application_test_lab.journeys.delegated_workflow_fixture import freeze_saved_cv_bindings
from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
from screen_selector.selector.persistence.project_location import resolve_project_location


class PartsProjectSave(CoinProjectSave):
    def run(self):
        ex, nav, handler = self.ex, self.nav, self.ex.selector.action_handler
        original = handler.get_save_profile()
        profile = replace(original, open_code_tool_after_save=False,
            result_project=replace(original.result_project,
                agent_documents=replace(original.result_project.agent_documents, enabled=False),
                python_environment=replace(original.result_project.python_environment,
                    enabled=False, allow_network=False, sync_dependencies=False)))
        handler.set_save_profile(profile, persist_user_settings=False)
        handler.default_save_dir = str(ex.output / "projects")
        delivery = nav.panel.findChild(QAbstractButton, "CVDeliveryParameters")
        if delivery is None:
            raise RuntimeError("CV parameter delivery control is unavailable")
        if not delivery.isChecked():
            yield from ex.presentation.click(delivery)
        yield ex.wait(lambda: ex.canvas.data_manager.cv_delivery_state.profile.mode == "parameters",
                      "Проект сохраняет параметры обработки", 10)
        self.expecting = True
        QApplication.instance().installEventFilter(self)
        self.click = _ModalClick(self, ex.selector.tools_panel.save_btn)
        yield ex.wait(lambda: bool(self.error) or self.dialog is not None, "Открыт диалог сохранения", 15)
        self.check()
        ex.set_host(self.dialog)
        editor = self.dialog.findChild(QLineEdit)
        yield from ex.presentation.click(editor)
        editor.selectAll()
        editor.insert("intro_film_parts")
        accept = self.dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        connection = accept.clicked.connect(lambda: ex.set_host(ex.selector), Qt.ConnectionType.DirectConnection)
        try:
            yield from ex.presentation.click(accept)
        finally:
            QObject.disconnect(connection)
        yield ex.wait(lambda: bool(self.error) or self.click.done, "Владелец сохранил проект деталей", 90)
        self.check()
        path = Path(ex.canvas.current_project_file_path).resolve(strict=True)
        if not path.is_relative_to(ex.output.resolve()):
            raise AssertionError("Saved project escaped the managed output")
        package = ProjectPackageReader().read(str(path))
        if not package.ok:
            raise AssertionError("Owner-published project does not reopen")
        location = resolve_project_location(path)
        if not location.canonical_path.is_relative_to(ex.output.resolve()):
            raise AssertionError("Canonical source project escaped the managed output")
        frozen = freeze_saved_cv_bindings(str(location.canonical_path))
        binding = next((row for row in frozen["bindings"] if row["subject_id"] == nav.element_id), None)
        if binding is None or binding["mode"] != "Contours" or binding["full_image"]:
            raise AssertionError("Canonical project lost the selected ROI recipe")
        row = next(row for row in package.payload["gui_elements"] if row["id"] == nav.element_id)
        entries = row.get("image_series", [])
        if not any(entry.get("cv_run_id") == nav.runs["round_parts"]["run_id"] for entry in entries):
            raise AssertionError("Canonical project lost the accepted CV run")
        frozen.update(subject_id=nav.element_id, binding_sha256=binding["binding_sha256"],
                      result_project_descriptor=str(path),
                      saved_run_id=nav.runs["round_parts"]["run_id"],
                      publication_owner="Selector.Save", package_readback=True,
                      qualification="saved native stateless Contours binding; no Code-agent authorship claim")
        ex.final_evidence["parts_saved_project"] = frozen
        return [frozen]

"""Native ordinary ROS Save, with an explicit exact saved-run selection."""
from contextlib import nullcontext
from hashlib import sha256
from pathlib import Path
import json

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QAbstractButton, QComboBox, QDialogButtonBox, QInputDialog, QLineEdit
from shiboken6 import isValid
from application_test_lab.applied_cv_demo.canvas_workflow import CoinProjectSave
from application_test_lab.guided_tour.video_import import _ModalClick
from application_test_lab.journeys.delegated_workflow_fixture import freeze_saved_cv_bindings


def verify_selected_saved_run(document, project_dir, *, subject_id, subject_uuid, expected, method):
    """Verify the selected immutable run, independently of the last editor binding."""
    from screen_selector.cv.code_export.project_subjects import capture_project_subjects
    from screen_selector.cv.result_store.execution_recipe import CVExecutionRecipeGraph

    candidates = [item for item in capture_project_subjects(document, project_dir=project_dir)
                  if item.subject_id == "run:" + expected["run_id"]]
    if len(candidates) != 1:
        raise AssertionError("The selected saved film run is absent or ambiguous")
    selected = candidates[0]
    source = selected.source_binding
    entity = "gui_elements:" + subject_id
    recipe_hash = CVExecutionRecipeGraph.from_dict(selected.recipe).recipe_hash
    if (selected.draft or selected.config["method_key"] != method
            or selected.config["run_kind"] != "single_method"
            or recipe_hash != expected["recipe_sha256"]
            or tuple(source["roi"]) != tuple(expected["roi"])
            or source["run_id"] != expected["run_id"]
            or source["entity_identities"].get(entity) != subject_uuid
            or entity not in source["entity_refs"]):
        raise AssertionError("The selected saved recipe differs from the accepted native calculation")
    return recipe_hash


def verify_saved_ros_package(target, frozen):
    """Bind the ordinary result package to canonical delivery and the selected run."""
    from screen_selector.selector.persistence.cv_code_delivery import load_cv_project_delivery
    from screen_selector.selector.persistence.project_location import read_project_document

    target = Path(target).resolve(strict=True)
    canonical, digest = read_project_document(Path(frozen["saved_project_path"]))
    delivery = load_cv_project_delivery(Path(frozen["saved_project_path"]))
    raw_receipt = (target / "ROS_PACKAGE.json").read_bytes()
    receipt = json.loads(raw_receipt)
    if (receipt["schema"] != "screph.ros.package-materials.v1"
            or digest != frozen["project_sha256"] or receipt["canonical_sha256"] != digest
            or canonical["project_info"]["project_id"] != frozen["project_id"]
            or receipt["project_id"] != frozen["project_id"]
            or delivery.index["canonical_sha256"] != digest):
        raise AssertionError("ROS package differs from the saved canonical delivery")
    if not 1 <= len(receipt["files"]) <= 700:
        raise AssertionError("ROS package inventory exceeds its finite budget")
    total = 0
    for relative, expected in receipt["files"].items():
        path = (target / relative).resolve(strict=True)
        if not path.is_relative_to(target) or not path.is_file():
            raise AssertionError("ROS package member escaped its workspace")
        total += path.stat().st_size
        if total > 80 * 1024 * 1024 or sha256(path.read_bytes()).hexdigest() != expected:
            raise AssertionError("ROS package material integrity mismatch")
    package = receipt["package_name"]
    if not package.isidentifier():
        raise AssertionError("Invalid ROS package name")
    module = f"src/{package}/{package}"
    manifest_ref = f"{module}/package_manifest.json"
    raw_manifest = (target / manifest_ref).read_bytes()
    manifest = json.loads(raw_manifest)
    code_subject = "run:" + frozen["saved_run_id"]
    selected = [row for row in delivery.index["subjects"] if row["subject_id"] == code_subject]
    objects = [row for row in canonical["gui_elements"] if row["id"] == frozen["subject_id"]]
    if (sha256(raw_manifest).hexdigest() != receipt["files"][manifest_ref]
            or manifest["schema"] != "screph.ros.python-package.v1"
            or manifest["default_subject_id"] != code_subject
            or code_subject not in receipt["selected_subject_ids"]
            or manifest["project_id"] != frozen["project_id"]
            or manifest["canonical_sha256"] != digest
            or manifest["generation_id"] != delivery.index["generation_id"]
            or len(selected) != 1 or len(objects) != 1
            or objects[0]["uuid_val"] != frozen["subject_uuid"]):
        raise AssertionError("ROS package does not select the exact saved film run")
    for member in delivery.files:
        relative = f"{module}/{member.target_ref}"
        if (receipt["files"].get(relative) != member.sha256
                or sha256((target / relative).read_bytes()).hexdigest() != member.sha256):
            raise AssertionError("Packaged CV source differs from the verified delivery")
    row = selected[0]
    cv_manifest = json.loads((target / module / row["manifest_ref"]).read_bytes())
    source = cv_manifest["input"]
    entity = "gui_elements:" + frozen["subject_id"]
    if (cv_manifest["draft"] is not False or cv_manifest["subject_id"] != code_subject
            or source["run_id"] != frozen["saved_run_id"] or entity not in source["entity_refs"]
            or source["entity_identities"].get(entity) != frozen["subject_uuid"]
            or manifest["subjects"][code_subject]["input"] != source):
        raise AssertionError("Packaged CV manifest lost the canonical object identity")
    selection = dict(subject_id=frozen["subject_id"], subject_uuid=frozen["subject_uuid"],
        cv_code_subject_id=code_subject, run_id=frozen["saved_run_id"],
        generation_id=delivery.index["generation_id"], cv_package=row["package_name"],
        manifest_ref=f"{module}/{row['manifest_ref']}",
        source_ref=f"{module}/cv_methods/{row['package_name']}/pipeline.py",
        entrypoint=row["entrypoint"], exact_cv_files=len(delivery.files))
    return dict(workspace=str(target), result_project_descriptor=frozen["result_project_descriptor"],
        package_receipt_path=str(target / "ROS_PACKAGE.json"),
        package_receipt_sha256=sha256(raw_receipt).hexdigest(), package_receipt=receipt,
        package_manifest_path=str(target / manifest_ref),
        package_manifest_sha256=sha256(raw_manifest).hexdigest(), package_manifest=manifest,
        files_verified=len(receipt["files"]), verified_cv_selection=selection, owner="Selector.Save.ROS2")


class RosFilmProjectSave(CoinProjectSave):
    def __init__(self, navigation, *, actions=None):
        super().__init__(navigation)
        self.actions, self.presenting = actions or self.ex.presentation, actions is None
        if not self.presenting:
            from .workflow_actions import NativeModalOwner
            self.t = NativeModalOwner(self.ex, self.actions)
        self.phase = ""
        self.settings_dialog = self.subject_dialog = None
        self.owned_dialogs, self.clicks, self.connections = [], [], []
        self.original_profile = self.ex.selector.action_handler.get_configured_save_profile()

    def eventFilter(self, widget, event):
        from screen_selector.selector.ui.dialogs.save_settings_dialog import SaveSettingsDialog
        from ros_integration.ui.save_subject import RosSaveSubjectDialog
        expected = {"settings": (SaveSettingsDialog, "settings_dialog"),
                    "name": (QInputDialog, "dialog"), "save": (RosSaveSubjectDialog, "subject_dialog")}
        kind, field = expected.get(self.phase, (type(None), ""))
        if (event.type() == QEvent.Type.Show and isinstance(widget, kind)
                and widget.parentWidget() is self.ex.selector and getattr(self, field) is None):
            setattr(self, field, widget)
            self.owned_dialogs.append(widget)
            self.ex.context.dialog_guard.defer_dialog(widget, 180)
        return False

    def _click(self, widget):
        if widget.window() in self.owned_dialogs:
            self.connections.append(widget.clicked.connect(
                lambda: self.ex.set_host(self.ex.selector), Qt.ConnectionType.DirectConnection))
        self.click = _ModalClick(self, widget)
        self.clicks.append(self.click)
        return self.click

    def fail(self, error):
        self.error = str(error)
        self.ex.set_host(self.ex.selector)
        for dialog in reversed(self.owned_dialogs):
            if isValid(dialog) and dialog.isVisible():
                dialog.reject()

    def run(self):
        ex, nav, handler = self.ex, self.nav, self.ex.selector.action_handler
        handler.default_save_dir = str(ex.output / "projects")
        # The mode owns the platform; Save only displays its admitted target.
        platform = nav.panel.findChild(QComboBox, "modeTargetPlatform")
        if platform is None:
            raise RuntimeError("Native mode platform selector is unavailable")
        yield from self.actions.choose(platform, "ros2")
        from copy import deepcopy
        from mode_plugins.project_target import validate_target_state
        selected_target = validate_target_state(
            ex.canvas.data_manager.current_platform_target)["active"]
        if (platform.currentData() != "ros2" or selected_target["platform_id"] != "ros2"
                or selected_target["project_consumer"] != "ros2"):
            raise AssertionError("The project did not accept the visible ROS 2 platform choice")
        selected_target = deepcopy(selected_target)
        ex.final_evidence["ros_platform_selection"] = dict(
            control="modeTargetPlatform", selected=selected_target, saved_verified=False)
        control = nav.panel.findChild(QAbstractButton, "CVDeliveryCode")
        if control is None:
            raise RuntimeError("Native CV Code delivery selector is unavailable")
        if not control.isChecked():
            yield from self.actions.click(control)
        yield ex.wait(lambda: ex.canvas.data_manager.cv_delivery_state.profile.mode == "code",
                      "Выбраны исходники сохранённой обработки", 10)
        self.phase = "settings"
        QApplication.instance().installEventFilter(self)
        root_click = self._click(ex.selector.tools_panel.save_profile_change_btn)
        yield ex.wait(lambda: bool(self.error) or self.settings_dialog is not None,
                      "Открыты настройки обычного сохранения", 15)
        self.check()
        ex.set_host(self.settings_dialog)
        if (self.settings_dialog.target_combo.currentData() != "ros2"
                or self.settings_dialog.target_combo.isEnabled()):
            raise AssertionError("Save must retain the platform selected in the mode panel")
        if self.settings_dialog.open_code_tool_checkbox.isChecked():
            yield from self.actions.click(self.settings_dialog.open_code_tool_checkbox)
        if self.settings_dialog.auto_start_code_agent_checkbox.isChecked():
            yield from self.actions.click(self.settings_dialog.auto_start_code_agent_checkbox)
        self.phase = ""
        self._click(self.settings_dialog.apply_button)
        yield ex.wait(lambda: not self.settings_dialog.isVisible() and all(click.done for click in self.clicks),
                      "Настройки сохранения применены без передачи агенту", 20)
        ex.set_host(ex.selector)
        self.phase = "name"
        from .save_menu import click_save_only
        root_click = yield from click_save_only(self, actions=None if self.presenting else self.actions)
        yield ex.wait(lambda: bool(self.error) or self.dialog is not None, "Открыт диалог имени проекта", 15)
        self.check()
        ex.set_host(self.dialog)
        editor = self.dialog.findChild(QLineEdit)
        yield from self.actions.click(editor)
        editor.selectAll()
        editor.insert("ros_film_plates")
        self.phase = "save"
        from .action_speech import ActionSpeech
        with (ActionSpeech(ex, "06a") if self.presenting else nullcontext()) as speech:
            self._click(self.dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok))
            yield ex.wait(lambda: bool(self.error) or self.subject_dialog is not None or root_click.done,
                          "Подготовлен выбор сохранённой обработки ROS 2", 100)
            self.check()
            if self.subject_dialog is not None:
                ex.set_host(self.subject_dialog)
                yield from self.actions.choose(self.subject_dialog.subject_combo,
                                                 "run:" + nav.runs["plate_contours"]["run_id"])
                self._click(self.subject_dialog.buttons.button(QDialogButtonBox.StandardButton.Ok))
            yield ex.wait(lambda: bool(self.error) or (root_click.done and all(click.done for click in self.clicks)),
                          "Проект и самостоятельный пакет ROS 2 сохранены", 100)
            self.check()
            if speech is not None:
                yield from speech.finish()
        ex.set_host(ex.selector)
        QApplication.instance().removeEventFilter(self)
        from screen_selector.selector.persistence.project_location import resolve_project_location
        from screen_selector.selector.persistence.cv_code_delivery import load_cv_project_delivery
        descriptor = Path(ex.canvas.current_project_file_path).resolve(strict=True)
        location = resolve_project_location(descriptor)
        if not location.canonical_path.is_relative_to(ex.output.resolve()):
            raise AssertionError("Saved film project escaped the managed output")
        frozen = freeze_saved_cv_bindings(str(location.canonical_path))
        binding = next(row for row in frozen["bindings"] if row["subject_id"] == nav.element_id)
        from screen_selector.selector.persistence.project_location import read_project_document
        document, digest = read_project_document(location.canonical_path)
        saved_target = validate_target_state(document.get("platform_target"))["active"]
        if saved_target != selected_target:
            raise AssertionError("The saved project lost its selected ROS 2 platform")
        ex.final_evidence["ros_platform_selection"]["saved_verified"] = True
        subject = next(row for row in document["gui_elements"] if row["id"] == nav.element_id)
        selected_recipe_hash = verify_selected_saved_run(
            document, location.canonical_path.parent, subject_id=nav.element_id,
            subject_uuid=binding["subject_uuid"], expected=nav.runs["plate_contours"], method="Contours")
        from screen_selector.selector.domain.geometry import GeometryV1
        geometry = GeometryV1.from_payload(subject["geometry"])
        bounds = geometry.bounds
        left, top, right, bottom = (round(bounds.left), round(bounds.top), round(bounds.right), round(bounds.bottom))
        saved_roi = (left, top, right - left, bottom - top)
        if (digest != frozen["project_sha256"]
                or geometry.coordinate_space != "screenshot_raw_px"
                or tuple(geometry.source_size or ()) != (nav.asset.image.width(), nav.asset.image.height())
                or saved_roi != tuple(nav.runs["plate_contours"]["roi"])
                or saved_roi != tuple(nav.contract.roi)):
            raise AssertionError("Saved Contours parameters or ROI differ from the accepted native calculation")
        delivery = load_cv_project_delivery(str(location.canonical_path))
        if delivery.mode != "code" or delivery.index["canonical_sha256"] != frozen["project_sha256"]:
            raise AssertionError("Code materials are not bound to the saved canonical revision")
        frozen.update(subject_id=nav.element_id, binding_sha256=binding["binding_sha256"],
                      subject_uuid=binding["subject_uuid"], result_project_descriptor=str(descriptor),
                      saved_run_id=nav.runs["plate_contours"]["run_id"], delivery_mode="code",
                      selected_run_recipe_sha256=selected_recipe_hash)
        ex.final_evidence["parts_saved_project"] = frozen
        exported = verify_saved_ros_package(location.workspace_root, frozen)
        from ros_integration.node_input import input_digest
        from ros_integration.project_input import read_project_binding
        expected_input = ex.final_evidence["ros_node_input"]["selected"]
        expected_domain = ex.final_evidence["ros_node_input"]["domain_id"]
        saved_binding = read_project_binding(location.canonical_path)
        packaged_input = exported["package_manifest"].get("node_input")
        if (saved_binding is None or saved_binding["input"] != expected_input or packaged_input != expected_input
                or saved_binding["domain_id"] != expected_domain
                or exported["package_manifest"]["ros"]["domain_id"] != expected_domain
                or exported["package_manifest"].get("node_input_sha256") != input_digest(expected_input)):
            raise AssertionError("The exported node lost the input visibly configured in ROS settings")
        exported["verified_node_input"] = dict(configuration=expected_input,
            sha256=input_digest(expected_input), project_binding_verified=True,
            project_binding_sha256=saved_binding["binding_sha256"], domain_id=expected_domain,
            package_binding_verified=True)
        ex.final_evidence["ros_export"] = exported
        ex.final_evidence["ros_save_intent"] = dict(action="SelectorSaveOnly", code_opened=False,
            model_requests=0, auto_start_code_agent=handler.get_save_profile().auto_start_code_agent)
        return [frozen, exported]


    def close(self):
        for click in self.clicks:
            click.stop()
        for connection in self.connections:
            QObject.disconnect(connection)
        self.connections.clear()
        self.ex.set_host(self.ex.selector)
        for dialog in reversed(self.owned_dialogs):
            if isValid(dialog):
                if dialog.isVisible():
                    dialog.reject()
                self.ex.context.dialog_guard.release_dialog(dialog)
        super().close()
        if self.original_profile is not None:
            self.ex.selector.action_handler.set_save_profile(self.original_profile)
            self.original_profile = None

"""Native ROS controls and Selector actions for one verifiable inspection story."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from time import monotonic

import numpy as np
from PySide6.QtCore import Qt, QCoreApplication
from PySide6.QtGui import QImage

from application_test_lab.guided_tour.panel_focus import FullSourceFraming
from application_test_lab.guided_tour.recording import image_digest
from application_test_lab.journeys.base import PrerequisiteUnavailable
from application_test_lab.journeys.local_tasks import worker
from .capture import RosSnapshotScope
from .consumer_view import ConsumerView


class RosFilmNavigation:
    def __init__(self, ex, *, actions=None):
        self.ex, self.parts = ex, ex.navigation
        self.actions = actions or ex.presentation
        self.presenting = actions is None
        self.ros = self.peer = None
        self.external = self.external_close_future = None
        self.close_future = self.close_pool = None
        self.consumer = ConsumerView(ex.selector)
        ex.defer(self.consumer.deleteLater)
        ex.defer(self.consumer.close)
        self.receipts = []

    def handlers(self):
        return {"ros-film-01": self.opening, "ros-film-02": self.connect_and_preview,
            "ros-film-02s": self.inspect_node_inputs,
            "ros-film-03": self.capture_region,
            "ros-film-05c": self.configure_delegation, "ros-film-05d": self.show_delegation_reply,
            "ros-film-05e": self.refine_agent_result,
            "ros-film-04c": self.configure_pipeline, "ros-film-04d": self.inspect_pipeline,
            "ros-film-06a": self.save_and_start,
            "ros-film-06x": self.start_external_node,
            "ros-film-06b": self.confirm_complete, "ros-film-07c": self.stop,
            "ros-film-08": self.export_and_close}

    def preparations(self):
        return {"ros-film-01": self.prepare_opening,
            "ros-film-06x": self.close_code_inspection,
            "ros-film-06b": self.wait_first_result}

    def state(self):
        state = self.peer.poll()
        if state["error"]:
            raise RuntimeError(state["error"])
        return state

    def prepare(self):
        python = self.ex.parameters["ros_python"]
        if not python or not Path(python).is_file():
            raise PrerequisiteUnavailable("Для фильма нужна готовая отдельная Python-среда ROS")
        from experiments.ros_film.peer_client import FilmPeerClient
        self.peer = FilmPeerClient(python, self.ex.parameters["input_paths_file"], self.ex.output / "dds-peer",
            domain_id=self.ex.parameters["domain_id"], prefix="/screph/ros_film", qos="reliable")
        yield from worker(self.ex, self.peer.start, operation="ros-film.peer-start", timeout_seconds=35)
        yield self.ex.wait(lambda: self.state()["ready"], "Учебный ROS-узел готов", 45)
        self.ex.final_evidence["ros_peer_runtime"] = self.state()["runtime"]

    def show(self, host):
        host.show()
        host.raise_()
        host.activateWindow()
        self.ex.set_host(host)
        if self.presenting:
            yield self.ex.settle(self.ex.presentation.timing.feedback)

    def prepare_opening(self):
        self.consumer.opening(self.parts.inputs[0].path)
        yield from self.show(self.consumer)

    def opening(self):
        yield from self.ex.presentation.point(self.consumer.photo)
        return [{"source": str(self.parts.inputs[0].path), "kind": "teaching_photo_replay"}]

    def connect_and_preview(self):
        yield from self.connect_snapshot()
        return (yield from self.preview())

    def inspect_node_inputs(self):
        from .node_inputs import inspect_node_inputs
        return (yield from inspect_node_inputs(self))

    def edit(self, control, value):
        yield from self.actions.click(control)
        control.selectAll()
        control.insert(str(value))
        yield from self.actions.key(control, Qt.Key.Key_Tab)

    def select_frame(self, index):
        self.consumer.waiting(self.parts.inputs[index].path)
        command = self.peer.select_frame(index)
        yield self.ex.wait(lambda: command in self.state()["acks"] and self.state().get("published_header") == self.state()["header"],
                           "Учебный ROS-источник опубликовал новый снимок", 20)
        if self.external is not None:
            self.external.expect_frame(index)

    def connect_snapshot(self):
        from ros_integration.settings_schema import get_ros_provider
        ex = self.ex
        window = ex.context.application.main_window
        page = window._page_widget_for_attr("ros_settings_tab")
        if page.panel._connected or page.panel.jobs.is_running:
            raise PrerequisiteUnavailable("Настройки ROS уже заняты другим сеансом")
        for spec in get_ros_provider().specs:
            ex.preserve_setting(spec.key, ex.selector.settings_manager.get_setting(spec.key, spec.default_value()))
        self.settings_window = window
        saved = (window.isVisible(), window.saveGeometry(), window.nav_list.currentRow())
        def restore_settings_window():
            window.nav_list.setCurrentRow(saved[2])
            window.restoreGeometry(saved[1])
            window.setVisible(saved[0])
        ex.defer(restore_settings_window)
        self.ros = page.panel
        self.consumer.hide()
        window.showMaximized()
        yield from self.show(window)
        index = window._page_attr_to_index["ros_settings_tab"]
        row = next(i for i, (_item, target) in enumerate(window._nav_items) if target == index)
        item = window.nav_list.item(row)
        window.nav_list.scrollToItem(item)
        yield from self.actions.click(window.nav_list.viewport(),
            position=lambda: window.nav_list.visualItemRect(item).center())
        yield ex.wait(page.isVisible, "Открыта страница настроек ROS 2", 10)
        from .node_inputs import configure_topic
        yield from configure_topic(self)
        yield from self.actions.choose(self.ros.mode, "exchange")
        yield from self.edit(self.ros.python, ex.parameters["ros_python"])
        yield from self.edit(self.ros.domain.lineEdit(), ex.parameters["domain_id"])
        yield from self.actions.choose(self.ros.qos, "reliable")
        for name, value in (("input_topic", "/screph/ros_film/input"),
                            ("image_topic", "/screph/ros_film/image"),
                            ("result_topic", "/screph/ros_film/result")):
            yield from self.edit(getattr(self.ros, name), value)
        yield from self.select_frame(0)
        yield from self.actions.click(self.ros.connect_button)
        yield ex.wait(lambda: self.ros._connected and not self.ros.jobs.is_running,
                      "Подключение ROS и список топиков готовы", 45)
        yield from self.actions.click(self.ros.snapshot_button)
        yield ex.wait(lambda: self.ros._frame is not None and not self.ros.jobs.is_running,
                      "Снимок DDS появился в панели ROS", 35)
        frame = self.ros._frame
        photo = QImage(str(self.parts.inputs[0].path)).convertToFormat(QImage.Format.Format_RGB888)
        rgb = np.frombuffer(photo.constBits(), np.uint8).reshape(photo.height(), photo.bytesPerLine())
        bgr = np.ascontiguousarray(rgb[:, :photo.width() * 3].reshape(photo.height(), photo.width(), 3)[:, :, ::-1])
        if frame.header != self.state()["header"] or not np.array_equal(frame.image, bgr):
            raise AssertionError("ROS snapshot did not preserve the actual published image/header")
        # The first graph query can precede DDS discovery even though a later
        # snapshot succeeds. Refresh after receiving pixels so the film selects
        # the real Image topic visibly, instead of pointing at an incomplete list.
        item = yield from self._refresh_input_topic()
        if "sensor_msgs/msg/Image" not in item.data(0, Qt.ItemDataRole.UserRole):
            raise AssertionError("The selected DDS topic is not an Image publisher")
        self.ros.graph.scrollToItem(item)
        yield from self.actions.click(self.ros.graph.viewport(),
            position=lambda: self.ros.graph.visualItemRect(item).center())
        yield from self.actions.click(self.ros.topic_button)
        ex.final_evidence["ros_snapshot"] = dict(header=frame.header, pixel_equality=True,
            source_sha256=self.parts.inputs[0].sha256, graph_image_topic_selected=True)

    def _refresh_input_topic(self):
        """Retry the real graph control under one discovery deadline."""
        ex, ros = self.ex, self.ros
        started = monotonic()
        deadline = started + 20
        expected = ros.service.config.input_topic
        receipt = {"topic": expected, "deadline_seconds": 20, "refresh_attempts": 0,
                   "observations": [], "found": False}
        ex.final_evidence["ros_graph_discovery"] = receipt
        while monotonic() < deadline:
            remaining = deadline - monotonic()
            yield ex.wait(lambda: not ros.jobs.is_running or monotonic() >= deadline,
                          "Поиск топиков ROS завершён", remaining)
            if monotonic() >= deadline:
                break
            if ros.service.config.input_topic != expected:
                raise AssertionError("ROS input topic changed during graph discovery")
            rows, item = [], None
            for index in range(ros.graph.topLevelItemCount()):
                candidate = ros.graph.topLevelItem(index)
                name = candidate.text(0)
                types = tuple(candidate.data(0, Qt.ItemDataRole.UserRole) or ())
                rows.append({"name": name, "types": list(types)})
                if name == expected:
                    item = candidate
            receipt["observations"].append({"elapsed_seconds": round(monotonic() - started, 3),
                                            "rows": rows})
            if item is not None:
                if "sensor_msgs/msg/Image" not in item.data(0, Qt.ItemDataRole.UserRole):
                    raise AssertionError("The selected DDS topic is not an Image publisher")
                receipt.update(found=True, elapsed_seconds=round(monotonic() - started, 3))
                return item
            if receipt["refresh_attempts"]:
                yield ex.settle(min(0.5, max(0.0, deadline - monotonic())))
                if monotonic() >= deadline:
                    break
            receipt["refresh_attempts"] += 1
            yield from self.actions.click(ros.graph_button)
        receipt["elapsed_seconds"] = round(monotonic() - started, 3)
        raise AssertionError("В графе не появился входной топик изображения за общий срок 20 с")

    def preview(self):
        yield from self.ex.presentation.point(self.ros.graph)
        yield from self.ex.presentation.point(self.ros.preview)
        return [self.ex.final_evidence["ros_snapshot"]]

    def capture_region(self):
        ex = self.ex
        self.parts.capture_scope = RosSnapshotScope(ex)
        yield from self.actions.click(self.ros.capture_button)
        yield ex.wait(lambda: ex.selector.screen_capture_widget.get_frame_count() == 1,
                      "Capture принял один снимок ROS", 15)
        self.parts.capture_scope.claim()
        self.settings_window.hide()
        yield from self.show(ex.selector)
        capture = ex.selector.screen_capture_widget
        capture.go_to_frame(0)
        expected = image_digest(self.parts.asset.image)
        def ready():
            source = ex.canvas.image_source
            return (source is not None and bool(source.source_ref) and bool(source.frame_ref)
                    and bool(source.context.source_image_sha256) and image_digest(source.image) == expected)
        yield ex.wait(ready, "Canvas получил тот же ROS-снимок с идентичностью Capture", 25)
        if self.presenting:
            ex.timing, ex.panel_focus = ex.presentation.timing, ex.presentation.panel_focus
        self.parts.framing = FullSourceFraming(ex, (self.parts.inputs[0].width, self.parts.inputs[0].height))
        self.parts.framing.fit()
        self.parts.framing.install()
        self.parts.capture_scope.set_framing(self.parts.framing)
        yield ex.wait(self.parts.framing.visible, "Снимок целиком виден в Canvas", 10)
        source = ex.canvas.image_source
        ex.final_evidence["ros_capture"] = dict(source_ref=source.source_ref, frame_ref=source.frame_ref,
            source_image_sha256=source.context.source_image_sha256, owner="RosIntegrationDialog.capture → Capture")
        result = yield from self.parts.region(actions=None if self.presenting else self.actions)
        from .auto_tune_asset import align_parts_roi
        result.append((yield from align_parts_roi(ex, actions=None if self.presenting else self.actions)))
        return result

    def configure_pipeline(self):
        from .pipeline_inspection import RosPipelineInspection
        self.pipeline = RosPipelineInspection(self.ex, self.parts,
            actions=None if self.presenting else self.actions)
        return (yield from self.pipeline.configure_run())

    def inspect_pipeline(self):
        from screen_selector.cv.panel.constants import get_current_algo_mode_key, get_current_algo_ui_mode
        result = yield from self.pipeline.inspect_restore()
        expected = self.ex.final_evidence["manual_cv_refinement"]["after"]
        panel = self.ex.panel
        if (get_current_algo_mode_key(panel) != expected["method"]
                or expected["method"] != "Contours"
                or get_current_algo_ui_mode(panel) != "single_method"
                or panel.method_params_editor.get_params() != expected["parameters"]):
            raise AssertionError("Final ROS calculation requires the unchanged refined Contours recipe")
        previous = self.parts.runs["plate_contours"]["run_id"]
        # The temporary pipeline publication replaces the current result in the
        # object's series. Recalculate visibly so ordinary Save references the
        # restored single operation, instead of an unreferenced historical run.
        final = yield from self.parts.apply("plate_contours", 2, actions=self.actions,
                                           present=self.presenting)
        accepted = self.parts.runs["plate_contours"]
        if (accepted["run_id"] == previous or not accepted["accepted_publication"]
                or accepted["parameters"] != expected["parameters"]
                or panel.method_params_editor.get_params() != expected["parameters"]):
            raise AssertionError("The final Contours run did not preserve the refined parameters")
        self.ex.final_evidence["final_cv_export_run"] = dict(
            previous_refinement_run_id=previous, saved_run_id=accepted["run_id"],
            recipe_sha256=accepted["recipe_sha256"], parameters=deepcopy(accepted["parameters"]),
            accepted_publication=True, restored_after_pipeline=True)
        return [*result, *final, self.ex.final_evidence["final_cv_export_run"]]

    def configure_delegation(self):
        from .auto_tune_demo import CVDelegationDemo
        ex = self.ex
        ex.cv_delegation = CVDelegationDemo(ex, mode="replay",
            manifest_sha256=ex.parameters["auto_tune_manifest_sha256"],
            actions=None if self.presenting else self.actions)
        return (yield from ex.cv_delegation.configure())

    def apply_recorded_recommendation(self):
        # A/B navigation is qualified separately; the film follows one ROI.
        return (yield from self.ex.cv_delegation.invoke())

    def show_delegation_reply(self):
        yield from self.apply_recorded_recommendation()
        return (yield from self.ex.cv_delegation.show_reply())

    def refine_agent_result(self):
        from application_test_lab.intro_film.navigation import PARAMS
        from screen_selector.cv.panel.constants import get_current_algo_mode_key
        evidence = self.ex.final_evidence.get("cv_auto_tune_recording", {})
        if not evidence.get("fresh_owner_receipt", {}).get("accepted"):
            raise AssertionError("Manual refinement requires the Agent's fresh accepted result")
        self.ex.cv_delegation.close()
        yield from self.show(self.ex.selector)
        panel = self.ex.panel
        before = dict(method=get_current_algo_mode_key(panel),
                      parameters=deepcopy(panel.method_params_editor.get_params()))
        if self.presenting:
            yield from self.ex.presentation.point(panel.preview)
        if before["method"] != "Contours":
            yield from self.actions.processing_method(panel, "Contours")
        for name, value in {**PARAMS, "contour_area_min": 40000.0}.items():
            if panel.method_params_editor.get_params().get(name) != value:
                yield from self.parts.parameter(name, value, actions=self.actions)
        result = yield from self.parts.apply("plate_contours", 2, actions=self.actions,
                                            present=self.presenting)
        self.ex.final_evidence["manual_cv_refinement"] = dict(
            agent_run_id=evidence["fresh_owner_receipt"]["run_id"], before=before,
            after=dict(method="Contours", parameters=deepcopy(panel.method_params_editor.get_params())),
            method_replaced=before["method"] != "Contours",
            verified_run_id=self.parts.runs["plate_contours"]["run_id"])
        return result

    def save_and_start(self):
        from .code_export import RosFilmProjectSave
        from .code_inspection import show_exported_code
        ex = self.ex
        # Stop the development connection before publishing the external result.
        yield from self.show(self.settings_window)
        yield from self.actions.click(self.ros.disconnect_button)
        yield ex.wait(lambda: not self.ros.jobs.is_running and self.ros.service.cleanup_complete,
                      "Мост разработки отключён перед внешним исполнением", 25)
        self.settings_window.hide()
        yield from self.show(ex.selector)
        exported = yield from RosFilmProjectSave(self.parts,
            actions=None if self.presenting else self.actions).run()
        if not self.presenting:
            return exported
        inspected = yield from show_exported_code(ex, ex.final_evidence["ros_export"])
        ex.final_evidence["ros_export_code_view"] = inspected
        return [*exported, inspected]

    def close_code_inspection(self):
        from .code_inspection import close_exported_code
        yield from close_exported_code(self.ex)

    def start_external_node(self):
        from .external_execution import ExternalCodeRun
        if self.ros._connected or self.ros._live or not self.ros.service.cleanup_complete:
            raise AssertionError("Screph development bridge must be stopped before external code execution")
        self.external = ExternalCodeRun(self)
        return (yield from self.external.start())

    def wait_receipt(self, index, count=None):
        return (yield from self.external.wait_receipt(index, count))

    def wait_first_result(self):
        yield from self.wait_receipt(0, 2)
        yield from self.show(self.consumer)

    def confirm_complete(self):
        yield from self.ex.presentation.point(self.consumer.measurements)
        yield from self.ex.presentation.point(self.consumer.photo)
        return list(self.receipts)

    def stats(self):
        command = self.peer.request_stats()
        yield self.ex.wait(lambda: command in self.state()["acks"], "Получены счётчики DDS", 10)
        return self.state()["acks"][command]

    def stop(self):
        return (yield from self.external.stop())

    def export_and_close(self):
        if len(self.receipts) != 1 or len(self.receipts[0].get("geometries", [])) != 2:
            raise AssertionError("The conclusion requires two independently measured DDS plate contours")
        self.consumer.result.setText(QCoreApplication.translate("ConsumerView", "Проверенная схема → код для ROS → прикладная программа"))
        self.consumer.detail.setText(QCoreApplication.translate("ConsumerView", "Сохранённый проект позволяет вернуться к настройке.\n"
            "Калибровку камеры и управление оборудованием добавляет прикладная программа."))
        yield from self.show(self.consumer)
        yield from self.ex.presentation.point(self.consumer.result)
        return [dict(geometry_units="px", executor="exported_cv_code_in_external_ros_node")]

    def request_close(self):
        self.consumer.close()
        if self.ros is not None:
            self.ros.cleanup()
        if self.peer is not None and self.close_future is None:
            self.peer.request_close()
            self.close_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ros-film-cleanup")
            self.close_future = self.close_pool.submit(self.peer.close)
        if self.external is not None and self.external_close_future is None:
            self.external.request_close()
            self.external_close_future = self.close_pool.submit(self.external.close)

    def cleanup_ready(self):
        ready = self.ros is None or self.ros.cleanup_complete
        if self.close_future is not None:
            ready = ready and self.close_future.done()
        if self.external_close_future is not None:
            ready = ready and self.external_close_future.done() and not self.external.jobs.is_running
        if ready and self.close_pool is not None:
            self.close_pool.shutdown(wait=False)
            self.close_pool = None
        return ready

    def cleanup_evidence(self):
        error = str(self.close_future.exception()) if self.close_future is not None and self.close_future.done() else ""
        if error == "None":
            error = ""
        if error:
            self.ex.context.session_tainted = True
        external = self.external.session.snapshot if self.external is not None else None
        if self.external_close_future is not None and self.external_close_future.done():
            failure = self.external_close_future.exception()
            if failure or not external["cleanup_complete"]:
                error = (error + "; external code cleanup: " + str(failure or external)).lstrip("; ")
                self.ex.context.session_tainted = True
        return {"dialog_cleanup_complete": self.ros is None or self.ros.cleanup_complete,
                "peer_cleanup_complete": self.peer is None or self.peer.snapshot["cleanup_complete"],
                "external_code": external, "error": error}

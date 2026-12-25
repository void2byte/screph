"""Native input, parameter editing, real A/B execution and bounded evidence."""
from copy import deepcopy

from PySide6.QtCore import Qt

from ..demo_timing import emit_timing
from ..journeys.base import PrerequisiteUnavailable
from ..program_overview.navigation import OverviewNavigation
from .content import SCENES
from .composition import parameter_space, show_parameter, show_result
from .evidence import PROVIDER, SequenceDemoOwnerGap, presentation_evidence, verify_boundary_markers, verify_pair, verify_run
from .fixture import COUNT, copy_fixture
from .experiment import save_reopen_experiment
from .gestures import NativeDialogs, click_plot_frame, enter_number
from .project import preserve_experiment_library, save_initial_project
from .source import SceneCaptureScope, canvas_matches, import_source


class SequenceSceneNavigation(OverviewNavigation):
    def __init__(self, ex):
        super().__init__(ex)
        self.workspace = self.selector.sequence_workspace
        self.host = self.workspace.authoring_host
        self.capture_scope = None
        self.runs, self.completed = {}, []
        self.frozen = self.project_path = None
        self.previous_mode = self.selector.program_mode_combo.currentData()
        preserve_experiment_library(ex)
        ex.audit.watch("sequence_program_mode", self.selector.program_mode_combo.currentData)
        ex.defer(self.restore_mode)
        canvas = self.selector.canvas_controller
        if canvas.elements_map or canvas.features_map or canvas.edges_map:
            raise PrerequisiteUnavailable("Урок требует пустой учебный проект без чужой разметки")
        if self.workspace.inline_settings.handoff is not None:
            raise PrerequisiteUnavailable("Урок требует свободный редактор параметров Sequence")
        if self.host.controller.is_running:
            raise PrerequisiteUnavailable("В Sequence уже выполняется чужой запуск")
        self.previous_configuration = deepcopy(self.host.sequence_configuration())
        self.previous_provider = self.host.provider_box.currentData()
        self.previous_scope = self.host.scope_box.currentData()
        self.previous_numbers = {name: getattr(self.host, name).value() for name in
                                 ("start_spin", "end_spin", "stride_spin", "pre_roll_spin", "post_roll_spin")}
        ex.defer(self.restore_parameters)
        self.capture_scope = SceneCaptureScope(ex, audit_name="sequence_scene_capture")
        self.manifest, self.truth, self.paths = copy_fixture(ex.output / "scene-inputs")
        self.dialogs = NativeDialogs(ex)

    def prepare(self, surface):
        index = next(i for i, scene in enumerate(SCENES) if scene.surface == surface)
        if self.completed != [scene.surface for scene in SCENES[:index]]:
            raise PrerequisiteUnavailable("Предыдущий этап урока не завершён; зависимое действие не выполняется")
        self.ex.set_host(self.selector)
        if surface == "scene_source":
            if self.selector.program_mode_combo.currentData() != "general":
                yield from self.ex.presentation.choose(self.selector.program_mode_combo, "general")
                yield self.ex.wait(lambda: self.selector.program_mode_combo.currentData() == "general",
                                   "Выбран режим General", 15)
            self.selector.ensure_capture_ui(show=True)
            self._select_capture_page(self.selector.screen_capture_widget)
        elif surface == "scene_configure":
            yield from self._show_sequences()
        yield self.ex.settle(self.ex.presentation.timing.feedback)

    def present(self, surface):
        actions = {
            "scene_source": lambda: import_source(self),
            "scene_project": lambda: save_initial_project(self),
            "scene_configure": self.configure,
            "scene_baseline": lambda: self.run("A", 8, (4,)),
            "scene_navigation": self.navigate,
            "scene_candidate": self.candidate,
            "scene_compare": self.compare,
            "scene_experiment": lambda: save_reopen_experiment(self),
        }
        result = yield from actions[surface]()
        self.completed.append(surface)
        return result

    def configure(self):
        ex, workspace = self.ex, self.workspace
        yield from ex.presentation.choose(workspace.profile_box, "sequences.general")
        # Playhead navigation preserves a previously selected range. A normal
        # timeline click clears it through the shared native selection owner.
        timeline = self.capture_scope.widget.get_timeline_presentation_host()
        if timeline is None:
            raise PrerequisiteUnavailable("Capture не предоставил общий таймлайн серии")
        strip = timeline.timeline_canvas
        yield from ex.presentation.click(strip, position=lambda: strip.frame_marker_rect(0).center().toPoint())
        yield ex.wait(lambda: workspace.snapshot is not None
                      and workspace.snapshot.context.scope is not None
                      and (workspace.snapshot.context.scope.start_frame,
                           workspace.snapshot.context.scope.end_frame) == (0, COUNT - 1),
                      "Выбран полный диапазон импортированной серии", 10)
        item = next((workspace.method_list.item(i) for i in range(workspace.method_list.count())
                     if workspace.method_list.item(i).data(Qt.ItemDataRole.UserRole) == PROVIDER), None)
        if item is None:
            raise PrerequisiteUnavailable("В текущем профиле отсутствует Native Scene Difference")
        workspace.method_list.scrollToItem(item)
        yield from ex.presentation.click(workspace.method_list.viewport(),
                                         position=lambda: workspace.method_list.visualItemRect(item).center())
        yield ex.wait(lambda: workspace.inline_settings.handoff is not None
                      and workspace.snapshot.selected_provider_id == PROVIDER,
                      "Открыты параметры Native Scene Difference", 15)
        handoff = workspace.inline_settings.handoff
        scope = handoff.request.scope
        receipt = dict(expected_range=[0, COUNT - 1], actual_range=[scope.start_frame, scope.end_frame],
                       expected_count=len(self.frozen.entries), actual_count=len(handoff.input_snapshot.entries),
                       exact_entries_match=handoff.input_snapshot.entries == self.frozen.entries,
                       imported_timeline=[self.frozen.timeline_id, self.frozen.timeline_revision],
                       authored_timeline=[handoff.input_snapshot.timeline_id, handoff.input_snapshot.timeline_revision])
        ex.final_evidence["sequence_authoring_input"] = receipt
        if (handoff.input_snapshot.entries != self.frozen.entries
                or (handoff.request.scope.start_frame, handoff.request.scope.end_frame) != (0, COUNT - 1)):
            raise AssertionError(f"Sequence authoring did not bind the complete imported range: {receipt}")
        self.frozen = handoff.input_snapshot
        yield from parameter_space(self, self.host.sequence_parameter_widget("threshold"))
        for name, value in (("threshold", .35), ("minimum_gap", 8)):
            yield from enter_number(ex, self.host.sequence_parameter_widget(name), value)
        yield ex.wait(lambda: self.host.sequence_configuration()["params"] == {"threshold": .35, "minimum_gap": 8},
                      "Владелец принял параметры первого запуска", 10)
        ex.final_evidence["sequence_parameters_a"] = yield from show_parameter(
            self, self.host.sequence_parameter_widget("minimum_gap"), "sequence-parameters-a")
        return [dict(provider_id=PROVIDER, frame_count=COUNT, configuration=self.host.sequence_configuration())]

    def run(self, label, gap, boundaries):
        ex, workspace = self.ex, self.workspace
        before = {row.run_id for row in workspace.command_snapshot().runs}
        yield ex.wait(workspace.run_button.isEnabled, "Sequence готов к запуску", 15)
        yield from ex.presentation.click(workspace.run_button)

        def finished():
            snapshot = workspace.snapshot
            if snapshot is None:
                return False
            fresh = [row for row in snapshot.runs if row.run_id not in before]
            if len(fresh) > 1:
                raise AssertionError("One native click produced multiple Sequence runs")
            if fresh and fresh[0].status in {"failed", "cancelled", "partial"}:
                raise RuntimeError(f"Native run {label} ended as {fresh[0].status}")
            return bool(fresh and fresh[0].status == "completed" and not fresh[0].stale
                        and snapshot.selected_run_id == fresh[0].run_id
                        and snapshot.presentation is not None
                        and snapshot.presentation.status.value == "ready"
                        and not self.host.controller.is_running)

        yield ex.wait(finished, "Новый запуск завершён и его результат открыт", 60)
        snapshot = workspace.snapshot
        detail = snapshot.selected_run_detail
        samples = workspace.read_observation_window(detail.run_id, start_frame=0, end_frame=COUNT - 1,
                                                    output_kind="scene_boundary")
        config = self.selector.temporal_project_run_query_service.get_run_config(detail.run_id)
        receipt = verify_run(detail, samples, self.frozen, config, gap=gap, expected_boundaries=boundaries)
        receipt["visible_boundary_markers"] = verify_boundary_markers(
            workspace.typed_output_plot.boolean_lanes, receipt["observations"])
        self.runs[label] = receipt
        ex.final_evidence.setdefault("sequence_runs", {})[label] = receipt
        emit_timing(ex, "action_complete", action="sequence_run_completed", label=label,
                    run_id=detail.run_id, detected_boundaries=list(boundaries))
        receipt["plot_composition"] = yield from show_result(self, workspace.typed_output_plot, "plot-" + label)
        receipt["result_screenshot"] = ex.screenshot("sequence-result-" + label.lower())
        receipt["table_composition"] = yield from show_result(self, workspace.result_viewport_table, "table-" + label)
        receipt["table_screenshot"] = ex.screenshot("sequence-result-table-" + label.lower())
        # The result header precedes the plot/table in the nested scroll area.
        # Bring it back before the scene's post-action element accent captures it.
        yield from ex.presentation.point(workspace.result_status)
        return [receipt]

    def result_tab(self, index):
        tabs = self.workspace.presentation_tabs
        yield from self.ex.presentation.click(tabs.tabBar(), position=lambda: tabs.tabBar().tabRect(index).center())

    def select_frame(self, index, *, plot):
        ex, workspace = self.ex, self.workspace
        yield ex.wait(lambda: workspace.snapshot.presentation is not None
                      and workspace.snapshot.presentation.status.value == "ready",
                      "Таблица и график результата загружены", 15)
        if plot:
            yield from show_result(self, workspace.typed_output_plot, "navigate-plot")
            yield from click_plot_frame(ex, workspace.typed_output_plot, index)
        else:
            table = workspace.result_viewport_table
            yield from show_result(self, table, "navigate-table")
            item = next((table.item(row, 0) for row in range(table.rowCount())
                         if table.item(row, 0).data(Qt.ItemDataRole.UserRole) == index), None)
            if item is None:
                raise AssertionError("Native frame table does not contain the requested frame")
            table.scrollToItem(item)
            point = table.visualItemRect(item).center()
            yield from ex.presentation.click(table.viewport(), position=lambda: point)
        yield ex.wait(lambda: canvas_matches(self, index)
                      and workspace.snapshot.selection.timeline_frame_index == index
                      and workspace.snapshot.presentation is not None
                      and workspace.snapshot.presentation.status.value == "ready"
                      and workspace.snapshot.presentation.anchor_frame == index,
                      "Выбор результата и Capture показывают один исходный кадр", 15)
        active = workspace.snapshot.presentation.active_observations
        if len(active) != 1 or active[0].source_frame_ref != self.frozen.entries[index].source_frame_ref:
            raise AssertionError("Result playhead resolved a different SourceFrameRef")
        yield from ex.presentation.point(ex.selector.active_canvas_view)
        yield ex.settle(ex.presentation.timing.result_hold)
        receipt = dict(gesture="plot_click" if plot else "frame_table_click", index=index,
                       source_frame_ref=active[0].source_frame_ref.to_dict(),
                       screenshot=ex.screenshot(f"sequence-{'plot' if plot else 'table'}-{index}"))
        emit_timing(ex, "action_complete", action="sequence_result_navigation", **receipt)
        return receipt

    def navigate(self):
        yield from self.result_tab(1)
        result = [(yield from self.select_frame(4, plot=False))]
        result.append((yield from self.select_frame(9, plot=True)))
        self.ex.final_evidence["sequence_navigation"] = result
        return result

    def candidate(self):
        ex, workspace = self.ex, self.workspace
        yield from self.result_tab(3)
        yield from ex.presentation.click(workspace.pin_baseline_button)
        yield ex.wait(lambda: workspace.snapshot.baseline_ref is not None
                      and workspace.snapshot.baseline_ref.run_id == self.runs["A"]["detail"]["run_id"],
                      "Запуск A закреплён", 10)
        before = deepcopy(self.host.sequence_configuration())
        control = self.host.sequence_parameter_widget("minimum_gap")
        yield from parameter_space(self, control)
        yield from enter_number(ex, control, 3)
        yield ex.wait(lambda: self.host.sequence_configuration()["params"]["minimum_gap"] == 3,
                      "Владелец принял новый минимальный интервал", 10)
        expected = deepcopy(before)
        expected["params"]["minimum_gap"] = 3
        after = self.host.sequence_configuration()
        handoff = self.workspace.inline_settings.handoff
        current_input = handoff.input_snapshot
        ex.final_evidence["sequence_candidate_input_check"] = dict(
            before_configuration=before, after_configuration=after,
            configuration_unchanged_except_gap=after == expected,
            original_snapshot_id=self.frozen.snapshot_id, current_snapshot_id=current_input.snapshot_id,
            current_request_revision=handoff.request.request_revision,
            original_frame_count=len(self.frozen.entries), current_frame_count=len(current_input.entries),
            exact_entries_equal=current_input.entries == self.frozen.entries,
            timeline_equal=(current_input.timeline_id, current_input.timeline_revision)
                == (self.frozen.timeline_id, self.frozen.timeline_revision),
            frozen_snapshot_equal=current_input == self.frozen)
        if after != expected:
            raise AssertionError("Editing minimum_gap changed another execution setting")
        if current_input != self.frozen:
            raise SequenceDemoOwnerGap("Sequence replaced the original frozen input before run B")
        ex.final_evidence["sequence_parameters_b"] = yield from show_parameter(
            self, self.host.sequence_parameter_widget("minimum_gap"), "sequence-parameters-b")
        result = yield from self.run("B", 3, self.truth["boundary_frames"])
        self.ex.final_evidence["sequence_ab"] = verify_pair(self.runs["A"], self.runs["B"])
        return result

    def compare(self):
        ex, workspace = self.ex, self.workspace
        yield from self.result_tab(1)
        yield from self.select_frame(9, plot=True)
        yield from self.result_tab(3)
        yield ex.wait(lambda: workspace.snapshot.sample_comparison is not None
                      and workspace.snapshot.sample_comparison.status.value == "ready",
                      "Готово сравнение A/B для выбранного исходного кадра", 15)
        snapshot = workspace.snapshot
        if snapshot.comparison.status.value != "ready" or not snapshot.comparison.input_compatible:
            raise AssertionError("Native A/B comparison is not exact-input ready")
        comparison = snapshot.sample_comparison
        boundary = next((value for value in comparison.values if value.column.path == "boundary"), None)
        if boundary is None or boundary.baseline_value is not False or boundary.candidate_value is not True:
            raise AssertionError("A/B comparison did not publish the real changed boundary decision")
        yield from show_result(self, workspace.compare_sample_table, "ab-values")
        if not workspace.compare_sample_table.isVisible():
            raise AssertionError("Native A/B boundary values are not visible")
        receipt = dict(**verify_pair(self.runs["A"], self.runs["B"]),
                       sample_comparison=presentation_evidence(comparison), boundary_false_to_true=True,
                       native_values_visible=workspace.compare_sample_table.isVisible(),
                       save_experiment_enabled=workspace.save_experiment_button.isEnabled())
        ex.final_evidence["sequence_comparison"] = receipt
        yield ex.settle(ex.presentation.timing.result_hold)
        receipt["screenshot"] = ex.screenshot("sequence-ab-comparison")
        return [receipt]

    def restore_parameters(self):
        self.workspace.inline_settings.release()
        index = self.host.provider_box.findData(self.previous_provider)
        if index >= 0:
            self.host.provider_box.setCurrentIndex(index)
        for name, value in self.previous_configuration["params"].items():
            widget = self.host.sequence_parameter_widget(name)
            if widget is not None:
                if hasattr(widget, "setChecked"):
                    widget.setChecked(value)
                elif hasattr(widget, "set_value"):
                    widget.set_value(value)
                else:
                    widget.setValue(value)
        self.host.set_sequence_settings_direction(self.previous_configuration["direction"])
        index = self.host.scope_box.findData(self.previous_scope)
        if index >= 0:
            self.host.scope_box.setCurrentIndex(index)
        for name, value in self.previous_numbers.items():
            getattr(self.host, name).setValue(value)

    def restore_mode(self):
        combo = self.selector.program_mode_combo
        if combo.currentData() != self.previous_mode:
            index = combo.findData(self.previous_mode)
            if index < 0:
                raise RuntimeError("Original program mode is no longer selectable")
            combo.setCurrentIndex(index)

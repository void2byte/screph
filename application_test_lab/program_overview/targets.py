"""Real, finite UI targets and view-only navigation for overview speech cues."""

from PySide6.QtCore import QCoreApplication, QPointF, QRectF
from PySide6.QtWidgets import QToolButton

from .focus import FOCUS_KEYS, resolve_target as resolve_control


class CanvasRegion:
    """Reproject a saved object's bounds on every cursor/highlight update."""

    def __init__(self, view, element, name):
        self.view, self.element, self.name = view, element, name
        self.widget = view

    def rect(self):
        item = self.element
        return QRectF(self.view.map_canvas_to_widget(QPointF(item.x1, item.y1)),
                      self.view.map_canvas_to_widget(QPointF(item.x2, item.y2))).normalized().toAlignedRect()

    def mapTo(self, parent, point):
        return self.widget.mapTo(parent, point)

    def isVisible(self):
        return self.widget.isVisible()

    def isEnabled(self):
        return self.widget.isEnabled()

    def objectName(self):
        return self.name


def _visible(*widgets):
    """Explicit simple/advanced presentation alternatives of the same control."""
    return next((widget for widget in widgets if widget is not None and widget.isVisible()), None)


def resolve_target(nav, key):
    ex, selector = nav.ex, nav.selector
    if key in {"image", "search_region", "sample_region"}:
        nav._activate_selector()
        selector.capture_dock.hide()
        yield from nav._fit_canvas()
        if key == "image":
            return ex.scene.view
        elements = sorted(ex.canvas.elements_map.values(),
                          key=lambda item: (item.x2 - item.x1) * (item.y2 - item.y1), reverse=True)
        if len(elements) < 2:
            raise RuntimeError(QCoreApplication.translate(
                "ApplicationTestLabCatalog", "В обзорном проекте нет области поиска и образца"))
        return CanvasRegion(ex.scene.view, elements[0 if key == "search_region" else 1], key)

    if key.startswith("capture_"):
        nav._select_capture_page(selector.screen_capture_widget)
        ui = selector.screen_capture_widget.controller.view.ui_manager
        if key == "capture_scope":
            yield from nav.show_capture_scope()
        return {"capture_source": lambda: ui.source_panel.source_type_combo,
                "capture_timeline": lambda: ui.capture_bar,
                "capture_scope": lambda: ui.source_panel.scope_picker.scope_combo}[key]()
    if key == "processing_preview":
        # The introductory scene does not run CV. Show a real mask from the
        # copied project instead of pointing at an empty calculation preview.
        from .saved_mask import saved_mask_preview
        return (yield from saved_mask_preview(nav))
    if key.startswith("processing_") or key == "explicit_run":
        nav._select_capture_page(selector.cv_panel_scroll)
        if key in FOCUS_KEYS:
            return resolve_control(selector, key)
        return selector.cv_panel_widget.single_method_box
    if key in {"feature_owner", "feature_source"}:
        from .feature_metadata import feature_metadata
        return (yield from feature_metadata(nav, key.removeprefix("feature_")))
    if key in {"saved_assets", "feature_assets", "feature_preview", "feature_details"}:
        panel = selector.feature_assets_review_widget
        nav._select_capture_page(panel)
        return {"saved_assets": panel.assets_tree, "feature_assets": panel.assets_tree,
                "feature_preview": panel.preview_label, "feature_details": panel.details_view}[key]
    if key in {"object_tree", "object_graph"}:
        info = selector.info_panel_widget
        nav._activate_selector()
        selector.info_dock_tabs.show_information()
        info.tabs.setCurrentWidget(info.elements_tab)
        info.element_tree_tabs.setCurrentWidget(info.element_tree_block if key == "object_tree" else info.graph_block)
        return info.element_tree if key == "object_tree" else info.element_graph
    if key in FOCUS_KEYS:
        return resolve_control(selector, key)
    if key in {"creation_shape", "relation_tool", "selection_tool"}:
        nav.expand_tools()
        if key == "creation_shape":
            return selector.tools_panel.findChild(QToolButton, "ToolsPanelShapeButton_rect")
        return selector.tools_panel.mode_buttons["relation" if key == "relation_tool" else "select"]
    if key in {"inspector_source", "histogram", "inspector_tabs"}:
        inspector = selector.image_analysis_widget
        return {"inspector_source": inspector.histogram_widget.source_badge,
                "histogram": inspector.histogram_widget, "inspector_tabs": inspector.tabs.tabBar()}[key]
    if key.startswith("sequence_"):
        selector.sequence_dock_tab_binder.activate()
        yield ex.settle(.2)
        seq = selector.sequence_workspace
        return {"sequence_timeline": seq.timeline_title, "sequence_scope": seq.scope_label,
                "sequence_methods": seq.method_list}[key]
    if key.startswith("dataset_") or key == "new_dataset":
        workspace = selector.learning_workspace
        panel = workspace.dataset_panel
        return {"new_dataset": lambda: workspace.workspace_toolbar.widgetForAction(workspace.new_dataset_action),
                "dataset_selector": lambda: panel.dataset_combo,
                "dataset_import": lambda: _visible(workspace.add_data_button,
                    workspace.workspace_toolbar.widgetForAction(workspace.import_files_action)),
                "dataset_classes": lambda: panel.add_class_button,
                "dataset_samples": lambda: panel.sample_view}[key]()
    if key.startswith("training_"):
        panel = selector.learning_workspace.training_panel
        panel.workspace_tabs.setCurrentWidget(panel.results_scroll if key == "training_results" else panel.setup_scroll)
        yield ex.settle(.2)
        return {"training_model": lambda: panel.model_selector,
                "training_parameters": lambda: _visible(panel.simple_preset_combo, panel.epochs_spin),
                "training_device": lambda: _visible(panel.simple_device_combo, panel.device_combo),
                "training_results": lambda: panel.workspace_tabs.tabBar()}[key]()
    if key.startswith("agent_"):
        views = nav._agent_window.views
        return {"agent_model": lambda: views.llm_model_selector,
                "agent_context": lambda: views.context_chips_label,
                "agent_task": lambda: views.task_edit}[key]()
    if key.startswith("code_"):
        code = ex.host.codegen_widget
        return {"code_file": lambda: code.code_tab_file_label,
                "code_editor": lambda: code.result_text.widget(),
                "code_project": lambda: code.project_tabs.tabBar(),
                "code_task": lambda: code.chat_input}[key]()
    if key.startswith("runtime_"):
        window = selector._run_inspection_window
        return {"runtime_target": window.target_list, "runtime_source": window.source_selector.source_label,
                "runtime_status": window.target_status, "runtime_viewport": window.viewport_title}[key]
    if key.startswith("help_"):
        docs = nav.main_window.documentation_tab
        if key == "help_demonstrations":
            docs.content_tabs.setCurrentWidget(docs.demonstrations_group)
            yield ex.settle(.2)
            return docs.demonstrations_group
        return docs.nav_tree if key == "help_topics" else docs.browser
    raise ValueError(f"Unknown overview cue target: {key}")

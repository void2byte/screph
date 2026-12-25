"""A real task-catalog draft, editable color chain and intermediate result views."""
from copy import deepcopy
import json

import numpy as np
from PySide6.QtCore import QCoreApplication, QObject, QPoint, Qt
from PySide6.QtTest import QTest
from shiboken6 import isValid

from screen_selector.cv.panel.constants import MODE_KEY_ROLE
from screen_selector.cv.pipeline.models import serialize_pipeline_spec
from ..guided_tour.cv_pipeline import CVPipelineChapter, verify_graph_layout
from ..guided_tour.mask_focus import _mask_tile, _tile_preview
from ..guided_tour.visibility import input_point, reveal_item
from .evidence import digest, verify_photo
from .navigation import AppliedCVNavigation
from .workflows_content import COLOR_SCENES


def verify_color_chain(expected, packet):
    """Validate actual linear dispatch, its complete stage trace and owner publication."""
    request, result, publication, shown_mask = packet
    if not result.ok or result.value is None or result.value.request is not request:
        raise AssertionError("Нет успешного ответа именно этой цепочки")
    if not publication or not publication.accepted:
        raise AssertionError("CV owner отклонил результат цепочки")
    if (request.mode != "Pipeline" or request.ui_mode != "pipeline_linear"
            or not request.force_save or request.live_preview or request.is_full_image
            or request.method_flow_json
            or not result.request.job_id or request.owner_id != expected["owner"]
            or request.context_revision != expected["context"]
            or tuple(request.roi_rect) != expected["rect"]
            or request.execution_recipe().lineage != expected["lineage"]
            or request.execution_recipe_hash != publication.execution_recipe_hash
            or json.loads(request.pipeline_json) != expected["pipeline"]
            or not np.array_equal(request.image, expected["image"])
            or request.roi_input_token() != expected["token"]):
        raise AssertionError("Источник, область или recipe цепочки изменились")
    stages = expected["pipeline"]["steps"]
    if [step["type"] for step in stages] != ["hsv_mask", "morph", "extract_contours"]:
        raise AssertionError("Ожидалась цепочка HSV → Morph → Contours")
    trace = result.value.frame.metrics.get("pipeline_steps", [])
    if ([(row.get("id"),row.get("type")) for row in trace] != [(step["id"],step["type"]) for step in stages]
            or any(row.get("status") != "ok" or row.get("stop_pipeline")
                   or row.get("source_identity_stable") is not True for row in trace)):
        raise AssertionError("Нет успешного выполнения всех трёх шагов")
    mask = result.value.frame.mask
    if (not isinstance(mask,np.ndarray) or mask.dtype != np.uint8
            or mask.shape != expected["image"].shape[:2] or not np.isin(mask,(0,255)).all()
            or not np.array_equal(mask, shown_mask)):
        raise AssertionError("Показанная маска отличается от настоящего результата цепочки")
    return mask.copy(), trace


class PipelineCleanupBridge(QObject):
    """The guided chapter's cleanup protocol, with overview evidence as owner."""
    def __init__(self, ex):
        super().__init__(ex)
        self.panel = ex.panel
        self.selector = ex.selector
        self.context = ex.context
        self.metadata = ex.final_evidence
        self._execution = ex

    def set_host(self, host):
        self._execution.set_host(host)


class ColorWorkflow(AppliedCVNavigation):
    def __init__(self, ex):
        super().__init__(ex)
        self.editor = self.panel.pipeline_editor
        self.linear = self.editor.linear_editor
        self.catalog = self.step_dialog = self.gallery = None
        # The existing pipeline chapter owns comprehensive persistence restoration.
        self.pipeline_bridge = PipelineCleanupBridge(ex)
        self.pipeline_cleanup = CVPipelineChapter(self.pipeline_bridge)
        owner = self.pipeline_cleanup
        owner.store = self.panel.context_ports.settings.parameter_store
        owner.saved = dict(spec=deepcopy(self.editor.get_spec()),
            cv_panel=deepcopy(owner.store.get_setting("cv_panel",{},expected_type=dict)),
            repository=self.panel.pipeline_artifact_repository,
            preset_expanded=self.linear.presets_group.isExpanded(),
            preset_data=deepcopy(self.linear.preset_box.currentData()),
            method_cache=deepcopy(getattr(self.panel,"_method_params_by_mode",None)))

    def prepare(self, surface):
        if surface not in {item.surface for item in COLOR_SCENES}:
            raise ValueError("Неизвестная сцена цветовой цепочки")
        yield from super().prepare(self.definition.scenes[0].surface)
        self.surface = surface

    def present(self, surface):
        if surface != self.surface:
            raise RuntimeError("Сцена не подготовлена")
        action = surface.rsplit(".",1)[1]
        handlers = dict(source=self.source,agent=self.agent,region=self.region,task=self.task,
                        chain=lambda: self.calculate("initial"),edit=self.edit,
                        stages=self.stages,graph=self.graph,result=self.result)
        return (yield from handlers[action]())

    def agent(self):
        from ..recorded_agent_demo.presentation import show_recorded_agent
        return (yield from show_recorded_agent(self.ex,"color"))

    def task(self):
        ex,p = self.ex,self.ex.presentation
        yield from p.processing_view(self.panel, "pipeline_graph")
        def catalog_opened():
            self.catalog = self.editor._task_catalog_dialog
            if self.catalog is None or not self.catalog.isVisible():
                raise RuntimeError("Каталог готовых задач не открылся")
            # Register the opened modal before the gesture's feedback pause.
            ex.context.dialog_guard.defer_dialog(self.catalog,120)
            ex.set_host(self.catalog)
        yield from p.click(self.editor.task_catalog_btn,after_click=catalog_opened)
        from screen_selector.cv.task_catalog.ui import CVTaskCatalogWidget
        widget = self.catalog.findChild(CVTaskCatalogWidget)
        yield from p.choose(widget.task_box,"cv.segment_by_color")
        yield from p.choose(widget.recipe_box,"cv.recipe.segment_by_color.hsv")
        values = dict(h_min=0,h_max=25,s_min=100,v_min=35,cleanup_kernel=3)
        for key,value in values.items():
            control = widget.parameters_widget._editors[key]
            if key == "cleanup_kernel":
                yield from p.choose(control,value)
            else:
                yield from p.click(control)
                yield from p.key(control,Qt.Key.Key_A,modifiers=Qt.KeyboardModifier.ControlModifier)
                QTest.keyClicks(control,str(value))
                yield from p.key(control,Qt.Key.Key_Tab)
        if any(widget.parameters_widget.values().get(key) != value for key,value in values.items()):
            raise AssertionError("Каталог не принял общие настройки")
        dialog = self.catalog
        from .task_replacement import confirm_catalog_replacement
        with confirm_catalog_replacement(p, widget, self.editor) as confirmation:
            yield from p.click(widget.create_button,after_click=lambda: ex.set_host(ex.selector))
        yield ex.wait(lambda: not isValid(dialog) or not dialog.isVisible(),"Каталог открыл настоящую цепочку",10)
        ex.context.dialog_guard.release_dialog(dialog)
        self.catalog = None
        payload = serialize_pipeline_spec(self.editor.get_spec())
        if [step["type"] for step in payload["steps"]] != ["hsv_mask","morph","extract_contours"]:
            raise AssertionError("Готовая задача открыла другую схему")
        return [{"task_id":"cv.segment_by_color","recipe_id":"cv.recipe.segment_by_color.hsv",
                 "parameters":values,"pipeline":payload,"draft_replacement":confirmation}]

    def calculate(self, key):
        ex,jobs = self.ex,self.panel.context_ports.jobs
        yield from ex.presentation.processing_view(self.panel, "pipeline_linear")
        snapshot = self.panel.context_ports.input.capture_selected_roi(self.panel)
        if snapshot is None or snapshot.lineage != self.lineage:
            raise AssertionError("Изменился фотографический вход")
        expected = dict(owner=self.panel.execution_context.owner_id,
                        context=self.panel.current_selection_context_token().stable_key,
                        rect=tuple(snapshot.rect),lineage=snapshot.lineage,
                        token=snapshot.roi_input_token_payload(),image=self.input_pixels.copy(),
                        pipeline=serialize_pipeline_spec(self.editor.get_spec()))
        packets = []
        link = jobs.completed.connect(lambda request,result,publication:
               packets.append((request,result,publication,np.array(self.panel.last_mask,copy=True))),
               Qt.ConnectionType.DirectConnection)
        try:
            yield from ex.presentation.click(self.panel.apply_now_btn)
            yield ex.wait(lambda: bool(packets) and not jobs.is_running,"Опубликован результат всей цепочки",35)
        finally:
            QObject.disconnect(link)
        if len(packets) != 1:
            raise AssertionError("За один запуск получено несколько результатов")
        mask,trace = verify_color_chain(expected,packets[0])
        checks = verify_photo(mask,self.contract,final=key == "adjusted",
                              previous=self.runs.get("initial",{}).get("mask"))
        element = ex.scene.canvas.elements_map[self.element_id]
        if not element.image_series or not element.image_series[-1].cv_run_id:
            raise AssertionError("Цепочка не сохранила результат у области")
        run_id = element.image_series[-1].cv_run_id
        job_id = packets[0][1].request.job_id
        self.runs[key] = dict(mask=mask,run_id=run_id,job_id=job_id,pipeline=expected["pipeline"])
        evidence = dict(phase=key,cv_run_id=run_id,job_id=job_id,
                        recipe_hash=packets[0][0].execution_recipe_hash,stage_trace=trace,
                        pipeline=expected["pipeline"],independent_checks=checks,
                        source_file_sha256=self.asset.provenance["sha256"])
        ex.final_evidence.setdefault("color_workflow_runs",[]).append(evidence)
        yield from ex.presentation.choose(self.panel.preview_selection_controls.combo,"final")
        yield from ex.presentation.point(self.panel.preview)
        self.verify_preview(mask)
        return [evidence]

    def edit(self):
        ex,p = self.ex,self.ex.presentation
        step = next(step for step in self.editor.get_spec().steps if step.type == "hsv_mask")
        before = serialize_pipeline_spec(self.editor.get_spec())
        yield from p.click(self.linear._step_cards[step.id].settings_btn)
        self.step_dialog = self.linear._step_settings_windows.get(step.id)
        if self.step_dialog is None:
            raise RuntimeError("Настройки шага HSV не открылись")
        ex.set_host(self.step_dialog)
        control = self.step_dialog._widgets["h_max"]
        spin = control.primary_widget()
        yield from p.click(spin)
        yield from p.key(spin,Qt.Key.Key_A,modifiers=Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(spin,spin.textFromValue(8))
        yield from p.key(spin,Qt.Key.Key_Tab)
        yield ex.wait(lambda: self.linear._get_step_by_id(step.id).params.get("h_max") == 8,
                      "Первый шаг принял границу оттенка",5)
        yield from p.key(self.step_dialog,Qt.Key.Key_Escape)
        ex.set_host(ex.selector)
        self.step_dialog = None
        after = serialize_pipeline_spec(self.editor.get_spec())
        for original,current in zip(before["steps"],after["steps"],strict=True):
            expected = deepcopy(original)
            if original["type"] == "hsv_mask":
                expected["params"]["h_max"] = 8
            if expected != current:
                raise AssertionError("Изменение HSV затронуло другие параметры или шаги")
        return (yield from self.calculate("adjusted"))

    def close_gallery(self):
        window = self.gallery
        if window is not None and isValid(window) and window.isVisible():
            yield from self.ex.presentation.click(window.close_button,
                       after_click=lambda: self.ex.set_host(self.ex.selector))
            yield self.ex.wait(lambda: not isValid(window) or (
                not window.isVisible() and window._attached_editor is None),
                QCoreApplication.translate("ApplicationTestLabCatalog",
                    "Окно схемы закрыто, редактор возвращён в панель"),5)
        self.ex.set_host(self.ex.selector)
        self.gallery = None

    def release_gallery(self):
        """Restore the reparented editor even after a failed/cancelled scene."""
        window = self.gallery
        self.ex.set_host(self.ex.selector)
        if window is not None and isValid(window):
            window.close()
        self.gallery = None

    def open_gallery(self, button, editor):
        def opened():
            self.gallery = self.panel._pipeline_stage_gallery_window
            if self.gallery is None or not isValid(self.gallery):
                raise RuntimeError(QCoreApplication.translate("ApplicationTestLabCatalog",
                    "Штатное окно схемы не открылось"))
            self.ex.set_host(self.gallery)
        yield from self.ex.presentation.click(button, after_click=opened)
        yield self.ex.wait(lambda: self.gallery.isVisible()
            and self.gallery._attached_editor is editor,
            QCoreApplication.translate("ApplicationTestLabCatalog",
                "Редактор раскрыт в штатном окне схемы"),5)

    def leave_stage_preview(self):
        # Hovering the previous card can reopen its preview after Escape. The
        # sidebar lies outside every preview; leave the cards before scrolling.
        yield from self.ex.presentation.point(self.gallery.source_label)
        QTest.mouseMove(self.gallery.source_label,
            input_point(self.gallery.source_label, self.gallery))
        yield self.ex.wait(lambda: not self.gallery._hover_popup.isVisible(),
            QCoreApplication.translate("ApplicationTestLabCatalog",
                "Превью шага закрыто перед прокруткой списка"),5)

    def stages(self):
        ex = self.ex
        try:
            yield from self.open_gallery(self.linear.stage_gallery_btn, self.linear)
            evidence = []
            for step in self.editor.get_spec().steps:
                yield from self.leave_stage_preview()
                view = self.linear.steps_list
                yield from reveal_item(ex.presentation, view,
                    lambda step=step: view.indexFromItem(self.linear._step_items[step.id]))
                card = self.linear._step_cards[step.id]
                yield from ex.presentation.click(card,position=lambda card=card: QPoint(12,card.height()-12))
                popup = self.gallery._hover_popup
                yield ex.wait(popup.isVisible,"Показан результат шага",5)
                item = next(item for item in self.gallery._items if item.stage_id == step.id)
                if item.image is None or item.image.isNull():
                    raise AssertionError("Шаг не показал свои вычисленные пиксели")
                if popup.title_label.text() != f"{item.index}. {item.title}":
                    raise AssertionError("Большое окно показывает другой шаг")
                evidence.append(dict(stage_id=step.id,type=step.type,size=[item.image.width(),item.image.height()]))
                yield ex.settle(ex.presentation.timing.result_hold)
                yield from ex.presentation.key(self.gallery,Qt.Key.Key_Escape)
            yield from self.close_gallery()
            return evidence
        finally:
            self.release_gallery()

    def graph(self):
        try:
            return (yield from self.present_graph())
        finally:
            self.release_gallery()

    def present_graph(self):
        ex,p = self.ex,self.ex.presentation
        yield from p.processing_view(self.panel, "pipeline_graph")
        host = self.editor.graph_host
        yield from self.open_gallery(self.editor.graph_stage_gallery_btn, host)
        from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
        before = serialize_graph_spec(self.editor.get_graph_spec())
        advanced_visible = host._advanced_actions_btn.isChecked()
        if not advanced_visible:
            yield from p.click(host._advanced_actions_btn)
        yield from p.click(host.auto_layout_btn)
        verify_graph_layout(before, serialize_graph_spec(self.editor.get_graph_spec()))
        if not advanced_visible:
            yield from p.click(host._advanced_actions_btn)
        yield from p.click(host.zoom_fit_btn)
        yield from p.point(host.graph_view.view)
        bounds = [item.sceneBoundingRect() for item in host.graph_view._node_items.values()]
        if any(first.intersects(second)
               for index, first in enumerate(bounds) for second in bounds[index + 1:]):
            raise AssertionError("Карточки графа перекрываются после автораскладки")
        graph = self.editor.get_graph_spec()
        types = [node.node_type for node in graph.nodes]
        if not all(kind in types for kind in ("hsv_mask","morph","extract_contours")) or not graph.edges:
            raise AssertionError("Граф не представляет текущую цветовую цепочку")
        evidence = dict(nodes=types,edges=len(graph.edges),graph_execution_demonstrated=False,
                        graph_layout_only=True,graph_nodes_do_not_overlap=True)
        yield ex.settle(ex.presentation.timing.result_hold)
        if ex.parameters["screenshots"]:
            evidence["screenshot"] = ex.screenshot("color-graph-layout")
        yield from self.close_gallery()
        return [evidence]

    def result(self):
        ex = self.ex
        yield from ex.presentation.processing_view(self.panel, "pipeline_linear")
        run = self.runs["adjusted"]
        if serialize_pipeline_spec(self.editor.get_spec()) != run["pipeline"]:
            raise AssertionError("Просмотр графа изменил исполняемую цепочку")
        yield from ex.presentation.choose(self.panel.preview_selection_controls.combo,"final")
        yield from ex.presentation.point(self.panel.preview)
        self.verify_preview(run["mask"])
        ex.selector.info_dock_tabs.show_information()
        yield ex.wait(lambda: _tile_preview(_mask_tile(ex.selector,run["run_id"])) is not None,
                      "InfoPanel показывает результат цепочки",10)
        yield from ex.presentation.point(_tile_preview(_mask_tile(ex.selector,run["run_id"])))
        yield from ex.presentation.panel_focus.restore()
        if self.framing is not None:
            self.framing.fit()
        yield from ex.presentation.point(ex.scene.view)
        return [{"run_id":run["run_id"],"mask_sha256":digest(run["mask"]),"saved_result_visible":True}]

    def close(self):
        self.release_gallery()
        for widget in (self.catalog,self.step_dialog):
            if widget is not None and isValid(widget):
                self.ex.set_host(self.ex.selector)
                self.ex.context.dialog_guard.release_dialog(widget)
                widget.close()
        self.pipeline_cleanup.close()
        super().close()

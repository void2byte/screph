"""Document viewing, lighting and optional installed OCR through existing owners."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json
import subprocess

import numpy as np
from PySide6.QtCore import QCoreApplication, QObject, Qt
from PySide6.QtWidgets import QMessageBox
from shiboken6 import isValid

from screen_selector.cv.panel.constants import MODE_KEY_ROLE
from ..guided_tour.recording import image_digest
from ..journeys.canvas_comparison import ComparisonScene
from ..lighting_demo.navigation import LightingWalkthrough, pixels_digest
from .navigation import AppliedCVNavigation
from .workflows_content import DOCUMENT_SCENES


def installed_ocr(settings):
    """Read the explicitly resolved local runtime; never install or select a fallback."""
    path = str(settings.tesseract_path or "")
    if not path or not Path(path).is_file():
        return False,"Локальный Tesseract не настроен"
    try:
        result = subprocess.run([path,"--list-langs"],capture_output=True,text=True,
                                timeout=8,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    except (OSError,subprocess.TimeoutExpired) as error:
        return False,"Tesseract не подтвердил готовность: " + str(error)
    if result.returncode or "eng" not in {line.strip() for line in result.stdout.splitlines()}:
        return False,"Английские данные OCR недоступны"
    return True,""


def inspector_source_evidence(histogram, canvas_source, photo):
    source = histogram._source
    if (source is None or source.source_ref != canvas_source.source_ref
            or source.frame_ref != canvas_source.frame_ref
            or source.context.source_image_sha256 != canvas_source.context.source_image_sha256
            or image_digest(source.image) != image_digest(photo)
            or histogram.image_item.image is None or not histogram.image_item.image.size):
        raise AssertionError("Гистограмма показывает другой исходник или не содержит данных")
    return dict(source_ref=source.source_ref,frame_ref=source.frame_ref,
                photo_sha256=image_digest(source.image),layer=histogram.source_layer(),
                histogram_samples=int(histogram.image_item.image.size),correction_applied=False)


def configured_ocr(settings_manager):
    """Inspect the selected OCR runtime without requesting an unavailable operation."""
    from runtime.dependencies.service import RuntimeDependencyService, RuntimeDependencyServiceError
    from screen_selector.cv.methods.text_ocr.settings_access import OCR_TESSERACT_PATH_KEY, TextOCRSettings
    path = settings_manager.get_setting(OCR_TESSERACT_PATH_KEY,"",expected_type=str).strip()
    if not path:
        try:
            path = RuntimeDependencyService(settings_manager=settings_manager).executable_path_for_component("ocr.runtime")
        except RuntimeDependencyServiceError as error:
            return False,"Локальный OCR не готов: " + str(error)
    return installed_ocr(TextOCRSettings(tesseract_path=path))


def verify_document_text(text):
    normalized = " ".join(str(text).upper().split())
    fields = ("MAINTENANCE", "PUMP", "2.4", "VALVE", "CLOSED", "FILTER", "2026-11", "MOTOR", "1450", "TANK", "68", "OPERATOR", "03")
    missing = [field for field in fields if field not in normalized]
    if missing:
        raise AssertionError("OCR потерял поля контрольного листа: " + ", ".join(missing))
    return {"recognized_fields":list(fields),"text":str(text)}


def verify_full_lighting_material(frame, worker_frame, request, geometry):
    """Compare the owner's typed published material with the actual worker output."""
    from screen_selector.selector.application.presentation_processing_controller import _material_to_bgr
    from vision.cv_algorithms.lighting import apply_lighting

    pixels = worker_frame.working_image
    if (frame is None or frame.status.value != "ready" or frame.material_kind != "image"
            or not frame.execution_recipe_hash
            or frame.execution_recipe_hash != request.execution_recipe_hash
            or tuple(frame.geometry) != tuple(geometry)
            or frame.source_revision != request.execution_recipe().lineage.source_revision
            or frame.context_revision != request.execution_recipe().lineage.context_revision
            or frame.material_revision <= 0 or frame.applied_pipeline_revision <= 0
            or pixels is None or pixels.shape[:2] != (geometry[1],geometry[0])):
        raise AssertionError("Рабочее окно содержит не результат полного изображения")
    published = _material_to_bgr(frame.material_payload,frame.pixel_format,
                                 expected_geometry=tuple(geometry))
    expected,_metrics = apply_lighting(request.image,**json.loads(request.params_json))
    if (not np.array_equal(published,pixels) or not np.array_equal(pixels,expected)):
        raise AssertionError("Пиксели рабочего окна не совпадают с результатом освещения")
    return published


class DocumentWorkflow(AppliedCVNavigation):
    def __init__(self, ex):
        super().__init__(ex)
        self.lighting_owner = None
        self.comparison = None
        self.ocr_evidence = None
        self.ocr_readiness = None
        self.ocr_notice = None
        self.lighting_preparation = []
        self.panes_evidence = []

    def prepare(self, surface):
        if surface not in {item.surface for item in DOCUMENT_SCENES}:
            raise ValueError("Неизвестная сцена документа")
        if surface == "document.threshold":
            yield from self.acknowledge_ocr_notice()
        yield from super().prepare(self.definition.scenes[0].surface)
        self.surface = surface
        if surface == "document.lighting":
            self.lighting_owner = owner = LightingWalkthrough(self)
            owner.original_controls = {name:getattr(self.panel,name).isChecked() for name in self.checks}
            from ..lighting_demo.roi_result import select_roi
            owner.element = yield from select_roi(self)
            self.lighting_preparation = yield from owner.open()
            yield from owner._number("contrast",1.15)
            yield from owner._number("gamma",.9)
            owner.manual = owner.dialog.get_params()
            self.lighting_params = dict(owner.manual)
            yield from self.ex.presentation.choose(owner.dialog.mode_box,"wipe")
            yield from owner._preview()
        elif surface == "document.panes":
            if self.lighting_owner.result_window is not None:
                self.lighting_owner.result_window.close()
                self.ex.set_host(self.ex.selector)
            self.panes_evidence = yield from self.create_working_view()
        elif surface == "document.ocr":
            yield from self.probe_ocr()
            if not self.ocr_readiness[0]:
                self.show_ocr_unavailable()
        elif surface == "document.threshold":
            self.ex.selector.capture_dock.show()
        elif surface == "document.result":
            self.close_ocr_notice()
            self.ex.selector.capture_dock.hide()

    def scene_defaults(self, surface, defaults):
        if (surface == "document.result" and self.ocr_evidence is not None
                and not self.ocr_evidence["ocr_executed"]):
            # Reuse the existing conditional clip, whose prepared voice exists.
            defaults = {**defaults, "speech_text": QCoreApplication.translate(
                "ApplicationTestLabCatalog", DOCUMENT_SCENES[8].speech_text)}
        return defaults

    def present(self, surface):
        if surface != self.surface:
            raise RuntimeError("Сцена не подготовлена")
        action = surface.rsplit(".",1)[1]
        handlers = dict(source=self.source,agent=self.agent,region=self.region,lighting=self.lighting,
                        panes=self.panes,threshold=self.threshold,clean=self.adjust,
                        ocr=self.ocr,result=self.result,inspector=self.inspector)
        return (yield from handlers[action]())

    def agent(self):
        from ..recorded_agent_demo.presentation import show_recorded_agent
        return (yield from show_recorded_agent(self.ex,"document"))

    def inspector(self):
        ex = self.ex
        widget = ex.selector.image_analysis_widget
        tabs = ex.selector.capture_tabs
        index = tabs.indexOf(widget)
        original = widget.tabs.currentIndex()
        ex.defer(widget.tabs.setCurrentIndex,original)
        yield from ex.presentation.click(tabs.tabBar(),position=lambda:tabs.tabBar().tabRect(index).center())
        tone = widget.tabs.indexOf(widget.tone_profile_page)
        yield from ex.presentation.click(widget.tabs.tabBar(),position=lambda:widget.tabs.tabBar().tabRect(tone).center())
        histogram = widget.histogram_widget
        yield ex.wait(lambda:histogram.isEnabled() and histogram._source is not None,
                      "Гистограмма получила фотографию документа",10)
        evidence = inspector_source_evidence(histogram,ex.scene.canvas.image_source,self.asset.image)
        yield from ex.presentation.point(histogram)
        yield from ex.presentation.point(histogram.source_badge)
        ex.final_evidence["document_inspector"] = evidence
        # Return to the existing processing scope before its lighting workflow.
        processing = tabs.indexOf(ex.selector.cv_panel_scroll)
        yield from ex.presentation.click(tabs.tabBar(),position=lambda:tabs.tabBar().tabRect(processing).center())
        return [evidence]

    def lighting(self):
        ex = self.ex
        owner = self.lighting_owner
        yield from ex.presentation.point(owner.dialog.image_view)
        yield ex.settle(ex.presentation.timing.result_hold)
        yield from owner.prepare("lighting_apply")
        applied = yield from owner.apply()
        return [*self.lighting_preparation,
                {"action":"compare","modes":["wipe"],"params":self.lighting_params},*applied]

    def panes(self):
        yield from self.comparison.point_pair()
        return self.panes_evidence

    def create_working_view(self):
        ex,p = self.ex,self.ex.presentation
        if self.framing is not None:
            self.framing.close()
        self.comparison = scene = ComparisonScene(ex)
        scene.source_digest = image_digest(self.asset.image)
        canvas = ex.selector.canvas_controller
        scene.markup_before = (tuple(canvas.elements_map),tuple(canvas.features_map),tuple(canvas.edges_map))
        yield from scene.split()
        yield from scene.open_settings()
        bar = scene.dialog.tabs.tabBar()
        yield from p.click(bar,position=lambda:bar.tabRect(scene.dialog.processing_tab_index).center())
        yield from p.click(scene.dialog.processing_create_button)
        scene.presentation_id = scene.presentations.assignment(scene.pane_id)
        if scene.presentation_id in scene.initial_specs:
            raise AssertionError("Второе окно не создало собственное рабочее представление")
        personal = scene.panel = ex.selector.presentation_processing_stack.panel_for(scene.presentation_id)
        if personal is None:
            raise AssertionError("У рабочего представления нет своей обработки")
        yield from p.choose(personal.mode_box,"single_method",role=MODE_KEY_ROLE)
        yield from p.choose(personal.single_method_box,"Lighting",role=MODE_KEY_ROLE)
        original_panel = self.panel
        self.panel = personal
        try:
            for name in ("contrast","gamma"):
                yield from self.parameter(name,self.lighting_params[name])
        finally:
            self.panel = original_panel
        full_input = personal.context_ports.input.capture_full_material(personal)
        if full_input is None:
            raise AssertionError("Рабочее представление не предоставило полный источник")
        outcomes = []
        connection = personal.context_ports.jobs.completed.connect(
            lambda request,result,publication:outcomes.append((request,result,publication)))
        try:
            yield from p.click(personal.apply_btn)
            yield ex.wait(lambda:bool(outcomes) and not personal.context_ports.jobs.is_running,
                          "Освещение полного изображения опубликовано в рабочем представлении",35)
        finally:
            QObject.disconnect(connection)
        request,result,publication = outcomes[-1]
        if (len(outcomes) != 1 or not result.ok or result.value is None
                or result.value.request is not request or not publication or not publication.accepted
                or request.mode != "Lighting" or request.live_preview
                or not request.is_full_image or request.owner_id != f"presentation:{scene.presentation_id}"
                or request.execution_recipe_hash != publication.execution_recipe_hash
                or request.execution_recipe().lineage != full_input.lineage
                or not np.array_equal(request.image,full_input.image)):
            raise AssertionError("Рабочее представление не подтвердило настоящий запуск освещения")
        frame = scene.presentations.frame(scene.presentation_id)
        pixels = verify_full_lighting_material(frame,result.value.frame,request,
                                               (self.asset.image.width(),self.asset.image.height()))
        yield from scene.close_settings()
        ex.selector.capture_dock.hide()
        # The source's old size hint otherwise leaves the new view as a narrow
        # strip. Give both photographs equal room before fitting their images.
        for splitter in scene.workspace.splitters():
            sizes = splitter.sizes()
            if len(sizes) == 2:
                total = sum(sizes)
                splitter.setSizes([total // 2,total - total // 2])
        yield ex.settle(ex.presentation.timing.feedback)
        yield from p.click(scene.workspace.fit_all_button)
        yield from scene.point_pair()
        if image_digest(canvas.image_source.image) != scene.source_digest:
            raise AssertionError("Рабочее представление изменило исходную фотографию")
        evidence = dict(presentation_id=scene.presentation_id,material_kind="image",
                        source_unchanged=True,full_image_size=list(pixels.shape[1::-1]),
                        output_sha256=pixels_digest(pixels),recipe_hash=frame.execution_recipe_hash,
                        source_and_result_visible=True)
        ex.final_evidence["document_working_view"] = evidence
        return [evidence]

    def threshold(self):
        ex,p = self.ex,self.ex.presentation
        ex.set_host(ex.selector)
        # Re-enter the source pane with a real click on the authored region.
        x,y,w,h = self.contract.roi
        yield from p.click(ex.scene.view,position=lambda:ex.scene.point(x+w/2,y+h/2))
        yield from self.configure()
        return (yield from self.first())

    def probe_ocr(self):
        ex = self.ex
        executor = ThreadPoolExecutor(max_workers=1,thread_name_prefix="document-ocr-readiness")
        probe = executor.submit(configured_ocr,ex.selector.settings_manager)
        try:
            yield ex.wait(probe.done,"Проверена готовность локального OCR",25)
            self.ocr_readiness = probe.result()
        finally:
            executor.shutdown(wait=False,cancel_futures=True)

    def show_ocr_unavailable(self):
        from ui_common import notifications
        self.ocr_notice = notifications.information(self.ex.selector,
            QCoreApplication.translate("ApplicationTestLabCatalog", "Распознавание недоступно"),
            QCoreApplication.translate("ApplicationTestLabCatalog",
                "Локальный движок OCR или английский язык недоступен. "
                "В этом показе текст не получен. Сохранённая маска подготовки остаётся доступна."))
        self.ex.context.dialog_guard.defer_dialog(self.ocr_notice,45)
        self.ex.set_host(self.ocr_notice)

    def close_ocr_notice(self):
        if self.ocr_notice is not None and isValid(self.ocr_notice):
            self.ex.context.dialog_guard.release_dialog(self.ocr_notice)
            self.ocr_notice.close()
        self.ocr_notice = None
        self.ex.set_host(self.ex.selector)

    def acknowledge_ocr_notice(self):
        # The preceding scene has finished its narration before this transition.
        notice = self.ocr_notice
        if notice is None:
            return
        ex = self.ex
        acknowledged = False
        if isValid(notice) and notice.isVisible():
            yield from ex.presentation.click(notice.button(QMessageBox.StandardButton.Ok),
                after_click=lambda: ex.set_host(ex.selector))
            yield ex.wait(lambda: not isValid(notice) or not notice.isVisible(),
                QCoreApplication.translate("ApplicationTestLabCatalog", "Уведомление OCR закрыто"), 5)
            acknowledged = True
        self.close_ocr_notice()
        ex.final_evidence["document_ocr_notice"] = dict(
            acknowledged=acknowledged, notice_closed=True, before_scene="document.threshold")

    def ocr(self):
        ex,p = self.ex,self.ex.presentation
        available,reason = self.ocr_readiness
        if not available:
            yield from p.point(self.ocr_notice.button(QMessageBox.StandardButton.Ok))
            self.ocr_evidence = {"ocr_executed":False,"reason":reason,"prepared_mask_retained":True,
                                 "unavailable_notice_visible":self.ocr_notice.isVisible()}
            ex.final_evidence["document_ocr"] = self.ocr_evidence
            return [self.ocr_evidence]
        yield from p.processing_method(self.panel, "Text / OCR")
        for name,value in dict(psm=6,oem=3,scale=1,conf_min=30).items():
            yield from self.parameter(name,value)
        yield from self.parameter("preprocess","adaptive")
        yield from self.parameter("language","eng")
        jobs = self.panel.context_ports.jobs
        outcomes = []
        connection = jobs.completed.connect(lambda request,result,publication:
                     outcomes.append((request,result,publication)))
        snapshot = self.panel.context_ports.input.capture_selected_roi(self.panel)
        try:
            yield from p.click(self.panel.apply_now_btn)
            yield ex.wait(lambda:bool(outcomes) and not jobs.is_running,"Локальный OCR вернул поля листа",35)
        finally:
            QObject.disconnect(connection)
        request,result,publication = outcomes[-1]
        if (not result.ok or result.value is None or not publication or not publication.accepted
                or request.mode != "Text / OCR" or request.live_preview or not request.force_save
                or snapshot is None or request.execution_recipe().lineage != snapshot.lineage
                or request.execution_recipe_hash != publication.execution_recipe_hash
                or tuple(request.roi_rect) != tuple(snapshot.rect)
                or not np.array_equal(request.image,self.input_pixels)):
            raise AssertionError("OCR не подтвердил настоящий вход и публикацию")
        self.ocr_evidence = {"ocr_executed":True,"provider":"installed_tesseract",
                             "job_id":result.request.job_id,"recipe_hash":request.execution_recipe_hash,
                             **verify_document_text(result.value.frame.text)}
        ex.final_evidence["document_ocr"] = self.ocr_evidence
        yield from p.point(self.panel.preview)
        return [self.ocr_evidence]

    def result(self):
        ex = self.ex
        if self.comparison is not None:
            yield from self.comparison.point_pair()
        # Keep the accepted threshold's exact persisted record visible even if
        # a later OCR run changed the current operation/preview.
        from ..guided_tour.mask_focus import _mask_tile,_tile_preview
        run = self.runs["adjusted"]
        ex.selector.info_dock_tabs.show_information()
        yield ex.wait(lambda:_tile_preview(_mask_tile(ex.selector,run["run_id"])) is not None,
                      "Сохранённая маска подготовки доступна справа",10)
        yield from ex.presentation.point(_tile_preview(_mask_tile(ex.selector,run["run_id"])))
        return [{"threshold_run_id":run["run_id"],"ocr":self.ocr_evidence,
                 "working_view":ex.final_evidence.get("document_working_view",{})}]

    def close(self):
        self.close_ocr_notice()
        if self.lighting_owner is not None:
            self.lighting_owner.close()
        if self.comparison is not None:
            self.comparison.close()
        super().close()

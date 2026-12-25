"""Author coin markup through Canvas gestures, then save its actual CV result."""
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QAbstractButton, QComboBox, QDialogButtonBox, QInputDialog, QLineEdit, QToolButton
from shiboken6 import isValid

from ..demo_timing import emit_timing
from ..guided_tour.overlay import CanvasTarget
from ..guided_tour.recording import image_digest
from ..guided_tour.video_import import _ModalClick
from ..lighting_demo.navigation import _ModalGestureOwner
from .navigation import AppliedCVNavigation
from screen_selector.selector.domain.models import EdgeType
from screen_selector.selector.ui.tools.panel_components.tool_options import configure_relation_type


def verify_saved_coin_authoring(package, expected, photo_digest):
    from PySide6.QtGui import QImage
    from screen_selector.cv.delivery_contracts import project_cv_delivery_profile
    from ..guided_tour.project_code_evidence import owned_file
    if project_cv_delivery_profile(package.payload).mode != "parameters":
        raise AssertionError("Проект монет сохранил неверный профиль поставки CV")
    source = owned_file(Path(package.project_dir),package.base_screenshot_rel_path)
    if image_digest(QImage(str(source))) != photo_digest:
        raise AssertionError("Сохранённый проект потерял исходную фотографию монет")
    for section, subjects in expected.items():
        rows = {str(row["id"]):row for row in package.payload[section]}
        for identity, fields in subjects.items():
            row = rows.get(str(identity))
            if row is None:
                raise AssertionError("Сохранённый проект потерял геометрию или связь разметки монет")
            for key,value in fields.items():
                actual=row.get(key)
                if key == "geometry" and isinstance(actual,dict):
                    actual={name:item for name,item in actual.items() if name != "source"}
                if actual != value:
                    raise AssertionError("Сохранённый проект потерял геометрию или связь разметки монет")
    return dict(delivery_mode="parameters",original_photo_sha256=photo_digest,
                element_ids=list(expected["gui_elements"]),feature_ids=list(expected["image_features"]),
                edge_ids=list(expected["edges"]))


def verify_feature_crop(path, photo, bounds, *, output):
    from PySide6.QtGui import QImage
    path = Path(path).resolve(strict=True)
    if not path.is_relative_to(Path(output).resolve()):
        raise AssertionError("Артефакт признака находится вне сохранённого проекта показа")
    x1,y1,x2,y2 = bounds
    expected = photo.copy(round(x1),round(y1),round(x2-x1),round(y2-y1))
    actual = QImage(str(path))
    if actual.isNull() or image_digest(actual) != image_digest(expected):
        raise AssertionError("Сохранённый crop не соответствует фрагменту монеты")
    return actual


class CoinsWorkflow(AppliedCVNavigation):
    def __init__(self, ex):
        super().__init__(ex)
        tools = ex.selector.tools_panel
        ex.defer(configure_relation_type, tools, tools.relation_type())

    def present(self, surface):
        actions = {"coins.agent": self.agent, "coins.geometry": self.geometry,
                   "coins.feature": self.feature, "coins.history": self.history,
                   "coins.relation": self.relation, "coins.save": self.save,"coins.assets":self.assets}
        if surface in actions:
            return (yield from actions[surface]())
        return (yield from super().present(surface))

    def agent(self):
        from ..recorded_agent_demo.presentation import show_recorded_agent
        return (yield from show_recorded_agent(self.ex, "coins"))

    def draw(self, kind, shape, bounds):
        ex, canvas = self.ex, self.ex.scene.canvas
        yield from ex.presentation.panel_focus.restore()
        select = ex.selector.findChild(QAbstractButton, "ToolsPanelModeButton_select")
        intent = ex.selector.findChild(QComboBox, "ToolsPanelCreationIntentCombo")
        advanced = ex.selector.findChild(QAbstractButton, "ToolsPanelAdvancedToggle")
        if (not select.isVisible() or not intent.isVisible()) and advanced is not None and not advanced.isChecked():
            yield from ex.presentation.click(advanced)
        yield from ex.presentation.click(select)
        yield from ex.presentation.choose(intent, "feature_region" if kind == "feature" else "element")
        yield from ex.presentation.click(ex.selector.findChild(QAbstractButton, "ToolsPanelShapeButton_"+shape))
        before = set(canvas.features_map if kind == "feature" else canvas.elements_map)
        start, end = bounds[:2], bounds[2:]
        held, released = list(start), False
        with ex.cursor.intent("drag", action_seconds=ex.presentation.timing.drag):
            yield from self.point_canvas(*start)
        emit_timing(ex, "drag_start", start=list(start), end=list(end), shape=shape, object_kind=kind)
        ex.scene.press(*start)
        try:
            def move(progress):
                held[:] = [a+(b-a)*progress for a,b in zip(start,end,strict=True)]
                ex.scene.move(*held, held=True)
            ex.cursor.trace(lambda _p: CanvasTarget(ex.scene,*held),
                            round(ex.presentation.timing.drag*1000), on_progress=move,
                            reduced_motion=ex.parameters["reduced_motion"])
            yield ex.wait(lambda: not ex.cursor.tracing, "Создана рамка объекта", ex.presentation.timing.drag+5)
            if ex.cursor.trace_error:
                raise RuntimeError(ex.cursor.trace_error)
            ex.scene.release(*end)
            released = True
        finally:
            ex.cursor.stop()
            if not released:
                ex.scene.key(Qt.Key.Key_Escape)
                ex.scene.release(*held)
        objects = canvas.features_map if kind == "feature" else canvas.elements_map
        yield ex.wait(lambda: len(set(objects)-before)==1, "Разметка получила один объект", 10)
        subject = ex.scene.subject(kind,next(iter(set(objects)-before)))
        tolerance = max(2,2/ex.scene.view.scale_factor)
        if any(abs(a-b)>tolerance for a,b in zip(ex.scene.bounds(subject),bounds,strict=True)):
            raise AssertionError("Геометрия объекта не соответствует жесту")
        emit_timing(ex,"drag_end",end=list(end),object_id=subject.id)
        yield ex.settle(ex.presentation.timing.feedback)
        return subject

    def geometry(self):
        self.coin = yield from self.draw("ordinary","ellipse",(300,38,540,278))
        self.coin_bounds = self.ex.scene.bounds(self.coin)
        return [{"element_id":self.coin.id,"shape":"ellipse","bounds":list(self.coin_bounds)}]

    def feature(self):
        self.detail = yield from self.draw("feature","rect",(365,95,450,210))
        self.detail_bounds = self.ex.scene.bounds(self.detail)
        self.feature_history_index = self.ex.scene.history.stack.index()
        return [{"feature_id":self.detail.id,"bounds":list(self.detail_bounds)}]

    def history(self):
        ex, view = self.ex,self.ex.scene.view
        ex.selector.raise_()
        ex.selector.activateWindow()
        view.setFocus(Qt.FocusReason.OtherFocusReason)
        yield ex.wait(lambda: ex.selector.isActiveWindow() and view.hasFocus(),"Canvas готов к Undo",5)
        yield from ex.presentation.key(view,Qt.Key.Key_Z,modifiers=Qt.KeyboardModifier.ControlModifier)
        yield ex.wait(lambda: self.detail.id not in ex.scene.canvas.features_map,"Undo удалил только признак",5)
        if ex.scene.bounds(self.coin)!=self.coin_bounds:
            raise AssertionError("Undo изменил элемент монеты")
        yield from ex.presentation.key(view,Qt.Key.Key_Z,
                                      modifiers=Qt.KeyboardModifier.ControlModifier|Qt.KeyboardModifier.ShiftModifier)
        yield ex.wait(lambda: self.detail.id in ex.scene.canvas.features_map,"Redo вернул признак",5)
        if (ex.scene.bounds(self.detail)!=self.detail_bounds
                or ex.scene.history.stack.index()!=self.feature_history_index):
            raise AssertionError("Redo не восстановил точную разметку")
        return [{"undo_redo":True,"feature_id":self.detail.id,"history_index":self.feature_history_index}]

    def relation(self):
        ex, canvas = self.ex,self.ex.scene.canvas
        universal=ex.selector.findChild(QAbstractButton,"ToolsPanelModeButton_universal")
        advanced=ex.selector.findChild(QAbstractButton,"ToolsPanelAdvancedToggle")
        if not universal.isVisible() and advanced is not None and not advanced.isChecked():
            yield from ex.presentation.click(advanced)
        yield from ex.presentation.click(universal)
        # Match the existing Canvas tutorial's association preset before the
        # real handle-to-feature gesture; hierarchy only permits elements.
        if not configure_relation_type(ex.selector.tools_panel, EdgeType.ASSOCIATION):
            raise RuntimeError("Не удалось выбрать ассоциацию объектов")
        before=set(canvas.edges_map)
        with ex.cursor.intent("click", action_seconds=ex.presentation.timing.feedback):
            yield from self.point_canvas(492,160)
        ex.scene.click(492,160)
        yield ex.settle(ex.presentation.timing.feedback)
        if canvas.selection_subject!=self.coin:
            raise AssertionError("Источник связи — не выбранная монета")
        handle=ex.scene.view.findChild(QToolButton,"canvasRelationHandle")
        if handle is None or not handle.isVisible():
            raise RuntimeError("На выбранной монете нет ручки связи")
        yield from ex.presentation.click(handle)
        yield ex.wait(lambda: canvas.edge_controller.relation_pending,"Выбрано начало связи",5)
        with ex.cursor.intent("click", action_seconds=ex.presentation.timing.feedback):
            yield from self.point_canvas(407,152)
        ex.scene.move(407,152)
        ex.scene.click(407,152)
        yield ex.wait(lambda: len(set(canvas.edges_map)-before)==1,"Создана связь с признаком",5)
        edge_id=next(iter(set(canvas.edges_map)-before))
        edge=canvas.edges_map[edge_id]
        if edge.source.id!=self.coin.id or edge.target.id!=self.detail.id:
            raise AssertionError("Связаны другие объекты")
        self.edge_id=edge_id
        emit_timing(ex,"action_complete",action="coin_feature_relation",edge_id=edge_id)
        return [{"edge_id":edge_id,"source":self.coin.id,"target":self.detail.id}]

    def save(self):
        presenter=CoinProjectSave(self)
        return (yield from presenter.run())

    def assets(self):
        ex,widget = self.ex,self.ex.selector.feature_assets_review_widget
        tabs = ex.selector.capture_tabs
        index = tabs.indexOf(widget)
        if index < 0:
            raise RuntimeError("Вкладка Признаки не зарегистрирована")
        yield from ex.presentation.click(tabs.tabBar(),position=lambda:tabs.tabBar().tabRect(index).center())
        yield from ex.presentation.click(widget.refresh_button)
        tree = widget.assets_tree
        def crop_item():
            return next((tree.topLevelItem(i) for i in range(tree.topLevelItemCount())
                         if tree.topLevelItem(i).data(0,Qt.ItemDataRole.UserRole) == self.detail.id
                         and tree.topLevelItem(i).text(2) == "crop"),None)
        yield ex.wait(lambda:crop_item() is not None,"В списке появился сохранённый фрагмент признака",10)
        item = crop_item()
        tree.scrollToItem(item)
        yield from ex.presentation.click(tree.viewport(),position=lambda:tree.visualItemRect(item).center())
        yield from ex.presentation.click(widget.resave_button)
        yield ex.wait(lambda:widget._current_payload.get("feature_id") == self.detail.id
                      and widget._current_payload.get("role") == "crop"
                      and bool(widget._current_payload.get("path"))
                      and not widget._current_payload.get("needs_repair"),
                      "Владелец сохранил артефакты выбранного признака",10)
        payload = widget._current_payload
        if payload.get("feature_id") != self.detail.id or payload.get("role") != "crop":
            raise AssertionError("Выбран артефакт другого признака")
        path = Path(str(payload.get("path", ""))).resolve(strict=True)
        actual = verify_feature_crop(path,self.asset.image,self.detail_bounds,output=ex.output)
        if image_digest(widget.preview_label._source_pixmap.toImage()) != image_digest(actual):
            raise AssertionError("Превью вкладки Признаки не показывает выбранный crop")
        yield from ex.presentation.point(widget.preview_label)
        yield from ex.presentation.point(widget.details_view)
        yield ex.settle(ex.presentation.timing.result_hold)
        evidence = dict(feature_id=self.detail.id,role="crop",artifact=str(path),
                        crop_sha256=image_digest(actual),source_photo_sha256=image_digest(self.asset.image),
                        bounds=list(self.detail_bounds),needs_repair=bool(payload.get("needs_repair")),
                        resaved_through_owner=True)
        ex.final_evidence["feature_asset_review"] = evidence
        return [evidence]


class CoinProjectSave(QObject):
    """Own just the modal save gesture and verify the saved owner package."""
    def __init__(self, navigation):
        super().__init__(navigation.ex)
        self.nav,self.ex=navigation,navigation.ex
        self.t=_ModalGestureOwner(self.ex)
        self.dialog=self.click=None
        self.error=""
        self.expecting=False
        self.old_dir=self.ex.selector.action_handler.default_save_dir
        self.ex.defer(self.close)

    def eventFilter(self, widget,event):
        if (self.expecting and isinstance(event,QEvent) and event.type()==QEvent.Type.Show
                and isinstance(widget,QInputDialog) and widget.parentWidget() is self.ex.selector):
            self.expecting=False
            self.dialog=widget
            QApplication.instance().removeEventFilter(self)
            self.ex.context.dialog_guard.defer_dialog(widget,180)
        return False

    def check(self):
        if self.error:
            raise RuntimeError(self.error)

    def fail(self,error):
        self.error=str(error)
        if self.dialog is not None and isValid(self.dialog):
            self.ex.set_host(self.ex.selector)
            self.dialog.reject()

    def run(self):
        ex,nav=self.ex,self.nav
        handler=ex.selector.action_handler
        original=handler.get_save_profile()
        profile=replace(original,open_code_tool_after_save=False,
            result_project=replace(original.result_project,
                agent_documents=replace(original.result_project.agent_documents,enabled=False),
                python_environment=replace(original.result_project.python_environment,
                    enabled=False,allow_network=False,sync_dependencies=False)))
        handler.set_save_profile(profile,persist_user_settings=False)
        handler.default_save_dir=str(ex.output/"projects")
        delivery=nav.panel.findChild(QAbstractButton,"CVDeliveryParameters")
        if delivery is None:
            raise RuntimeError("Отсутствует профиль сохранения параметров операций")
        if not delivery.isChecked():
            yield from ex.presentation.click(delivery)
        yield ex.wait(lambda:ex.selector.canvas_controller.data_manager.cv_delivery_state.profile.mode == "parameters",
                      "Проект сохраняет параметры обработки",5)
        saved_pixels=image_digest(ex.scene.canvas.image_source.image)
        from screen_selector.selector.persistence.serialization.elements import screen_element_to_dict
        from screen_selector.selector.persistence.serialization.features import image_primitive_feature_to_dict
        from screen_selector.selector.persistence.serialization.relations_and_groups import edge_to_dict
        coin=screen_element_to_dict(ex.scene.canvas.elements_map[nav.coin.id])
        detail=image_primitive_feature_to_dict(ex.scene.canvas.features_map[nav.detail.id])
        edge=edge_to_dict(ex.scene.canvas.edges_map[nav.edge_id])
        # Source publication may rebind affinity; compare the authored shape and
        # exact pixel bounds, and preserve both relation endpoints independently.
        expected=dict(gui_elements={nav.coin.id:{"bounding_box":coin["bounding_box"],
                          "geometry":{key:value for key,value in coin["geometry"].items() if key != "source"}}},
                      image_features={nav.detail.id:{"geometry":{key:value for key,value in detail["geometry"].items() if key != "source"}}},
                      edges={nav.edge_id:{key:edge[key] for key in ("source","target","edge_type")}})
        self.expecting=True
        QApplication.instance().installEventFilter(self)
        self.click=_ModalClick(self,ex.selector.tools_panel.save_btn)
        yield ex.wait(lambda: bool(self.error) or self.dialog is not None,"Открыт диалог сохранения проекта",15)
        self.check()
        ex.set_host(self.dialog)
        editor=self.dialog.findChild(QLineEdit)
        yield from ex.presentation.click(editor)
        editor.selectAll()
        editor.insert("coins_project")
        accept=self.dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        connection=accept.clicked.connect(lambda: ex.set_host(ex.selector),Qt.ConnectionType.DirectConnection)
        try:
            yield from ex.presentation.click(accept)
        finally:
            QObject.disconnect(connection)
        yield ex.wait(lambda: bool(self.error) or self.click.done,"Проект сохранён",90)
        self.check()
        path=Path(ex.scene.canvas.current_project_file_path).resolve(strict=True)
        if not path.is_relative_to(ex.output.resolve()):
            raise AssertionError("Проект сохранился вне каталога демонстрации")
        from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
        from ..guided_tour.canvas_project import _saved_mask_checks
        package=ProjectPackageReader().read(str(path))
        if not package.ok:
            raise AssertionError("Не читается сохранённый проект монет")
        authoring=verify_saved_coin_authoring(package,expected,saved_pixels)
        run=nav.runs["adjusted"]
        masks=_saved_mask_checks(package,{"coins":dict(run_id=run["run_id"],
            roi=list(nav.contract.roi),element_id=nav.element_id,mask_sha256=run["receipt"].mask_digest)})
        if image_digest(ex.scene.canvas.image_source.image)!=saved_pixels:
            raise AssertionError("Сохранение изменило фотографию")
        result={"project":str(path),"saved_masks":masks,"element_id":nav.coin.id,
                "feature_id":nav.detail.id,"edge_id":nav.edge_id,"pixel_sha256":saved_pixels,
                "saved_authoring":authoring}
        ex.final_evidence["applied_saved_project"]=result
        emit_timing(ex,"action_complete",action="save_coins_project",project=str(path))
        return [result]

    def close(self):
        QApplication.instance().removeEventFilter(self)
        if self.click is not None:
            self.click.stop()
        self.ex.set_host(self.ex.selector)
        if self.dialog is not None and isValid(self.dialog):
            if self.dialog.isVisible():
                self.dialog.reject()
            self.ex.context.dialog_guard.release_dialog(self.dialog)
        self.ex.selector.action_handler.default_save_dir=self.old_dir

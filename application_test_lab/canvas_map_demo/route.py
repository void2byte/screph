"""The lesson route over the real Canvas and its project map.

Each scene has ``prepare`` (an instant setup) and ``present`` (what the viewer sees).
The same code runs as the functional check and as the narrated demonstration; only
the hands differ. Geometry and waits come from the live drivers of the map
(``canvas_actions``), so there is one description of how to aim at the map.
"""
from __future__ import annotations

from dataclasses import replace
from time import monotonic

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtWidgets import QToolButton

from ..canvas_actions.drivers import _map_support as aim
from ..canvas_actions.harness import ActionHarness, require
from .flowers import FlowerProject
from .hands import MapHands, PresentedHands

NOTCH = 120


class MapRoute:
    """Movements over the map shared by the flower lesson and the project films."""

    def __init__(self, ex):
        self.ex = ex
        self.h = ActionHarness(ex)
        self.canvas, self.selector, self.view = ex.canvas, ex.selector, ex.scene.view
        self.layer, self.owner = aim.layer(self.h), aim.owner(self.h)
        self.hands = PresentedHands(ex) if hasattr(ex, "presentation") else MapHands(ex)
        self.capture_scope = None

    # --- state of the user's map --------------------------------------------------------
    def keep_map_state(self):
        """The look of the map lives on this machine: give the user's choices back."""
        m, o = self.layer, self.owner
        appearance, enabled, view = m.appearance, m.toggle.isChecked(), o.user_view
        self.ex.audit.watch("project_map_look", lambda: {**m.appearance.to_payload(), "enabled": m.toggle.isChecked()})

        def restore():
            aim.close_popups()
            if m.settings is not None:
                m.settings.hide()
            m._leave_free()
            m.set_appearance(appearance)
            if m.toggle.isChecked() != enabled:
                m.toggle.setChecked(enabled)
            o.present(view, o.revision)

        self.ex.defer(restore)

    def make_room(self, info_width=380):
        """A wide Canvas: the timeline hides, the properties stay narrow. The window layout returns later."""
        selector = self.selector
        self.ex.defer(selector.restoreState, selector.saveState())
        selector.capture_dock.setVisible(False)
        selector.resizeDocks([selector.info_dock], [info_width], Qt.Orientation.Horizontal)

    def hide_properties(self):
        """The person's own way to give the map more room: the panel button in the header."""
        dock = self.selector.info_dock
        button = self.selector.findChild(QToolButton, "selectorPanelToggle_info")
        yield from self.hands.click(button)
        yield self.ex.wait(lambda: not dock.isVisible(), "Панель свойств скрыта", 5)
        yield from self.settled()

    def show_tree(self):
        """The list of elements needs no web component and reads better than the graph beside a map."""
        view = self.selector.info_panel_widget
        view = getattr(view, "main_view", view)
        tabs = view.element_tree_tabs
        self.ex.defer(tabs.setCurrentIndex, tabs.currentIndex())
        tabs.setCurrentWidget(view.element_tree_block)

    def restore_capture_source(self):
        """Required by the capture cleanup; the lesson never replaces the Canvas source."""

    def reach(self, hops, limit):
        o = self.owner
        o.present(replace(o.user_view, hops=hops, limit=limit), o.revision)

    def show_to_viewers(self):
        """Continue with the drawn pointer after a setup that nobody had to watch."""
        self.hands = PresentedHands(self.ex)
        return self

    def recover_scene(self, _key):
        yield from self.recover()

    def recover(self):
        """After a broken scene: no popup, no held gesture, so that the next scene can start."""
        yield from self.hands.outside()
        aim.close_popups()
        if self.layer.settings is not None:
            self.layer.settings.hide()
        self.h.scene.reset_transient_interaction()
        yield self.ex.settle(0.3)

    # --- waits --------------------------------------------------------------------------
    def still(self):
        return aim.still(self.h)

    def settled(self, label="Карта остановилась"):
        """One motion step of the map covers at most 50 ms, so a busy processor stretches the same way."""
        yield from aim.settled(self.h, label, 60)

    def scene_changed(self, label, predicate=lambda: True):
        m, o = self.layer, self.owner
        yield self.ex.wait(lambda: o.index_state == "ready" and m._revision == o.revision
                           and not m._timer.isActive() and predicate(), label, 30)
        yield from self.settled()

    def look(self, label, seconds=2.6):
        """The check waits for the map to stop; a viewer has seen a rearrangement a little earlier."""
        if self.hands.presenting:
            started = monotonic()
            yield self.ex.wait(lambda: self.still() or monotonic() - started > seconds, label, 15)
        else:
            yield from self.settled(label)

    def show_stacks(self):
        """A low window leaves no room beside a fitted image: zoom out until both stacks have a place."""
        def shown():
            return all(self.layer.stacks[side].isVisible() for side in ("before", "after"))

        for _ in range(8):
            started = monotonic()       # the stacks are placed a moment after the image has stopped
            yield self.ex.wait(lambda: shown() or monotonic() - started > 1.2, "Стопки размещены", 5)
            if shown():
                return
            self.selector.view_transform.apply_zoom_at_viewport_center(self.view.scale_factor * .94)
            yield from self.settled()
        yield self.ex.wait(shown, "У краёв снимка видны стопки соседних кадров", 5)

    def canvas_key(self, key, modifiers=Qt.KeyboardModifier.NoModifier):
        """A key of the Canvas itself: the scene gives the keyboard to its pane first."""
        yield from self.hands.key(self.view, key, modifiers, send=self.h.scene.key)

    # --- the image and the map ----------------------------------------------------------
    def frame_index(self, index):
        capture = self.selector.screen_capture_widget
        current = str(getattr(self.canvas.image_source, "frame_ref", "") or "")
        if capture.controller.model.frame_manager.current_frame == index and current:
            return
        capture.go_to_frame(index)
        yield self.ex.wait(lambda: str(getattr(self.canvas.image_source, "frame_ref", "") or "") not in ("", current),
                           f"Кадр {index + 1} открыт на холсте", 40)
        yield self.ex.settle(0.2)

    @property
    def pane(self):
        """The part of the Canvas on screen; the widget itself grows with the zoom."""
        return self.view.visibleRegion().boundingRect()

    def wheel_out(self, *, stop=lambda: False, limit=14):
        """Wheel back over the image until the map takes the camera."""
        m = self.layer
        for _ in range(limit):
            if m._free or stop():
                break
            yield from self.hands.wheel(self.view, lambda: self.pane.center(), -NOTCH)
            yield self.ex.wait(lambda: self.still(), "Шаг колеса закончился", 10)

    def wheel_into(self, ref, *, limit=26):
        """Wheel forward over a frame card until the frame opens on Canvas."""
        m, o = self.layer, self.owner
        for _ in range(limit):
            if o.current == ref:
                break
            card = aim.screen_rect(self.h, ref)
            require(card is not None, "Кадр пропал с карты")
            yield from self.hands.wheel(m, lambda: self._inside(aim.screen_rect(self.h, ref) or card).toPoint(), NOTCH)
            yield self.ex.wait(lambda: not m._free_wheel.running, "Шаг колеса к кадру закончился", 10)
        yield self.ex.wait(lambda: o.current == ref and not m._free, "Кадр открылся на холсте", 40)
        yield from self.settled()

    def _inside(self, rect):
        pane = QRectF(self.layer.rect()).adjusted(20, 20, -20, -20)
        return QPointF(min(max(rect.center().x(), pane.left()), pane.right()),
                       min(max(rect.center().y(), pane.top()), pane.bottom()))

    def wheel_closer(self, share=0.8, limit=12):
        """Wheel forward over the open image until it fills the pane."""
        m = self.layer
        for _ in range(limit):
            if m._share() >= share:
                break
            yield from self.hands.wheel(self.view, lambda: self.pane.center(), NOTCH)
            yield self.ex.wait(lambda: self.still(), "Шаг колеса закончился", 10)

    def whole(self):
        yield from self.hands.click(self.layer.hud.fit_button)
        yield from self.settled("«Вся сцена» показана")

    def home(self):
        yield from self.hands.click(self.layer.hud.home_button)
        yield from self.settled("Камера у текущего кадра")

    def gather(self, refs, *, fill=.8, limit=12):
        """Bring several frames together: the wheel fits them into the pane, a drag centres them."""
        m = self.layer

        def area():
            box = QRectF()
            for ref in refs:
                rect = aim.screen_rect(self.h, ref)
                require(rect is not None, f"Кадра {ref} нет на карте")
                box = box.united(rect)
            return box

        def share():
            box = area()
            return max(box.width() / m.width(), box.height() / m.height())

        yield from self.hands.point(m, lambda: self._inside(area()).toPoint())
        notch = NOTCH if share() < fill / 1.3 else -NOTCH
        for _ in range(limit):
            if share() <= fill if notch < 0 else share() >= fill / 1.3:
                break
            yield from self.hands.wheel(m, lambda: self._inside(area()).toPoint(), notch)
            yield self.ex.wait(lambda: not m._free_wheel.running, "Шаг колеса закончился", 10)
        yield from self.settled()
        shift = QRectF(m.rect()).center() - area().center()
        if shift.manhattanLength() > 60:
            point = aim.empty_point(self.h)
            require(point is not None, "На карте нет пустого места, чтобы её подвинуть")
            yield from self.hands.drag(m, point, self._inside(QRectF(point + shift, point + shift)), 1.2)
            yield from self.settled()

    def aside(self, part=.47):
        """Keep the whole map in the left part of the pane: the gear's window opens over the right one."""
        m = self.layer

        def area():
            box = QRectF()
            for ref in m.drawing.cards:
                box = box.united(aim.screen_rect(self.h, ref) or QRectF())
            return box

        yield from self.whole()
        for _ in range(12):
            if area().width() <= part * m.width():
                break
            yield from self.hands.wheel(m, lambda: self._inside(area()).toPoint(), -NOTCH // 4)
            yield self.ex.wait(lambda: not m._free_wheel.running, "Шаг колеса закончился", 10)
        yield from self.settled()
        shift = QPointF(part * m.width() / 2 + 12 - area().center().x(), 0)
        point = aim.empty_point(self.h)
        require(point is not None, "На карте нет пустого места, чтобы её подвинуть")
        yield from self.hands.drag(m, point, self._inside(QRectF(point + shift, point + shift)), 1.0)
        yield from self.settled()

    # --- aiming at nodes ------------------------------------------------------------------
    def element_ref(self, identity):
        return next((ref for ref in self.layer._hosts if ref.kind == "element" and ref.id == str(identity)), None)

    def frame_node(self, index):
        """The map's node of a timeline frame."""
        manager = self.selector.screen_capture_widget.controller.model.frame_manager
        place = manager.timeline_mapping_service().resolve_placement(index).source_frame_ref
        wanted = f"{place.asset_id}@{place.asset_revision_id}:{int(place.source_frame_ordinal)}"
        return next((ref for ref in self.layer._refs if ref.kind == "frame" and wanted in str(ref.id)), None)

    def node_area(self, ref):
        m = self.layer
        rect = aim.marker_rect(self.h, ref) if ref in m._hosts else aim.screen_rect(self.h, ref)
        require(rect is not None, f"Узла {ref} нет на карте")
        return rect.toAlignedRect()

    def over_node(self, ref):
        """The pointer over a node: its links stand out."""
        yield from self.hands.point(self.layer, area=lambda: self.node_area(ref))
        point = aim.hit_point(self.h, ref)
        require(point is not None, f"На узел {ref} нельзя навести указатель")
        aim.move_layer(self.h, point, Qt.MouseButton.NoButton)
        yield self.ex.settle(0.1)

    def away(self):
        point = aim.empty_point(self.h)
        if point is not None:
            yield from self.hands.point(self.layer, lambda: point.toPoint())

    # --- the gear -------------------------------------------------------------------------
    @property
    def gear(self):
        return self.layer.settings

    def open_gear(self):
        m = self.layer
        yield from self.hands.click(m.settings_button)
        yield self.ex.wait(lambda: m.settings is not None and m.settings.isVisible(), "Открыт «Вид карты»", 5)
        yield from self.hands.inside(m.settings)

    def close_gear(self):
        yield from self.hands.outside()
        self.layer.settings.hide()
        yield self.ex.settle(0.1)

    def pick(self, row, value):
        choice = getattr(self.gear, row)
        yield from self.hands.click(choice.buttons[choice.values.index(value)])

    def slide(self, row, percent, seconds=1.4):
        slider = getattr(self.gear, row).slider
        yield from self.hands.slide(slider, percent, seconds)
        require(abs(slider.value() - percent) <= 3, f"Ползунок «{row}» остановился на {slider.value()} %")

    def tick(self, row, value):
        from PySide6.QtWidgets import QStyle
        box = getattr(self.gear, row)
        if box.isChecked() != value:
            side = box.style().pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth)
            yield from self.hands.click(box, lambda: QRect(0, 0, side, box.height()).center())
        require(box.isChecked() == value, f"Флажок «{row}» не переключился")


class FlowerNavigation(MapRoute):
    STEPS = ("project", "stacks", "zoom_out", "overview", "views", "find", "enter", "markup", "link", "nodes",
             "gear", "gear_links", "gear_layout", "gear_nodes", "gear_reach", "finish")

    def __init__(self, ex):
        super().__init__(ex)
        self.project = FlowerProject(ex)
        self.drawn = None
        self.built = False

    def prepare(self, key):
        if key == "project" and not self.built:
            yield from self.setup()

    def present(self, key):
        return (yield from getattr(self, "scene_" + key)())

    def setup(self):
        ex = self.ex
        self.keep_map_state()
        self.make_room()
        project = self.project
        building = project.build()
        for wait in building:
            self.capture_scope = project.capture_scope
            yield wait
        self.capture_scope = project.capture_scope
        yield from self.frame_index(project.index(project.sample))
        self.canvas.set_object_display_mode("current_image")
        self.show_tree()
        ex.selector.capture_dock.setVisible(False)
        from screen_selector.selector.ui.canvas.project_map.appearance import MapAppearance
        self.layer.set_appearance(MapAppearance(extent="part"))   # the film tells about branches and stacks
        if not self.layer.toggle.isChecked():
            self.layer.toggle.setChecked(True)
        self.selector.fit_zoom()
        self.reach(8, 256)
        yield from aim.ready(self.h)
        self.selector.fit_zoom()
        yield from self.scene_changed("Карта учебного проекта построена")
        yield from self.show_stacks()
        o, m = self.owner, self.layer
        ex.final_evidence["project"] = {
            "elements": len(self.canvas.elements_map), "links": len(self.canvas.edges_map),
            "nodes": len(m._rows), "truncated": bool(o.scene().truncated),
            "sides": {side: len(members) for side, members in m._sides.items()}}
        self.built = True

    # --- helpers --------------------------------------------------------------------------
    def _box(self, shot):
        image = self.canvas.image_source.image
        x1, y1, x2, y2 = shot.bounds(image.width(), image.height())
        corner = self.view.map_canvas_to_widget(QPointF(x1, y1)).toPoint()
        return QRect(corner, self.view.map_canvas_to_widget(QPointF(x2, y2)).toPoint())

    @property
    def sample_element(self):
        return self.project.elements["sunflowers", self.project.sample.number]

    def _links_of_sample(self):
        return [edge for edge in self.canvas.edges_map.values()
                if self.sample_element in (str(edge.source.id), str(edge.target.id))]

    # --- scenes ---------------------------------------------------------------------------
    def scene_project(self):
        project, m = self.project, self.layer
        yield from self.hands.cue(.42)
        yield from self.hands.point(self.view, area=lambda: self._box(project.sample))
        yield from self.hands.cue(.75)
        for side in ("before", "after"):
            stack = m.stacks[side]
            require(stack.isVisible(), f"Стопки {side} нет у края снимка")
            yield from self.hands.point(stack)
        return {side: len(members) for side, members in m._sides.items()}

    def scene_stacks(self):
        m = self.layer
        stack = m.stacks["after"]
        yield from self.hands.cue(.3)
        yield from self.hands.enter(stack, lambda: stack.rect().center())
        yield self.ex.wait(lambda: stack.fanned and bool(stack._cells), "Стопка раскрылась веером", 5)
        yield self.ex.settle(0.5)
        yield from self.hands.cue(.5)
        pictures = [rect for rect, target in stack._cells if not isinstance(target, str)]
        for rect in pictures[:3]:
            yield from self.hands.point(stack, area=lambda rect=rect: rect.toAlignedRect())
        yield from self.hands.cue(.74)
        button = next(rect for rect, target in stack._cells if isinstance(target, str))
        yield from self.hands.click(stack, lambda: button.center().toPoint())
        yield self.ex.wait(lambda: "after" in m._open_sides() and m.isVisible(), "Ветка развёрнута на карте", 10)
        yield from self.settled()
        return {"frames": len(m._sides["after"])}

    def scene_zoom_out(self):
        m = self.layer
        yield from self.hands.point(self.view, lambda: self.pane.center())
        yield from self.wheel_out(stop=lambda: m._share() < .47)
        require(m._free or (m.isVisible() and m._alpha() > .99), "Окрестность кадра не проявилась")
        yield from self.settled()
        yield from self.hands.cue(.62)
        yield from self.wheel_out()
        require(m._free, "Колесо не передало камеру карте")
        yield from self.settled()

    def scene_overview(self):
        m = self.layer
        yield from self.whole()
        yield from self.hands.cue(.24)
        point = aim.empty_point(self.h)
        require(point is not None, "В обзоре нет пустого места")
        yield from self.hands.drag(m, point, point + QPointF(-150, 60), 1.6)
        yield from self.settled()
        yield from self.hands.cue(.42)
        require(m.minimap.isVisible(), "Мини-карта не видна")
        size = m.minimap.rect()
        yield from self.hands.click(m.minimap, lambda: QPointF(size.width() * .32, size.height() * .4).toPoint())
        yield from self.settled()
        yield from self.hands.cue(.72)
        yield from self.home()

    def _neighbours(self):
        """The sample and the two photographs after it: one linked, one forgotten."""
        first = self.project.index(self.project.sample)
        return [self.frame_node(first + step) for step in range(3)]

    def scene_find(self):
        project = self.project
        yield from self.over_node(self.frame_node(project.index(project.sample)))
        links = self._links_of_sample()
        require(len(links) == 6, f"У образца {len(links)} связей вместо шести")
        yield from self.hands.cue(.72)
        missed = self.frame_node(project.index(project.missed))
        yield from self.hands.point(self.layer, area=lambda: self.node_area(missed))
        return {"links": len(links)}

    def scene_enter(self):
        project = self.project
        missed = self.frame_node(project.index(project.missed))
        yield from self.hands.point(self.layer, area=lambda: self.node_area(missed))
        yield from self.hands.cue(.2)
        yield from self.wheel_into(missed)
        yield from self.hands.cue(.7)
        yield from self.hands.click(self.selector.findChild(QToolButton, "canvasWorkspaceFitAll"))
        yield from self.settled()

    def scene_markup(self):
        from ..canvas_actions.drivers.tools import keep_creation_spec
        self.ex.defer(keep_creation_spec(self.h))
        project, scene = self.project, self.h.scene
        panel = self.selector.tools_panel
        from screen_selector.selector.application.creation_tools import CreationIntent
        if panel.current_creation_spec().intent is not CreationIntent.ELEMENT:
            panel.select_creation_intent(CreationIntent.ELEMENT)
        from PySide6.QtWidgets import QAbstractButton
        button = self.selector.findChild(QAbstractButton, "ToolsPanelShapeButton_rect")
        yield from self.hands.click(button)
        if self.canvas.mode.value != "create":
            scene.tool("create")
        before = set(self.canvas.elements_map)
        yield from self.hands.cue(.12)
        box = self._box(project.missed)
        yield from self.hands.drag(self.view, box.topLeft(), box.bottomRight(), 2.2)
        yield self.ex.wait(lambda: len(set(self.canvas.elements_map) - before) == 1, "Рамка цветка создана", 10)
        self.drawn = str(next(iter(set(self.canvas.elements_map) - before)))
        scene.tool("select")
        yield from self.hands.cue(.62)
        left = self.canvas.elements_map[self.drawn].x1
        for _ in range(3):
            yield from self.canvas_key(Qt.Key.Key_Left)
        yield from self.hands.cue(.8)
        revision = self.owner.revision
        yield from self.canvas_key(Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        require(self.canvas.elements_map[self.drawn].x1 == left - 2, "Стрелки и отмена не сдвинули рамку на два пикселя")
        yield self.ex.wait(lambda: self.owner.revision != revision, "Карта узнала о рамке", 5)
        yield self.ex.settle(0.2)

    def scene_link(self):
        m = self.layer
        yield from self.hands.point(self.view, lambda: self.pane.center())
        yield from self.wheel_out()
        yield from self.scene_changed("Новая рамка на карте", lambda: self.element_ref(self.drawn) is not None)
        yield from self.gather(self._neighbours())
        drawn, sample = self.element_ref(self.drawn), self.element_ref(self.sample_element)
        yield from self.hands.cue(.3)
        yield from self.over_node(drawn)
        yield from self.hands.cue(.45)
        start, end = aim.hit_point(self.h, drawn), aim.hit_point(self.h, sample)
        require(start is not None and end is not None, "Рамки нельзя соединить: одна из них закрыта")
        count = len(self.canvas.edges_map)
        with self.h.answer_dialogs():
            yield from self.hands.drag(m, start, end, 2.0)
            yield self.ex.wait(lambda: len(self.canvas.edges_map) == count + 1, "Связь между кадрами создана", 15)
        require(len(self._links_of_sample()) == 7, "Новая связь ведёт не к образцу")
        yield from self.scene_changed("Новая связь на карте")

    def scene_nodes(self):
        m = self.layer
        missed = self.frame_node(self.project.index(self.project.missed))
        yield from self.whole()
        rows = [(ref, point) for ref, point in aim.neighbour_frames(self.h)]
        require(rows, "Нет кадра, который можно перетащить")
        middle = QPointF(m.width() / 2, m.height() / 2)
        ref, point = max(rows, key=lambda row: (row[1] - middle).manhattanLength())
        before = m._pos(ref)
        towards = (middle - point) * .3
        yield from self.hands.drag(m, point, point + QPointF(-towards.y(), towards.x()) * .8, 1.6)
        require(m._pos(ref) != before, "Кадр остался на месте")
        yield from self.hands.cue(.4)
        yield from self.home()
        marker = self.element_ref(self.drawn)
        point = aim.hit_point(self.h, marker)
        require(point is not None, "Рамка на карте закрыта")
        yield from self.hands.click(m, lambda: point.toPoint())
        yield self.ex.wait(lambda: str(self.canvas.selection_subject.id) == self.drawn, "Элемент выбран на холсте", 10)
        return {"moved": str(ref.id)[-12:], "missed": str(missed.id)[-12:]}

    def scene_views(self):
        m = self.layer
        titles = m._preset_titles
        yield from self.wheel_out()
        yield from self.settled()
        for cue, name in ((.22, "frames"), (.45, "timeline"), (.75, "markup")):
            yield from self.hands.cue(cue)
            yield from self.hands.choose_view(m.hud.view_button, titles[name])
            yield from self.scene_changed(f"Представление «{titles[name]}»")
            yield from self.whole()

    def scene_gear(self):
        yield from self.hide_properties()
        yield from self.aside()
        yield from self.open_gear()

    def scene_gear_links(self):
        yield from self.pick("shape", "straight")
        yield from self.hands.cue(.16)
        yield from self.pick("shape", "arcs")
        yield from self.hands.cue(.27)
        yield from self.slide("curvature", 60)
        yield from self.slide("thickness", 150)
        yield from self.hands.cue(.8)
        yield from self.tick("signals", False)
        yield from self.hands.pause(1.2)
        yield from self.tick("signals", True)

    def scene_gear_layout(self):
        for cue, value in ((0, "strata"), (.2, "radial"), (.42, "clouds")):
            yield from self.hands.cue(cue)
            yield from self.pick("strategy", value)
            yield from self.look(f"Раскладка «{value}»")
            if not self.hands.presenting and self.ex.parameters.get("screenshots"):
                self.ex.screenshot(f"layout-{value}")
        yield from self.hands.cue(.62)
        yield from self.slide("spread", 135)
        yield from self.look("Узлы раздвинуты")
        yield from self.hands.cue(.78)
        yield from self.hands.click(self.gear.arrange)
        yield from self.settled("Карта разложена заново")

    def scene_gear_nodes(self):
        yield from self.slide("thumbs", 140)
        yield from self.hands.cue(.25)
        yield from self.pick("titles", "near")
        yield from self.hands.pause(1.2)
        yield from self.pick("titles", "auto")
        yield from self.hands.cue(.52)
        yield from self.pick("depth", "flat")
        yield from self.hands.pause(1.5)
        yield from self.pick("depth", "perspective")

    def scene_gear_reach(self):
        """The clips return to the map first: the reach counts them, and the halos are theirs."""
        m, o = self.layer, self.owner
        yield from self.close_gear()
        yield from self.hands.choose_view(m.hud.view_button, m._preset_titles["all"])
        yield from self.scene_changed("Все объекты и связи на карте")
        yield from self.aside()
        yield from self.open_gear()
        yield from self.hands.cue(.4)
        yield from self.pick("hops", 1)
        yield from self.scene_changed("Карта с охватом в один шаг", lambda: o.view.hops == 1)
        near = len(self.layer._rows)
        yield from self.hands.cue(.58)
        yield from self.pick("hops", 8)
        yield from self.scene_changed("Карта с охватом в восемь шагов", lambda: o.view.hops == 8)
        yield from self.pick("limit", 256)
        whole = len(self.layer._rows)
        require(near < whole, f"Охват не изменил карту: {near} и {whole}")
        yield from self.hands.cue(.86)
        yield from self.tick("halos", False)
        yield from self.hands.pause(.8)
        yield from self.tick("halos", True)
        return {"one_step": near, "eight_steps": whole}

    def scene_finish(self):
        m = self.layer
        yield from self.close_gear()
        yield from self.hands.choose_view(m.hud.view_button, m._preset_titles["markup"])
        yield from self.scene_changed("Разметка и связи между кадрами на карте")
        yield from self.whole()
        yield from self.over_node(self.frame_node(self.project.index(self.project.sample)))
        links = self._links_of_sample()
        require(len(links) == 7, f"У образца {len(links)} связей вместо семи")
        yield from self.hands.cue(.24)
        yield from self.hands.key(m, Qt.Key.Key_Escape)
        yield self.ex.wait(lambda: not m._free, "Камера вернулась к изображению", 10)
        yield from self.settled()
        yield from self.wheel_closer(.44)
        yield from self.settled()
        yield from self.open_gear()
        yield from self.slide("opacity", 50)
        yield from self.hands.cue(.8)
        yield from self.hands.click(self.gear.reset)
        from screen_selector.selector.ui.canvas.project_map.appearance import MapAppearance
        yield self.ex.wait(lambda: m.appearance == MapAppearance(), "Исходный вид карты возвращён", 5)
        yield from self.close_gear()
        m.set_appearance(MapAppearance(extent="part"))
        return {"links": len(links)}

"""What the project map draws: markup in its frame, clouds of pictures, names, dots and CV."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPixmap
from pytestqt.qtbot import QtBot

from screen_selector.selector.application.canvas.project_map.model import (
    Link, Node, ProjectMap, Ref, Scene, VisibleNode,
)
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.canvas.project_map.clouds import PANE_SHARE, fitting, picture_cells, united
from tests.test_canvas_project_map_interactions import _render_at
from tests.test_image_edit_agent import _window


@pytest.fixture(scope="module")
def stand(request, qapp, tmp_path_factory):
    """One Selector window for the whole file: opening it takes most of the time of such a test."""
    qtbot = QtBot(request)
    with pytest.MonkeyPatch.context() as patch:
        window = _window(qtbot, patch, tmp_path_factory.mktemp("map"))
        layer, canvas = window.canvas_map_layer, window.canvas_controller
        owner = layer.owner
        try:
            # Half of the map is enough for a list of a dozen names. The window itself stops at the
            # small screen of the tests.
            layer.parentWidget().setMinimumSize(1100, 900)
            window.show()
            # On Canvas is a small crop, on the map beside it stand frames of full size.
            crop = QPixmap(50, 42)
            crop.fill(QColor("navy"))
            assert window.screen_capture_widget.add_captured_frame(crop)
            qtbot.waitUntil(lambda: owner.current is not None and bool(owner.scene().nodes), timeout=60000)
            layer.set_appearance(replace(layer.appearance, depth_mode="flat", extent="part"))

            def display(nodes, links, *, elements=(), focus=None):
                canvas.elements_cache.update((item.id, item) for item in elements)
                rows = tuple(VisibleNode(node if isinstance(node, Node) else Node(node), 0, 0) for node in nodes)
                scene = Scene(focus or owner.current, rows, tuple(links), False, ())
                patch.setattr(owner, "scene", lambda: scene)
                layer._memory.clear()
                owner.present(replace(owner.user_view, display="show"), owner.revision)
                qtbot.waitUntil(lambda: layer._revision == owner.revision and layer._free
                                and set(layer._target) == {row.node.ref for row in rows}
                                and not layer._moving(), timeout=30000)
                return layer

            def look(centre=None, scale=None):
                """The map at rest around a node or as a whole: names and pictures have finished fading."""
                if centre is None:
                    layer.fit_all(remember=False)
                    qtbot.waitUntil(lambda: not layer._moving(), timeout=10000)
                    layer._cache = None
                    layer.repaint()
                else:
                    _render_at(layer, centre, scale)
                qtbot.waitUntil(lambda: not layer._moving(), timeout=10000)

            yield SimpleNamespace(current=owner.current, display=display, look=look, qtbot=qtbot)
        finally:
            window._closing_for_update = True
            window.close()


def _place(layer, places):
    """Put nodes where the test needs them, in frame widths."""
    for ref, place in places.items():
        i = layer._ix[ref]
        layer._p[i] = layer._target_list[i] = layer._target[ref] = place
    layer._geometry_epoch += 1


def _frame(name, size=(1920, 1080)):
    return Node(Ref("frame", name, "material"), size=size)


def _element(name, *box):
    return ScreenElement(*box, id=name, name=name)


def _pictured(layer):
    """Cards of the frames whose pictures are drawn."""
    return {ref: card for ref, card in layer.drawing.cards.items()
            if ref.kind == "frame" and layer.drawing.picture_alpha.get(ref, 0.0) > 0.5}


def test_markup_stays_in_the_card_of_its_frame_while_a_crop_is_on_canvas(stand):
    other = _frame("full-size")
    items = [_element("wide", 0, 0, 1900, 1000), _element("corner", 1880, 1060, 1920, 1080),
             _element("beyond", 1500, 900, 2400, 1400)]
    refs = [Ref("element", item.id) for item in items]
    layer = stand.display([stand.current, other, *refs], [
        Link("next_frame", stand.current, other.ref), *(Link("on_frame", ref, other.ref) for ref in refs)],
        elements=items)
    # Distant links need only the frame. An individual point can still
    # be requested by a hover without projecting all the other markers.
    cards, _, points = layer._geometry((18, QPointF(100, 100)))
    assert not points._points
    index = layer._ix[refs[0]]
    assert cards[layer._ix[other.ref]].contains(points[index])
    assert set(points._points) == {index}
    stand.look(other.ref, 300)
    card = layer.drawing.cards[other.ref]
    boxes = [layer._marker_box(ref, layer.drawing.markers[ref], card, 12.0) for ref in refs]
    assert all(card.contains(box) for box in boxes)
    assert boxes[0].width() == pytest.approx(300 * 1900 / 1920, abs=1)
    # Nothing of a frame can be pointed at beside its card.
    for step in range(20, 400, 40):
        for point in (card.bottomRight() + QPointF(step, step / 2), card.topLeft() - QPointF(step, step / 2)):
            assert layer._hosts.get(layer._node_at(point)) != other.ref


def test_an_observation_stands_at_its_element_or_in_the_corner_of_its_frame(stand):
    frame, item = _frame("tracked"), _element("tracked-box", 400, 400, 1200, 800)
    box, own, other = Ref("element", item.id), Ref("observation", "own", "track"), Ref("observation", "other", "track")
    layer = stand.display([stand.current, frame, box, own, other], [
        Link("next_frame", stand.current, frame.ref), Link("on_frame", box, frame.ref),
        Link("observed_on", own, frame.ref), Link("observed_on", other, frame.ref),
        Link("confirmed_member", box, own)], elements=[item])
    stand.look(frame.ref, 400)
    card = layer.drawing.cards[frame.ref]
    marks = {ref: layer._marker_box(ref, layer.drawing.markers[ref], card) for ref in (box, own, other)}
    assert all(card.contains(mark) for mark in marks.values())
    assert marks[own].contains(marks[box].topRight()) and not marks[other].intersects(marks[box])
    # The small mark lies inside the large one and still gets the pointer.
    assert [layer._node_at(marks[ref].center()) for ref in (own, other)] == [own, other]


def _cloud(stand, dataset, frames):
    """Links of a dataset to its frames, which stand on the map by themselves too and are not its pile."""
    return [link for node in frames for link in (
        Link("next_frame", stand.current, node.ref), Link("assigned_dataset", node.ref, dataset))]


def _shown(layer, hub):
    """Cards of the pictures a node shows in its cloud."""
    return {ref: card for card, ref, _, alpha in layer.drawing.chip_cells[layer._ix[hub]][1] if alpha > 0.5}


def test_a_card_has_the_proportions_of_its_own_frame_and_the_picture_is_not_stretched(stand, monkeypatch):
    tall, wide, unknown = _frame("tall", (516, 1032)), _frame("wide", (1920, 480)), _frame("not seen yet", None)
    layer = stand.display([stand.current, tall, wide, unknown], [
        Link("next_frame", stand.current, node.ref) for node in (tall, wide, unknown)])
    stand.look(stand.current, 100)
    shapes = {ref: card.height() / card.width() for ref, card in layer.drawing.cards.items()}
    assert shapes[tall.ref] == pytest.approx(2.0) and shapes[wide.ref] == pytest.approx(0.25)
    assert shapes[unknown.ref] == pytest.approx(9 / 16)   # nothing to do with the crop on Canvas
    # A preview of other proportions than expected is fitted into the card.
    square = QImage(100, 100, QImage.Format.Format_RGB32)
    square.fill(QColor("red"))
    monkeypatch.setitem(layer._thumbs._timeline, wide.ref, square)
    stand.look(wide.ref, 300)
    shot, card = layer.grab().toImage(), layer.drawing.cards[wide.ref]

    def is_red(x):
        color = shot.pixelColor(QPointF(x, card.center().y()).toPoint())
        return color.red() > 200 and color.green() < 60

    assert is_red(card.center().x()) and not is_red(card.left() + 6)


def test_what_lies_on_top_of_a_pile_gets_the_click(stand):
    clip = Ref("clip", "pile")
    frames = [_frame(f"pile-{n}", (100, 60)) for n in range(5)]
    items = [_element(f"pile-box-{n}", 10, 10, 90, 50) for n in range(5)]
    layer = stand.display([stand.current, clip, *frames, *(Ref("element", item.id) for item in items)], [
        *(Link("in_clip", ref, clip) for ref in (stand.current, *(node.ref for node in frames))),
        *(Link("on_frame", Ref("element", item.id), node.ref) for item, node in zip(items, frames))],
        elements=items)
    crossed = 0
    for scale in (100, 120, 140):
        stand.look(clip, scale)
        cards = [(ref, layer.drawing.cards[ref]) for ref in layer.drawing.draw_refs if ref.kind == "frame"]
        for n, (below, card) in enumerate(cards):
            for _, cover in cards[n + 1:]:
                shared = card.intersected(cover)
                if not shared.isEmpty():
                    crossed += 1
                    hit = layer._node_at(shared.center())
                    assert layer._hosts.get(hit, hit) != below
    assert crossed


def test_pictures_of_a_cloud_leave_half_of_the_pane_and_the_frames_beside_them_free():
    from screen_selector.selector.ui.canvas.project_map.detail import OccupiedRows

    pane = 1500 * 900
    for width in (60, 150, 300, 450, 620):
        cards = [card for card, _, _ in picture_cells(750, 600, width, [0.5625] * 12, 1.0)]
        assert len(cards) == 12 and max(card.bottom() for card in cards) <= 600.001
        kept = fitting(cards, pane, OccupiedRows())
        area = united(cards[k] for k in kept)
        assert 0 in kept   # the picture right above the name
        assert len(kept) == 1 or area.width() * area.height() <= PANE_SHARE * pane
        # A large frame or the picture of a node nearer to the centre keeps its place.
        assert 0 not in fitting(cards, pane, OccupiedRows([cards[0]]))
        assert 3 in fitting(cards, pane, OccupiedRows([united(cards)]), aimed=3)   # the wheel is turned over it


def test_every_picture_of_a_cloud_has_the_proportions_of_its_frame(stand):
    dataset = Ref("dataset", "mixed")
    frames = [_frame(f"mixed-{n}", size) for n, size in enumerate([(1920, 1080), (516, 1032), (1920, 480)] * 2)]
    layer = stand.display([stand.current, dataset, *frames], _cloud(stand, dataset, frames))
    shapes = {node.ref: node.size[1] / node.size[0] for node in frames}
    for scale in (60, 300):
        stand.look(dataset, scale)
        cells = layer.drawing.chip_cells[layer._ix[dataset]][1]
        assert len(cells) >= 4
        assert all(card.height() / card.width() == pytest.approx(shapes[ref], abs=0.01) for card, ref, _, _ in cells)


def test_pictures_of_neighbouring_clouds_do_not_cover_each_other(stand):
    left, right = Ref("dataset", "left"), Ref("dataset", "right")
    frames = {hub: [_frame(f"{hub.id}-{n}") for n in range(5)] for hub in (left, right)}
    layer = stand.display([stand.current, left, right, *frames[left], *frames[right]],
                          [link for hub, nodes in frames.items() for link in _cloud(stand, hub, nodes)])
    _place(layer, {left: (3.0, 0.0), right: (3.2, 0.0)})
    for scale in (40, 60, 90):
        stand.look(left, scale)
        clouds = [list(_shown(layer, hub).values()) for hub in (left, right)]
        assert any(clouds)
        assert not any(a.intersects(b) for a in clouds[0] for b in clouds[1]), scale


def test_a_cloud_leaves_the_name_of_its_node_free(stand):
    dataset, frames = Ref("dataset", "named"), [_frame(f"named-{n}") for n in range(3)]
    layer = stand.display([stand.current, dataset, *frames], _cloud(stand, dataset, frames))
    stand.look(dataset, 400)
    assert layer.drawing.chip_cells[layer._ix[dataset]][0] >= 0.5   # the cloud is open
    cards = _shown(layer, dataset).values()
    assert cards and not any(card.intersects(layer.drawing.title_hits[dataset]) for card in cards)


def test_closed_clouds_keep_their_shape_and_recheck_neighbours_after_a_move(stand, monkeypatch):
    dataset = Ref("dataset", "folded")
    frames = [_frame(f"fold-{i}") for i in range(6)]
    layer = stand.display([stand.current, dataset, *frames], _cloud(stand, dataset, frames))
    monkeypatch.setattr(layer, "_whole", True)
    _place(layer, {stand.current: (0, 0), dataset: (0.1, 0),
                   **{node.ref: (n + 5, 3) for n, node in enumerate(frames)}})
    camera = 20, QPointF(400, 250)
    layer._geometry(camera)
    hub = layer._ix[dataset]
    assert layer._cloud_crowded(hub)
    cells = layer.drawing.chip_cells[hub][1]
    assert len(cells) == 4
    _place(layer, {dataset: (2.1, 0)})
    layer._geometry(camera)
    assert not layer._cloud_crowded(hub)
    moved = layer.drawing.chip_cells[hub][1]
    for (card, ref, turn, _), (new, image, angle, _) in zip(cells, moved, strict=True):
        assert (image, angle, new.size()) == (ref, turn, card.size())
        assert new.center() == card.center() + QPointF(40, 0)


def test_a_cloud_counts_the_frames_that_found_no_room(stand):
    dataset = Ref("dataset", "many")
    frames = [_frame(f"many-{n}") for n in range(20)]
    layer = stand.display([stand.current, dataset, *frames], _cloud(stand, dataset, frames))
    i = layer._ix[dataset]
    assert (len(layer._chip_images[i]), layer._chip_rest[i]) == (12, 8)
    counted = []
    layer._paint_rest, paint_rest = (lambda painter, card, count: counted.append(count)), layer._paint_rest
    try:
        for scale in (60, 200, 400, 800):
            counted.clear()
            stand.look(dataset, scale)
            spread, cells = layer.drawing.chip_cells[i]
            cards = [card for card, _, _, alpha in cells if alpha > 0.5]
            area = united(cards)
            assert len(cards) <= 1 or area.width() * area.height() <= PANE_SHARE * layer.width() * layer.height()
            large = [card for card in _pictured(layer).values() if card.width() >= layer.PILE_OPEN]
            assert not any(card.intersects(other) for card in cards for other in large)
            assert set(counted) == ({20 - len(cards)} if spread >= 0.5 and cards else set())
    finally:
        layer._paint_rest = paint_rest


def test_cv_is_named_after_its_method_and_says_where_it_is_used(stand):
    own = stand.current
    single = Node(Ref("cv_binding", "single_method:Template-Match", own.id), "single_method",
                  steps=("Template-Match",), members=16)
    chain = Node(Ref("cv_binding", "pipeline_linear:Template-Match:Contours", own.id), "pipeline_linear",
                 steps=("Template-Match", "Contours"), members=1)
    method = Node(Ref("method", "Template-Match"), members=678, frames=158)
    layer = stand.display([own, single, chain, method], [
        *(Link("bound_to", own, node.ref) for node in (single, chain)),
        *(Link("uses", node.ref, method.ref) for node in (single, chain))])
    title = layer._method_title("Template-Match")   # as the CV panel names it
    assert title and title != "Template-Match"
    assert layer._label(single.ref) == f"{title} · элементов: 16"
    assert layer._label(chain.ref) == "Цепочка, шагов: 2 · элементов: 1"
    assert layer._label(method.ref) == f"{title} · кадров: 158"
    assert f"Шаги: {title} → " in layer._describe(chain.ref)
    assert "Используется · кадров: 158 · элементов: 678" in layer._describe(method.ref)
    # The frames stand beside it, a cloud of the same pictures would repeat them.
    assert not {layer._refs[i].kind for i in layer._chip_images} & {"cv_binding", "cv_result", "method"}


def test_the_tooltip_of_a_processing_names_the_states_its_owner_reports(stand, monkeypatch):
    boxes = [Ref("element", str(n)) for n in range(3)]
    cv = Node(Ref("cv_binding", "single_method:Color", stand.current.id), "single_method", steps=("Color",), members=3)
    links = [Link("bound_to", ref, cv.ref) for ref in (stand.current, *boxes)]
    layer = stand.display([stand.current, cv], links[:1])
    owner = layer.owner
    monkeypatch.setattr(owner, "_base", ProjectMap({ref: Node(ref) for ref in (stand.current, *boxes)} | {cv.ref: cv},
                                                   links))
    monkeypatch.setattr(owner.canvas.main_window_logic, "deferred_cv_binding", SimpleNamespace(
        state_for=lambda element: SimpleNamespace(state="stale") if element == "1" else None))
    assert owner.cv_states(cv.ref) == {"assigned": 2, "stale": 1}
    assert "Устарел: 1" in layer._describe(cv.ref)


def test_the_tooltip_of_a_clip_shows_what_its_author_wrote(stand):
    clip = Node(Ref("clip", "a"), "Login", "placed", description="Mark the button")
    layer = stand.display([stand.current, clip], [Link("in_clip", stand.current, clip.ref)])
    assert "Mark the button" in layer._describe(clip.ref).splitlines()


def test_a_name_without_room_becomes_a_dot_that_can_be_pointed_at(stand):
    models = [Ref("trained_model", f"model-{n}") for n in range(8)]
    layer = stand.display([stand.current, *models], [Link("association", stand.current, ref) for ref in models])
    _place(layer, {ref: (3.0, 0.06 * n) for n, ref in enumerate(models)})
    stand.look(models[4], 100)
    assert set(layer.drawing.dots) | set(layer.drawing.title_hits) >= set(models)
    assert layer.drawing.dots and not set(layer.drawing.dots) & set(layer.drawing.title_hits)
    titles = [layer.drawing.title_hits[ref] for ref in models if ref in layer.drawing.title_hits]
    assert not any(a.intersects(b) for n, a in enumerate(titles) for b in titles[n + 1:])
    for ref, dot in layer.drawing.dots.items():
        assert layer._node_at(dot) == ref
        path = next(path for path, pair, _ in layer.drawing.groups if ref in pair)
        assert min((path.pointAtPercent(t) - dot).manhattanLength() for t in (0, 1)) < 12   # its link ends there


@pytest.mark.parametrize("apart", [0.12, 0.04])   # at the edge of another name and right under it
def test_a_name_hidden_until_hover_comes_up_under_the_pointer_and_stays(stand, monkeypatch, apart):
    model, chosen = Ref("trained_model", "hidden"), Ref("trained_model", "chosen")
    layer = stand.display([stand.current, model, chosen], [
        Link("association", stand.current, ref) for ref in (model, chosen)])
    monkeypatch.setattr(layer, "appearance", replace(layer.appearance, titles="none"))
    monkeypatch.setattr(layer, "_selected", chosen)
    _place(layer, {model: (3.0, 0.0), chosen: (3.0, apart)})   # the name of the chosen one takes this place too
    stand.look(model, 100)
    dot, beside = layer.drawing.dots[model], layer.drawing.title_hits[chosen]
    assert model not in layer.drawing.title_hits
    for step in range(30):
        point = dot + QPointF(0.1 * step, 0)
        layer.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove, point, QPointF(layer.mapToGlobal(point.toPoint())),
                                         Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                                         Qt.KeyboardModifier.NoModifier))
        assert layer._hover == model
        layer._cache = None
        layer.repaint()
        if step > 3:
            stand.qtbot.wait(20)
    stand.qtbot.waitUntil(lambda: not layer._moving(), timeout=10000)
    assert layer.drawing.title_hits[model].contains(dot) and layer.drawing.title_hits[chosen] == beside
    layer._hover = None


def test_a_name_never_lies_on_the_picture_of_another_frame(stand):
    other, model = _frame("covering"), Ref("trained_model", "behind")
    layer = stand.display([stand.current, other, model], [
        Link("next_frame", stand.current, other.ref), Link("association", stand.current, model)])
    for scale in (60, 120, 300):
        for dy in (0.0, 0.2, 0.35):
            _place(layer, {other.ref: (3.0, 0.0), model: (3.0, dy)})
            stand.look(other.ref, scale)
            for ref, title in layer.drawing.title_hits.items():
                letters = title.adjusted(4, 2, -4, -2)
                assert not any(letters.intersects(card) for card in _pictured(layer).values()), (scale, dy, ref)


def test_the_list_of_cv_goes_round_a_picture_under_its_frame(stand):
    own = [Node(Ref("cv_binding", f"single_method:{name}", stand.current.id), "single_method", steps=(name,), members=1)
           for name in ("Color", "Template-Match", "Contours")]
    below = _frame("below")
    layer = stand.display([stand.current, below, *own], [
        Link("next_frame", stand.current, below.ref), *(Link("bound_to", stand.current, node.ref) for node in own)])
    x, y = layer._target[own[0].ref]
    _place(layer, {below.ref: (x, y + 0.3)})   # its picture covers the places of the whole list
    stand.look(stand.current, 120)
    card = _pictured(layer)[below.ref]
    rows = [layer.drawing.title_hits[node.ref].adjusted(4, 2, -4, -2) for node in own]
    assert not any(row.intersects(card) for row in rows)
    assert not any(a.intersects(b) for n, a in enumerate(rows) for b in rows[n + 1:])


def test_the_cv_of_the_open_frame_stays_under_it_around_another_centre(stand, monkeypatch):
    clip = Ref("clip", "centre")
    own = Node(Ref("cv_binding", "single_method:Color", stand.current.id), "single_method", steps=("Color",), members=1)
    layer = stand.display([stand.current, own, clip], [
        Link("in_clip", stand.current, clip), Link("bound_to", stand.current, own.ref)], focus=clip)
    monkeypatch.setattr(layer, "depth_mode", "perspective")
    frame, processing = layer._ix[stand.current], layer._ix[own.ref]
    layer._node_depth[frame] = layer._node_depth[processing] = 2.0
    x, y = layer._target[stand.current]
    for far in (-3.0, 3.0):   # the frame stands to a side of the middle of the pane
        _place(layer, {clip: (x + far, y)})
        stand.look(clip, 100)
        rects = layer._geometry()[0]
        assert rects[processing].center().x() == pytest.approx(rects[frame].center().x(), abs=1)
        assert rects[processing].top() > rects[frame].bottom()


def test_cv_moves_with_its_frame(stand):
    frame = _frame("dragged")
    own = Node(Ref("cv_binding", "single_method:Color", frame.ref.id), "single_method", steps=("Color",), members=2)
    method = Node(Ref("method", "Color"), members=2, frames=1)
    layer = stand.display([stand.current, frame, own, method], [
        Link("next_frame", stand.current, frame.ref), Link("bound_to", frame.ref, own.ref),
        Link("uses", own.ref, method.ref)])
    stand.look(frame.ref, 150)
    before = dict(layer._target)
    x, y = before[frame.ref]
    assert before[own.ref][0] == before[method.ref][0] == pytest.approx(x)
    assert y < before[own.ref][1] < before[method.ref][1]
    start = layer.drawing.cards[frame.ref].center().toPoint()
    stand.qtbot.mousePress(layer, Qt.MouseButton.LeftButton, pos=start)
    stand.qtbot.mouseMove(layer, pos=start + QPoint(60, 30))
    stand.qtbot.mouseRelease(layer, Qt.MouseButton.LeftButton, pos=start + QPoint(60, 30))
    for ref in (frame.ref, own.ref, method.ref):
        assert layer._target[ref] == pytest.approx((before[ref][0] + 60 / 150, before[ref][1] + 30 / 150))
    assert layer._target[stand.current] == before[stand.current]
    # Its place follows from the frame. Only what the user moved itself is remembered.
    assert frame.ref in layer._memory and own.ref not in layer._memory


def test_tidying_up_takes_back_cv_that_was_dragged_without_its_frame(stand):
    own = Node(Ref("cv_binding", "single_method:Color", "filtered-out"), "single_method", steps=("Color",), members=2)
    method = Node(Ref("method", "Color"), members=2, frames=1)
    layer = stand.display([stand.current, own, method], [Link("uses", own.ref, method.ref)])
    x, y = place = layer._target[method.ref]
    _place(layer, {method.ref: (x + 2.5, y + 1.0)})
    layer._memory[method.ref] = layer._target[method.ref]
    layer._placed.add(method.ref)
    layer.relayout()
    stand.qtbot.waitUntil(lambda: layer._target[method.ref] == pytest.approx(place, abs=0.01), timeout=30000)


def test_a_method_stays_in_sight_when_one_of_its_frames_is_folded_away(stand, monkeypatch):
    before, after = _frame("folded"), _frame("open")
    cv = [Node(Ref("cv_binding", "single_method:Color", frame.ref.id), "single_method", steps=("Color",), members=1)
          for frame in (before, after)]
    method = Node(Ref("method", "Color"), members=2, frames=2)
    layer = stand.display([stand.current, before, after, *cv, method], [
        *(Link("next_frame", stand.current, frame.ref) for frame in (before, after)),
        *(Link("bound_to", frame.ref, node.ref) for frame, node in zip((before, after), cv)),
        *(Link("uses", node.ref, method.ref) for node in cv)])
    monkeypatch.setattr(layer, "_full", lambda: False)
    for folded, opened in ((0, 1), (1, 0)):   # the method stands in the list of one of them
        frames = (before, after)
        layer._sides = {"before": [frames[folded].ref], "after": [frames[opened].ref], "other": []}
        layer._side_of = {frames[folded].ref: "before", frames[opened].ref: "after"}
        layer._expanded = {"after"}
        layer._update_shown()
        seen = {ref for ref, shown in zip(layer._refs, layer._shown_node) if shown}
        assert seen == {stand.current, frames[opened].ref, cv[opened].ref, method.ref}
    layer._expanded = None


def test_a_chosen_method_shows_the_frames_that_use_it(stand):
    method = Node(Ref("method", "Color"), members=59, frames=59)
    # One frame is a long strip. It does not spread the others over the whole pane.
    frames = [_frame("strip", (490, 2169)), *(_frame(f"used-{n}") for n in range(58))]
    layer = stand.display([stand.current, method, *frames],
                          [Link("uses", ref, method.ref) for ref in (stand.current, *(node.ref for node in frames))],
                          focus=method.ref)
    stand.look()
    pictured = _pictured(layer)
    assert {node.ref for node in frames} <= set(pictured)
    assert all(layer.rect().contains(card.toAlignedRect()) for card in pictured.values())
    cards = list(pictured.values())
    assert not any(a.intersects(b) for n, a in enumerate(cards) for b in cards[n + 1:])
    for ref in pictured.keys() & layer.drawing.title_hits.keys():   # further away it would seem to be the name of another one
        assert 0 <= layer.drawing.title_hits[ref].top() - pictured[ref].bottom() < 2 * layer.drawing.title_hits[ref].height()


def test_the_whole_map_leaves_room_for_the_bar_and_for_the_list_of_cv_under_the_lowest_frame(stand):
    names = ["Color", "Template-Match", "Contours", "Hough-Circles", "Canny"]
    own = [Node(Ref("cv_binding", f"single_method:{name}", stand.current.id), "single_method", steps=(name,), members=1)
           for name in names]
    methods = [Node(Ref("method", name), members=1, frames=1) for name in names]
    clips = [Ref("clip", f"above-{n}") for n in range(12)]   # a high map: the list is long for its scale
    layer = stand.display([stand.current, *own, *methods, *clips], [
        *(Link("bound_to", stand.current, node.ref) for node in own),
        *(Link("uses", node.ref, method.ref) for node, method in zip(own, methods)),
        Link("in_clip", stand.current, clips[0]), *(Link("next_clip", a, b) for a, b in zip(clips, clips[1:]))])
    stand.look()
    rows = sorted((layer.drawing.title_hits[node.ref] for node in (*own, *methods)), key=lambda row: row.top())
    assert all(layer.rect().contains(row.toAlignedRect()) for row in rows)
    assert layer.hud.isVisible()
    assert min(title.top() for title in layer.drawing.title_hits.values()) > layer.hud.geometry().bottom()
    assert all(a.bottom() <= b.top() for a, b in zip(rows, rows[1:]))   # one under another, none is hidden
    for node, method in zip(own, methods):   # a method stands right under the processing that runs it
        assert rows.index(layer.drawing.title_hits[method.ref]) == rows.index(layer.drawing.title_hits[node.ref]) + 1


def test_the_whole_map_leaves_room_for_the_lists_of_neighbouring_frames(stand):
    frames = [Node(stand.current), *(_frame(f"next-{n}") for n in range(4))]
    cv = {Node(Ref("cv_binding", f"single_method:{name}", frame.ref.id), "single_method", steps=(name,), members=12):
          frame.ref for frame in frames for name in ("Template-Match", "Contours")}
    clips = [Ref("clip", f"over-{n}") for n in range(8)]
    layer = stand.display([*frames, *cv, *clips], [
        *(Link("next_frame", a.ref, b.ref) for a, b in zip(frames, frames[1:])),
        *(Link("bound_to", frame, node.ref) for node, frame in cv.items()),
        Link("in_clip", stand.current, clips[0]), *(Link("next_clip", a, b) for a, b in zip(clips, clips[1:]))])
    stand.look()
    rects = layer._geometry()[0]
    lists = [rects[layer._ix[node.ref]] for node in cv]
    assert all(layer.rect().contains(rect.toAlignedRect()) for rect in lists)
    assert not any(a.intersects(b) for n, a in enumerate(lists) for b in lists[n + 1:])   # one under another

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QImage, QPainter
import pytest

from screen_selector.selector.ui.canvas.rendering.view_aid_registry import (CanvasViewAidDefinition, CanvasViewAidDrawContext, CanvasViewAidRegistry)


def test_hit_test_is_owned_by_registry_and_prefers_topmost_region() -> None:
    registry = CanvasViewAidRegistry()
    registry.apply(
        "component_evidence",
        {
            "regions": [
                {"evidence_id": "bottom", "x": 0, "y": 0, "width": 10, "height": 10},
                {"evidence_id": "top", "x": 2, "y": 2, "width": 10, "height": 10},
            ]
        },
    )

    assert registry.hit_test("component_evidence", QPointF(3, 3))["evidence_id"] == "top"
    assert registry.hit_test("component_evidence", QPointF(30, 30)) is None


def test_mapping_payload_is_copied_at_apply_and_read_boundaries() -> None:
    registry = CanvasViewAidRegistry()
    payload = {"regions": [{"track_id": "t1"}]}
    registry.apply("temporal_cv", payload)
    payload["extra"] = True
    payload["regions"][0]["track_id"] = "mutated"

    borrowed = registry.payload("temporal_cv")
    borrowed["changed"] = True
    assert registry.payload("temporal_cv") == {"regions": [{"track_id": "t1"}]}


def test_registering_custom_aid_has_no_handler_side_effect() -> None:
    registry = CanvasViewAidRegistry()
    received = []
    registry.register_handler("legend", received.append)

    assert received == []
    registry.apply("legend", {"range": [0, 255]})
    assert received == [{"range": [0, 255]}]


def test_new_drawable_aid_is_registered_without_canvas_widget_change(qapp) -> None:
    registry = CanvasViewAidRegistry()

    def draw_marker(painter, payload, _context):
        painter.fillRect(1, 1, 3, 3, QColor(payload["color"]))

    registry.register(
        CanvasViewAidDefinition(
            "marker",
            "agent",
            lambda payload: dict(payload),
            draw_marker,
            z_order=999,
        ),
        initial_payload={"color": "red"},
    )
    target = QImage(8, 8, QImage.Format.Format_RGBA8888)
    target.fill(QColor("transparent"))
    painter = QPainter(target)
    registry.draw_layer(
        "agent",
        painter,
        context=CanvasViewAidDrawContext(scale_factor=1.0),
    )
    painter.end()

    assert target.pixelColor(2, 2) == QColor("red")


def test_builtin_drawers_tolerate_empty_payloads(qapp) -> None:
    registry = CanvasViewAidRegistry()
    target = QImage(8, 8, QImage.Format.Format_RGBA8888)
    painter = QPainter(target)
    context = CanvasViewAidDrawContext(scale_factor=1.0, base_image=target)

    registry.draw_layer("cv", painter, context=context)
    registry.draw_layer("agent", painter, context=context)
    registry.draw_layer("view_aids", painter, context=context)
    painter.end()


def test_transient_frames_can_be_painted_only_by_the_interaction_overlay(qapp) -> None:
    registry = CanvasViewAidRegistry()
    registry.apply(
        "region_draft",
        {"type": "rect", "bbox": {"x": 2, "y": 2, "w": 8, "h": 6}},
    )
    target = QImage(16, 12, QImage.Format.Format_RGBA8888)
    target.fill(QColor("transparent"))
    painter = QPainter(target)
    context = CanvasViewAidDrawContext(scale_factor=1.0, base_image=target)

    registry.draw_layer(
        "view_aids",
        painter,
        context=context,
        excluded_names=("region_draft", "object_marquee"),
    )
    assert target.pixelColor(2, 2).alpha() == 0

    registry.draw_names(("region_draft", "object_marquee"), painter, context=context)
    painter.end()

    assert target.pixelColor(2, 2).alpha() > 0


def test_faulty_drawer_does_not_block_later_registered_aid(qapp, caplog) -> None:
    registry = CanvasViewAidRegistry()
    registry.register(
        CanvasViewAidDefinition(
            "broken",
            "diagnostics",
            lambda payload: payload,
            lambda _painter, _payload, _context: (_ for _ in ()).throw(
                RuntimeError("broken drawer")
            ),
            z_order=1,
        ),
        initial_payload=None,
    )
    registry.register(
        CanvasViewAidDefinition(
            "survivor",
            "diagnostics",
            lambda payload: payload,
            lambda painter, _payload, _context: painter.fillRect(
                0, 0, 2, 2, QColor("green")
            ),
            z_order=2,
        ),
        initial_payload=None,
    )
    target = QImage(4, 4, QImage.Format.Format_RGBA8888)
    target.fill(QColor("transparent"))
    painter = QPainter(target)

    registry.draw_layer(
        "diagnostics",
        painter,
        context=CanvasViewAidDrawContext(scale_factor=1.0),
    )
    assert painter.isActive()
    painter.end()
    assert target.pixelColor(0, 0) == QColor("green")
    assert "Canvas view aid draw failed: broken" in caplog.text


def test_failed_registration_does_not_reserve_name() -> None:
    registry = CanvasViewAidRegistry()
    broken = CanvasViewAidDefinition(
        "optional",
        None,
        lambda _payload: (_ for _ in ()).throw(ValueError("invalid initial")),
    )
    with pytest.raises(ValueError, match="invalid initial"):
        registry.register(broken, initial_payload=None)

    registry.register_handler("optional", lambda _payload: None)


def test_registry_rejects_duplicate_and_unknown_aids() -> None:
    registry = CanvasViewAidRegistry()
    with pytest.raises(ValueError, match="already exists"):
        registry.register_handler("cv", lambda _payload: None)
    with pytest.raises(ValueError, match="Unsupported"):
        registry.apply("missing", {})

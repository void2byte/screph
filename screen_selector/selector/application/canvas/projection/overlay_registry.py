"""Typed retained overlay registry for the multi-presentation canvas."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from screen_selector.selector.domain.canvas_presentation import (
    CanvasOverlayDescriptor,
    CanvasOverlayEnvelope,
    CanvasOverlayHitTestPolicy,
    CanvasOverlayId,
    CanvasOverlayScope,
)
from screen_selector.selector.domain.canvas_render_snapshot import (
    freeze_canvas_render_value,
)

OverlayPayloadValidator = Callable[[object], None]
OverlayClearFactory = Callable[[object], object]


@dataclass(frozen=True, slots=True)
class CanvasOverlayDefinition:
    overlay_id: str
    payload_schema_version: int
    clear_payload: OverlayClearFactory
    validate_payload: OverlayPayloadValidator
    z_order: int = 0
    hit_test_policy: CanvasOverlayHitTestPolicy | str = CanvasOverlayHitTestPolicy.NONE

    def __post_init__(self) -> None:
        overlay_id = str(self.overlay_id or "").strip()
        if not overlay_id:
            raise ValueError("overlay_id must be non-empty")
        if int(self.payload_schema_version) <= 0:
            raise ValueError("payload_schema_version must be positive")
        if not callable(self.clear_payload) or not callable(self.validate_payload):
            raise TypeError(
                "overlay definition requires validation and clear callables"
            )
        object.__setattr__(self, "overlay_id", overlay_id)
        object.__setattr__(
            self,
            "hit_test_policy",
            CanvasOverlayHitTestPolicy(self.hit_test_policy),
        )


class CanvasOverlayRegistry:
    """Validate, retain, clear and match overlay envelopes by typed scope."""

    def __init__(self) -> None:
        self._definitions: dict[str, CanvasOverlayDefinition] = {}
        self._envelopes: dict[tuple[object, ...], CanvasOverlayEnvelope] = {}
        self._revision = 0
        for definition in default_canvas_overlay_definitions():
            self.register_definition(definition)

    @property
    def revision(self) -> int:
        return self._revision

    def register_definition(self, definition: CanvasOverlayDefinition) -> None:
        if not isinstance(definition, CanvasOverlayDefinition):
            raise TypeError("definition must be CanvasOverlayDefinition")
        existing = self._definitions.get(definition.overlay_id)
        if existing is not None and existing != definition:
            raise ValueError(
                f"overlay type is already registered: {definition.overlay_id}"
            )
        self._definitions[definition.overlay_id] = definition

    def definition(self, overlay_id: str) -> CanvasOverlayDefinition:
        normalized = self._normalize_id(overlay_id)
        try:
            return self._definitions[normalized]
        except KeyError as exc:
            raise ValueError(f"Unsupported canvas overlay type: {normalized}") from exc

    def publish(
        self,
        descriptor: CanvasOverlayDescriptor,
        payload: object,
    ) -> CanvasOverlayEnvelope:
        if not isinstance(descriptor, CanvasOverlayDescriptor):
            raise TypeError("descriptor must be CanvasOverlayDescriptor")
        definition = self.definition(descriptor.name)
        definition.validate_payload(payload)
        self._revision += 1
        envelope = CanvasOverlayEnvelope(
            descriptor=descriptor,
            payload=freeze_canvas_render_value(payload),
            payload_schema_version=definition.payload_schema_version,
            z_order=definition.z_order,
            hit_test_policy=definition.hit_test_policy,
            overlay_revision=self._revision,
        )
        self._envelopes[self.key(descriptor)] = envelope
        return envelope

    def envelope(
        self,
        descriptor: CanvasOverlayDescriptor,
    ) -> CanvasOverlayEnvelope | None:
        return self._envelopes.get(self.key(descriptor))

    def clear_envelope(
        self,
        descriptor: CanvasOverlayDescriptor,
        *,
        previous_payload: object = None,
        view: object = None,
    ) -> CanvasOverlayEnvelope:
        return self.publish(
            descriptor,
            self.empty_payload(
                descriptor.name,
                previous_payload=previous_payload,
                view=view,
            ),
        )

    def empty_payload(
        self,
        overlay_id: str,
        *,
        previous_payload: object = None,
        view: object = None,
    ) -> object:
        definition = self.definition(overlay_id)
        if (
            previous_payload is None
            and definition.overlay_id == "cv"
            and view is not None
        ):
            previous_payload = (
                None,
                int(getattr(view, "cv_overlay_alpha", 128)),
                int(getattr(view, "cv_overlay_stroke_width", 1)),
                bool(getattr(view, "cv_overlay_fill", True)),
            )
        return freeze_canvas_render_value(definition.clear_payload(previous_payload))

    def applicable(
        self,
        *,
        source_revision: int,
        context_revision: int,
        frame=None,
    ) -> tuple[CanvasOverlayEnvelope, ...]:
        matches = []
        for envelope in self._envelopes.values():
            descriptor = envelope.descriptor
            if descriptor.source_revision != int(
                source_revision
            ) or descriptor.context_revision != int(context_revision):
                continue
            if descriptor.scope is CanvasOverlayScope.CANONICAL:
                matches.append(envelope)
                continue
            if frame is None:
                continue
            if descriptor.scope is CanvasOverlayScope.PRESENTATION and (
                str(getattr(frame, "presentation_id", "")) == descriptor.presentation_id
                and int(getattr(frame, "material_revision", -1))
                == descriptor.material_revision
            ):
                matches.append(envelope)
                continue
            provenance = dict(getattr(frame, "provenance", {}) or {})
            if descriptor.scope is CanvasOverlayScope.ARTIFACT and (
                str(provenance.get("artifact_ref", "")) == descriptor.artifact_ref
                and int(provenance.get("artifact_revision", -1))
                == descriptor.artifact_revision
            ):
                matches.append(envelope)
        return tuple(
            sorted(
                matches,
                key=lambda item: (
                    int(item.z_order),
                    item.descriptor.name,
                    int(item.overlay_revision),
                ),
            )
        )

    def advance_source(self, source_revision: int, context_revision: int) -> None:
        """Drop scoped overlays and retain canonical clear state for late panes."""

        canonical = {}
        for envelope in self._envelopes.values():
            if envelope.descriptor.scope is CanvasOverlayScope.CANONICAL:
                canonical[envelope.descriptor.name] = envelope
        self._envelopes.clear()
        for overlay_id, previous in canonical.items():
            self.publish(
                CanvasOverlayDescriptor(
                    name=overlay_id,
                    scope=CanvasOverlayScope.CANONICAL,
                    source_revision=int(source_revision),
                    context_revision=int(context_revision),
                ),
                self.empty_payload(
                    overlay_id,
                    previous_payload=previous.payload,
                ),
            )

    def clear(self) -> None:
        self._envelopes.clear()

    @staticmethod
    def key(descriptor: CanvasOverlayDescriptor) -> tuple[object, ...]:
        return (
            descriptor.name,
            descriptor.scope.value,
            descriptor.source_revision,
            descriptor.context_revision,
            descriptor.presentation_id,
            descriptor.artifact_ref,
            descriptor.material_revision,
            descriptor.artifact_revision,
        )

    @staticmethod
    def _normalize_id(overlay_id: object) -> str:
        value = getattr(overlay_id, "value", overlay_id)
        normalized = str(value or "").strip()
        if not normalized:
            raise ValueError("overlay_id must be non-empty")
        return normalized


def default_canvas_overlay_definitions() -> tuple[CanvasOverlayDefinition, ...]:
    mapping_ids = (
        ("action_cv", 100),
        ("temporal_cv", 110),
        ("component_evidence", 120),
        ("agent_preview", 130),
    )
    return (
        CanvasOverlayDefinition(
            "cv",
            1,
            _clear_cv_payload,
            _validate_cv_payload,
            z_order=90,
        ),
        *(
            CanvasOverlayDefinition(
                overlay_id,
                1,
                lambda _payload: {},
                _validate_mapping_payload,
                z_order=z_order,
                hit_test_policy=(
                    CanvasOverlayHitTestPolicy.OVERLAY_ITEMS
                    if overlay_id in {"temporal_cv", "component_evidence"}
                    else CanvasOverlayHitTestPolicy.NONE
                ),
            )
            for overlay_id, z_order in mapping_ids
        ),
        CanvasOverlayDefinition(
            "active_segment_line",
            1,
            lambda _payload: None,
            _validate_line_payload,
            z_order=140,
        ),
        # Draft of a source-image edit; a source advance clears it.
        CanvasOverlayDefinition(
            CanvasOverlayId.IMAGE_EDIT_PREVIEW.value,
            1,
            lambda _payload: {},
            _validate_mapping_payload,
            z_order=170,
        ),
    )


def _validate_mapping_payload(payload: object) -> None:
    if not isinstance(payload, Mapping):
        raise TypeError("overlay payload must be a mapping")


def _validate_cv_payload(payload: object) -> None:
    if not isinstance(payload, (tuple, list)) or len(payload) != 4:
        raise TypeError("cv overlay payload must contain image, alpha, stroke and fill")
    _image, alpha, stroke_width, fill = payload
    int(alpha)
    int(stroke_width)
    if not isinstance(fill, bool):
        raise TypeError("cv overlay fill flag must be bool")


def _validate_line_payload(payload: object) -> None:
    if payload is not None and (
        not isinstance(payload, (tuple, list)) or len(payload) != 2
    ):
        raise TypeError("active segment line must contain two points")


def _clear_cv_payload(payload: object) -> tuple[object, int, int, bool]:
    try:
        _image, alpha, stroke_width, fill = payload
    except (TypeError, ValueError):
        alpha, stroke_width, fill = 128, 1, True
    return None, int(alpha), int(stroke_width), bool(fill)

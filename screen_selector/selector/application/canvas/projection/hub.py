"""Fan one canonical selector canvas projection out to multiple views."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from time import perf_counter_ns

from PySide6.QtCore import QObject, Signal

from screen_selector.selector.application.canvas.projection.overlay_registry import (
    CanvasOverlayDefinition,
    CanvasOverlayRegistry,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasOverlayDescriptor,
    CanvasOverlayEnvelope,
    CanvasOverlayScope,
)
from screen_selector.selector.domain.canvas_render_snapshot import (
    BorrowedCanvasRenderView,
)
from screen_selector.selector.application.canvas.projection.render_metrics import (
    CanvasRenderMetrics,
)

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class _PaneProjection:
    view: object
    visibility_owner: object | None = None
    read_only: bool = False
    dirty: bool = True
    applied_source_revision: int = -1
    applied_context_revision: int = -1
    applied_render_revision: int = -1


class CanvasProjectionHub(QObject):
    """Publish source and shallow render snapshots to registered pane views."""

    snapshot_published = Signal(object)
    source_published = Signal(int, int)

    def __init__(
        self, parent=None, *, render_metrics: CanvasRenderMetrics | None = None
    ) -> None:
        super().__init__(parent)
        self._panes: dict[str, _PaneProjection] = {}
        self._source = None
        self._context = None
        self._source_revision = 0
        self._context_revision = 0
        self._snapshot: BorrowedCanvasRenderView | None = None
        self._display_image = None
        self._display_active = False
        self._display_source_revision = -1
        self._presentation_display_owner = None
        self._legacy_display_owner = None
        self._layer_stack = None
        self._profile_line = None
        self._measurements: tuple[object, ...] = ()
        self._selected_measurement_id = ""
        self._overlay_registry = CanvasOverlayRegistry()
        self._applied_overlays_by_view: dict[
            int,
            dict[tuple[object, ...], CanvasOverlayEnvelope],
        ] = {}
        self._view_options: dict[str, object] = {}
        self._render_metrics = render_metrics or CanvasRenderMetrics()

    @property
    def source_revision(self) -> int:
        return self._source_revision

    @property
    def context_revision(self) -> int:
        return self._context_revision

    @property
    def current_snapshot(self) -> BorrowedCanvasRenderView | None:
        return self._snapshot

    @property
    def current_source_context(self) -> object | None:
        """Expose source geometry context to revision-gated adapters."""

        return self._context

    @property
    def current_source(self) -> object | None:
        """Expose immutable source identity to revision-gated adapters."""

        return self._source

    @property
    def overlay_registry(self) -> CanvasOverlayRegistry:
        return self._overlay_registry

    def register_overlay_type(self, definition: CanvasOverlayDefinition) -> None:
        """Register an extensible overlay payload contract for this projection."""

        self._overlay_registry.register_definition(definition)

    @property
    def display_channel(self) -> str:
        if self._presentation_display_owner is not None:
            return "presentation"
        if self._legacy_display_owner is not None:
            return "legacy_global"
        return "unclaimed"

    def claim_presentation_display_owner(self, owner: object) -> None:
        """Make pane presentations the sole display-raster authority."""

        if owner is None:
            raise ValueError("presentation display owner is required")
        if self._legacy_display_owner is not None:
            raise RuntimeError(
                "Legacy global display is already active on this canvas projection"
            )
        existing = self._presentation_display_owner
        if existing is not None and existing is not owner:
            raise RuntimeError("Canvas presentation display already has another owner")
        self._presentation_display_owner = owner
        self._display_image = None
        self._display_active = False
        self._display_source_revision = self._source_revision

    def claim_legacy_display_owner(self, owner: object) -> None:
        """Reserve the compatibility display channel for one legacy adapter."""

        if owner is None:
            raise ValueError("legacy display owner is required")
        if self._presentation_display_owner is not None:
            raise RuntimeError(
                "Pane presentations already own display rasters on this canvas projection"
            )
        existing = self._legacy_display_owner
        if existing is not None and existing is not owner:
            raise RuntimeError("Legacy global display already has another owner")
        self._legacy_display_owner = owner

    def pane_ids(self) -> tuple[str, ...]:
        return tuple(self._panes)

    def register_overlay_definition(
        self,
        definition: CanvasOverlayDefinition,
    ) -> None:
        self._overlay_registry.register_definition(definition)

    def register_pane(
        self,
        pane_id: str,
        view: object,
        *,
        visibility_owner: object | None = None,
        read_only: bool = False,
        initialize_hidden: bool = False,
    ) -> None:
        """Register a view and optionally initialize it before it is shown.

        ``initialize_hidden`` is reserved for lifecycle owners that publish the
        pane to other Canvas collaborators immediately after registration.  It
        keeps the general lazy-hidden-pane contract while ensuring those
        collaborators never observe an uninitialized projection.
        """

        normalized = str(pane_id or "").strip()
        if not normalized:
            raise ValueError("pane_id must be non-empty")
        if view is None:
            raise ValueError("view is required")
        existing = self._panes.get(normalized)
        if existing is not None and existing.view is not view:
            raise ValueError(f"pane_id is already registered: {normalized}")
        setter = getattr(view, "set_projection_identity", None)
        if callable(setter):
            setter(normalized, read_only=bool(read_only))
        hub_setter = getattr(view, "set_projection_hub", None)
        if callable(hub_setter):
            hub_setter(self)
        state = existing or _PaneProjection(view=view)
        state.visibility_owner = visibility_owner
        state.read_only = bool(read_only)
        state.dirty = True
        self._panes[normalized] = state
        synchronized = (
            self._apply_current(state)
            if initialize_hidden
            else self.ensure_current(normalized)
        )
        if initialize_hidden and not synchronized:
            if existing is None:
                self.unregister_pane(normalized)
            projection_state = self._view_projection_state(view)
            logger.error(
                "Canvas pane initialization failed before attachment: "
                "pane=%s source_revision=%s context_revision=%s "
                "render_revision=%s view_state=%s",
                normalized,
                self._source_revision,
                self._context_revision,
                getattr(self._snapshot, "render_revision", -1),
                projection_state,
            )
            raise RuntimeError(
                f"Canvas pane could not initialize its projection: {normalized}"
            )
        if initialize_hidden:
            logger.info(
                "Canvas pane projection initialized before attachment: "
                "pane=%s source_revision=%s context_revision=%s "
                "render_revision=%s",
                normalized,
                self._source_revision,
                self._context_revision,
                getattr(self._snapshot, "render_revision", -1),
            )

    def unregister_pane(self, pane_id: str) -> object | None:
        normalized = str(pane_id or "").strip()
        state = self._panes.pop(normalized, None)
        if state is None:
            return None
        self._applied_overlays_by_view.pop(id(state.view), None)
        hub_setter = getattr(state.view, "set_projection_hub", None)
        if callable(hub_setter):
            hub_setter(None)
        return state.view

    def mark_dirty(self, pane_id: str) -> None:
        state = self._panes.get(str(pane_id or "").strip())
        if state is not None:
            state.dirty = True

    def pane_is_interaction_compatible(self, pane_id: str) -> bool:
        """Return whether a pane can safely own canonical document gestures."""

        normalized = str(pane_id or "").strip()
        state = self._panes.get(normalized)
        if state is None or state.read_only:
            return False
        if bool(getattr(state.view, "projection_read_only", False)):
            return False
        if not callable(getattr(state.view, "map_widget_to_canvas", None)):
            return False
        projection_state = self._view_projection_state(state.view)
        return bool(
            state.applied_source_revision == self._source_revision
            and state.applied_context_revision == self._context_revision
            and projection_state is not None
            and projection_state.matches(
                source_revision=self._source_revision,
                context_revision=self._context_revision,
            )
        )

    def resolve_overlay_target(
        self,
        name: str,
        *,
        scope: str,
        source_revision: int,
        context_revision: int,
        presentation_id: str = "",
        artifact_ref: str = "",
        material_revision: int | None = None,
        artifact_revision: int | None = None,
    ) -> object | None:
        """Resolve an explicitly scoped, revision-checked overlay target."""

        targets = self.resolve_overlay_targets(
            name,
            scope=scope,
            source_revision=source_revision,
            context_revision=context_revision,
            presentation_id=presentation_id,
            artifact_ref=artifact_ref,
            material_revision=material_revision,
            artifact_revision=artifact_revision,
        )
        return targets[0] if targets else None

    def resolve_overlay_targets(
        self,
        name: str,
        *,
        scope: str,
        source_revision: int,
        context_revision: int,
        presentation_id: str = "",
        artifact_ref: str = "",
        material_revision: int | None = None,
        artifact_revision: int | None = None,
    ) -> tuple[object, ...]:
        """Resolve all panes that own one exact overlay scope/material."""

        self._overlay_registry.definition(name)
        normalized_scope = str(scope or "").strip().lower()
        if normalized_scope not in {"canonical", "presentation", "artifact"}:
            raise ValueError(f"Unsupported canvas overlay scope: {scope!r}")
        if int(source_revision) != self._source_revision:
            return ()
        if int(context_revision) != self._context_revision:
            return ()
        if normalized_scope == "canonical":
            primary = self._panes.get("primary")
            if primary is None or not self.ensure_current("primary"):
                return ()
            return tuple(
                state.view
                for state in self._panes.values()
                if self._pane_visible(state) and self._state_matches_current(state)
            )
        wanted_presentation = str(presentation_id or "").strip()
        wanted_artifact = str(artifact_ref or "").strip()
        if normalized_scope == "presentation" and (
            not wanted_presentation or material_revision is None
        ):
            return ()
        if normalized_scope == "artifact" and (
            not wanted_artifact or artifact_revision is None
        ):
            return ()
        targets = []
        for pane_id, state in self._panes.items():
            if not self.ensure_current(pane_id) or not self._state_matches_current(
                state
            ):
                continue
            frame = self._presentation_frame_for_view(state.view)
            if frame is None:
                continue
            if (
                normalized_scope == "presentation"
                and str(getattr(frame, "presentation_id", "")) == wanted_presentation
                and int(getattr(frame, "material_revision", -1))
                == int(material_revision)
            ):
                targets.append(state.view)
                continue
            provenance = dict(getattr(frame, "provenance", {}) or {})
            if (
                normalized_scope == "artifact"
                and str(provenance.get("artifact_ref", "")) == wanted_artifact
                and int(provenance.get("artifact_revision", -1))
                == int(artifact_revision)
            ):
                targets.append(state.view)
        return tuple(targets)

    def publish_named_overlay(
        self,
        name: str,
        payload: object,
        *,
        scope: str,
        source_revision: int,
        context_revision: int,
        presentation_id: str = "",
        artifact_ref: str = "",
        material_revision: int | None = None,
        artifact_revision: int | None = None,
    ) -> bool:
        """Publish a revision-checked overlay through the shared projection."""

        if int(source_revision) != self._source_revision:
            return False
        if int(context_revision) != self._context_revision:
            return False
        normalized_scope = str(getattr(scope, "value", scope) or "").strip().lower()
        if normalized_scope == CanvasOverlayScope.PRESENTATION.value and (
            not str(presentation_id or "").strip() or material_revision is None
        ):
            return False
        if normalized_scope == CanvasOverlayScope.ARTIFACT.value and (
            not str(artifact_ref or "").strip() or artifact_revision is None
        ):
            return False

        descriptor = self._overlay_descriptor(
            name,
            scope=scope,
            source_revision=source_revision,
            context_revision=context_revision,
            presentation_id=presentation_id,
            artifact_ref=artifact_ref,
            material_revision=material_revision,
            artifact_revision=artifact_revision,
        )
        targets = self.resolve_overlay_targets(
            descriptor.name,
            scope=descriptor.scope.value,
            source_revision=descriptor.source_revision,
            context_revision=descriptor.context_revision,
            presentation_id=descriptor.presentation_id,
            artifact_ref=descriptor.artifact_ref,
            material_revision=descriptor.material_revision,
            artifact_revision=descriptor.artifact_revision,
        )
        envelope = self._overlay_registry.publish(descriptor, payload)
        for target in targets:
            self._apply_overlay_envelope(target, envelope)
        # Valid scoped state is retained even before its pane is mounted.
        return True

    def clear_named_overlay(self, name: str, **scope) -> bool:
        """Clear a named overlay only from its explicitly matched targets."""
        if int(scope.get("source_revision", -1)) != self._source_revision:
            return False
        if int(scope.get("context_revision", -1)) != self._context_revision:
            return False
        descriptor = self._overlay_descriptor(name, **scope)
        targets = self.resolve_overlay_targets(
            descriptor.name,
            scope=descriptor.scope.value,
            source_revision=descriptor.source_revision,
            context_revision=descriptor.context_revision,
            presentation_id=descriptor.presentation_id,
            artifact_ref=descriptor.artifact_ref,
            material_revision=descriptor.material_revision,
            artifact_revision=descriptor.artifact_revision,
        )
        previous = self._overlay_registry.envelope(descriptor)
        envelope = self._overlay_registry.clear_envelope(
            descriptor,
            previous_payload=(previous.payload if previous is not None else None),
            view=targets[0],
        )
        for target in targets:
            self._apply_overlay_envelope(target, envelope)
        return True

    def clear_scoped_overlays_for_view(self, view: object) -> int:
        """Clear overlays bound to the previous presentation in one view."""

        applied = self._applied_overlays_by_view.get(id(view), {})
        scoped = tuple(
            (key, envelope)
            for key, envelope in applied.items()
            if envelope.descriptor.scope is not CanvasOverlayScope.CANONICAL
        )
        for key, envelope in scoped:
            self._apply_overlay_payload(
                view,
                envelope.descriptor.name,
                self._overlay_registry.empty_payload(
                    envelope.descriptor.name,
                    previous_payload=envelope.payload,
                    view=view,
                ),
            )
            applied.pop(key, None)
        if not applied:
            self._applied_overlays_by_view.pop(id(view), None)
        return len(scoped)

    def replay_overlays_for_view(self, view: object) -> bool:
        """Replay retained overlays after a pane changes presentation identity."""

        for state in self._panes.values():
            if state.view is not view:
                continue
            if not self._pane_visible(state) or not self._state_matches_current(state):
                state.dirty = True
                return False
            self._apply_overlays(state)
            return True
        return False

    def ensure_current(self, pane_id: str) -> bool:
        state = self._panes.get(str(pane_id or "").strip())
        if state is None or not self._pane_visible(state):
            return False
        if not state.dirty and self._projection_matches_current(state):
            return True
        return self._apply_current(state)

    def publish_source(
        self,
        source: object,
        context: object,
        *,
        source_revision: int,
        context_revision: int,
    ) -> bool:
        source_revision = int(source_revision)
        context_revision = int(context_revision)
        if source_revision < self._source_revision:
            return False
        if (
            source_revision == self._source_revision
            and context_revision < self._context_revision
        ):
            return False
        source_changed = source_revision != self._source_revision
        context_changed = context_revision != self._context_revision
        self._source = source
        self._context = context
        self._source_revision = source_revision
        self._context_revision = context_revision
        if source_changed:
            self._display_image = None
            self._display_active = False
            self._display_source_revision = source_revision
            if (
                self._snapshot is not None
                and self._snapshot.source_revision != source_revision
            ):
                self._snapshot = None
        projection_changed = source_changed or context_changed
        if projection_changed:
            self._clear_source_bound_overlays()
        for state in self._panes.values():
            state.dirty = True
            if self._pane_visible(state):
                if self._apply_source(state):
                    self._apply_display(state)
                    if projection_changed:
                        self._apply_overlays(state)
        self.source_published.emit(source_revision, context_revision)
        return True

    def publish(self, snapshot: BorrowedCanvasRenderView) -> bool:
        if not isinstance(snapshot, BorrowedCanvasRenderView):
            raise TypeError("snapshot must be BorrowedCanvasRenderView")
        snapshot.assert_access_thread()
        if snapshot.source_revision != self._source_revision:
            self._record_publish_rejection(snapshot)
            return False
        if snapshot.context_revision != self._context_revision:
            self._record_publish_rejection(snapshot)
            return False
        current = self._snapshot
        if (
            current is not None
            and current.source_revision == snapshot.source_revision
            and snapshot.render_revision <= current.render_revision
        ):
            self._record_publish_rejection(snapshot)
            return False
        self._snapshot = snapshot
        for state in self._panes.values():
            state.dirty = True
            if self._pane_visible(state):
                if self._state_matches_current(state):
                    self._apply_snapshot(state, snapshot)
                else:
                    self._apply_current(state)
        self.snapshot_published.emit(snapshot)
        return True

    def _publish_legacy_display_image(
        self,
        owner: object,
        image: object | None,
        *,
        active: bool,
        source_revision: int | None = None,
    ) -> bool:
        if owner is not self._legacy_display_owner:
            raise RuntimeError(
                "Legacy canvas display publication requires the claimed adapter"
            )
        if self._presentation_display_owner is not None:
            raise RuntimeError(
                "Legacy and presentation display channels cannot be active together"
            )
        revision = (
            self._source_revision if source_revision is None else int(source_revision)
        )
        if revision != self._source_revision:
            return False
        self._display_image = image
        self._display_active = bool(active)
        self._display_source_revision = revision
        for state in self._panes.values():
            if self._pane_visible(state):
                if not self._apply_display(state):
                    state.dirty = True
            else:
                state.dirty = True
        return True

    def publish_layer_stack(self, stack: object) -> None:
        self._layer_stack = stack
        for state in self._panes.values():
            if self._pane_visible(state):
                setter = getattr(state.view, "set_canvas_layer_stack", None)
                if callable(setter):
                    setter(stack)
            else:
                state.dirty = True

    def publish_profile_line(self, line: object | None) -> None:
        self._profile_line = line
        for state in self._panes.values():
            if self._pane_visible(state):
                setter = getattr(state.view, "set_profile_line", None)
                if callable(setter):
                    setter(line)
            else:
                state.dirty = True

    def publish_measurements(
        self,
        measurements: tuple[object, ...],
        selected_id: str,
    ) -> None:
        self._measurements = tuple(measurements or ())
        self._selected_measurement_id = str(selected_id or "")
        for state in self._panes.values():
            if self._pane_visible(state):
                setter = getattr(state.view, "set_measurements", None)
                if callable(setter):
                    setter(self._measurements, self._selected_measurement_id)
            else:
                state.dirty = True

    def publish_overlay(self, name: str, payload: object) -> None:
        descriptor = self._overlay_descriptor(
            name,
            scope=CanvasOverlayScope.CANONICAL.value,
            source_revision=self._source_revision,
            context_revision=self._context_revision,
        )
        envelope = self._overlay_registry.publish(descriptor, payload)
        for state in self._panes.values():
            if self._pane_visible(state) and self._state_matches_current(state):
                self._apply_overlay_envelope(state.view, envelope)
            else:
                state.dirty = True

    def publish_view_option(self, name: str, value: object) -> None:
        normalized = str(name or "").strip()
        if not normalized:
            raise ValueError("view option name must be non-empty")
        self._view_options[normalized] = value
        for state in self._panes.values():
            if self._pane_visible(state):
                setter = getattr(state.view, "apply_shared_view_option", None)
                if callable(setter):
                    setter(normalized, value)
            else:
                state.dirty = True

    def _apply_current(self, state: _PaneProjection) -> bool:
        try:
            if not self._source_matches_current(state) and not self._apply_source(
                state
            ):
                state.dirty = True
                return False
            if (
                self._snapshot is not None
                and not self._snapshot_matches_current(state)
                and not self._apply_snapshot(state, self._snapshot)
            ):
                state.dirty = True
                return False
            if not self._apply_display(state):
                state.dirty = True
                return False
            if self._layer_stack is not None:
                setter = getattr(state.view, "set_canvas_layer_stack", None)
                if callable(setter):
                    setter(self._layer_stack)
            setter = getattr(state.view, "set_profile_line", None)
            if callable(setter):
                setter(self._profile_line)
            setter = getattr(state.view, "set_measurements", None)
            if callable(setter):
                setter(self._measurements, self._selected_measurement_id)
            self._apply_overlays(state)
            option_setter = getattr(state.view, "apply_shared_view_option", None)
            if callable(option_setter):
                for name, value in self._view_options.items():
                    option_setter(name, value)
            state.dirty = False
            return True
        except Exception:
            state.dirty = True
            logger.exception("Failed to apply current canvas projection")
            return False

    @staticmethod
    def _presentation_frame_for_view(view: object) -> object | None:
        getter = getattr(view, "current_presentation_frame", None)
        if callable(getter):
            return getter()
        return getattr(view, "presentation_frame", None)

    def _apply_overlays(self, state: _PaneProjection) -> None:
        frame = self._presentation_frame_for_view(state.view)
        applicable = self._overlay_registry.applicable(
            source_revision=self._source_revision,
            context_revision=self._context_revision,
            frame=frame,
        )
        previous = self._applied_overlays_by_view.setdefault(
            id(state.view),
            {},
        )
        desired = {
            self._overlay_registry.key(envelope.descriptor): envelope
            for envelope in applicable
        }
        for key, envelope in tuple(previous.items()):
            if key in desired:
                continue
            self._apply_overlay_payload(
                state.view,
                envelope.descriptor.name,
                self._overlay_registry.empty_payload(
                    envelope.descriptor.name,
                    previous_payload=envelope.payload,
                    view=state.view,
                ),
            )
            previous.pop(key, None)
        for key, envelope in desired.items():
            applied = previous.get(key)
            if (
                applied is not None
                and applied.overlay_revision == envelope.overlay_revision
            ):
                continue
            self._apply_overlay_envelope(state.view, envelope)

    def _clear_source_bound_overlays(self) -> None:
        """Invalidate pixel/geometry overlays when their projection changes."""

        for state in self._panes.values():
            applied = self._applied_overlays_by_view.get(id(state.view), {})
            cleared_ids = set()
            for envelope in applied.values():
                if envelope.descriptor.scope is CanvasOverlayScope.CANONICAL:
                    continue
                overlay_id = envelope.descriptor.name
                if overlay_id in cleared_ids:
                    continue
                cleared_ids.add(overlay_id)
                self._apply_overlay_payload(
                    state.view,
                    overlay_id,
                    self._overlay_registry.empty_payload(
                        overlay_id,
                        previous_payload=envelope.payload,
                        view=state.view,
                    ),
                )
        self._applied_overlays_by_view.clear()
        self._overlay_registry.advance_source(
            self._source_revision,
            self._context_revision,
        )

    @staticmethod
    def _overlay_descriptor(
        name: str,
        *,
        scope: str,
        source_revision: int,
        context_revision: int,
        presentation_id: str = "",
        artifact_ref: str = "",
        material_revision: int | None = None,
        artifact_revision: int | None = None,
    ) -> CanvasOverlayDescriptor:
        normalized_scope = CanvasOverlayScope(str(scope or "").strip().lower())
        if (
            normalized_scope is CanvasOverlayScope.PRESENTATION
            and material_revision is None
        ):
            raise ValueError("presentation overlay requires material_revision")
        if (
            normalized_scope is CanvasOverlayScope.ARTIFACT
            and artifact_revision is None
        ):
            raise ValueError("artifact overlay requires artifact_revision")
        return CanvasOverlayDescriptor(
            name=str(getattr(name, "value", name) or "").strip(),
            scope=normalized_scope,
            source_revision=int(source_revision),
            context_revision=int(context_revision),
            presentation_id=str(presentation_id or ""),
            artifact_ref=str(artifact_ref or ""),
            material_revision=int(material_revision or 0),
            artifact_revision=int(artifact_revision or 0),
        )

    def _apply_overlay_envelope(
        self,
        view: object,
        envelope: CanvasOverlayEnvelope,
    ) -> bool:
        setter = getattr(view, "apply_overlay_envelope", None)
        if callable(setter):
            setter(envelope)
        elif not self._apply_overlay_payload(
            view,
            envelope.descriptor.name,
            envelope.payload,
        ):
            return False
        key = self._overlay_registry.key(envelope.descriptor)
        self._applied_overlays_by_view.setdefault(id(view), {})[key] = envelope
        return True

    @staticmethod
    def _apply_overlay_payload(view, overlay_id, payload) -> bool:
        setter = getattr(view, "apply_shared_overlay", None)
        if not callable(setter):
            return False
        setter(str(getattr(overlay_id, "value", overlay_id) or "").strip(), payload)
        return True

    def _apply_source(self, state: _PaneProjection) -> bool:
        setter = getattr(state.view, "apply_source_projection", None)
        if callable(setter):
            applied = setter(
                self._source,
                self._context,
                source_revision=self._source_revision,
                context_revision=self._context_revision,
            )
            if applied is False:
                logger.warning(
                    "Canvas source projection rejected by view: "
                    "source_revision=%s context_revision=%s",
                    self._source_revision,
                    self._context_revision,
                )
                return False
        else:
            source_setter = getattr(state.view, "set_image_source", None)
            if callable(source_setter):
                source_setter(self._source)
            context_setter = getattr(state.view, "set_image_context", None)
            if callable(context_setter):
                context_setter(self._context)
        state.applied_source_revision = self._source_revision
        state.applied_context_revision = self._context_revision
        return True

    def _apply_snapshot(
        self,
        state: _PaneProjection,
        snapshot: BorrowedCanvasRenderView,
    ) -> bool:
        started_ns = perf_counter_ns()
        accepted = False
        setter = getattr(state.view, "apply_render_snapshot", None)
        try:
            if callable(setter):
                applied = setter(snapshot)
                if applied is False:
                    logger.warning(
                        "Canvas render snapshot rejected by view: "
                        "source_revision=%s context_revision=%s render_revision=%s",
                        snapshot.source_revision,
                        snapshot.context_revision,
                        snapshot.render_revision,
                    )
                    return False
            else:
                state.view.update_render_data(**snapshot.render_kwargs())
                updater = getattr(state.view, "update", None)
                if callable(updater):
                    updater()
            state.applied_render_revision = snapshot.render_revision
            state.dirty = False
            accepted = True
            return True
        finally:
            self._render_metrics.record(
                "pane_apply",
                perf_counter_ns() - started_ns,
                render_revision=snapshot.render_revision,
                pane_id=str(getattr(state.view, "projection_pane_id", "") or ""),
                pane_count=len(self._panes),
                element_count=len(snapshot.elements),
                feature_count=len(snapshot.features),
                accepted=accepted,
            )

    def _record_publish_rejection(self, snapshot: BorrowedCanvasRenderView) -> None:
        self._render_metrics.record(
            "publish_revision_gate",
            0,
            render_revision=snapshot.render_revision,
            pane_count=len(self._panes),
            element_count=len(snapshot.elements),
            feature_count=len(snapshot.features),
            accepted=False,
        )

    def _apply_display(self, state: _PaneProjection) -> bool:
        if self._presentation_display_owner is not None:
            return True
        if self._display_source_revision != self._source_revision:
            return True
        setter = getattr(state.view, "apply_shared_display_image", None)
        if callable(setter):
            applied = setter(
                self._display_image,
                active=self._display_active,
                source_revision=self._source_revision,
            )
            if applied is False:
                logger.warning(
                    "Canvas shared display image rejected by view: "
                    "source_revision=%s",
                    self._source_revision,
                )
                return False
            return True
        setter = getattr(state.view, "set_display_image", None)
        if callable(setter):
            setter(self._display_image, active=self._display_active)
        return True

    @staticmethod
    def _pane_visible(state: _PaneProjection) -> bool:
        owner = state.visibility_owner
        if owner is None:
            return True
        hidden = getattr(owner, "isHidden", None)
        return not bool(hidden()) if callable(hidden) else True

    def _state_matches_current(self, state: _PaneProjection) -> bool:
        return self._source_matches_current(state)

    def _source_matches_current(self, state: _PaneProjection) -> bool:
        projection_state = self._view_projection_state(state.view)
        return bool(
            state.applied_source_revision == self._source_revision
            and state.applied_context_revision == self._context_revision
            and projection_state is not None
            and projection_state.matches(
                source_revision=self._source_revision,
                context_revision=self._context_revision,
            )
        )

    def _snapshot_matches_current(self, state: _PaneProjection) -> bool:
        snapshot = self._snapshot
        if snapshot is None:
            return True
        projection_state = self._view_projection_state(state.view)
        return bool(
            projection_state is not None
            and self._source_matches_current(state)
            and state.applied_render_revision == snapshot.render_revision
            and projection_state.render_revision == snapshot.render_revision
        )

    def _projection_matches_current(self, state: _PaneProjection) -> bool:
        return bool(
            self._source_matches_current(state)
            and self._snapshot_matches_current(state)
        )

    @staticmethod
    def _view_projection_state(view):
        getter = getattr(view, "projection_state", None)
        if not callable(getter):
            return None
        try:
            return getter()
        except Exception:
            logger.exception("Canvas view projection-state query failed")
            return None

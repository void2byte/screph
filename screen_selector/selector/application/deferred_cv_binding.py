"""Persist deferred CV configuration through Canvas commands; restore explicitly."""

from __future__ import annotations

from contextlib import contextmanager
from copy import copy
import logging
from typing import Mapping

from PySide6.QtCore import QCoreApplication, QObject, QSignalBlocker, QTimer
from dataclasses import dataclass, replace

from screen_selector.cv.deferred_binding import (
    PROPERTY_KEY,
    binding_from_request,
    binding_matches_request,
    binding_recipe_hash,
    element_binding,
)
from screen_selector.cv.panel.constants import restore_algo_mode_selection
from screen_selector.cv.pipeline.models import deserialize_pipeline_spec_strict
from screen_selector.cv.pipeline.method_graph_ui.models import (
    deserialize_graph_spec_strict,
)
from screen_selector.cv.settings_access import cv_app_mode_for_panel
from screen_selector.selector.application.authoring.cv_state import (CanvasCVLifecycle, CanvasCVState, CanvasCVStateStore, action_label, lifecycle_from_state, lifecycle_source_identity, state_from_lifecycle, PROPERTY_KEY as LIFECYCLE_PROPERTY_KEY)
from screen_selector.shared.selection_context import SelectionContextToken

logger = logging.getLogger(__name__)

_NO_PASS = object()


@dataclass(frozen=True, slots=True)
class _BatchItem:
    element_id: str
    binding_hash: str
    context_key: str


class DeferredCVBindingController(QObject):
    def __init__(self, main_window, panel):
        super().__init__(panel)
        self.mw = main_window
        self.panel = panel
        self.cv_states = CanvasCVStateStore()
        # Per object: the revision of its latest run and the state before the run.
        self._runs: dict[str, tuple[int, object]] = {}
        self._batch: list[_BatchItem] = []
        self._batch_skipped: list[dict[str, str]] = []
        self._batch_advance_scheduled = False
        # Selection context shared by the state queries of one render pass.
        self._pass_context = _NO_PASS
        panel.automatic_compute.authored_apply.connect(self.remember)
        panel.automatic_compute.pending_changed.connect(self._on_pending_changed)
        panel.automatic_compute.submitted.connect(self._on_submitted)
        panel.automatic_compute.completed.connect(self._on_completed)
        result_persisted = getattr(panel, "result_persisted", None)
        if result_persisted is not None and hasattr(result_persisted, "connect"):
            result_persisted.connect(self.record_saved_artifact)

    def _element(self, element_id):
        return self.mw.selection_manager.get_element_by_id(element_id)

    @contextmanager
    def selection_context_pass(self):
        """Read the panel's selection context once for a batch of state queries.

        A render pass asks ``state_for`` for every CV-bound frame it shows, and
        each query built the same context token twice (dozens of builds per
        pointer move). The context cannot change inside one synchronous pass.
        """
        if self._pass_context is not _NO_PASS:
            yield
            return
        self._pass_context = None
        try:
            yield
        finally:
            self._pass_context = _NO_PASS

    def _current_context(self):
        if self._pass_context is _NO_PASS:
            return self.panel.current_selection_context_token()
        if self._pass_context is None:
            self._pass_context = self.panel.current_selection_context_token()
        return self._pass_context

    def _write(self, element, binding, *, lifecycle=None):
        properties = dict(element.properties or {})
        if binding is None:
            properties.pop(PROPERTY_KEY, None)
        else:
            properties[PROPERTY_KEY] = binding
        if lifecycle is not None:
            properties[LIFECYCLE_PROPERTY_KEY] = lifecycle
        if properties == dict(element.properties or {}):
            return
        updated = copy(element)
        updated.properties = properties
        self.mw.canvas_controller.update_element(updated)

    def _write_lifecycle(self, element_id: str, state) -> None:
        # A terminal worker notification is execution state. While geometry is
        # a draft, replacing the canonical element here would invalidate the
        # gesture's identity and could persist preview coordinates. The state
        # store still exposes the terminal outcome; committed geometry/source
        # revisions determine whether the durable result is current.
        if getattr(self.panel, "_selection_context_status", "") == "editing":
            return
        element = self._element(element_id)
        binding = element_binding(element)
        if element is None or binding is None:
            return
        context = self._selection_context_payload(
            state.context_key, element_id=element_id
        )
        if not context:
            return
        lifecycle = lifecycle_from_state(
            state,
            binding,
            context,
            source_identity=self._element_source_identity(element, binding),
        )
        properties = dict(element.properties or {})
        if properties.get(LIFECYCLE_PROPERTY_KEY) == lifecycle:
            return
        properties[LIFECYCLE_PROPERTY_KEY] = lifecycle
        updated = copy(element)
        updated.properties = properties
        self.mw.canvas_controller.update_element(updated)

    def _selection_context_payload(self, expected_key: str, *, element_id: str) -> dict:
        current = self._current_context()
        if expected_key and current.stable_key == expected_key:
            return current.to_dict()
        # Persisted contexts are reconstructed only from already valid schema
        # data; a different active selection must never overwrite intent.
        for element in (self._element(element_id),):
            raw = (getattr(element, "properties", None) or {}).get(
                LIFECYCLE_PROPERTY_KEY
            )
            if isinstance(raw, dict):
                context = raw.get("intent", {}).get("selection_context")
                if isinstance(context, dict):
                    key = SelectionContextToken.from_value(context).stable_key
                    if key == expected_key:
                        return dict(context)
        return {}

    def remember(self, request) -> bool:
        """Publish an explicit authored Apply through the canonical owner."""
        context = self.panel.current_selection_context_token()
        element = self._element(context.element_id)
        if element is not None and request.context_revision == context.stable_key:
            try:
                self.validate_assignment(request, element_id=element.id)
            except ValueError as exc:
                # A temporary source can be processed before it is published.
                # Only durable assignment needs a canonical source reference;
                # do not let its validation failure escape a Qt admission slot.
                logger.info("Automatic CV binding was not assigned: %s", exc)
                self.mw.update_status_bar(str(exc))
                return False
            self.assign_request(request, element_id=element.id)
            return True
        return False

    def validate_assignment(self, request, *, element_id: str) -> dict:
        """Validate assignment authority and source identity without mutation."""
        context = self.panel.current_selection_context_token()
        if (not element_id or str(context.element_id) != str(element_id)
                or request.context_revision != context.stable_key):
            raise ValueError(QCoreApplication.translate(
                "DeferredCVBinding", "CV assignment selection changed"))
        element = self._element(element_id)
        if element is None:
            raise ValueError(QCoreApplication.translate(
                "DeferredCVBinding", "CV assignment element no longer exists"))
        binding = binding_from_request(request)
        if not context.source_ref:
            raise ValueError(QCoreApplication.translate(
                "DeferredCVBinding",
                "The target has no saved source reference. Save the source/project, then read Canvas and CV again. Assignment also requires consistent source metadata."))
        if context.source_ref != binding["source_ref"]:
            raise ValueError(QCoreApplication.translate(
                "DeferredCVBinding", "CV assignment source differs from selected element"))
        source_identity = self._element_source_identity(element, binding)
        # Save re-points a frame's objects to the saved file while Capture
        # shows the frame under its own digest; the Capture frame is the same.
        bound_frame = str((element.properties or {}).get("geometry_source_frame_ref") or "")
        same_capture_frame = bool(bound_frame) and bound_frame == str(context.frame_ref or "")
        if (binding["source_sha256"] and source_identity and not same_capture_frame
                and source_identity.removeprefix("sha256:") != binding["source_sha256"].removeprefix("sha256:")
                and str((element.properties or {}).get("geometry_source_sha256") or "")):
            raise ValueError(QCoreApplication.translate(
                "DeferredCVBinding",
                "Canvas and CV source metadata have different image digests. Assignment is unavailable until the project owner reconciles the source identity."))
        return binding

    def assign_request(self, request, *, element_id: str) -> dict:
        """Revalidate and persist CV intent through the canonical Canvas command."""
        binding = self.validate_assignment(request, element_id=element_id)
        return self._persist_assignment(element_id, binding)

    def preview_template_threshold(self, element_id, expected_binding, threshold):
        """Edit one scalar on an existing, self-contained template without loading its historic frame."""
        from screen_selector.cv.reference_assets import reference_digest
        binding = element_binding(self._element(element_id))
        if (binding is None or binding != expected_binding or binding["mode"] != "Template-Match"
                or binding["ui_mode"] != "single_method" or binding["pipeline"] or binding["graph"]
                or str(self.panel.current_selection_context_token().element_id) != element_id):
            raise ValueError(QCoreApplication.translate(
                "DeferredCVBinding", "Activate the inspected single Template-Match element first."))
        params = binding["params"]
        reference_digest(params.get("template_path"))
        if (type(threshold) not in (int, float) or not 0 <= threshold <= 1
                or type(params.get("threshold")) not in (int, float) or params["threshold"] == threshold):
            raise ValueError(QCoreApplication.translate(
                "DeferredCVBinding", "Choose a different template threshold between zero and one."))
        params["threshold"] = float(threshold)
        return binding

    def set_bound_template_threshold(self, element_id, expected_binding, threshold):
        binding = self.preview_template_threshold(element_id, expected_binding, threshold)
        return self._persist_assignment(element_id, binding)

    def _persist_assignment(self, element_id, binding):
        context = self.panel.current_selection_context_token()
        element = self._element(element_id)
        source_identity = self._element_source_identity(element, binding)
        state = CanvasCVState(str(element_id), context.stable_key)
        lifecycle = lifecycle_from_state(
            state, binding, context.to_dict(), source_identity=source_identity,
        )
        self._write(element, binding, lifecycle=lifecycle)
        persisted = self._element(element_id)
        if (element_binding(persisted) != binding
                or (getattr(persisted, "properties", None) or {}).get(LIFECYCLE_PROPERTY_KEY) != lifecycle):
            raise RuntimeError("Canvas did not preserve the assigned CV workflow")
        self.cv_states.assigned(str(element_id), context.stable_key)
        return binding

    def _on_pending_changed(self, pending) -> None:
        if pending is None:
            return
        element = self._element(pending.element_id)
        binding = element_binding(element)
        if binding is None or binding_recipe_hash(binding) != pending.binding_recipe_hash:
            return
        self.cv_states.transition(
            pending.element_id,
            CanvasCVLifecycle.PENDING,
            context_key=pending.context_key,
            message=pending.reason,
        )
        # Pending/running are execution-lane state.  The authored assignment
        # is already durable; writing every scheduler transition would create
        # needless undo/autosave traffic.

    def _on_submitted(self, request) -> None:
        element_id = self._bound_element_for_request(request, submitting=True)
        if not element_id:
            return
        previous = self.cv_states.get(element_id)
        replaces_run = previous is not None and previous.state is CanvasCVLifecycle.RUNNING
        before = self._runs[element_id][1] if replaces_run and element_id in self._runs else previous
        self._runs[element_id] = (request.automatic_revision, before)
        if previous is None or previous.context_key != request.context_revision:
            self.cv_states.assigned(element_id, request.context_revision)
        self.cv_states.transition(
            element_id,
            CanvasCVLifecycle.RUNNING,
            context_key=request.context_revision,
        )

    def _bound_element_for_request(self, request, *, submitting: bool = False) -> str | None:
        element_id = self.cv_states.element_for_context(request.context_revision)
        if not element_id and submitting:
            # Reopening a project can change its path and live source counter.
            # Only submission can adopt a new key. Late completions cannot.
            context = self._current_context()
            if request.context_revision == context.stable_key:
                element_id = context.element_id
        if not element_id:
            return None
        binding = element_binding(self._element(element_id))
        return element_id if binding_matches_request(binding, request) else None

    def _on_completed(self, request, outcome: str, saved: bool) -> None:
        automatic = getattr(self.panel, "automatic_compute", None)
        if (
            bool(getattr(request, "automatic", False))
            and int(getattr(request, "automatic_revision", -1)) >= 0
            and automatic is not None
            and request.context_revision == self.panel.current_selection_context_token().stable_key
            and not automatic.accepts_result(request)
        ):
            # A superseded worker can terminate inside the geometry dialog's
            # nested event loop, before the result owner's revision check.
            outcome = "discarded"
        element_id = self._bound_element_for_request(request)
        if not element_id:
            return
        if outcome == "discarded":
            # Replaced, cancelled or left for another object: that says nothing about
            # the object, it is again what it was before the run. Changed geometry or
            # source still makes it stale, they are compared in state_for. A newer run
            # of the object keeps its own lifecycle.
            revision, before = self._runs.get(element_id, (None, None))
            current = self.cv_states.get(element_id)
            if (revision != request.automatic_revision or current is None
                    or current.state is not CanvasCVLifecycle.RUNNING):
                logger.info("Ignoring the end of a CV run that is no longer the object's latest")
                return
            self._runs.pop(element_id)
            self.cv_states.put_back(element_id, before)
            if before is not None and before.state is CanvasCVLifecycle.PENDING:
                # The run took the offer to calculate, nothing waits any more.
                self.cv_states.transition(element_id, CanvasCVLifecycle.ASSIGNED)
            self.mw.canvas_controller.update_view()
            self._advance_batch(element_id)
            return
        self._runs.pop(element_id, None)
        lifecycle = {
            "ready": CanvasCVLifecycle.READY,
            "stale": CanvasCVLifecycle.STALE,
            "error": CanvasCVLifecycle.ERROR,
        }.get(str(outcome), CanvasCVLifecycle.ERROR)
        state = self.cv_states.transition(
            element_id,
            lifecycle,
            context_key=request.context_revision,
            # force_save is a request intent, not proof that an artifact exists.
            result_saved=None,
            message="" if lifecycle is CanvasCVLifecycle.READY else str(outcome),
        )
        if lifecycle is not CanvasCVLifecycle.READY:
            self._write_lifecycle(element_id, state)
        self._advance_batch(element_id)

    def _advance_batch(self, element_id: str) -> None:
        if self._batch and self._batch[0].element_id == element_id:
            self._batch.pop(0)
            self._schedule_next_batch()

    def state_for(self, element_id: str, *, context_key: str = ""):
        element = self._element(element_id)
        if element is None or element_binding(element) is None:
            # Undo/removal of the canonical assignment invalidates the cache.
            self.cv_states._items.pop(str(element_id), None)
            return None
        if not context_key:
            context = self._current_context()
            if str(getattr(context, "element_id", "")) == str(element_id):
                context_key = context.stable_key
        state = self.cv_states.get(element_id, context_key=context_key)
        if state is None:
            element = self._element(element_id)
            try:
                binding = element_binding(element)
                raw = (getattr(element, "properties", None) or {}).get(
                    LIFECYCLE_PROPERTY_KEY
                )
                if binding is not None and raw is not None:
                    state = state_from_lifecycle(element_id, raw, binding)
                    self.cv_states._items[str(element_id)] = state
            except ValueError:
                logger.warning("Invalid CV lifecycle on %s", element_id, exc_info=True)
        if state is None:
            return None
        try:
            canonical = self._canonical_context_for_element(element_id, state)
        except (TypeError, ValueError, OverflowError):
            # Invalid persisted intent is a CV error, not a failed frame render.
            # Keep the original document/provenance intact. An explicit new
            # computation can replace it with the current typed context.
            return replace(
                state, state=CanvasCVLifecycle.ERROR,
                message="invalid_selection_context", result=None,
                result_saved=False, result_applied=False,
            )
        current = self.cv_states.get(element_id, context_key=canonical.stable_key)
        if current is None:
            return None
        element = self._element(element_id)
        raw = (getattr(element, "properties", None) or {}).get(LIFECYCLE_PROPERTY_KEY)
        if isinstance(raw, dict):
            try:
                binding = element_binding(element)
                if binding is not None and lifecycle_source_identity(raw).removeprefix(
                    "sha256:"
                ) != self._element_source_identity(element, binding).removeprefix(
                    "sha256:"
                ):
                    return self.cv_states.transition(
                        element_id,
                        CanvasCVLifecycle.STALE,
                        context_key=current.context_key,
                        message="source_identity_changed",
                    )
            except ValueError:
                return self.cv_states.transition(
                    element_id,
                    CanvasCVLifecycle.STALE,
                    context_key=current.context_key,
                    message="source_identity_invalid",
                )
        return current

    def _canonical_context_for_element(self, element_id: str, state):
        """Use element-owned revisions, never whichever image is displayed."""
        persisted = self._selection_context_payload(
            state.context_key, element_id=element_id
        )
        token = SelectionContextToken.from_value(persisted)
        element = self._element(element_id)
        geometry_revision = int(
            getattr(element, "geometry_revision", token.geometry_revision)
            if element is not None
            else token.geometry_revision
        )
        return SelectionContextToken(
            project_ref=token.project_ref,
            element_id=str(element_id),
            geometry_revision=geometry_revision,
            source_revision=token.source_revision,
            source_ref=token.source_ref,
            frame_ref=token.frame_ref,
            timeline_id=token.timeline_id,
            timeline_revision=token.timeline_revision,
            frame_index=token.frame_index,
        )

    @staticmethod
    def _element_source_identity(element, binding: dict | None = None) -> str:
        properties = getattr(element, "properties", None) or {}
        return str(
            properties.get("geometry_source_sha256")
            or properties.get("geometry_source_revision")
            or properties.get("geometry_source_ref")
            or (binding or {}).get("source_sha256")
            or (binding or {}).get("source_ref")
            or ""
        ).strip()

    def record_saved_artifact(self, metadata: dict) -> None:
        """Receive saver proof only after canonical bundle + series entry exist."""
        if not isinstance(metadata, dict):
            return
        current = self.panel.current_selection_context_token()
        provenance = metadata.get("spatial_provenance")
        saved_context = (
            provenance.get("selection_context")
            if isinstance(provenance, dict)
            else None
        )
        if not isinstance(saved_context, dict):
            logger.warning(
                "Ignoring CV saver receipt without immutable selection context"
            )
            return
        try:
            context = SelectionContextToken.from_value(saved_context)
        except (TypeError, ValueError):
            logger.warning("Ignoring CV saver receipt with invalid selection context")
            return
        # A queued Qt signal may arrive after the user selected another
        # ROI. A receipt belongs only to the immutable context that wrote it.
        if context.stable_key != current.stable_key:
            logger.info("Ignoring obsolete CV saver receipt")
            return
        element_id = str(metadata.get("element_id") or context.element_id or "")
        if element_id != str(context.element_id or ""):
            logger.warning(
                "Ignoring CV saver receipt with inconsistent element identity"
            )
            return
        artifact_ref = str(metadata.get("primary_output_artifact_ref") or "")
        run_id = str(metadata.get("run_id") or "")
        if not element_id or not run_id:
            return
        element = self._element(element_id)
        if element is None or element_binding(element) is None:
            # The saver signal is shared by all CV uses.  It must not create a
            # Canvas lifecycle for an unrelated or already removed element.
            return
        # A visual result may name a canonical PNG artifact. Structured-only
        # results intentionally have no primary artifact; the canonical saver
        # receipt and its immutable run id remain the persistence proof. The
        # geometry source revision is the immutable Canvas lineage to compare.
        selection_geometry = provenance.get("selection_geometry")
        geometry_source = (
            selection_geometry.get("source")
            if isinstance(selection_geometry, Mapping)
            else None
        )
        receipt_source_identity = (
            str(geometry_source.get("revision") or "").strip()
            if isinstance(geometry_source, Mapping)
            else ""
        )
        raw_lifecycle = (getattr(element, "properties", None) or {}).get(
            LIFECYCLE_PROPERTY_KEY
        )
        if not receipt_source_identity or not isinstance(raw_lifecycle, dict):
            return
        try:
            if receipt_source_identity.removeprefix(
                "sha256:"
            ) != lifecycle_source_identity(raw_lifecycle).removeprefix("sha256:"):
                logger.info("Ignoring CV saver receipt for another source identity")
                return
        except ValueError:
            return
        state = self.cv_states.get(element_id, context_key=context.stable_key)
        if state is None:
            state = self.state_for(element_id, context_key=context.stable_key)
        if state is None or state.state is CanvasCVLifecycle.STALE:
            logger.info("Ignoring CV saver receipt without a current Canvas lifecycle")
            return
        artifact_sha256 = str(metadata.get("primary_output_sha256") or "")
        if not artifact_sha256:
            for asset in metadata.get("assets", ()) or ():
                if (
                    isinstance(asset, dict)
                    and str(asset.get("artifact_ref") or asset.get("ref") or "")
                    == artifact_ref
                ):
                    artifact_sha256 = str(asset.get("sha256") or "")
                    break
        state = self.cv_states.transition(
            element_id,
            CanvasCVLifecycle.READY,
            context_key=context.stable_key,
            result_saved=True,
            result={
                "run_id": run_id,
                "artifact_ref": artifact_ref,
                "artifact_sha256": artifact_sha256,
            },
        )
        self._write_lifecycle(element_id, state)

    def action_label_for(self, element_id: str) -> str:
        return action_label(self.state_for(element_id))

    def list_states(self, element_ids=(), *, states=None):
        """Export Canvas-ready status rows; callers may filter lifecycle states."""
        for element_id in element_ids:
            element_id = str(element_id)
            if self.cv_states.get(element_id) is None and self.has_binding(element_id):
                self.cv_states.assigned(element_id, "")
        return self.cv_states.snapshots(
            context_for=lambda element_id: self._canonical_context_for_element(
                element_id, self.cv_states.get(element_id)
            ).stable_key,
            states=states,
        )

    def availability_for(self, element_id: str) -> dict:
        if not self.has_binding(element_id):
            return {"available": False, "reason": "no_binding"}
        try:
            self._require_source(element_binding(self._element(element_id)))
        except ValueError as exc:
            return {"available": False, "reason": str(exc)}
        return {"available": True, "reason": ""}

    def has_binding(self, element_id: str) -> bool:
        try:
            return element_binding(self._element(element_id)) is not None
        except ValueError:
            logger.warning(
                "Invalid deferred CV binding on %s", element_id, exc_info=True
            )
            return False

    def other_mode(self, element_id: str) -> str | None:
        """The CV mode a saved binding is set up in, when the panel is in another one.

        A project with markup from several CV modes is ordinary: selecting such a frame
        must not be a failure. ``restore`` still refuses it for an explicit request.
        """
        try:
            binding = element_binding(self._element(element_id))
        except ValueError:
            return None
        if binding is None:
            return None
        mode = cv_app_mode_for_panel(self.panel, context="DeferredCVBinding.other_mode")
        current = str(getattr(mode, "value", mode))
        return binding["cv_mode"] if current != binding["cv_mode"] else None

    def restore(self, element_id: str) -> bool:
        binding = element_binding(self._element(element_id))
        if binding is None:
            return False
        self._require_source(binding)
        mode = cv_app_mode_for_panel(self.panel, context="DeferredCVBinding.restore")
        if str(getattr(mode, "value", mode)) != binding["cv_mode"]:
            raise ValueError(
                QCoreApplication.translate(
                    "DeferredCVBinding",
                    "Переключите CV в режим, в котором настроена эта рамка.",
                )
            )
        panel = self.panel
        panel.automatic_compute.invalidate()
        previous = getattr(panel, "_restoring_selection_analysis_state", False)
        panel._restoring_selection_analysis_state = True
        try:
            if not restore_algo_mode_selection(
                panel, {"ui_mode": binding["ui_mode"], "single_method": binding["mode"]}
            ):
                raise ValueError(
                    QCoreApplication.translate(
                        "DeferredCVBinding", "Привязанная операция сейчас недоступна."
                    )
                )
            if binding["mode"] == "Pipeline":
                workspace = panel.pipeline_editor
                if binding["pipeline"]:
                    workspace.hydrate_spec(
                        deserialize_pipeline_spec_strict(binding["pipeline"]),
                        silent=True,
                        mutation_origin="history",
                        mutation_operation="restore_deferred_cv",
                    )
                if binding["graph"]:
                    workspace.graph_host.hydrate_graph_spec(
                        deserialize_graph_spec_strict(binding["graph"]),
                        mutation_origin="history",
                        mutation_operation="restore_deferred_cv",
                    )
                workspace.select_runtime_mode(binding["ui_mode"])
            else:
                panel.method_params_editor.set_mode(binding["mode"])
                panel.method_params_editor.update_params(binding["params"])
            with QSignalBlocker(panel.apply_to_full_image_chk):
                panel.apply_to_full_image_chk.setChecked(binding["full_image"])
        finally:
            panel._restoring_selection_analysis_state = previous
            panel.automatic_compute.invalidate()
        return True

    def _require_source(self, binding):
        descriptor = self.panel.roi_source_router.refresh()
        token = descriptor.token
        if not descriptor.available or token is None:
            raise ValueError(descriptor.message)
        same_source = (
            token.canonical_source_sha256 == binding["source_sha256"]
            if binding["source_sha256"]
            else token.canonical_source_ref == binding["source_ref"]
        )
        if not same_source:
            raise ValueError(
                QCoreApplication.translate(
                    "DeferredCVBinding",
                    "Откройте изображение, для которого настроена эта рамка, и повторите расчёт.",
                )
            )
        if binding["presentation_id"] != (
            token.presentation_id if getattr(token, "derived", False) else ""
        ) or binding["presentation_recipe_hash"] != (
            token.execution_recipe_hash if getattr(token, "derived", False) else ""
        ):
            raise ValueError(
                QCoreApplication.translate(
                    "DeferredCVBinding",
                    "Выберите то же представление изображения, на котором настроен CV этой рамки.",
                )
            )

    def run(self, element_id: str) -> bool:
        try:
            if not self.has_binding(element_id):
                return False
            # Selection restores the element's own analysis context. Do not use
            # whichever frame happened to be selected before opening the menu.
            self.mw.selection_coordinator.on_element_selected_from_panel(element_id)
            self.restore(element_id)
            # The accepted request marks the object as running, a refused one does not.
            self.panel.apply(force_save=True, show_warning_dialogs=True)
            return True
        except (ValueError, RuntimeError) as exc:
            logger.warning("Deferred CV run was not started: %s", exc)
            self.mw.update_status_bar(str(exc))
            return False

    def save_ready_result(self, element_id: str) -> bool:
        """Persist the current exact preview without silently recomputing it."""
        from screen_selector.cv.results.cv_saver import (
            current_result_preview_qimage,
            save_preview_to_results,
        )

        state = self.state_for(element_id)
        if state is None or state.state is not CanvasCVLifecycle.READY:
            return False
        try:
            # Re-selecting the active frame restores its previous history entry
            # and can discard a freshly published preview from an agent.
            if str(self.panel.current_selection_context_token().element_id) != str(element_id):
                self.mw.selection_coordinator.on_element_selected_from_panel(element_id)
            self.panel.prepare_context_sensitive_operation("save_preview_to_results")
            current = self.panel.current_selection_context_token()
            frame = self.panel._last_result_frame
            if current.stable_key != state.context_key or frame is None:
                self.cv_states.transition(
                    element_id, CanvasCVLifecycle.STALE,
                    message="geometry_changed" if current.stable_key != state.context_key else "preview_unavailable",
                )
                return False
            # Only the series writer emits the receipt for record_saved_artifact.
            return bool(save_preview_to_results(
                self.panel, current_result_preview_qimage(self.panel, frame.preview_qimg),
                select_element_id=element_id, result_frame=frame,
            ))
        except (ValueError, RuntimeError) as exc:
            self.cv_states.transition(
                element_id, CanvasCVLifecycle.ERROR, message=str(exc)
            )
            self.mw.update_status_bar(str(exc))
            return False

    def mark_result_applied(self, element_id: str) -> None:
        """Called by the reviewed candidate-to-markup boundary after apply."""
        state = self.state_for(element_id)
        if state is not None:
            updated = self.cv_states.transition(
                element_id,
                state.state,
                result_applied=True,
            )
            self._write_lifecycle(element_id, updated)

    def mark_result_applied_if_current(
        self,
        element_id: str,
        *,
        run_id: str,
        artifact_ref: str,
    ) -> bool:
        """Accept only the exact saved CV output for the current ROI context."""
        state = self.state_for(element_id)
        current = self.panel.current_selection_context_token()
        if (
            state is None
            or not state.result_saved
            or state.context_key != current.stable_key
            or str((state.result or {}).get("run_id") or "") != str(run_id or "")
            or str((state.result or {}).get("artifact_ref") or "")
            != str(artifact_ref or "")
        ):
            return False
        self.mark_result_applied(element_id)
        return True

    def run_selected(self, element_ids) -> dict:
        """Queue compatible selected bindings one at a time through the CV scheduler."""
        accepted, unavailable = [], []
        self._batch_skipped.clear()
        for element_id in dict.fromkeys(str(value) for value in element_ids):
            availability = self.availability_for(element_id)
            if not availability["available"]:
                unavailable.append(
                    {"element_id": element_id, "reason": availability["reason"]}
                )
            else:
                binding = element_binding(self._element(element_id))
                state = self.state_for(element_id)
                accepted.append(element_id)
                item = _BatchItem(
                    element_id,
                    binding_recipe_hash(binding),
                    str(getattr(state, "context_key", "") or ""),
                )
                if item.element_id not in {queued.element_id for queued in self._batch}:
                    self._batch.append(item)
        self._run_next_batch()
        return {"queued": tuple(accepted), "unavailable": tuple(unavailable)}

    def batch_status(self) -> dict:
        return {
            "queued": tuple(item.element_id for item in self._batch),
            "skipped": tuple(dict(item) for item in self._batch_skipped),
        }

    def cancel_selected_runs(self) -> bool:
        self._batch.clear()
        jobs = getattr(getattr(self.panel, "context_ports", None), "jobs", None)
        cancel = getattr(jobs, "cancel", None)
        return bool(cancel("Canvas CV batch cancelled.") if callable(cancel) else False)

    def _run_next_batch(self) -> None:
        if not self._batch:
            return
        item = self._batch[0]
        element_id = item.element_id
        try:
            binding = element_binding(self._element(element_id))
            state = self.state_for(element_id)
            if (
                binding_recipe_hash(binding) != item.binding_hash
                or str(getattr(state, "context_key", "")) != item.context_key
                or getattr(state, "state", None) is CanvasCVLifecycle.STALE
            ):
                self._batch.pop(0)
                self._batch_skipped.append(
                    {
                        "element_id": element_id,
                        "reason": "recipe_or_geometry_changed",
                    }
                )
                status = getattr(self.mw, "update_status_bar", None)
                if callable(status):
                    status(
                        QCoreApplication.translate(
                            "DeferredCVBinding",
                            "CV batch item skipped: its recipe or geometry changed.",
                        )
                    )
                self._schedule_next_batch()
                return
        except (ValueError, TypeError):
            self._batch.pop(0)
            self._batch_skipped.append(
                {"element_id": element_id, "reason": "binding_invalid"}
            )
            self._schedule_next_batch()
            return
        if not self.run(element_id):
            self._batch.pop(0)
            self._schedule_next_batch()

    def _schedule_next_batch(self) -> None:
        if self._batch_advance_scheduled:
            return
        self._batch_advance_scheduled = True
        QTimer.singleShot(0, self._advance_batch_after_completion)

    def _advance_batch_after_completion(self) -> None:
        self._batch_advance_scheduled = False
        self._run_next_batch()

"""Persist deferred CV configuration through Canvas commands; restore explicitly."""

from __future__ import annotations

from copy import copy
import logging

from PySide6.QtCore import QCoreApplication, QObject, QSignalBlocker, QTimer
from PySide6.QtWidgets import QMessageBox
from dataclasses import dataclass, replace

from screen_selector.cv.deferred_binding import (
    PROPERTY_KEY,
    binding_from_request,
    binding_matches_request,
    binding_recipe_hash,
    element_binding,
    reads_processed_view,
)
from screen_selector.cv.panel.constants import restore_algo_mode_selection
from screen_selector.cv.pipeline.models import deserialize_pipeline_spec_strict
from screen_selector.cv.pipeline.method_graph_ui.models import (
    deserialize_graph_spec_strict,
)
from screen_selector.cv.settings_access import cv_app_mode_for_panel
from screen_selector.selector.application.authoring.availability import source_affinity
from screen_selector.selector.application.authoring.cv_state import (
    CanvasCVLifecycle, CanvasCVState, CanvasCVStateStore, ComputeBasis, PROPERTY_KEY as RESULT_KEY,
    action_label, compute_basis, result_receipt, saved_state,
)
from screen_selector.selector.application.change_author import PERSON, author_of_run
from screen_selector.shared.selection_context import SelectionContextToken

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _BatchItem:
    element_id: str
    basis: ComputeBasis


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
        # The selected object whose own processing the panel could not show: it still
        # holds the settings of whatever was selected before.
        self._not_shown = ""
        panel.automatic_compute.authored_apply.connect(self.remember)
        panel.automatic_compute.pending_changed.connect(self._on_pending_changed)
        panel.automatic_compute.submitted.connect(self._on_submitted)
        panel.automatic_compute.completed.connect(self._on_completed)
        result_persisted = getattr(panel, "result_persisted", None)
        if result_persisted is not None and hasattr(result_persisted, "connect"):
            result_persisted.connect(self.record_saved_artifact)

    def _element(self, element_id):
        return self.mw.selection_manager.get_element_by_id(element_id)

    def _write(self, element, **properties):
        properties = {**(element.properties or {}), **properties}
        if properties == (element.properties or {}):
            return
        updated = copy(element)
        updated.properties = properties
        self.mw.canvas_controller.update_element(updated)

    def remember(self, request) -> bool:
        """Publish an explicit authored Apply through the canonical owner."""
        context = self.panel.current_selection_context_token()
        element = self._element(context.element_id)
        if element is not None and request.context_revision == context.stable_key:
            if self._not_shown == element.id and not self._may_replace_unseen(request):
                return False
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

    def _may_replace_unseen(self, request) -> bool:
        """The object has processing the panel does not show: only the person gives it up."""
        title = QCoreApplication.translate("DeferredCVBinding", "Заменить обработку рамки?")
        if author_of_run(request.initiator) != PERSON:
            self.mw.update_status_bar(QCoreApplication.translate(
                "DeferredCVBinding",
                "Сохранённая обработка рамки оставлена: в панели показаны не её настройки."))
            return False
        return QMessageBox.question(self.panel, title, QCoreApplication.translate(
            "DeferredCVBinding",
            "У этой рамки есть своя обработка, но сейчас её нельзя показать. "
            "Заменить её настройками из панели? При отказе расчёт пройдёт, "
            "но обработка рамки останется прежней.")) == QMessageBox.StandardButton.Yes

    def validate_assignment(self, request, *, element_id: str) -> dict:
        """Validate assignment authority and the object's own image without mutation."""
        context = self.panel.current_selection_context_token()
        if (not element_id or str(context.element_id) != str(element_id)
                or request.context_revision != context.stable_key):
            raise ValueError(QCoreApplication.translate(
                "DeferredCVBinding", "CV assignment selection changed"))
        element = self._element(element_id)
        if element is None:
            raise ValueError(QCoreApplication.translate(
                "DeferredCVBinding", "CV assignment element no longer exists"))
        if reads_processed_view(request):
            raise ValueError(self._processed_view_message())
        source = request.roi_input_token().get("canonical_source_sha256", "")
        if source_affinity(element, source, context.frame_ref) == "other":
            raise ValueError(self._other_frame_message())
        return binding_from_request(request)

    @staticmethod
    def _other_frame_message() -> str:
        return QCoreApplication.translate(
            "DeferredCVBinding",
            "Сейчас открыт другой кадр. Откройте кадр этой рамки и повторите.")

    @staticmethod
    def _processed_view_message() -> str:
        return QCoreApplication.translate(
            "DeferredCVBinding",
            "Сейчас показано обработанное изображение. Обработка рамки считается по исходному: "
            "покажите исходное изображение, а нужные шаги добавьте в цепочку этой рамки.")

    def assign_request(self, request, *, element_id: str) -> dict:
        """Revalidate and persist CV intent through the canonical Canvas command."""
        binding = self.validate_assignment(request, element_id=element_id)
        self._persist_assignment(element_id, binding)
        self._not_shown = ""
        return binding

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
        self._persist_assignment(element_id, binding)
        return binding

    def _persist_assignment(self, element_id, binding) -> None:
        self._write(self._element(element_id), **{PROPERTY_KEY: binding})
        if element_binding(self._element(element_id)) != binding:
            raise RuntimeError("Canvas did not preserve the assigned CV workflow")
        self.cv_states.discard(element_id)

    def _on_pending_changed(self, pending) -> None:
        if pending is None:
            return
        element = self._element(pending.element_id)
        binding = element_binding(element)
        if binding is None or binding_recipe_hash(binding) != pending.binding_recipe_hash:
            return
        self._started(element, binding, CanvasCVLifecycle.PENDING, pending.context_key, pending.reason)

    def _started(self, element, binding, state, context_key, message=""):
        self.cv_states.put(CanvasCVState(
            str(element.id), compute_basis(element, binding), state, str(context_key), message=str(message)))

    def _on_submitted(self, request) -> None:
        element_id = self._bound_element_for_request(request, submitting=True)
        if not element_id:
            return
        previous = self.cv_states.get(element_id)
        replaces_run = previous is not None and previous.state is CanvasCVLifecycle.RUNNING
        before = self._runs[element_id][1] if replaces_run and element_id in self._runs else previous
        self._runs[element_id] = (request.automatic_revision, before)
        element = self._element(element_id)
        self._started(element, element_binding(element), CanvasCVLifecycle.RUNNING, request.context_revision)

    def _bound_element_for_request(self, request, *, submitting: bool = False) -> str | None:
        element_id = self.cv_states.element_for_context(request.context_revision)
        if not element_id and submitting:
            # Reopening a project can change its path and live source counter.
            # Only submission can adopt a new key. Late completions cannot.
            context = self.panel.current_selection_context_token()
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
            # the object, it is again what it was before the run. A changed recipe,
            # geometry or image is compared in state_for. A newer run of the object
            # keeps its own state.
            revision, before = self._runs.get(element_id, (None, None))
            current = self.cv_states.get(element_id)
            if (revision != request.automatic_revision or current is None
                    or current.state is not CanvasCVLifecycle.RUNNING):
                logger.info("Ignoring the end of a CV run that is no longer the object's latest")
                return
            self._runs.pop(element_id)
            if before is None or before.state is CanvasCVLifecycle.PENDING:
                # The run took the offer to calculate, nothing waits any more.
                self.cv_states.discard(element_id)
            else:
                self.cv_states.put(before)
            self.mw.canvas_controller.update_view()
            self._advance_batch(element_id)
            return
        self._runs.pop(element_id, None)
        state = {
            "ready": CanvasCVLifecycle.READY,
            "stale": CanvasCVLifecycle.STALE,
            "error": CanvasCVLifecycle.ERROR,
        }.get(str(outcome), CanvasCVLifecycle.ERROR)
        # What was computed is what was submitted: the object may have changed since.
        self.cv_states.put(replace(
            self.cv_states.get(element_id), state=state,
            message="" if state is CanvasCVLifecycle.READY else str(outcome)))
        self._advance_batch(element_id)

    def _advance_batch(self, element_id: str) -> None:
        if self._batch and self._batch[0].element_id == element_id:
            self._batch.pop(0)
            self._schedule_next_batch()

    def state_for(self, element_id: str) -> CanvasCVState | None:
        """The run of this window while it describes the object, else what the project says."""
        saved = saved_state(self._element(element_id))
        if saved is None:
            # Undo/removal of the canonical assignment invalidates the run.
            self.cv_states.discard(element_id)
            return None
        run = self.cv_states.get(element_id)
        if run is None or run.basis != saved.basis:
            return saved
        # A repeated preview of a saved result is not a new unsaved one.
        return saved if run.state is saved.state is CanvasCVLifecycle.READY else run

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
        state = self.state_for(element_id)
        # The saver signal is shared by all CV uses: an unrelated or already removed
        # element has no processing here. An outdated state is not proved by it either.
        if state is None or state.state is CanvasCVLifecycle.STALE:
            logger.info("Ignoring CV saver receipt without a current Canvas run")
            return
        # A visual result may name a canonical PNG artifact. Structured-only
        # results intentionally have no primary artifact; the canonical saver
        # receipt and its immutable run id remain the persistence proof. The
        # geometry source revision is the immutable Canvas lineage to compare.
        geometry = provenance.get("selection_geometry") or {}
        source = str((geometry.get("source") or {}).get("revision") or "").strip().removeprefix("sha256:")
        if not source or source != (state.basis.source_identity or source):
            logger.info("Ignoring CV saver receipt for another source identity")
            return
        # While geometry is a draft, replacing the canonical element would invalidate
        # the gesture's identity and could persist preview coordinates.
        if getattr(self.panel, "_selection_context_status", "") == "editing":
            return
        artifact_sha256 = str(metadata.get("primary_output_sha256") or "")
        if not artifact_sha256:
            artifact_sha256 = next((
                str(asset.get("sha256") or "") for asset in metadata.get("assets", ()) or ()
                if isinstance(asset, dict)
                and str(asset.get("artifact_ref") or asset.get("ref") or "") == artifact_ref), "")
        self._write(self._element(element_id), **{RESULT_KEY: result_receipt(
            state.basis, run_id=run_id, artifact_ref=artifact_ref, artifact_sha256=artifact_sha256)})
        run = self.cv_states.get(element_id)
        if run is not None:  # its completion can still be on the way
            self.cv_states.put(replace(run, state=CanvasCVLifecycle.READY, message=""))

    def action_label_for(self, element_id: str) -> str:
        return action_label(self.state_for(element_id))

    def availability_for(self, element_id: str) -> dict:
        if not self.has_binding(element_id):
            return {"available": False, "reason": "no_binding"}
        try:
            self._require_source(self._element(element_id))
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
        must not be a failure. ``restore`` still refuses it.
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

    def follow_selection(self, element_id: str | None, *, restored: bool) -> bool:
        """Show the processing of the newly selected object; True when it can be calculated now.

        ``restored``: the panel already shows the object's own latest run.
        """
        self._not_shown = ""
        if restored or not element_id or not self.has_binding(element_id):
            return False
        # Cleared by ``restore`` only: on any failure the panel keeps another object's settings.
        self._not_shown = str(element_id)
        try:
            self.restore(element_id)
        except ValueError as exc:
            logger.info("Saved CV processing of %s is not shown: %s", element_id, exc)
            self.mw.update_status_bar(str(exc))
            return False
        return self.availability_for(element_id)["available"]

    def shows(self, element_id: str) -> bool:
        """Whether the panel's settings may be presented as this selected object's own."""
        return self._not_shown != str(element_id) and not self.other_mode(element_id)

    def restore(self, element_id: str) -> bool:
        """Put the saved recipe into the panel. It belongs to the object, whatever image is shown."""
        binding = element_binding(self._element(element_id))
        if binding is None:
            return False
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
        self._not_shown = ""
        return True

    def _require_source(self, element):
        """A calculation reads the shown pixels, so the object's own image has to be shown."""
        descriptor = self.panel.roi_source_router.refresh()
        token = descriptor.token
        if not descriptor.available or token is None:
            raise ValueError(descriptor.message)
        if getattr(token, "derived", False):
            raise ValueError(self._processed_view_message())
        affinity = source_affinity(
            element, token.canonical_source_sha256, self.panel.current_selection_context_token().frame_ref)
        # An object drawn before its image had an identity has nothing to compare.
        if affinity == "other" or (
                affinity == "unknown" and compute_basis(element, element_binding(element)).source_identity):
            raise ValueError(self._other_frame_message())

    def run(self, element_id: str) -> bool:
        try:
            if not self.has_binding(element_id):
                return False
            # Selection restores the element's own analysis context. Do not use
            # whichever frame happened to be selected before opening the menu.
            self.mw.selection_coordinator.on_element_selected_from_panel(element_id)
            self.restore(element_id)
            self._require_source(self._element(element_id))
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

        run = self.cv_states.get(element_id)
        state = self.state_for(element_id)
        if state is None or run is None or run.state is not CanvasCVLifecycle.READY or run.basis != state.basis:
            return False
        try:
            # Re-selecting the active frame restores its previous history entry
            # and can discard a freshly published preview from an agent.
            if str(self.panel.current_selection_context_token().element_id) != str(element_id):
                self.mw.selection_coordinator.on_element_selected_from_panel(element_id)
            self.panel.prepare_context_sensitive_operation("save_preview_to_results")
            current = self.panel.current_selection_context_token()
            frame = self.panel._last_result_frame
            if current.stable_key != run.context_key or frame is None:
                self.cv_states.put(replace(
                    run, state=CanvasCVLifecycle.STALE,
                    message="geometry_changed" if current.stable_key != run.context_key else "preview_unavailable",
                ))
                return False
            # Only the series writer emits the receipt for record_saved_artifact.
            return bool(save_preview_to_results(
                self.panel, current_result_preview_qimage(self.panel, frame.preview_qimg),
                select_element_id=element_id, result_frame=frame,
            ))
        except (ValueError, RuntimeError) as exc:
            self.cv_states.put(replace(run, state=CanvasCVLifecycle.ERROR, message=str(exc)))
            self.mw.update_status_bar(str(exc))
            return False

    def mark_result_applied_if_current(
        self,
        element_id: str,
        *,
        run_id: str,
        artifact_ref: str,
    ) -> bool:
        """Accept only the exact saved CV output of the selected object."""
        element = self._element(element_id)
        state = saved_state(element)
        if (
            state is None
            or state.state is not CanvasCVLifecycle.READY
            or str(self.panel.current_selection_context_token().element_id) != str(element_id)
            or state.result["run_id"] != str(run_id or "")
            or state.result["artifact_ref"] != str(artifact_ref or "")
        ):
            return False
        self._write(element, **{RESULT_KEY: {**element.properties[RESULT_KEY], "applied": True}})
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
                accepted.append(element_id)
                item = _BatchItem(element_id, self.state_for(element_id).basis)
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
            state = self.state_for(element_id)
            if state is None or state.basis != item.basis:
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

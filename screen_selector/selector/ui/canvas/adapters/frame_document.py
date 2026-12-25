"""Bind shared authoring to the single Canvas document and its Qt observers."""

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.application.authoring.availability import (
    FrameEditBlock,
    FrameEditPolicy,
)
from screen_selector.selector.application.mode_feature_profiles import (
    feature_profile_for_owner,
)
from screen_selector.selector.application.selector_mode import SelectorCapability
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.shared.selection_context import (
    SelectionContextChange,
    SelectionContextToken,
)
from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import (
    report_block,
)


class CanvasFrameDocument:
    def __init__(self, canvas):
        self._canvas = canvas

    @property
    def elements(self):
        return self._canvas.elements_cache

    @property
    def features(self):
        return self._canvas.features_cache

    def item(self, subject):
        return (
            self.elements if subject.kind.value == "element" else self.features
        ).get(subject.id)

    def context_token(self):
        return self._canvas._object_marquee_context_token()

    def availability(self, subjects, *, geometry=True, source_bound=True):
        """Why the subjects cannot be edited now; ``None`` when they can.

        A move between frames or a project-wide association can opt out of
        image affinity. Locks, layers and the mode still apply.
        """
        canvas = self._canvas
        profile = feature_profile_for_owner(
            canvas.main_window_logic, context="FrameActions"
        )
        policy = FrameEditPolicy(
            source_token=canvas.geometry_source_revision_token(),
            source_required=source_bound and canvas.image_source is not None,
            locked_layers=frozenset(
                layer
                for layer in ("annotations", "features")
                if canvas.view.layer_locked(layer)
            ),
            is_locked=lambda subject: canvas.is_object_locked(subject.kind, subject.id),
            feature_editable=profile.allows(SelectorCapability.FEATURE_EDIT),
            frame_ref=str(getattr(canvas.image_source, "frame_ref", "") or ""),
        )
        return policy.check(subjects, self.item, geometry=geometry)

    def reason(self, subjects, *, geometry=True, source_bound=True):
        code = self.availability(subjects, geometry=geometry, source_bound=source_bound)
        messages = {
            FrameEditBlock.EMPTY: QCoreApplication.translate(
                "FrameActions", "Выберите области"
            ),
            FrameEditBlock.MISSING: QCoreApplication.translate(
                "FrameActions", "Объект больше не существует"
            ),
            FrameEditBlock.LOCKED: QCoreApplication.translate(
                "FrameActions", "Объект или его слой заблокирован"
            ),
            FrameEditBlock.SOURCE: QCoreApplication.translate(
                "FrameActions", "Откройте исходное изображение"
            ),
            FrameEditBlock.GEOMETRY: QCoreApplication.translate(
                "FrameActions", "Действие требует области с геометрией"
            ),
            FrameEditBlock.FEATURE_MODE: QCoreApplication.translate(
                "FrameActions", "Редактирование признаков недоступно в этом режиме"
            ),
        }
        return messages.get(code, "")

    def allow_geometry(self, element_ids, feature_ids):
        subjects = tuple(SelectionSubject.element(key) for key in element_ids) + tuple(
            SelectionSubject.feature(key) for key in feature_ids
        )
        reason = self.reason(subjects, geometry=False)
        if reason:
            report_block(self._canvas, reason)
        return not reason

    def geometry_context(self, element_id):
        return self._canvas.build_selection_context_token(element_id)

    def approve_geometry(self, pending):
        pending.context_impacts = (
            self._canvas._current_geometry_context_impacts_for_elements(
                pending.snapshots
            )
        )
        canvas = self._canvas
        previous = canvas._finalizing_geometry_edit
        canvas._finalizing_geometry_edit = True
        try:
            return canvas._resolve_geometry_edit_decision(pending)
        finally:
            canvas._finalizing_geometry_edit = previous

    def mutate_geometry(self, operation, *, element_ids, feature_ids, label):
        canvas = self._canvas
        label = label or QCoreApplication.translate(
            "CanvasAuthoring", "Переместить выбранные объекты"
        )
        gateway = canvas._project_mutation_gateway()
        if gateway is None:
            # Embedded document editors have an explicit non-history host.
            # Keep their canonical edit boundary usable without a main window.
            from screen_selector.selector.application.undo.canvas.frames import (
                FrameMutationSnapshot,
            )

            before = FrameMutationSnapshot.capture(canvas, element_ids, feature_ids)
            try:
                result = operation()
            except Exception:
                before.restore(canvas)
                raise
            return result
        return gateway.run_frame_mutation(
            operation, element_ids=element_ids, feature_ids=feature_ids, label=label
        )

    def invalidate_geometry(self, element_ids, feature_ids, *, reason):
        service = self._canvas.selection_area_service
        for key in element_ids:
            service.mark_membership_stale_for_element(key, reason=reason)
        for key in feature_ids:
            service.mark_membership_stale_for_feature(key, reason=reason)

    def publish_geometry(self, element_ids, feature_ids, context, decision):
        canvas = self._canvas
        if feature_ids:
            canvas.feature_controller.context._notify_changed()
        if element_ids:
            canvas.element_geometry_committed.emit(
                SelectionContextChange(
                    reason="geometry_changed",
                    previous=SelectionContextToken.from_value(context),
                    current=canvas.build_selection_context_token(element_ids[0]),
                    affected_element_ids=tuple(element_ids),
                    refresh_targets=tuple(
                        getattr(decision, "refresh_targets", ()) or ()
                    ),
                ).to_dict()
            )
        canvas.data_manager.trigger_auto_save()
        canvas.update_view()

    def refresh_feature_geometry(self, feature_ids):
        for key in feature_ids:
            self._canvas.feature_controller.sampling._refresh_feature_sampling(
                self.features[key]
            )

    def preview_geometry(self, contexts, *, pending):
        for key, context in contexts.items():
            self._canvas.element_geometry_edit_pending.emit(
                {
                    "element_id": key,
                    "pending": pending,
                    "context": SelectionContextToken.from_value(context).to_dict(),
                }
            )

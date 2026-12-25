"""Segmentation review.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from ui_common import notifications

from collections.abc import Mapping
from typing import TYPE_CHECKING
from uuid import uuid4

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QMessageBox

from learning_data import (
    BinaryInstanceMask,
    NewSegmentationInstance,
    SegmentationDraftStore,
    SegmentationProposalDecision,
    SegmentationProposalDecisionKind,
    SegmentationSourceKind,
    correct_segmentation_proposal_decisions,
    list_segmentation_proposal_sets,
    load_segmentation_proposal_decisions,
    load_segmentation_proposal_set,
    record_segmentation_proposal_decisions,
)

from ..segmentation_canvas import binary_mask_to_painter_path

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator

import logging

logger = logging.getLogger("learning_workspace.coordinator")

from .segmentation_proposal_jobs import _SEGMENTATION_PROPOSAL_BATCH_RESULT_FORMAT


def enter_segmentation_proposals(
    workspace: LearningWorkspaceCoordinator, payload: object
) -> None:
    store = workspace._store
    artifacts = workspace._artifacts
    model = workspace._pending_segmentation_proposal_model
    scope = workspace._pending_segmentation_proposal_scope
    if (
        not isinstance(store, SegmentationDraftStore)
        or artifacts is None
        or model is None
        or not isinstance(payload, Mapping)
        or payload.get("format") != _SEGMENTATION_PROPOSAL_BATCH_RESULT_FORMAT
        or payload.get("model_id") != model.model_id
        or payload.get("scope") != scope
    ):
        raise RuntimeError(QCoreApplication.translate(
            "LearningMessages",
            "Пакет предложений не соответствует текущему запуску",
        ))
    raw_records = payload.get("proposal_sets")
    if not isinstance(raw_records, list) or not all(
        isinstance(item, Mapping) for item in raw_records
    ):
        raise RuntimeError(QCoreApplication.translate(
            "LearningMessages",
            "Пакет предложений не содержит список результатов",
        ))
    records = tuple(dict(item) for item in raw_records)
    for record in records:
        proposal_set = load_segmentation_proposal_set(
            artifacts,
            str(record["manifest_ref"]),
            expected_digest=str(record["manifest_digest"]),
        )
        if (
            proposal_set.draft_id != store.draft_id
            or proposal_set.model_id != model.model_id
            or proposal_set.parameters.get("batch_id") != payload.get("batch_id")
        ):
            raise RuntimeError(QCoreApplication.translate(
                "LearningMessages",
                "Сохранённый ProposalSet не соответствует пакету",
            ))

    processed_count = int(payload.get("processed_count", 0))
    proposal_count = int(payload.get("proposal_count", 0))
    workspace._pending_segmentation_proposal_sample_ids = ()
    workspace._pending_segmentation_proposal_revision = -1
    workspace._pending_segmentation_proposal_model = None
    workspace._pending_segmentation_proposal_scope = ""
    workspace._refresh_segmentation_proposal_queue()
    reviewable = tuple(
        record for record in records if int(record["proposal_count"]) > 0
    )
    if reviewable:
        current_sample_id = workspace.canvas_adapter.current_sample_id
        target = next(
            (
                record
                for record in reviewable
                if record["sample_id"] == current_sample_id
            ),
            reviewable[0],
        )
        workspace._open_queued_segmentation_proposals(str(target["manifest_ref"]))
    if scope in {
        "next_unannotated",
        "all_unannotated",
        "current_filter",
    }:
        workspace.segmentation_panel.status_label.setText(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Пакет готов: {processed_count} изображений · "
                "{proposal_count} новых масок. Результаты сохранены в очереди.",
            ).format(
                processed_count=processed_count,
                proposal_count=proposal_count,
            )
        )
    elif proposal_count:
        workspace.segmentation_panel.status_label.setText(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Экспериментальные предложения готовы. Отметьте маски и "
                "примите, отклоните или оставьте решение на потом.",
            )
        )
    else:
        workspace.segmentation_panel.status_label.setText(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Модель не нашла новых масок: точные дубликаты разметки скрыты.",
            )
        )


def render_segmentation_proposals(workspace: LearningWorkspaceCoordinator) -> None:
    selected = set(workspace.segmentation_panel.checked_proposal_ids())
    masks = []
    for proposal_id in selected:
        proposal = workspace._segmentation_proposals.get(proposal_id)
        if proposal is None:
            continue
        masks.append(
            {
                "path": binary_mask_to_painter_path(proposal["mask"]),
                "label": (
                    QCoreApplication.translate(
                        "LearningMessages",
                        "ЭКСПЕРИМЕНТ · {class_name} · {confidence:.1%}",
                    ).format(
                        class_name=proposal['class_name'],
                        confidence=float(proposal['confidence']),
                    )
                ),
                "color": proposal["color"],
                "proposal": True,
            }
        )
    if masks:
        workspace.segmentation_proposal_canvas.show(
            {
                "classification": None,
                "detections": [],
                "masks": masks,
            }
        )
    else:
        workspace.segmentation_proposal_canvas.clear()


def refresh_segmentation_proposal_queue(
    workspace: LearningWorkspaceCoordinator,
) -> None:
    store = workspace._store
    artifacts = workspace._artifacts
    if not isinstance(store, SegmentationDraftStore) or artifacts is None:
        workspace.segmentation_panel.set_proposal_queue(())
        return
    entries: list[dict[str, object]] = []
    for proposal_set in list_segmentation_proposal_sets(
        artifacts,
        draft_id=store.draft_id,
    ):
        decisions = load_segmentation_proposal_decisions(
            artifacts,
            proposal_set,
        )
        pending = tuple(
            proposal
            for proposal in proposal_set.proposals
            if decisions.get(proposal.proposal_id)
            in {None, SegmentationProposalDecisionKind.UNSURE}
        )
        terminal = tuple(
            proposal
            for proposal in proposal_set.proposals
            if decisions.get(proposal.proposal_id)
            in {
                SegmentationProposalDecisionKind.ACCEPT,
                SegmentationProposalDecisionKind.REJECT,
            }
        )
        if not pending and not (
            workspace.segmentation_panel.show_terminal_proposals and terminal
        ):
            continue
        visible = (
            proposal_set.proposals
            if workspace.segmentation_panel.show_terminal_proposals
            else pending
        )
        sample_ids = tuple(dict.fromkeys(item.sample_id for item in visible))
        if len(sample_ids) == 1:
            sample_name = store.get_sample(sample_ids[0]).original_name
        else:
            sample_name = QCoreApplication.translate(
                "LearningMessages",
                "Изображений: {count}",
            ).format(count=len(sample_ids))
        state_note = (
            QCoreApplication.translate(
                "LearningMessages",
                "ожидают {count} · решено {count2}",
            ).format(count=len(pending), count2=len(terminal))
            if workspace.segmentation_panel.show_terminal_proposals
            else QCoreApplication.translate(
                "LearningMessages",
                "{count} масок",
            ).format(count=len(pending))
        )
        entries.append(
            {
                "manifest_ref": proposal_set.manifest_ref,
                "pending_count": len(pending),
                "terminal_count": len(terminal),
                "label": (
                    f"{sample_name} · {state_note} · " f"{proposal_set.created_at[:10]}"
                ),
            }
        )
    current_ref = (
        workspace._segmentation_proposal_set.manifest_ref
        if workspace._segmentation_proposal_set is not None
        else ""
    )
    workspace.segmentation_panel.set_proposal_queue(
        tuple(entries),
        current_manifest_ref=current_ref,
    )


def on_segmentation_proposal_history_visibility_changed(
    workspace: LearningWorkspaceCoordinator,
    _visible: bool,
) -> None:
    current_ref = (
        workspace._segmentation_proposal_set.manifest_ref
        if workspace._segmentation_proposal_set is not None
        else ""
    )
    workspace._refresh_segmentation_proposal_queue()
    if current_ref:
        workspace._open_queued_segmentation_proposals(current_ref)


def open_queued_segmentation_proposals(
    workspace: LearningWorkspaceCoordinator, manifest_ref: str
) -> None:
    store = workspace._store
    artifacts = workspace._artifacts
    if (
        not isinstance(store, SegmentationDraftStore)
        or artifacts is None
        or not workspace._active
    ):
        return
    try:
        proposal_set = load_segmentation_proposal_set(
            artifacts,
            str(manifest_ref),
        )
        if proposal_set.draft_id != store.draft_id:
            raise RuntimeError(QCoreApplication.translate(
                "LearningMessages",
                "Набор предложений принадлежит другому черновику",
            ))
        decisions = load_segmentation_proposal_decisions(
            artifacts,
            proposal_set,
        )
        pending = tuple(
            proposal
            for proposal in proposal_set.proposals
            if decisions.get(proposal.proposal_id)
            in {None, SegmentationProposalDecisionKind.UNSURE}
        )
        visible = (
            proposal_set.proposals
            if workspace.segmentation_panel.show_terminal_proposals
            else pending
        )
        if not visible:
            workspace._clear_segmentation_proposals(reset_pending=False)
            workspace._refresh_segmentation_proposal_queue()
            return
        sample_ids = {item.sample_id for item in visible}
        if len(sample_ids) != 1:
            raise RuntimeError(QCoreApplication.translate(
                "LearningMessages",
                "Canvas открывает предложения одного изображения за раз",
            ))
        sample_id = next(iter(sample_ids))
        sample = store.get_sample(sample_id)
        sample_input = next(
            (
                item
                for item in proposal_set.sample_inputs
                if item.get("sample_id") == sample_id
            ),
            None,
        )
        if (
            sample_input is None
            or sample_input.get("artifact_ref") != sample.artifact_ref
            or sample_input.get("content_sha256") != sample.content_sha256
            or int(sample_input.get("width", -1)) != sample.width
            or int(sample_input.get("height", -1)) != sample.height
        ):
            raise RuntimeError(
                QCoreApplication.translate(
                    "LearningMessages",
                    "Исходное изображение изменилось после создания предложений",
                )
            )
        classes = {item.class_id: item for item in store.list_classes()}
        existing_signatures = {
            (item.class_id, item.mask_sha256)
            for item in store.list_instances(sample_id)
        }
        presentation: dict[str, dict[str, object]] = {}
        for proposal in visible:
            definition = classes.get(proposal.class_id)
            if definition is None:
                raise RuntimeError(
                    QCoreApplication.translate(
                        "LearningMessages",
                        "Класс предложения отсутствует в текущем черновике: {class_id}",
                    ).format(class_id=proposal.class_id)
                )
            mask = BinaryInstanceMask.from_bytes(
                artifacts.read_bytes(proposal.mask_ref)
            )
            if (
                mask.width != sample.width
                or mask.height != sample.height
                or mask.area != proposal.mask_area
            ):
                raise RuntimeError(QCoreApplication.translate(
                    "LearningMessages",
                    "Сохранённая маска предложения повреждена",
                ))
            presentation[proposal.proposal_id] = {
                "proposal_id": proposal.proposal_id,
                "class_id": proposal.class_id,
                "class_name": definition.name,
                "color": definition.color,
                "confidence": proposal.confidence,
                "mask": mask,
                "mask_digest": proposal.mask_digest,
                "source_ref": proposal.source_ref,
                "decision": (
                    decisions[proposal.proposal_id].value
                    if proposal.proposal_id in decisions
                    else ""
                ),
                "already_in_truth": (
                    proposal.class_id,
                    proposal.mask_digest,
                )
                in existing_signatures,
            }

        workspace._clear_segmentation_proposals()
        index = workspace.segmentation_panel.ensure_sample_visible(sample_id)
        if not index.isValid():
            raise RuntimeError(
                QCoreApplication.translate(
                    "LearningMessages",
                    "Изображение предложений отсутствует в текущем черновике",
                )
            )
        workspace.dataset_panel.sample_view.setCurrentIndex(index)
        workspace.dataset_panel.sample_view.scrollTo(index)
        workspace._open_sample(sample_id)
        workspace._segmentation_proposal_set = proposal_set
        workspace._segmentation_proposal_sample_id = sample_id
        workspace._segmentation_proposals = presentation
        workspace.segmentation_panel.set_proposals(tuple(presentation.values()))
        workspace._refresh_segmentation_proposal_queue()
        workspace._render_segmentation_proposals()
        if workspace.segmentation_panel.show_terminal_proposals:
            proposal_status = QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "История предложений открыта на Canvas. "
                "Завершённые решения можно исправить явной операцией.",
            )
        else:
            proposal_status = QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Сохранённые предложения открыты на Canvas. "
                "Проверьте каждую маску перед решением.",
            )
        workspace.segmentation_panel.status_label.setText(proposal_status)
    except Exception as error:
        logger.exception("Opening segmentation proposal queue item failed")
        workspace._show_operation_failure(str(error))


def decide_segmentation_proposals(
    workspace: LearningWorkspaceCoordinator,
    decision: SegmentationProposalDecisionKind,
) -> None:
    if not workspace._dataset_mutation_available():
        return
    mutation_context = workspace._dataset_mutation_context()
    store = workspace._store
    artifacts = workspace._artifacts
    proposal_set = workspace._segmentation_proposal_set
    selected_ids = workspace.segmentation_panel.checked_proposal_ids()
    if (
        not isinstance(store, SegmentationDraftStore)
        or artifacts is None
        or proposal_set is None
        or not selected_ids
        or workspace.canvas_adapter.current_sample_id
        != workspace._segmentation_proposal_sample_id
    ):
        return
    selected = tuple(workspace._segmentation_proposals[item] for item in selected_ids)
    decisions = tuple(
        SegmentationProposalDecision(item, decision) for item in selected_ids
    )
    accepted_count = 0
    try:
        workspace._require_dataset_mutation("annotation.review", context=mutation_context)
        if decision is SegmentationProposalDecisionKind.ACCEPT:
            accepted_count = workspace._accept_segmentation_proposal_masks(selected)
        record_segmentation_proposal_decisions(
            artifacts,
            proposal_set,
            decisions,
        )
    except Exception as error:
        if accepted_count:
            for proposal_id in selected_ids:
                workspace._segmentation_proposals.pop(proposal_id, None)
            workspace._refresh_segmentation_proposal_panel()
            workspace._refresh_segmentation_proposal_queue()
            message = QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Принято масок: {accepted_count}, но не удалось сохранить "
                "аудит решения: {error}",
            ).format(accepted_count=accepted_count, error=error)
            workspace.segmentation_panel.status_label.setText(message)
            notifications.warning(
                workspace._main_window,
                QCoreApplication.translate(
                    "LearningWorkspaceCoordinator",
                    "Частичный результат предложений",
                ),
                message,
            )
            return
        workspace._show_operation_failure(str(error))
        return

    if decision is SegmentationProposalDecisionKind.UNSURE:
        for proposal_id in selected_ids:
            workspace._segmentation_proposals[proposal_id][
                "decision"
            ] = SegmentationProposalDecisionKind.UNSURE.value
    else:
        for proposal_id in selected_ids:
            workspace._segmentation_proposals.pop(proposal_id, None)
    workspace._refresh_segmentation_proposal_panel()
    workspace._refresh_segmentation_proposal_queue()
    labels = {
        SegmentationProposalDecisionKind.ACCEPT: QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Принято масок",
        ),
        SegmentationProposalDecisionKind.REJECT: QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Отклонено предложений",
        ),
        SegmentationProposalDecisionKind.UNSURE: QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Отложено предложений",
        ),
    }
    if decision is SegmentationProposalDecisionKind.UNSURE:
        outcome = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Они сохранены в очереди для повторной проверки.",
        )
    else:
        outcome = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Решение сохранено.",
        )
    workspace.segmentation_panel.status_label.setText(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "{label}: {count}. {outcome}",
        ).format(
            label=labels[decision],
            count=len(selected_ids),
            outcome=outcome,
        )
    )


def _correct_segmentation_proposal_decisions(
    workspace: LearningWorkspaceCoordinator,
) -> None:
    if not workspace._dataset_mutation_available():
        return
    mutation_context = workspace._dataset_mutation_context()
    store = workspace._store
    artifacts = workspace._artifacts
    proposal_set = workspace._segmentation_proposal_set
    selected_ids = workspace.segmentation_panel.checked_proposal_ids()
    if (
        not isinstance(store, SegmentationDraftStore)
        or artifacts is None
        or proposal_set is None
        or not selected_ids
        or workspace.canvas_adapter.current_sample_id
        != workspace._segmentation_proposal_sample_id
    ):
        return
    selected = tuple(workspace._segmentation_proposals[item] for item in selected_ids)
    current = {
        SegmentationProposalDecisionKind(str(item.get("decision") or ""))
        for item in selected
    }
    if current == {SegmentationProposalDecisionKind.ACCEPT}:
        target = SegmentationProposalDecisionKind.REJECT
        effect = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Связанные с этими предложениями agent-маски будут удалены "
            "из текущего черновика. Изменение останется в истории Canvas.",
        )
    elif current == {SegmentationProposalDecisionKind.REJECT}:
        target = SegmentationProposalDecisionKind.ACCEPT
        effect = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Предложенные маски будут добавлены в текущий черновик. "
            "Точные дубликаты повторно не создаются.",
        )
    else:
        workspace._show_operation_failure(
            QCoreApplication.translate(
                "LearningMessages",
                "Для исправления выберите завершённые решения одного типа.",
            )
        )
        return
    if (
        QMessageBox.question(
            workspace._main_window,
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Исправить решение по предложениям",
            ),
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Будет изменено решений: {count}.\n\n{effect}\n\n"
                "Предыдущее решение не удаляется: оно останется в истории "
                "ссылкой на исправление.",
            ).format(count=len(selected_ids), effect=effect),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        != QMessageBox.StandardButton.Yes
    ):
        return

    draft_change_count = 0
    try:
        workspace._require_dataset_mutation("annotation.review", context=mutation_context)
        if target is SegmentationProposalDecisionKind.ACCEPT:
            draft_change_count = workspace._accept_segmentation_proposal_masks(selected)
        else:
            draft_change_count = workspace._remove_segmentation_proposal_masks(selected)
        correct_segmentation_proposal_decisions(
            artifacts,
            proposal_set,
            tuple(
                SegmentationProposalDecision(proposal_id, target)
                for proposal_id in selected_ids
            ),
            correction_reason="human_review",
        )
    except Exception as error:
        if draft_change_count:
            message = QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Разметка изменена, но историю исправления сохранить не "
                "удалось: {error}. Используйте Отменить на Canvas либо "
                "повторите исправление.",
            ).format(error=error)
            workspace.segmentation_panel.status_label.setText(message)
            notifications.warning(
                workspace._main_window,
                QCoreApplication.translate(
                    "LearningWorkspaceCoordinator",
                    "Частичный результат исправления",
                ),
                message,
            )
        else:
            workspace._show_operation_failure(str(error))
        return

    for proposal_id in selected_ids:
        workspace._segmentation_proposals[proposal_id]["decision"] = target.value
    workspace._refresh_segmentation_proposal_panel()
    workspace._refresh_segmentation_proposal_queue()
    if target is SegmentationProposalDecisionKind.ACCEPT:
        action = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "принято",
        )
    else:
        action = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "отклонено",
        )
    workspace.segmentation_panel.status_label.setText(
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Исправлено решений: {count} · теперь {action}. "
            "Изменено масок в черновике: {draft_change_count}.",
        ).format(
            count=len(selected_ids),
            action=action,
            draft_change_count=draft_change_count,
        )
    )


def accept_segmentation_proposal_masks(
    workspace: LearningWorkspaceCoordinator,
    selected: tuple[dict[str, object], ...],
) -> int:
    workspace._require_dataset_mutation("annotation.review")
    store = workspace._store
    if not isinstance(store, SegmentationDraftStore):
        raise RuntimeError("Segmentation dataset is not active")
    existing_signatures = {
        (item.class_id, item.mask_sha256)
        for item in store.list_instances(workspace._segmentation_proposal_sample_id)
    }
    new_instances = tuple(
        NewSegmentationInstance(
            instance_id=f"instance:{uuid4().hex}",
            sample_id=workspace._segmentation_proposal_sample_id,
            class_id=str(item["class_id"]),
            mask=item["mask"],
            source_kind=SegmentationSourceKind.ASSISTANT,
            source_ref=str(item["source_ref"]),
        )
        for item in selected
        if (
            str(item["class_id"]),
            str(item["mask_digest"]),
        )
        not in existing_signatures
    )
    if not new_instances:
        return 0
    return len(workspace.segmentation_canvas.accept_assistant_instances(new_instances))


def remove_segmentation_proposal_masks(
    workspace: LearningWorkspaceCoordinator,
    selected: tuple[dict[str, object], ...],
) -> int:
    workspace._require_dataset_mutation("annotation.review")
    store = workspace._store
    if not isinstance(store, SegmentationDraftStore):
        raise RuntimeError("Segmentation dataset is not active")
    source_refs = {str(item["source_ref"]) for item in selected}
    linked = tuple(
        instance
        for instance in store.list_instances(workspace._segmentation_proposal_sample_id)
        if instance.source_kind is SegmentationSourceKind.ASSISTANT
        and instance.source_ref in source_refs
    )
    return len(workspace.segmentation_canvas.remove_assistant_instances(linked))


def refresh_segmentation_proposal_panel(
    workspace: LearningWorkspaceCoordinator,
) -> None:
    workspace.segmentation_panel.set_proposals(
        tuple(workspace._segmentation_proposals.values())
    )
    workspace._render_segmentation_proposals()


def clear_segmentation_proposals(
    workspace: LearningWorkspaceCoordinator,
    *,
    reset_pending: bool = True,
) -> None:
    if reset_pending:
        workspace._pending_segmentation_proposal_sample_ids = ()
        workspace._pending_segmentation_proposal_revision = -1
        workspace._pending_segmentation_proposal_model = None
        workspace._pending_segmentation_proposal_scope = ""
        workspace._segmentation_proposal_processed_count = 0
        workspace._segmentation_proposal_total_count = 0
        workspace._segmentation_proposal_created_count = 0
    workspace._segmentation_proposal_sample_id = ""
    workspace._segmentation_proposal_set = None
    workspace._segmentation_proposals.clear()
    workspace.segmentation_proposal_canvas.clear()
    workspace.segmentation_panel.clear_proposals()

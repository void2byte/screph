"""Unified project and local Undo/Redo infrastructure for the selector."""

from .history_adapters import (
    CVHistoryAdapter,
    MethodFlowHistoryAdapter,
    QUndoStackHistoryAdapter,
    SnapshotHistoryAdapter,
    TimelineHistoryAdapter,
)
from .history_contracts import (
    HistoryAdapter,
    HistoryEntryView,
    HistoryKey,
    HistoryMoveResult,
    HistoryMoveStatus,
    HistoryScope,
    HistoryText,
    LocalHistoryKey,
)
from .undo_context_registry import UndoContextRegistry
from .undo_router import UndoRouter
from .project_command import (
    CommandMetadata,
    ProjectCommand,
    SubjectRef,
    TransitionDirection,
    TransitionPreparationError,
)
from .project_undo_service import (
    ProjectHistoryAdapter,
    ProjectOperationResult,
    ProjectOperationStatus,
    ProjectUndoService,
)
from .snapshot_history import SnapshotHistoryStore
from .process_history import ActionCvCheckpointHistoryAdapter
from screen_selector.selector.application.undo.canvas.checkpoints import (CanvasProjectCheckpointBoundary, CanvasProjectSnapshotCommand)
from screen_selector.selector.application.undo.canvas.elements import (CanvasElementCreationCommand, CanvasElementDeletionCommand, CanvasElementStateCommand)
from screen_selector.selector.application.undo.canvas.features import (CanvasFeaturePresenceCommand, CanvasFeatureStateCommand)
from screen_selector.selector.application.undo.canvas.gateway import (CanvasProjectMutationGateway)
from screen_selector.selector.application.undo.canvas.geometry import (CanvasElementGeometryCommand)
from screen_selector.selector.application.undo.canvas.membership import (SelectionAreaMembershipDeltaBoundary, SelectionAreaMembershipProjectCommand)
from screen_selector.selector.application.undo.canvas.objects import (CanvasLayerStateCommand, CanvasMappingItemCommand, CanvasObjectFlagCommand)
from .canvas_project_participants import (
    CanvasProjectParticipantError,
    CanvasProjectStateParticipant,
    CanvasProjectStateParticipantRegistry,
    canvas_project_participant_registry,
    install_canvas_project_participant_registry,
)
from .snapshot_project_commands import (
    SnapshotProjectCommand,
    SnapshotProjectMutationGateway,
)
from .artifact_project_commands import (
    FileContentProjectCommand,
    FileSetProjectCommand,
    record_applied_file_replace,
    record_applied_file_set,
)
from .temporal_markup_delta_command import (
    TemporalTrackDelta,
    TemporalTrackDeltaProjectCommand,
    TemporalTrackDeltaRow,
)

__all__ = [
    "HistoryAdapter",
    "HistoryEntryView",
    "HistoryKey",
    "HistoryMoveResult",
    "HistoryMoveStatus",
    "HistoryScope",
    "HistoryText",
    "LocalHistoryKey",
    "CVHistoryAdapter",
    "MethodFlowHistoryAdapter",
    "TimelineHistoryAdapter",
    "SnapshotHistoryAdapter",
    "SnapshotHistoryStore",
    "ActionCvCheckpointHistoryAdapter",
    "CanvasProjectMutationGateway",
    "CanvasProjectCheckpointBoundary",
    "SelectionAreaMembershipDeltaBoundary",
    "SelectionAreaMembershipProjectCommand",
    "CanvasElementCreationCommand",
    "CanvasElementDeletionCommand",
    "CanvasElementGeometryCommand",
    "CanvasElementStateCommand",
    "CanvasFeaturePresenceCommand",
    "CanvasFeatureStateCommand",
    "CanvasLayerStateCommand",
    "CanvasMappingItemCommand",
    "CanvasObjectFlagCommand",
    "CanvasProjectSnapshotCommand",
    "CanvasProjectParticipantError",
    "CanvasProjectStateParticipant",
    "CanvasProjectStateParticipantRegistry",
    "canvas_project_participant_registry",
    "install_canvas_project_participant_registry",
    "SnapshotProjectCommand",
    "SnapshotProjectMutationGateway",
    "FileContentProjectCommand",
    "FileSetProjectCommand",
    "record_applied_file_replace",
    "record_applied_file_set",
    "TemporalTrackDelta",
    "TemporalTrackDeltaProjectCommand",
    "TemporalTrackDeltaRow",
    "QUndoStackHistoryAdapter",
    "CommandMetadata",
    "ProjectCommand",
    "ProjectHistoryAdapter",
    "ProjectOperationResult",
    "ProjectOperationStatus",
    "ProjectUndoService",
    "SubjectRef",
    "TransitionDirection",
    "TransitionPreparationError",
    "UndoContextRegistry",
    "UndoRouter",
]

from pathlib import Path
from types import SimpleNamespace

from screen_selector.cv.timeline.selection import export_service as export_service_module

from screen_selector.cv.timeline.selection import (
    TimelineInterval,
    TimelineIntervalSelection,
    TimelineSelectionSnapshot,
    TimelineSelectionTransferService,
)


def _path_ref(filename: str) -> Path:
    return Path("tests") / "_path_refs" / filename


def _snapshot() -> TimelineSelectionSnapshot:
    selection = TimelineIntervalSelection(
        interval=TimelineInterval(5, 8),
        is_draft=False,
        source="timeline",
        selection_id="sel_001",
        label="Clip",
        tags=("train",),
        note="note",
    )
    return TimelineSelectionSnapshot(selections=(selection,), active=selection)


def test_transfer_service_exports_manifest(monkeypatch):
    service = TimelineSelectionTransferService()
    target_path = _path_ref("selection_manifest.json")
    saved = {}

    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.export_service.QFileDialog.getSaveFileName",
        lambda *args, **kwargs: (str(target_path), "JSON Files (*.json)"),
    )
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.export_service.save_timeline_selection_manifest",
        lambda snapshot, path, context: saved.update(
            {"snapshot": snapshot, "path": path, "context": context}
        )
        or path,
    )

    result = service.export_manifest(
        host=None,
        snapshot=_snapshot(),
        context={"frame_rate": 12.0},
    )

    assert result is not None
    assert result.path == Path(target_path)
    assert saved["path"] == Path(target_path)
    assert saved["context"]["frame_rate"] == 12.0
    assert result.status_message == "Manifest сохранён: selection_manifest.json"
    assert result.event_name == "interval_selection_manifest_exported"
    assert result.event_payload == {"path": str(target_path)}


def test_transfer_service_imports_otio_like(monkeypatch):
    service = TimelineSelectionTransferService()
    source_path = _path_ref("selection_otio_like.json")
    manifest = {
        "timeline_selection": {
            "schema_version": 1,
            "active_selection_id": "sel_001",
            "selections": [
                {
                    "selection_id": "sel_001",
                    "source": "timeline",
                    "start_frame": 5,
                    "end_frame": 8,
                    "label": "Clip",
                    "tags": ["train"],
                    "note": "note",
                }
            ],
        }
    }

    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.export_service.QFileDialog.getOpenFileName",
        lambda *args, **kwargs: (str(source_path), "JSON Files (*.json)"),
    )
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.export_service.load_otio_like_as_selection_manifest",
        lambda path: manifest if path == Path(source_path) else {},
    )

    result = service.import_otio_like(host=None)

    assert result is not None
    assert result.path == Path(source_path)
    assert result.snapshot is not None
    assert result.snapshot.active is not None
    assert result.snapshot.active.interval.normalized_start_frame == 5
    assert result.snapshot.active.interval.normalized_end_frame == 8
    assert result.status_message == "OTIO-like импорт загружен: selection_otio_like.json"
    assert result.event_name == "interval_selection_otio_like_imported"
    assert result.event_payload == {"path": str(source_path)}


def test_transfer_service_builds_empty_export_result():
    service = TimelineSelectionTransferService()

    result = service.build_empty_export_result("экспорта в manifest")

    assert result.success is False
    assert result.path is None
    assert result.status_message == "Нет интервалов для экспорта в manifest."
    assert result.event_name == ""
    assert result.feedback_level == "warning"


def test_transfer_service_translates_generated_status_messages(monkeypatch):
    translations = {
        "Нет интервалов для {target}.": "No intervals for {target}.",
        "экспорта в manifest": "manifest export",
    }
    monkeypatch.setattr(
        export_service_module,
        "QCoreApplication",
        SimpleNamespace(
            translate=lambda context, source: (
                translations.get(source, source)
                if context == "TimelineSelectionTransferService"
                else source
            )
        ),
    )

    service = TimelineSelectionTransferService()
    target = export_service_module.QCoreApplication.translate(
        "TimelineSelectionTransferService",
        "экспорта в manifest",
    )
    result = service.build_empty_export_result(target)

    assert result.status_message == "No intervals for manifest export."


def test_transfer_service_returns_cancelled_result_for_manifest_export(monkeypatch):
    service = TimelineSelectionTransferService()

    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.export_service.QFileDialog.getSaveFileName",
        lambda *args, **kwargs: ("", "JSON Files (*.json)"),
    )

    result = service.export_manifest(host=None, snapshot=_snapshot(), context=None)

    assert result is not None
    assert result.success is False
    assert result.status_message == "Экспорт manifest отменён."
    assert result.feedback_level == "warning"


def test_transfer_service_returns_error_result_for_otio_like_import(monkeypatch):
    service = TimelineSelectionTransferService()
    source_path = _path_ref("broken_otio_like.json")

    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.export_service.QFileDialog.getOpenFileName",
        lambda *args, **kwargs: (str(source_path), "JSON Files (*.json)"),
    )
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.export_service.load_otio_like_as_selection_manifest",
        lambda path: (_ for _ in ()).throw(RuntimeError("broken file")),
    )

    result = service.import_otio_like(host=None)

    assert result is not None
    assert result.success is False
    assert result.feedback_level == "error"
    assert "Не удалось выполнить 'Импорт OTIO-like': broken file" == result.status_message

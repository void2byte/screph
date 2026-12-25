from __future__ import annotations

import ast
import json
from pathlib import Path
from string import Formatter
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QTranslator
from PySide6.QtWidgets import QApplication

from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FOLDER,
    SOURCE_KIND_VIDEO_FILE,
    MediaSourceSpec,
)
from screen_selector.capture.domain.project_timeline_state import (
    build_project_timeline_state,
    missing_project_timeline_source_paths,
    project_timeline_state_path,
    read_project_timeline_state,
    write_project_timeline_state,
)
from screen_selector.capture.application.temporal_source_service import (
    SourceFingerprintJob,
)
from screen_selector.selector.application import project_timeline_state_service as service


def test_project_timeline_runtime_translations_preserve_text_and_placeholders(qapp):
    """Catalog publication is separate; Qt falls back to source for unfinished text."""
    source_tree = ast.parse(Path(service.__file__).read_text(encoding="utf-8"))
    runtime_sources = {
        call.args[1].value
        for call in ast.walk(source_tree)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and isinstance(call.func.value, ast.Name)
        and call.func.value.id == "QCoreApplication"
        and call.func.attr == "translate"
        and len(call.args) >= 2
        and isinstance(call.args[0], ast.Constant)
        and call.args[0].value == "ProjectTimelineStateService"
        and isinstance(call.args[1], ast.Constant)
        and isinstance(call.args[1].value, str)
    }
    assert runtime_sources

    project_root = Path(__file__).resolve().parents[1]
    translations = {}
    formatter = Formatter()
    for language in ("en_US", "ru_RU", "zh_CN"):
        translator = QTranslator()
        assert translator.load(str(project_root / "i18n" / f"{language}_auto.qm"))
        assert QApplication.installTranslator(translator)
        try:
            translated = translations[language] = {
                source: QCoreApplication.translate("ProjectTimelineStateService", source)
                for source in runtime_sources
            }
            for source, text in translated.items():
                assert text
                source_fields = {field for _, field, _, _ in formatter.parse(source) if field is not None}
                translated_fields = {field for _, field, _, _ in formatter.parse(text) if field is not None}
                assert translated_fields == source_fields, (language, source, text)
                assert text.format(**{field: "value" for field in source_fields})
        finally:
            QApplication.removeTranslator(translator)



def _write_project(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"json_role": "canonical_project"}', encoding="utf-8")
    return path


def _write_project_entry(root: Path, nested: bool) -> tuple[Path, Path]:
    canonical = _write_project(
        root / "SCREPH_SOURCE_PROJECT" / "project.json" if nested else root / "project.json"
    )
    if not nested:
        return canonical, canonical
    entry = root / "project.json"
    entry.write_text(json.dumps({
        "json_role": "result_project", "schema_version": "1.0.0",
        "source_project_ref": "SCREPH_SOURCE_PROJECT/project.json",
    }), encoding="utf-8")
    return entry, canonical


def _write_fake_png(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n")


def _timeline_state(
    *,
    sources: list[MediaSourceSpec],
    frame_counts: list[int],
    current_frame: int = 0,
):
    clips = [
        {
            "clip_id": source.clip_id,
            "asset_id": source.asset_id,
            "asset_revision_id": source.asset_revision_id,
            "source_path": source.path,
            "frame_count": frame_count,
            "source_start_frame": source.source_start_frame,
        }
        for source, frame_count in zip(sources, frame_counts)
    ]
    return build_project_timeline_state(
        sources=sources,
        clips=clips,
        frame_count=sum(frame_counts),
        current_frame=current_frame,
    )


def test_project_timeline_state_preserves_cuts_and_external_paths(tmp_path):
    project_path = _write_project(tmp_path / "project" / "project.json")
    frames_dir = project_path.parent / "frames"
    frame_paths = []
    for index in range(4):
        frame_path = frames_dir / f"frame_{index:04d}.png"
        _write_fake_png(frame_path)
        frame_paths.append(str(frame_path))
    external_video = tmp_path / "external" / "source.mp4"
    external_video.parent.mkdir()
    external_video.write_bytes(b"fake-video")

    sources = [
        MediaSourceSpec(
            kind=SOURCE_KIND_IMAGE_FOLDER,
            path=str(frames_dir),
            frame_count=4,
            source_start_frame=1,
            segment_frame_count=2,
            resolved_frame_paths=tuple(frame_paths),
        ),
        SourceFingerprintJob(
            MediaSourceSpec(
                kind=SOURCE_KIND_VIDEO_FILE,
                path=str(external_video),
                frame_count=20,
                source_start_frame=7,
                segment_frame_count=3,
                fps=30.0,
            )
        ).run(),
    ]
    state = _timeline_state(
        sources=sources,
        frame_counts=[2, 3],
        current_frame=4,
    )

    state_path = write_project_timeline_state(project_path, state)
    raw = json.loads(state_path.read_text(encoding="utf-8"))
    restored = read_project_timeline_state(project_path)

    assert state_path == project_timeline_state_path(project_path)
    assert raw["schema_version"] == 4
    assert raw["kind"] == "media"
    assert raw["timeline_id"] == state.timeline_id
    assert raw["timeline_revision"] == state.timeline_revision
    assert raw["sources"][0]["path"] == "frames"
    assert raw["sources"][0]["resolved_frame_paths"][0] == (
        Path("frames") / "frame_0000.png"
    ).as_posix()
    assert raw["sources"][1]["path"] == str(external_video)
    assert raw["sources"][1]["fingerprint"]["algorithm"] == "sha256"
    assert restored is not None
    assert restored.frame_count == 5
    assert restored.current_frame == 4
    assert restored.timeline_id == state.timeline_id
    assert restored.timeline_revision == state.timeline_revision
    assert [source.asset_id for source in restored.sources] == [
        source.asset_id for source in sources
    ]
    assert [source.clip_id for source in restored.sources] == [
        source.clip_id for source in sources
    ]
    assert restored.sources[1].fingerprint_digest == sources[1].fingerprint_digest
    assert [
        (source.path, source.source_start_frame, source.segment_frame_count)
        for source in restored.sources
    ] == [
        (str(frames_dir.resolve()), 1, 2),
        (str(external_video.resolve()), 7, 3),
    ]
    assert missing_project_timeline_source_paths(restored) == ()

    Path(frame_paths[0]).unlink()
    assert missing_project_timeline_source_paths(restored) == ()
    Path(frame_paths[1]).unlink()
    assert missing_project_timeline_source_paths(restored) == (frame_paths[1],)


def test_project_timeline_state_removes_stale_sidecar_for_empty_timeline(tmp_path):
    project_path = _write_project(tmp_path / "project.json")
    state_path = project_timeline_state_path(project_path)
    state_path.write_text("stale", encoding="utf-8")

    assert write_project_timeline_state(project_path, None) == state_path
    assert not state_path.exists()


def test_project_open_replaces_timeline_automatically_with_saved_selection(tmp_path, monkeypatch):
    from unittest.mock import Mock, call
    project_path = _write_project(tmp_path / "main" / "main.json")
    video = project_path.parent / "clip.avi"
    video.write_bytes(b"fake-video")
    source = MediaSourceSpec(
        kind=SOURCE_KIND_VIDEO_FILE, path=str(video), frame_count=12,
        source_start_frame=4, segment_frame_count=5,
    )
    write_project_timeline_state(
        project_path, _timeline_state(sources=[source], frame_counts=[5], current_frame=3)
    )
    calls = Mock()
    calls.restore.return_value = True
    capture = SimpleNamespace(clear_project_timeline=calls.clear, restore_project_timeline_state=calls.restore)
    main_window = SimpleNamespace(
        canvas_controller=SimpleNamespace(current_project_file_path=str(project_path), data_manager=SimpleNamespace()),
        screen_capture_widget=capture, update_status_bar=Mock(),
        frame_service=SimpleNamespace(startup_pending=False, cancel_pending_capture=calls.cancel),
    )
    dialog = Mock()
    monkeypatch.setattr(service, "show_non_blocking_message_box", dialog)
    assert service.restore_project_timeline_state(main_window)
    capture.clear_project_timeline.assert_called_once()
    state = capture.restore_project_timeline_state.call_args.args[0]
    assert state.current_frame == 3
    assert state.frame_count == 5
    assert [(Path(spec.path), spec.source_start_frame, spec.segment_frame_count) for spec in state.sources] == [(video.resolve(), 4, 5)]
    assert calls.mock_calls == [call.cancel(), call.clear(), call.restore(state)]
    dialog.assert_not_called()


@pytest.mark.parametrize("nested", [False, True], ids=["canonical", "result-descriptor"])
def test_project_without_sidecar_clears_old_timeline_without_discovering_adjacent_media(tmp_path, nested):
    from unittest.mock import Mock
    project_path, canonical = _write_project_entry(tmp_path, nested)
    (canonical.parent / "recording.mp4").write_bytes(b"fake-video")
    capture = SimpleNamespace(clear_project_timeline=Mock(), restore_project_timeline_state=Mock())
    main_window = SimpleNamespace(
        canvas_controller=SimpleNamespace(current_project_file_path=str(project_path), data_manager=SimpleNamespace()),
        screen_capture_widget=capture,
    )
    assert service.restore_project_timeline_state(main_window)
    capture.clear_project_timeline.assert_called_once()
    capture.restore_project_timeline_state.assert_not_called()


@pytest.mark.parametrize("nested", [False, True], ids=["canonical", "result-descriptor"])
def test_project_base_image_without_sidecar_is_registered_with_saved_capture_context(tmp_path, qapp, nested):
    from unittest.mock import Mock
    from PySide6.QtGui import QPixmap
    project_path, _canonical = _write_project_entry(tmp_path, nested)
    image = QPixmap(8, 8)
    context = {"capture_origin": {"x": -128, "y": 16}, "capture_provenance": "saved-source"}
    capture = SimpleNamespace(clear_project_timeline=Mock(), add_initial_frame=Mock(return_value=True))
    main_window = SimpleNamespace(
        canvas_controller=SimpleNamespace(
            current_project_file_path=str(project_path), base_pixmap=image,
            data_manager=SimpleNamespace(get_current_capture_context=lambda: context),
        ), screen_capture_widget=capture,
    )
    assert service.restore_project_timeline_state(main_window)
    capture.add_initial_frame.assert_called_once_with(image, metadata=context)


@pytest.mark.parametrize("nested", [False, True], ids=["canonical", "result-descriptor"])
@pytest.mark.parametrize("sidecar", ["broken json", '{"json_role": "wrong_role"}'], ids=["json", "role"])
def test_invalid_sidecar_is_reported_without_adopting_loaded_base_image(tmp_path, monkeypatch, qapp, nested, sidecar):
    from unittest.mock import Mock
    from PySide6.QtGui import QPixmap
    project_path, canonical = _write_project_entry(tmp_path, nested)
    project_timeline_state_path(canonical).write_text(sidecar, encoding="utf-8")
    capture = SimpleNamespace(clear_project_timeline=Mock(), add_initial_frame=Mock(), restore_project_timeline_state=Mock(),
                              report_project_timeline_restore_failure=Mock())
    main_window = SimpleNamespace(
        canvas_controller=SimpleNamespace(current_project_file_path=str(project_path), base_pixmap=QPixmap(8, 8), data_manager=SimpleNamespace()),
        screen_capture_widget=capture,
    )
    dialog = Mock()
    monkeypatch.setattr(service, "show_non_blocking_message_box", dialog)
    assert not service.restore_project_timeline_state(main_window)
    capture.clear_project_timeline.assert_called_once()
    capture.add_initial_frame.assert_not_called()
    capture.restore_project_timeline_state.assert_not_called()
    capture.report_project_timeline_restore_failure.assert_called_once()
    dialog.assert_called_once()


@pytest.mark.parametrize("nested", [False, True], ids=["canonical", "result-descriptor"])
@pytest.mark.parametrize("source_kind", ["absent", "timeline", "standalone"])
def test_explicit_empty_sidecar_preserves_only_standalone_canvas_source(tmp_path, qapp, nested, source_kind):
    from unittest.mock import Mock
    from PySide6.QtGui import QPixmap
    project_path, canonical = _write_project_entry(tmp_path, nested)
    write_project_timeline_state(canonical, _timeline_state(sources=[], frame_counts=[]))
    capture = SimpleNamespace(clear_project_timeline=Mock(), restore_project_timeline_state=Mock(return_value=True), add_initial_frame=Mock())
    canvas = SimpleNamespace(current_project_file_path=str(project_path), base_pixmap=QPixmap(8, 8), data_manager=SimpleNamespace(), set_base_image=Mock())
    if source_kind != "absent":
        from screen_selector.selector.domain.image_source import CanvasImageSource
        from screen_selector.selector.domain.image_coordinates import CanvasImageContext
        metadata = {"preview_timeline_context": {"timeline_id": "former"}} if source_kind == "timeline" else {}
        context = CanvasImageContext.from_image_size(width=8, height=8, capture_context=metadata)
        canvas.image_source = CanvasImageSource.from_pixmap(canvas.base_pixmap, context=context)
    window = SimpleNamespace(canvas_controller=canvas, screen_capture_widget=capture, update_status_bar=Mock())
    assert service.restore_project_timeline_state(window)
    capture.restore_project_timeline_state.assert_called_once()
    state = capture.restore_project_timeline_state.call_args.args[0]
    assert state.kind == "empty" and state.frame_count == 0
    capture.add_initial_frame.assert_not_called()
    if source_kind == "standalone":
        canvas.set_base_image.assert_not_called()
    else:
        canvas.set_base_image.assert_called_once_with(None)


@pytest.mark.parametrize("source_ref, error", [
    ("../outside.json", "source_project_ref"),
    ("SCREPH_SOURCE_PROJECT/missing.json", "missing.json"),
    ("SCREPH_SOURCE_PROJECT/not-canonical.json", "canonical"),
])
def test_invalid_project_reference_fails_without_sidecar_or_base_fallback(
    tmp_path, monkeypatch, qapp, source_ref, error,
):
    from unittest.mock import Mock
    from PySide6.QtGui import QPixmap

    entry, canonical = _write_project_entry(tmp_path, True)
    (canonical.parent / "not-canonical.json").write_text(
        '{"json_role": "tree_module"}', encoding="utf-8",
    )
    payload = json.loads(entry.read_text(encoding="utf-8"))
    payload["source_project_ref"] = source_ref
    entry.write_text(json.dumps(payload), encoding="utf-8")
    # A valid sidecar at the entry must not conceal a rejected canonical reference.
    write_project_timeline_state(entry, _timeline_state(sources=[], frame_counts=[]))
    capture = SimpleNamespace(
        clear_project_timeline=Mock(), add_initial_frame=Mock(),
        restore_project_timeline_state=Mock(), report_project_timeline_restore_failure=Mock(),
    )
    canvas = SimpleNamespace(
        current_project_file_path=str(entry), base_pixmap=QPixmap(8, 8),
        data_manager=SimpleNamespace(),
    )
    dialog = Mock()
    monkeypatch.setattr(service, "show_non_blocking_message_box", dialog)
    assert not service.restore_project_timeline_state(SimpleNamespace(
        canvas_controller=canvas, screen_capture_widget=capture,
    ))
    capture.clear_project_timeline.assert_called_once()
    capture.add_initial_frame.assert_not_called()
    capture.restore_project_timeline_state.assert_not_called()
    capture.report_project_timeline_restore_failure.assert_called_once()
    assert error in capture.report_project_timeline_restore_failure.call_args.args[0]
    assert canvas.current_project_file_path == str(entry)
    dialog.assert_called_once()

import json

from settings_core.issues import get_settings_issue_reporter
from ide_interaction.codegen.local_state_service import (
    CodegenLocalStateService,
    get_codegen_local_state_path,
)


def _codegen_state_path(tmp_path):
    return tmp_path / "local_state" / "codegen_ui.json"


def test_codegen_local_state_service_roundtrips_file_explorer(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    service = CodegenLocalStateService()
    service.save_file_explorer_state(
        header_state=b"header-state",
        hidden_columns=[3, 2, 3],
        sort_column=1,
        sort_order=1,
    )

    state = CodegenLocalStateService().load_file_explorer_state()

    assert get_codegen_local_state_path() == str(_codegen_state_path(tmp_path))
    assert state.header_state == b"header-state"
    assert state.hidden_columns == {2, 3}
    assert state.sort_column == 1
    assert state.sort_order == 1


def test_codegen_local_state_service_roundtrips_widget_ui_state(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    service = CodegenLocalStateService()
    service.save_widget_splitter_state(
        splitter_state=b"splitter-state",
        splitter_sizes=[240, 900],
    )
    service.save_runtime_console_state(height=264, visible=False)

    state = CodegenLocalStateService().load_widget_ui_state()

    assert state.splitter_state == b"splitter-state"
    assert state.splitter_sizes == [240, 900]
    assert state.runtime_console_height == 264
    assert state.runtime_console_visible is False


def test_codegen_local_state_service_prunes_removed_chat_tuning_and_metrics(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    target = _codegen_state_path(tmp_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "local_state": {
                    "codegen": {
                        "chat_tuning": {"manual": True},
                        "chat_session": {"stats_json": "{}"},
                        "widget": {"main_splitter_sizes": "240,900"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    CodegenLocalStateService()

    codegen_state = json.loads(target.read_text(encoding="utf-8"))["local_state"][
        "codegen"
    ]
    assert "chat_tuning" not in codegen_state
    assert "chat_session" not in codegen_state
    assert codegen_state["widget"]["main_splitter_sizes"] == "240,900"


def test_codegen_local_state_service_roundtrips_logging_state(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    service = CodegenLocalStateService()
    service.save_logging_state(
        {
            "environment": "prod",
            "level": "debug",
            "path": "C:/logs/codegen",
            "max_bytes": 900_000,
            "backup_count": 7,
            "tail_chars": 20_000,
            "preview_filter": "warning",
        }
    )

    state = CodegenLocalStateService().load_logging_state()

    assert state == {
        "environment": "prod",
        "level": "DEBUG",
        "path": "C:/logs/codegen",
        "max_bytes": 900_000,
        "backup_count": 7,
        "tail_chars": 20_000,
        "preview_filter": "warning",
    }


def test_codegen_local_state_service_prunes_removed_explorer_and_right_dock_state(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    reporter = get_settings_issue_reporter()
    reporter.clear()

    target = _codegen_state_path(tmp_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "local_state": {
                    "codegen": {
                        "widget": {
                            "main_splitter_state": "c3BsaXR0ZXI=",
                            "main_splitter_sizes": "240,900",
                            "right_tab_index": 1,
                        },
                        "file_explorer": {
                            "header_state": "not-base64",
                            "hidden_columns": "not-a-column",
                            "sort_column": 0,
                            "sort_order": 0,
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    try:
        state = CodegenLocalStateService().load_file_explorer_state()
        payload = json.loads(target.read_text(encoding="utf-8"))
        widget_state = CodegenLocalStateService().load_widget_ui_state()

        assert state.header_state is None
        assert state.hidden_columns == set()
        assert "header_state" not in payload["local_state"]["codegen"]["file_explorer"]
        assert "hidden_columns" not in payload["local_state"]["codegen"]["file_explorer"]
        assert "right_tab_index" not in payload["local_state"]["codegen"]["widget"]
        assert widget_state.splitter_state == b"splitter"
        assert widget_state.splitter_sizes == [240, 900]
        issue_keys = {issue.key for issue in reporter.issues()}
        assert "codegen.file_explorer.header_state_decode_failed" in issue_keys
        assert "codegen.file_explorer.hidden_columns_decode_failed" in issue_keys
    finally:
        reporter.clear()

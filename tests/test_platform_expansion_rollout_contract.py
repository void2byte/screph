from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

from capability_registry.contracts import (
    CapabilityDefinition,
    CapabilitySnapshot,
    CapabilityState,
    ProbeClass,
    utc_now_iso,
)
from capability_registry.registry import CapabilityRegistry
from screen_selector.cv.task_catalog_rollout import (
    TASK_CATALOG_FEATURE_FLAG,
    install_task_catalog_surface_if_enabled,
    is_task_catalog_enabled,
)


class _PartialPassiveProvider:
    provider_id = "test_provider"
    supported_probe_classes = frozenset({ProbeClass.PASSIVE})

    def definitions(self):
        return (
            CapabilityDefinition(
                capability_id="test.ready",
                title="Ready",
                category="test",
                owner_id=self.provider_id,
            ),
            CapabilityDefinition(
                capability_id="test.missing",
                title="Missing snapshot",
                category="test",
                owner_id=self.provider_id,
            ),
        )

    def probe(self, request):
        del request
        return (
            CapabilitySnapshot(
                capability_id="test.ready",
                provider_id=self.provider_id,
                state=CapabilityState.READY,
                checked_at=utc_now_iso(),
            ),
        )


class _Settings:
    def get_all_settings(self):
        return {}

    def get_setting(self, key, default=None, expected_type=None):
        del key, expected_type
        return default

    def set_setting(self, key, value):
        del key, value
        return True


def test_task_catalog_rollout_is_opt_in_and_disabled_path_is_lazy():
    sys.modules.pop("screen_selector.cv.task_catalog.ui", None)
    calls = []

    assert not is_task_catalog_enabled({})
    assert not install_task_catalog_surface_if_enabled(
        object(),
        environ={},
        installer=calls.append,
    )
    assert calls == []
    assert "screen_selector.cv.task_catalog.ui" not in sys.modules

    assert is_task_catalog_enabled({TASK_CATALOG_FEATURE_FLAG: "1"})
    assert install_task_catalog_surface_if_enabled(
        "panel",
        environ={TASK_CATALOG_FEATURE_FLAG: "true"},
        installer=calls.append,
    )
    assert calls == ["panel"]


def test_main_cv_panel_does_not_import_or_install_catalog_when_disabled(
    monkeypatch,
    qtbot,
):
    from PySide6.QtWidgets import QVBoxLayout, QWidget

    from screen_selector.cv.panel import widget_setup
    from screen_selector.selector.ui.cv_panel import CVPanel

    monkeypatch.setenv(TASK_CATALOG_FEATURE_FLAG, "0")
    def initialize_minimal_panel(panel, main_window):
        # Keep the constructor's current layout contract without constructing
        # the full processing UI; the assertion concerns lazy catalog imports.
        panel.secondary_controls_layout = QVBoxLayout(panel)

    monkeypatch.setattr(
        widget_setup,
        "initialize_panel",
        initialize_minimal_panel,
    )
    sys.modules.pop("screen_selector.cv.task_catalog.ui", None)
    parent = QWidget()
    parent.settings_manager = _Settings()
    qtbot.addWidget(parent)

    panel = CVPanel(parent)
    qtbot.addWidget(panel)

    assert not hasattr(panel, "task_catalog_widget")
    assert "screen_selector.cv.task_catalog.ui" not in sys.modules


def test_data_privacy_center_flag_off_keeps_ui_out_of_cold_start():
    environment = dict(os.environ)
    environment["QT_QPA_PLATFORM"] = "offscreen"
    environment["SCREPH_DATA_PRIVACY_CENTER_ENABLED"] = "0"
    script = "\n".join(
        (
            "import sys",
            "import gui.main_window as module",
            "assert module._DATA_PRIVACY_CENTER_ENABLED is False",
            "assert 'data_privacy_center.ui' not in sys.modules",
        )
    )

    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr


def test_capability_registry_normalizes_and_publishes_one_snapshot_set():
    registry = CapabilityRegistry()
    registry.register(_PartialPassiveProvider())

    snapshots = registry.refresh_passive(max_workers=1)

    assert [item.capability_id for item in snapshots] == [
        "test.missing",
        "test.ready",
    ]
    assert registry.get_snapshot("test.ready").state is CapabilityState.READY
    missing = registry.get_snapshot("test.missing")
    assert missing.state is CapabilityState.UNKNOWN
    assert missing.incomplete
    assert missing.warnings == ("provider_snapshot_missing",)

from pathlib import Path


def test_batch_module_exposes_only_progress_runtime_entrypoint():
    from screen_selector.cv import tools

    assert hasattr(tools, "apply_batch_with_progress")
    assert "apply_batch_with_progress" in getattr(tools, "__all__", [])
    assert not hasattr(tools, "apply_batch_all")
    assert "apply_batch_all" not in getattr(tools, "__all__", [])


def test_legacy_batch_alias_is_removed_from_runtime_modules():
    batch_module = Path("screen_selector/cv/tools/batch.py").read_text(encoding="utf-8")
    cv_panel = Path("screen_selector/selector/ui/cv_panel.py").read_text(
        encoding="utf-8"
    )

    assert "def apply_batch_all(" not in batch_module
    assert "def apply_batch_all(" not in cv_panel
    assert "apply_batch_all as batch_apply_all" not in cv_panel

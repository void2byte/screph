from ide_interaction.codegen.agent_core.workspace_changes import (
    apply_workspace_change_preview,
)


def test_apply_workspace_change_preview_updates_matching_file(tmp_path):
    target = tmp_path / "main.py"
    target.write_text("print('before')\n", encoding="utf-8")

    result = apply_workspace_change_preview(
        target_file=target,
        before_text="print('before')\n",
        after_text="print('after')\n",
    )

    assert result.success is True
    assert result.conflict is False
    assert result.file_path == target
    assert result.applied_text == "print('after')\n"
    assert target.read_text(encoding="utf-8") == "print('after')\n"


def test_apply_workspace_change_preview_creates_new_file_when_before_is_empty(tmp_path):
    target = tmp_path / "nested" / "main.py"

    result = apply_workspace_change_preview(
        target_file=target,
        before_text="",
        after_text="print('created')\n",
    )

    assert result.success is True
    assert target.read_text(encoding="utf-8") == "print('created')\n"


def test_apply_workspace_change_preview_rejects_conflict_without_overwrite(tmp_path):
    target = tmp_path / "main.py"
    target.write_text("print('changed on disk')\n", encoding="utf-8")

    result = apply_workspace_change_preview(
        target_file=target,
        before_text="print('before')\n",
        after_text="print('after')\n",
    )

    assert result.success is False
    assert result.conflict is True
    assert target.read_text(encoding="utf-8") == "print('changed on disk')\n"


def test_apply_workspace_change_preview_rejects_empty_after_text(tmp_path):
    target = tmp_path / "main.py"
    target.write_text("print('before')\n", encoding="utf-8")

    result = apply_workspace_change_preview(
        target_file=target,
        before_text="print('before')\n",
        after_text="  \n",
    )

    assert result.success is False
    assert result.conflict is False
    assert target.read_text(encoding="utf-8") == "print('before')\n"

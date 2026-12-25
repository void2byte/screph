from pathlib import Path

from scripts.dev.architecture_trends import inspect_file, render_markdown


def test_architecture_trend_report_measures_functions_without_a_size_gate(
    tmp_path: Path,
):
    source = tmp_path / "sample.py"
    source.write_text(
        "def small(flag):\n    if flag:\n        return 1\n    return 0\n",
        encoding="utf-8",
    )

    metrics = inspect_file(tmp_path, "sample.py")
    report = render_markdown([metrics])

    assert metrics.functions == 1
    assert metrics.largest_function == "small"
    assert metrics.approximate_branch_points == 1
    assert "`sample.py`" in report
    assert "CI gate" in report

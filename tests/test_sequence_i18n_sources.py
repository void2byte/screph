from __future__ import annotations

from pathlib import Path

from i18n.tools.check_i18n_health import extract_translatable_entries


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _extract(relative_path: str):
    path = PROJECT_ROOT / relative_path
    return extract_translatable_entries(
        path.read_text(encoding="utf-8"),
        relative_path,
    )


def test_sequence_workspace_primary_labels_use_extractable_qt_context():
    references, warnings = _extract(
        "screen_selector/cv/sequences/ui/workspace.py"
    )
    extracted = {(item.context, item.source) for item in references}

    assert not warnings
    assert {
        ("SequenceWorkspace", "② Профиль задачи и операция"),
        ("SequenceWorkspace", "⑤ Результаты"),
        ("SequenceWorkspace", "Запуски текущего таймлайна"),
        ("SequenceWorkspace", "Источник"),
        ("SequenceWorkspace", "Результат"),
        ("SequenceWorkspace", "Инвентарь"),
        ("SequenceWorkspace", "Сравнение"),
    }.issubset(extracted)


def test_sequence_auxiliary_widgets_and_dock_use_extractable_contexts():
    expected_by_file = {
        "screen_selector/cv/sequences/ui/inline_settings_panel.py": {
            ("SequenceInlineSettingsPanel", "③ Параметры шага"),
            (
                "SequenceInlineSettingsPanel",
                "параметры операции не прошли проверку",
            ),
        },
        "screen_selector/cv/sequences/ui/readiness_checklist.py": {
            ("SequenceReadinessChecklist", "④ Готовность к запуску"),
            ("SequenceReadinessChecklist", "Перейти к выбору операции"),
        },
        "screen_selector/cv/sequences/ui/plot_view.py": {
            ("SequencePlotView", "Нет данных для графика"),
            (
                "SequencePlotView",
                "Кадры таймлайна {minimum_frame}–{maximum_frame}",
            ),
        },
        "screen_selector/cv/sequences/ui/trajectory_view.py": {
            ("SequenceTrajectoryView", "Нет данных траектории"),
            (
                "SequenceTrajectoryView",
                "Кадры таймлайна {first}–{last}{suffix}",
            ),
        },
        "screen_selector/selector/ui/shell/sequence_dock_tab.py": {
            ("SelectorSequenceDockTab", "Последовательности кадров"),
            (
                "SelectorSequenceDockTab",
                "Открыть «Последовательности кадров»",
            ),
        },
    }

    for relative_path, expected in expected_by_file.items():
        references, warnings = _extract(relative_path)
        assert not warnings, relative_path
        extracted = {(item.context, item.source) for item in references}
        assert expected.issubset(extracted), relative_path

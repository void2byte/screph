"""Contract checks without a GUI. Qt types in the two policy tests are replaced with explicit probes."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from PIL import Image



def test_dataset_chapter_and_base_tour_are_independent():
    from application_test_lab.guided_tour.scenario import load, select, validate
    base = load()
    doc = load(chapter='datasets')
    validate(doc)
    assert [s['id'] for s in doc['steps']] == [f'GT-{i}' for i in range(101, 110)]
    assert all(s['action'] == 'datasets_panel' and s['gate'] is None for s in doc['steps'])
    for preset in ('full', 'chapter', 'screenshots'):
        steps, visible = select(doc, preset, 'datasets', 'connected')
        assert len(steps) == len(visible) == 9
    assert select(doc, 'website', 'datasets', 'connected') == ([], set())
    assert load() == base
    assert all(s['chapter'] != 'datasets' for s in load()['steps'])


def test_fixtures_and_deduplication_input(tmp_path):
    from application_test_lab.guided_tour.datasets_fixture import prepare, NAMES
    a, b = tmp_path/'a', tmp_path/'b'
    first, second = prepare(a, 73129), prepare(b, 73129)
    assert first == second and set(first) == set(NAMES)
    assert len(list(a.rglob('*.png'))) == 5
    contents = [(a/item['relative_path']).read_bytes() for item in first.values()]
    assert len(set(contents)) == 4
    assert (a/'folder/duplicate.png').read_bytes() == contents[0]
    for value in first.values():
        assert hashlib.sha256((a/value['relative_path']).read_bytes()).hexdigest() == value['sha256'].removeprefix('sha256:')
        with Image.open(a/value['relative_path']) as image:
            assert image.size == (192,144) and image.mode == 'RGBA'
    with pytest.raises(FileExistsError):
        prepare(a, 73129)
    prepare(tmp_path/'other', 73130)
    assert (tmp_path/'other/files/square-a.png').read_bytes() != contents[0]


@pytest.mark.parametrize('seed', [True, -1, 2**31, 1.5])
def test_fixture_rejects_bad_seed(tmp_path, seed):
    from application_test_lab.guided_tour.datasets_fixture import prepare
    with pytest.raises(ValueError):
        prepare(tmp_path/'images', seed)


def test_launcher_keeps_ordinary_lab_and_pause_flag():
    from application_test_lab.guided_tour.launcher import batch_command
    command = batch_command(Path('/repo'), Path('/run'), preset='chapter', chapter='datasets', scope='connected',
                            seed=73129, platform_name='windows', video=False, reduced_motion=False, pause_between_steps=True)
    assert 'application_test_lab' in command and 'demo.guided-tour' in command
    assert 'pause_between_steps=true' in command and 'chapter="datasets"' in command
    assert not any('train' in p or 'install' in p for p in command)


def test_hidden_narration_does_not_expand_import_confirmation_dialog(qtbot):
    from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

    from application_test_lab.guided_tour.datasets_panel import DatasetPanelChapter
    from application_test_lab.guided_tour.overlay import TourOverlay
    from ui_common.demo_timing import DemoTiming

    selector = QWidget()
    selector.resize(1536, 793)
    qtbot.addWidget(selector)
    selector.show()
    dialog = QMessageBox(selector)
    dialog.setWindowTitle('Проверка импорта')
    dialog.setText('Будет добавлено: 2\nНовых классов из папок: 0\n'
                   'Дубликатов пропущено: 0\nФайлов с ошибками: 0\n\nПродолжить импорт?')
    dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    dialog.show()
    QApplication.processEvents()
    natural_height = dialog.height()
    overlay = TourOverlay(selector)
    overlay.set_hints_enabled(False)
    tour = SimpleNamespace(
        selector=selector, overlay=overlay, timing=DemoTiming(),
        _settle=lambda duration: duration,
        set_host=lambda host: overlay.set_host(host),
    )
    try:
        for _ in DatasetPanelChapter._host_dialog(SimpleNamespace(t=tour), dialog):
            QApplication.processEvents()
        assert dialog.findChild(QWidget, 'datasetTourCaptionSpace') is None
        assert dialog.height() == natural_height
        assert dialog.height() <= dialog.screen().availableGeometry().height() - 40
        assert overlay.parentWidget() is dialog and not overlay.isVisible()
    finally:
        overlay.dispose()

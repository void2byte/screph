"""CNC locale changes update presentation without touching live process state."""
import copy
from pathlib import Path
import gc
import time
import pytest
from PySide6 import QtCore, QtWidgets as W


class FixtureTranslator(QtCore.QTranslator):
    def __init__(self, language):
        super().__init__()
        self.language = language

    def isEmpty(self):
        return False

    def translate(self, context, source, disambiguation=None, n=-1):
        from cnc_runtime.ui_sources import SOURCES
        if source in SOURCES.get(context, ()):
            return self.language + " · " + source
        return ""


@pytest.fixture
def locale_switch(qt_application):
    translators = []
    def change(locale):
        for translator in translators:
            qt_application.removeTranslator(translator)
        translators.clear()
        if locale != 'ru_RU':
            translator = FixtureTranslator(locale)
            assert qt_application.installTranslator(translator)
            translators.append(translator)
        qt_application.processEvents()
    yield change
    for translator in translators:
        qt_application.removeTranslator(translator)
    qt_application.processEvents()


@pytest.fixture
def window(qt_application, monkeypatch, tmp_path):
    from cnc_runtime import workflow
    monkeypatch.setattr(workflow, 'location', lambda: tmp_path / 'workflow.json')
    from cnc_runtime.multi_ui import Window
    owner = Window()
    owner.timer.stop()
    owner.show()
    qt_application.processEvents()
    yield owner
    owner.setup.close()
    owner.processing_inspector.close()
    owner.close()
    qt_application.processEvents()
    assert not owner.running()


def test_all_forms_retranslate_without_resetting_inputs(window, locale_switch):
    window.receiver.setCurrentIndex(1)
    window.target_platform.setCurrentIndex(window.target_platform.findData('ncstudio'))
    window.height_input.setValue(12.5)
    window.attest.setChecked(True)
    window.nesting_controls.fields['mode'].setCurrentIndex(1)
    window.nesting_controls.fields['leftover_edge'].setCurrentIndex(2)
    window.authoring.coords.setCurrentIndex(1)
    window.authoring.fields['x'].setValue(7.25)
    window.zone_controls.holes.setChecked(True)
    before = (copy.deepcopy(window.p.to_dict()), window.generation, window.batch.epoch,
              window.receiver.currentData(), window.height_input.value(), window.attest.isChecked(),
              window.authoring.fields['x'].value(), window.authoring.coords.currentIndex(), copy.deepcopy(window.batch.target))
    source = window.nesting_controls.fields['mode'].itemData(0)
    window.set_runtime_title('CNC Runtime — фото, нет live подтверждения')
    for locale in ('en_US', 'zh_CN', 'ru_RU'):
        locale_switch(locale)
        prefix = '' if locale == 'ru_RU' else locale + ' · '
        assert window.apply.text() == prefix + 'Применить'
        assert window.enabled.text() == prefix + 'Автоматический расчёт'
        assert window.windowTitle() == prefix + 'CNC Runtime — фото, нет live подтверждения'
        assert window.nesting_controls.fields['mode'].toolTip() == window.nesting_controls.fields['mode'].currentText()
        assert window.receiver.itemText(1) == prefix + 'Автоматически подготовить файл в папке'
        assert window.target_platform.itemText(1) == prefix + 'NcStudio'
        assert window.table.horizontalHeaderItem(2).text() == prefix + 'Высота, мм'
        assert window.setup.windowTitle() == prefix + 'Настройка процесса CNC Runtime'
        assert window.nesting_controls.fields['mode'].itemText(0) == prefix + 'Одна траектория на заготовку'
        assert window.zone_controls.holes.text() == prefix + 'Извлекать отверстия цветовой маски'
        assert window.authoring.pin.text() == prefix + 'Закрепить'
        assert window.processing_roles.title() == prefix + 'Обработки по сущностям'
        assert window.processing_inspector.role.itemText(0) == prefix + 'Рабочая поверхность'
        assert window.processing_inspector.refresh.text() == prefix + 'Получить кадр'
        assert window.nesting_controls.fields['mode'].itemData(0) == source
        assert (window.p.to_dict(), window.generation, window.batch.epoch,
                window.receiver.currentData(), window.height_input.value(), window.attest.isChecked(),
                window.authoring.fields['x'].value(), window.authoring.coords.currentIndex(), window.batch.target) == before
        assert not window.worker.isRunning()


def test_diagnostic_text_is_presentation_only(locale_switch):
    from cnc_runtime.diagnostic_presentation import DiagnosticLabel, diagnostic_text, diagnostic_document
    label = DiagnosticLabel()
    original = 'Отказ: длина, ширина (×2)'
    label.setText(original)
    payload = {'status': 'error', 'error': 'Контроллер занят', 'path': '/Фото/Камера.nc'}
    for locale in ('en_US', 'zh_CN', 'ru_RU'):
        locale_switch(locale)
        assert label.source_text == original
        assert label.text() == diagnostic_text(original)
        assert diagnostic_text('/Фото/Камера.nc') == '/Фото/Камера.nc'
        assert diagnostic_text('/custom; Камера') == '/custom; Камера'
        assert diagnostic_text('unknown native error') == 'unknown native error'
        output = diagnostic_document(payload)
        assert output['path'] == payload['path']
        assert output['status'] == payload['status']
        assert output['error'] == diagnostic_text(payload['error'])
        assert payload['error'] == 'Контроллер занят'
        if locale != 'ru_RU':
            assert locale in label.text()
            assert diagnostic_text('Расчёт компоновки в фоне; бюджет: 3000 проверок. Можно отменить поиск.').count(locale) == 2
            assert diagnostic_text('Строка 42: синтаксис').count(locale) == 2
            assert diagnostic_text('Партия готова; активная деталь 3. Предварительный просмотр; время условное. Исходный подход неизвестен.').startswith(locale)
    label.deleteLater()


def test_bindings_retranslate_without_changing_roles_or_safety(window, locale_switch):
    from cnc_runtime.vision_bindings_ui import BindingsDialog
    outputs = [{'key':'stock_mask','kind':'mask','coordinate_space':'source_image_px','units':'px'},
               {'key':'measurements','kind':'values','coordinate_space':'source_image_px','units':'px'}]
    dialog = BindingsDialog(outputs, {'stock_mask': {'role':'stock'}, 'measurements': {'role':'stock'}}, window)
    before = copy.deepcopy(dialog.bindings)
    raw = copy.deepcopy(dialog.rows)
    assert not dialog.buttons.button(W.QDialogButtonBox.Ok).isEnabled()
    for locale in ('en_US', 'zh_CN', 'ru_RU'):
        locale_switch(locale)
        prefix = '' if locale == 'ru_RU' else locale + ' · '
        assert dialog.table.horizontalHeaderItem(0).text() == prefix + 'Выход'
        assert dialog.table.item(1,4).text() == prefix + 'Не поддерживается'
        assert dialog.rows == raw and dialog.bindings == before
        assert dialog.combos['stock_mask'].currentData() == 'stock'
        assert not dialog.buttons.button(W.QDialogButtonBox.Ok).isEnabled()
    dialog.close()


def test_inspector_retains_snapshot_selection_role_and_zoom(window, locale_switch):
    import numpy as np
    inspector = window.processing_inspector
    inspector.show()
    payload=(window.generation, np.zeros((8,12,3),np.uint8), {'sequence':7},
             [{'package':'package-id','digest':'sha','parameters':{},'warnings':[],
               'entries':[{'key':'mask','kind':'mask','role':'stock','step':{'id':'s1','method':'Color'},'reason':''}]}])
    inspector.received(payload)
    group=inspector.tree.topLevelItem(1)
    inspector.tree.setCurrentItem(group.child(0))
    group.setExpanded(False)
    inspector.role.setCurrentIndex(inspector.role.findData('fixture'))
    inspector.view.zoom=3
    inspector.view.offset=QtCore.QPointF(4,5)
    inspector.pending=True
    inspector.request_time=time.monotonic()
    for locale in ('en_US', 'zh_CN', 'ru_RU'):
        locale_switch(locale)
        assert inspector.snapshot is payload
        assert inspector.tree.currentItem() is inspector.tree.topLevelItem(1).child(0)
        assert not inspector.tree.topLevelItem(1).isExpanded()
        assert inspector.role.currentData() == 'fixture'
        assert inspector.view.zoom == 3
        assert inspector.view.offset == QtCore.QPointF(4,5)
        assert inspector.pending
    inspector.pending=False


def test_standalone_catalog_lifetime_and_failed_switch(qt_application, monkeypatch, tmp_path):
    from cnc_runtime import localization
    loaded=[]
    class Catalog(FixtureTranslator):
        def __init__(self, parent=None):
            super().__init__('fixture')
            self.setParent(parent)
        def load(self, filename, *args):
            loaded.append(str(filename))
            return Path(str(filename)).name == 'cnc_en_US.qm'
    monkeypatch.setattr(localization, 'QTranslator', Catalog)
    manager=localization.RuntimeTranslations(qt_application, 'en_US', catalog_directory=tmp_path)
    try:
        gc.collect()
        assert manager.translators and manager.language == 'en_US'
        assert str(tmp_path / 'cnc_en_US.qm') in loaded
        previous=manager.translators[:]
        with pytest.raises(RuntimeError, match='missing or invalid'):
            manager.set_language('zh_CN')
        assert manager.language == 'en_US' and manager.translators == previous
        with pytest.raises(ValueError, match='Unsupported'):
            manager.set_language('de_DE')
        manager.set_language('ru_RU')
        assert manager.language == 'ru_RU'
    finally:
        manager.close()


def test_cli_passes_only_supported_language(monkeypatch):
    from cnc_runtime.entry import main
    from cnc_runtime import multi_ui
    seen=[]
    monkeypatch.setattr(multi_ui, 'run', lambda args: seen.append(args.language) or 0)
    assert main(['--language','en_US']) == 0
    assert main([]) == 0
    assert seen == ['en_US','ru_RU']
    with pytest.raises(SystemExit):
        main(['--language','de_DE'])


def test_real_catalogs_translate_every_source_and_preserve_live_values(window, qt_application):
    from cnc_runtime.localization import RuntimeTranslations
    from cnc_runtime.ui_sources import SOURCES
    window.height_input.setValue(12.5)
    window.attest.setChecked(True)
    before=(window.generation,window.batch.epoch,copy.deepcopy(window.p.to_dict()))
    manager=RuntimeTranslations(qt_application)
    try:
        for language,apply in (('en_US','Apply'),('zh_CN','应用'),('ru_RU','Применить')):
            manager.set_language(language)
            qt_application.processEvents()
            assert window.apply.text()==apply
            assert window.height_input.value()==12.5 and window.attest.isChecked()
            assert (window.generation,window.batch.epoch,window.p.to_dict())==before
            if language!='ru_RU':
                catalog=manager.translators[-1]
                assert all(catalog.translate(context,source) for context,sources in SOURCES.items() for source in sources)
    finally:
        manager.close()

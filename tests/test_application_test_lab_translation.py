"""Runtime language changes preserve selected cases and their edited options."""

from pathlib import Path

from PySide6.QtCore import QTranslator

from application_test_lab.window import ApplicationTestLabWindow


def _assert_header_focus_order(window):
    assert window.load_button.nextInFocusChain() is window.save_button
    assert window.save_button.nextInFocusChain() is window.run_button
    assert window.run_button.nextInFocusChain() is window.single_button


def test_live_panel_retranslates_without_resetting_plan(qapp, qtbot, tmp_path):
    window = ApplicationTestLabWindow(session_root=tmp_path)
    qtbot.addWidget(window)
    window.show()
    _assert_header_focus_order(window)
    window.scenario_panel.select_ids(("canvas.resize",))
    window.scenario_panel.tree.setCurrentItem(window.scenario_panel.items["canvas.resize"])
    # Rebuild through the options owner too: focus order must not depend on
    # the window repairing the chain after every dynamic parameter update.
    window.options.show_scenario("canvas.resize")
    _assert_header_focus_order(window)
    window.options.repetitions.setValue(3)
    editor = window.options.editors["frame_kind"]
    editor.setCurrentIndex(editor.findData("dataset"))
    before = window.options.plan(window.scenario_panel.selected_ids())
    for locale, label in (("en_US", "Run selected"), ("zh_CN", "运行所选测试")):
        translator = QTranslator()
        assert translator.load(str(Path("i18n") / f"{locale}_auto.qm"))
        qapp.installTranslator(translator)
        try:
            qtbot.waitUntil(lambda: window.run_button.text() == label)
            _assert_header_focus_order(window)
            assert window.options.plan(window.scenario_panel.selected_ids()) == before
            assert window.details_title.text() != "Изменение размера"
            assert window.options.editors["frame_kind"].currentText() != "Области датасетов"
            assert window.results.tabs.tabText(1) != "Производительность"
            assert window.results.performance.table.headerItem().text(0) != "Метрика"
            window.resize(window.minimumSizeHint())
            qtbot.wait(10)
            assert window.run_button.width() >= window.run_button.sizeHint().width()
            assert window.tabs.width() >= window.tabs.minimumSizeHint().width()
            for button in (window.load_button, window.save_button):
                assert button.geometry().center().y() == window.title_label.geometry().center().y()
                assert button.geometry().bottom() < window.splitter.geometry().top()
                assert window.centralWidget().rect().contains(button.geometry())
        finally:
            qapp.removeTranslator(translator)
    window.close()

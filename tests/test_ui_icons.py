"""Production icon qualification: palette, DPI, resources and live button states."""

from pathlib import Path
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import pytest
from PySide6.QtCore import QFile, QIODevice, QSize, Qt, QTranslator
from PySide6.QtGui import QIcon, QPalette, QPixmap
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout, QWidget

from gui.theme import apply_global_theme
from ui_common.assets import load_app_icon, load_icon
from ui_common.icon_catalog import ASSET_GLYPHS, STANDARD_GLYPHS
from ui_common.icons import set_icon_text, themed_icon
from learning_workspace.dataset_choice import DatasetChoice
from learning_workspace.dataset_target_bar import CanvasDatasetTargetBar
from screen_selector.selector.ui.info_panel.dataset_references import dataset_icon

ROOT = Path(__file__).resolve().parents[1]


def test_detached_icon_survives_original_deletion_and_native_teardown():
    # QIcon.addPixmap detaches a shared icon and calls the Python clone virtual.
    # Exercise native destruction in a child: a regression corrupts the heap,
    # so an in-process assertion cannot safely characterize this failure.
    import os
    import subprocess
    import sys
    code = '''
import gc
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtCore import QSize
from ui_common.icons import themed_icon
app = QApplication([])
for i in range(20):
    original = themed_icon("assistant")
    copy = QIcon(original)
    copy.addPixmap(QPixmap(16, 16))
    del original
    gc.collect()
    assert not copy.pixmap(QSize(20, 20)).isNull()
    del copy
    gc.collect()
print("native icon teardown passed")
'''
    result = subprocess.run([sys.executable, "-X", "faulthandler", "-c", code], cwd=ROOT,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, capture_output=True, text=True, timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "native icon teardown passed" in result.stdout


@pytest.fixture
def theme(qapp):
    old_palette, old_sheet = QPalette(qapp.palette()), qapp.styleSheet()
    old_style = qapp.style().objectName()
    def apply(mode):
        apply_global_theme(qapp, SimpleNamespace(get_setting=lambda key, default=None: mode))
    yield apply
    qapp.setStyle(old_style)
    qapp.setPalette(old_palette)
    qapp.setStyleSheet(old_sheet)


def opaque_colors(image):
    return {image.pixelColor(x, y).name() for y in range(image.height())
            for x in range(image.width()) if image.pixelColor(x, y).alpha() == 255}


def test_retained_icons_repaint_on_theme_change_and_respect_dpi(qapp, theme):
    icons = {alias: load_icon(alias) for alias in ASSET_GLYPHS}
    samples = {}
    for mode in ("light", "dark", "light"):
        theme(mode)
        for alias, icon in icons.items():
            assert not icon.isNull(), alias
            assert icon.name() == ASSET_GLYPHS[alias][0]
            for size, dpr in ((14, 1), (18, 1.5), (24, 2), (72, 1)):
                pixmap = icon.pixmap(QSize(size, size), dpr)
                assert pixmap.size() == QSize(round(size*dpr), round(size*dpr)), alias
                assert pixmap.deviceIndependentSize().width() == size
                image = pixmap.toImage()
                # Thin antialiased contours at 14 px need not contain any
                # completely opaque pixel, but must contain visible artwork.
                assert sum(image.pixelColor(x, y).alpha() for y in range(image.height())
                           for x in range(image.width())) > 255, alias
                assert image.pixelColor(0, 0).alpha() == 0, alias
        image = icons["nav_settings.svg"].pixmap(24, 24).toImage()
        assert qapp.palette().color(QPalette.ColorRole.ButtonText).name() in opaque_colors(image)
        if mode in samples:
            assert image == samples[mode]
        samples[mode] = image
    assert samples["light"] != samples["dark"]
    for icon_mode, group, role in (
        (QIcon.Mode.Disabled, QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText),
        (QIcon.Mode.Selected, QPalette.ColorGroup.Active, QPalette.ColorRole.HighlightedText),
    ):
        image = icons["record.svg"].pixmap(QSize(24, 24), icon_mode).toImage()
        assert qapp.palette().color(group, role).name() in opaque_colors(image)


def test_timeline_and_small_identity_markers_keep_their_surface_and_extent(qapp, theme):
    icon = load_icon("action_keyboard.svg", surface="timeline")
    for mode in ("light", "dark"):
        theme(mode)
        assert "#f8fafc" in opaque_colors(icon.pixmap(22, 22).toImage())
        marker = themed_icon("dataset", backing="#fafafa", max_size=12)
        pixmap = marker.pixmap(QSize(32, 32), 2)
        assert marker.actualSize(QSize(32, 32)) == QSize(12, 12)
        assert pixmap.deviceIndependentSize().width() == 32
        assert pixmap.size() == QSize(64, 64)
        image = pixmap.toImage()
        painted = [(x, y) for y in range(64) for x in range(64) if image.pixelColor(x, y).alpha()]
        assert max(x for x, y in painted) - min(x for x, y in painted) + 1 == 24
        assert max(y for x, y in painted) - min(y for x, y in painted) + 1 == 24
        assert image.pixelColor(20, 20).name() == "#fafafa"
        assert "#202020" in opaque_colors(image)


def test_style_updates_standard_icons_and_existing_dialog(qapp, qtbot, theme):
    from PySide6.QtWidgets import QStyle
    theme("light")
    dialog = QMessageBox(QMessageBox.Icon.Warning, "Screph", "Warning")
    qtbot.addWidget(dialog)
    custom_dialog = QMessageBox()
    qtbot.addWidget(custom_dialog)
    custom_pixmap = QPixmap(24, 24)
    custom_pixmap.fill(Qt.GlobalColor.magenta)
    custom_dialog.setIconPixmap(custom_pixmap)
    before = dialog.iconPixmap().toImage()
    assert dialog.iconPixmap().deviceIndependentSize().width() == 32
    theme("dark")
    qapp.processEvents()
    after = dialog.iconPixmap().toImage()
    assert before != after
    assert dialog.iconPixmap().deviceIndependentSize().width() == 32
    assert custom_dialog.icon() == QMessageBox.Icon.NoIcon
    assert custom_dialog.iconPixmap().toImage() == custom_pixmap.toImage()
    for key, spec in STANDARD_GLYPHS.items():
        icon = qapp.style().standardIcon(getattr(QStyle.StandardPixmap, key))
        assert icon.name() == spec[0]
        assert not icon.pixmap(24, 24).isNull()


def test_style_metrics_accept_only_live_widget_context(qapp, qtbot):
    from PySide6.QtWidgets import QStyle, QStyleOption, QWidgetItem
    from shiboken6 import delete
    from ui_common.icons import ScrephIconStyle

    style = ScrephIconStyle()
    widget = QWidget()
    qtbot.addWidget(widget)
    option = QStyleOption()
    option.initFrom(widget)
    metric = QStyle.PixelMetric.PM_LayoutLeftMargin
    assert style.pixelMetric(metric, option, widget) == style.baseStyle().pixelMetric(metric, option, widget)
    item = QWidgetItem(widget)
    try:
        assert style.pixelMetric(metric, option, item) == style.pixelMetric(metric, option)
    finally:
        delete(item)
    retired = QWidget()
    delete(retired)
    assert style.pixelMetric(metric, option, retired) == style.pixelMetric(metric, option)
    assert style.pixelMetric(QStyle.PixelMetric.PM_MessageBoxIconSize, option, widget) == 32
    delete(style)


def test_action_labels_and_preview_states_remain_accessible(qapp, qtbot):
    button = QPushButton()
    qtbot.addWidget(button)
    set_icon_text(button, "💾 Save", glyph="save")
    assert button.text() == button.accessibleName() == "Save"
    set_icon_text(button, "Saved", glyph="check")
    assert button.icon().name() == "check"
    assert button.accessibleName() == "Saved"
    from screen_selector.cv.widgets.animated_preview import AnimatedPreview, AnimatedPreviewControls
    preview = AnimatedPreview()
    qtbot.addWidget(preview)
    preview.set_frames([QPixmap(10, 10), QPixmap(10, 10)])
    controls = AnimatedPreviewControls(preview)
    qtbot.addWidget(controls)
    assert controls.play_btn.accessibleName()
    qtbot.mouseClick(controls.play_btn, Qt.MouseButton.LeftButton)
    assert preview.is_playing() and controls.play_btn.icon().name() == "pause"
    qtbot.mouseClick(controls.stop_btn, Qt.MouseButton.LeftButton)
    assert not preview.is_playing() and controls.play_btn.icon().name() == "play"
    assert controls.play_btn.text() == controls.stop_btn.text() == ""
    translator = QTranslator()
    assert translator.load(str(ROOT / "i18n/en_US_auto.qm"))
    qapp.installTranslator(translator)
    try:
        qapp.processEvents()
        assert controls.play_btn.accessibleName() == "Play"
        assert controls.stop_btn.accessibleName() == "Stop"
    finally:
        qapp.removeTranslator(translator)


def test_resource_collection_and_windows_icon_frames(qapp):
    for node in ET.parse(ROOT / "assets/icons.qrc").findall(".//file"):
        resource = QFile(":/icons/" + node.attrib["alias"])
        assert resource.open(QIODevice.OpenModeFlag.ReadOnly)
        assert bytes(resource.readAll()) == (ROOT / "assets" / node.text).read_bytes()
        resource.close()
    icon = QIcon(str(ROOT / "assets/app_icon.ico"))
    assert {s.width() for s in icon.availableSizes()} == {16, 20, 24, 32, 40, 48, 64, 128, 256}


def test_app_icon_uses_the_static_resource_without_legacy_brand_palette(qapp):
    assert not {"app_icon.svg", "app_icon.ico", "custom_icon.ico"} & ASSET_GLYPHS.keys()

    image = load_app_icon().pixmap(QSize(64, 64)).toImage()
    colors = {
        image.pixelColor(x, y).name()
        for x in range(image.width())
        for y in range(image.height())
        if image.pixelColor(x, y).alpha()
    }

    assert {"#aeb3b7", "#eceeef"} <= colors
    assert not {"#5845bf", "#baafff"} & colors


def test_dataset_consumers_keep_identity_sizes_and_current_selection(qapp, qtbot):
    bar = CanvasDatasetTargetBar()
    qtbot.addWidget(bar)
    bar.set_datasets((DatasetChoice("draft.sqlite3", "dataset-a", "Samples", "classification"),),
                     current_path="draft.sqlite3")
    bar.set_classes((SimpleNamespace(color="#fafafa", name="Light class", class_id="one"),),
                    current_class_id="one", available=True)
    assert bar.dataset_combo.currentData() == "draft.sqlite3"
    assert bar.class_combo.currentData() == "one"
    assert bar.dataset_combo.itemIcon(0).actualSize(QSize(16, 16)) == QSize(12, 12)
    assert bar.class_combo.itemIcon(0).actualSize(QSize(16, 16)) == QSize(14, 14)
    assert dataset_icon("dataset-a").pixmap(12, 12).toImage() == bar.dataset_combo.itemIcon(0).pixmap(12, 12).toImage()


def test_production_widgets_visual_evidence(qapp, qtbot, theme):
    widget = QWidget()
    widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    qtbot.addWidget(widget)
    layout = QVBoxLayout(widget)
    navigation = QListWidget()
    navigation.setIconSize(QSize(24, 24))
    for alias in ASSET_GLYPHS:
        if alias.startswith("nav_"):
            item = QListWidgetItem(load_icon(alias), alias, navigation)
            item.setSizeHint(QSize(180, 36))
    layout.addWidget(navigation)
    for alias in ("play.svg", "pause.svg", "record.svg", "record_stop.svg", "settings_main.svg"):
        button = QPushButton(load_icon(alias), alias)
        button.setIconSize(QSize(18, 18))
        layout.addWidget(button)
    widget.resize(390, 710)
    widget.show()
    target = ROOT / "codex_artifacts/ui_icon_update"
    target.mkdir(parents=True, exist_ok=True)
    for mode in ("light", "dark"):
        theme(mode)
        qapp.processEvents()
        assert widget.grab().save(str(target / f"production-{mode}.png"))

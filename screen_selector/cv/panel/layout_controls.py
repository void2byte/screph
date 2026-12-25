"""User-owned ROI layout preferences; never changes processing configuration."""
from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QMenu, QToolButton

from .settings_access import load_cv_panel_layout_for_panel, save_cv_panel_layout_for_panel


# These two optional groups were already folded before the spoiler redesign.
# Processing, mode tools, preview, overlay and diagnostics remain open.
DEFAULT_SECTION_STATES = {"point_prompt": "collapsed", "secondary": "collapsed"}


class PanelLayoutController(QObject):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.blocks = {
            "method_params": panel.method_params_group,
            "automatic": panel.automatic_section,
            "point_prompt": panel.point_prompt_group,
            "pipeline": panel.pipeline_section,
            "mode_tools": panel.mode_tools_section,
            "preview": panel.preview_section,
            "overlay": panel.overlay_group,
            "diagnostics": panel.diagnostics_section,
            "secondary": panel.secondary_controls_group,
            "segments": panel.segments_group,
        }
        self.stages = {key: getattr(panel, key + "_stage")
                       for key in ("pipeline", "mode_tools", "preview", "diagnostics")}
        self.columns = panel.cv_columns_splitter
        self._restoring = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(250)
        self._save_timer.timeout.connect(self._save)
        self.button = QToolButton(panel)
        self.button.setObjectName("cvPanelViewButton")
        self.button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QMenu(self.button)
        self.menu.setObjectName("cvPanelViewMenu")
        self.menu.aboutToShow.connect(self._refresh_menu)
        self.button.setMenu(self.menu)
        self._build_menu()
        for key, block in self.blocks.items():
            block.setObjectName("cvBlock_" + key)
            block._toggle.setObjectName("cvBlockExpand_" + key)
            block.displayModeChanged.connect(self._schedule_save)
        for key, stage in self.stages.items():
            stage.resize_handle.setObjectName("cvBlockResize_" + key)
            stage.preferredHeightChanged.connect(self._schedule_save)
        self.columns.userLayoutChanged.connect(self._schedule_save)
        panel.installEventFilter(self)
        ports = getattr(panel, "context_ports", None)
        if ports is not None:
            ports.close_callbacks.append(self.flush)
        self.restore(load_cv_panel_layout_for_panel(panel))
        self.retranslate_ui()

    def retranslate_ui(self):
        self.button.setText(self.tr("Вид"))
        self.button.setAccessibleName(self.tr("Настроить вид панели компьютерного зрения"))
        self.button.setToolTip(self.tr("Отображение блоков, компоновка и сброс размеров"))
        self.blocks["pipeline"].setTitle(self.tr("Построение схемы"))
        self.blocks["preview"].setTitle(self.tr("Превью"))
        self.arrangement_menu.setTitle(self.tr("Компоновка"))
        for mode, title in (("auto", self.tr("Автоматически по ширине")),
                            ("columns", self.tr("В две колонки")),
                            ("stacked", self.tr("В одну колонку"))):
            self.arrangement_actions[mode].setText(title)
        for key, submenu in self.block_menus.items():
            submenu.setTitle(self.blocks[key].title())
            for mode, title in (("open", self.tr("Показывать открытым")),
                                ("collapsed", self.tr("Свернуть в заголовок")),
                                ("hidden", self.tr("Скрыть"))):
                self.block_actions[key][mode].setText(title)
        self.reset_action.setText(self.tr("Сбросить вид"))
        self.reset_action.setToolTip(self.tr("Восстановить отображение блоков и их размеры"))

    def _build_menu(self):
        # Keep one Qt ownership tree for the panel's whole lifetime, including
        # repeated menu opens and language changes.
        arrangement_menu = self.arrangement_menu = self.menu.addMenu("")
        arrangement_menu.setObjectName("cvPanelArrangementMenu")
        self.arrangement_actions = {}
        self.block_menus = {}
        self.block_actions = {}
        group = QActionGroup(arrangement_menu)
        for mode in ("auto", "columns", "stacked"):
            action = arrangement_menu.addAction("")
            action.setObjectName("cvPanelArrangement_" + mode)
            action.setCheckable(True)
            group.addAction(action)
            self.arrangement_actions[mode] = action
            action.triggered.connect(lambda _checked=False, value=mode: self.set_arrangement(value))
        self.menu.addSeparator()
        for key, block in self.blocks.items():
            submenu = self.menu.addMenu(block.title())
            self.block_menus[key] = submenu
            self.block_actions[key] = {}
            submenu.setObjectName("cvBlockMenu_" + key)
            # Keep unavailable blocks configurable for the next eligible mode.
            group = QActionGroup(submenu)
            for mode in ("open", "collapsed", "hidden"):
                action = submenu.addAction("")
                action.setObjectName(f"cvBlockDisplay_{key}_{mode}")
                action.setCheckable(True)
                group.addAction(action)
                self.block_actions[key][mode] = action
                action.triggered.connect(lambda _checked=False, section=key, value=mode: self.set_block_display(section, value))
        self.menu.addSeparator()
        reset = self.reset_action = self.menu.addAction("")
        reset.setObjectName("cvPanelResetLayout")
        reset.triggered.connect(self.reset)

    def _refresh_menu(self):
        self.retranslate_ui()
        for mode, action in self.arrangement_actions.items():
            action.setChecked(self.columns.arrangement() == mode)
        for key, actions in self.block_actions.items():
            for mode, action in actions.items():
                action.setChecked(self.blocks[key].display_mode() == mode)

    def set_arrangement(self, mode):
        self.columns.set_arrangement(mode)
        self._schedule_save()

    def set_block_display(self, key, mode):
        # Explicitly revealing a nested block must also reveal its container.
        if key == "segments" and mode != "hidden":
            self.blocks["secondary"].set_display_mode("open")
        self.blocks[key].set_display_mode(mode)

    def snapshot(self):
        return {
            "sections": {key: block.display_mode() for key, block in self.blocks.items()},
            "heights": {key: stage.preferred_content_height() for key, stage in self.stages.items()},
            "columns": self.columns.column_sizes(),
            "arrangement": self.columns.arrangement(),
        }

    def restore(self, state, *, persist=False):
        self._restoring = True
        try:
            sections = state.get("sections", {})
            for key, block in self.blocks.items():
                block.set_display_mode(sections.get(key, DEFAULT_SECTION_STATES.get(key, "open")))
            for key, stage in self.stages.items():
                stage.set_content_height(state.get("heights", {}).get(key, stage.minimum_content_height()))
            self.columns.set_column_sizes(state.get("columns", [2, 1]))
            self.columns.set_arrangement(state.get("arrangement", "auto"))
        finally:
            self._restoring = False
        if persist:
            self._schedule_save()

    def reset(self):
        self.restore({})
        self._schedule_save()

    def _schedule_save(self, *_args):
        if not self._restoring:
            self._save_timer.start()

    def _save(self):
        save_cv_panel_layout_for_panel(self.panel, self.snapshot())

    def flush(self):
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._save()

    def eventFilter(self, watched, event):
        if watched is self.panel and event.type() in (QEvent.Type.Close, QEvent.Type.Hide):
            self.flush()
        return super().eventFilter(watched, event)

"""Bounded visual navigation audit of the normally composed settings window."""
from __future__ import annotations

import json
import traceback
from collections import deque
from time import perf_counter

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QAbstractButton, QScrollArea, QTabWidget

from .execution import ScenarioExecution


class MainWindowNavigationExecution(ScenarioExecution):
    def __init__(self, context, parent=None, *, parameters=None):
        super().__init__(parent)
        self.context = context
        self.window = context.application.main_window
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._advance)
        self.pending = deque()
        self.records = []
        self.done = False
        self.phase = 'select'
        self.target = None
        self.selection_before = None
        self.original_size = self.window.size()
        self.original_row = self.window.nav_list.currentRow()
        self.original_state = self.window.windowState()
        self.original_tabs = {}
        self.original_scrolls = {}
        self.theme_combo = None
        self.original_theme = None
        self.variants = deque(((1, 900, 650), (2, 900, 650), (1, 1280, 900)))
        self.output = context.workspace_root / 'main-window-gui'
        self.profile_steps = bool((parameters or {}).get('profile_steps', False))
        self.callback_timings = []

    def start(self):
        self.output.mkdir(parents=True, exist_ok=True)
        self._profile_callback(self._start_navigation, 'start')

    def _start_navigation(self):
        self.window.showNormal()
        settings_index = next(i for i, spec in enumerate(self.window._page_specs)
                              if spec['attr'] == 'settings_tab')
        self.window._ensure_page_widget(settings_index)
        self.theme_combo = self.window.settings_tab.theme_combo
        self.original_theme = self.theme_combo.currentIndex()
        self._begin_variant()
        self.timer.start(0)

    def _begin_variant(self):
        theme, width, height = self.variants.popleft()
        self.theme_combo.setCurrentIndex(theme)
        self.window.resize(width, height)
        for row, (_item, page_index) in enumerate(self.window._nav_items):
            if page_index is not None:
                attr = self.window._page_specs[page_index]['attr']
                if attr != 'voice_recognition_tab':
                    self.pending.append((row, attr, ()))

    def cancel(self):
        if not self.done:
            self._finish('Navigation audit cancelled')

    def _advance(self):
        phase = self.phase
        if phase == 'select' and not self.pending:
            phase = 'theme' if self.variants else 'restore'
        self._profile_callback(self._advance_navigation, phase)

    def _profile_callback(self, callback, phase):
        if not self.profile_steps:
            callback()
            return
        import cProfile
        import pstats

        profile = cProfile.Profile()
        started = perf_counter()
        profile.enable()
        try:
            callback()
        finally:
            profile.disable()
            elapsed_ms = (perf_counter() - started) * 1000
            target = (
                self.target[1]
                if self.target is not None and phase not in ('theme', 'restore')
                else 'theme'
            )
            record = {'phase': phase, 'page': target, 'duration_ms': round(elapsed_ms, 2)}
            if elapsed_ms >= 250:
                name = f'{len(self.callback_timings):03d}-{phase}-{target}'
                profile_path = self.output / (name + '.prof')
                profile.dump_stats(str(profile_path))
                with (self.output / (name + '.txt')).open('w', encoding='utf-8') as stream:
                    pstats.Stats(profile, stream=stream).sort_stats('cumulative').print_stats(50)
                record['profile'] = str(profile_path)
            self.callback_timings.append(record)
            (self.output / 'callback-timings.json').write_text(
                json.dumps(self.callback_timings, ensure_ascii=False, indent=2), encoding='utf-8')

    def _advance_navigation(self):
        if self.done:
            return
        try:
            if self.phase == 'select':
                if not self.pending:
                    if self.variants:
                        self._begin_variant()
                    else:
                        self._finish()
                        return
                if len(self.records) >= 160:
                    raise RuntimeError('Settings navigation exceeded its bounded surface catalog')
                self.target = self.pending.popleft()
                row, attr, path = self.target
                self.progress.emit(min(95, len(self.records)), 'Inspecting ' + attr)
                self.selection_before = (self.window.nav_list.currentRow(),
                                         self.window.pages.currentIndex())
                self.window.nav_list.scrollToItem(self.window.nav_list.item(row))
                self.window.nav_list.setCurrentRow(row)
                for tabs, index in path:
                    self.original_tabs.setdefault(tabs, tabs.currentIndex())
                    tabs.setCurrentIndex(index)
                for scroll in self.window.pages.currentWidget().findChildren(QScrollArea):
                    self.original_scrolls.setdefault(scroll, scroll.verticalScrollBar().value())
                    scroll.verticalScrollBar().setValue(0)
                self.phase = 'capture'
                self.timer.start(500)
                return

            row, attr, path = self.target
            page = self.window.pages.currentWidget()
            if page is not getattr(self.window, attr, None):
                actual_index = self.window.pages.currentIndex()
                actual_attr = (self.window._page_specs[actual_index]['attr']
                               if 0 <= actual_index < len(self.window._page_specs) else None)
                failure_image = self.output / 'navigation-failure.png'
                captured = self.window.grab().save(str(failure_image))
                raise RuntimeError(
                    f'Navigation did not open {attr}: target_row={row}, '
                    f'before={self.selection_before}, '
                    f'current_row={self.window.nav_list.currentRow()}, '
                    f'current_page=({actual_index}, {actual_attr}, {type(page).__name__}), '
                    f'expected_page={self.window._page_attr_to_index.get(attr)}, '
                    f'failure_screenshot={str(failure_image) if captured else "unavailable"}'
                )
            suffix = '-'.join(str(index) for _tabs, index in path) or 'root'
            filename = f'{len(self.records):03d}-{attr}-{suffix}.png'
            if not self.window.grab().save(str(self.output / filename)):
                raise RuntimeError('Could not capture settings window')
            scrolls = [s for s in page.findChildren(QScrollArea) if s.isVisible()]
            self.records.append({
                'page': attr, 'tab_path': [index for _tabs, index in path],
                'theme': ('system', 'light', 'dark')[self.theme_combo.currentIndex()],
                'tab_titles': [tabs.tabText(index) for tabs, index in path],
                'window_size': self.window.size().toTuple(),
                'page_size': page.size().toTuple(),
                'page_minimum_hint': page.minimumSizeHint().toTuple(),
                'scrolls': [{'name': s.objectName(), 'horizontal': s.horizontalScrollBar().maximum(),
                             'vertical': s.verticalScrollBar().maximum(), 'viewport': s.viewport().size().toTuple()}
                            for s in scrolls],
                'small_buttons': [b.objectName() or b.text() for b in page.findChildren(QAbstractButton)
                                  if b.isVisible() and (b.width() < b.minimumSizeHint().width() or b.height() < b.minimumSizeHint().height())],
                'screenshot': str(self.output / filename),
            })
            # Capture the bottom of long forms without invoking their actions.
            for scroll in scrolls:
                scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
            if any(s.verticalScrollBar().maximum() for s in scrolls):
                bottom = self.output / filename.replace('.png', '-bottom.png')
                if not self.window.grab().save(str(bottom)):
                    raise RuntimeError('Could not capture settings window bottom')
                self.records[-1]['bottom_screenshot'] = str(bottom)
            for scroll in scrolls:
                scroll.verticalScrollBar().setValue(0)
            self._write_report()
            # Traverse the real tab widgets; skip hidden and nested groups
            # until their parent page is visited.
            scope = path[-1][0].widget(path[-1][1]) if path else page
            groups = [scope] if isinstance(scope, QTabWidget) else scope.findChildren(QTabWidget)
            for tabs in reversed(groups):
                if not tabs.isVisible() or any(tabs is prior for prior, _ in path):
                    continue
                ancestor = tabs.parentWidget()
                nested = False
                while ancestor is not None and ancestor is not scope:
                    if isinstance(ancestor, QTabWidget):
                        nested = True
                        break
                    ancestor = ancestor.parentWidget()
                if nested:
                    continue
                for index in reversed(range(tabs.count())):
                    if tabs.isTabEnabled(index) and tabs.isTabVisible(index):
                        self.pending.appendleft((row, attr, path + ((tabs, index),)))
            self.phase = 'select'
            self.timer.start(0)
        except Exception as error:
            self._finish(str(error), traceback.format_exc())

    def _write_report(self):
        (self.output / 'geometry.json').write_text(json.dumps(self.records, ensure_ascii=False, indent=2), encoding='utf-8')

    def _finish(self, error='', details=''):
        self.done = True
        self.timer.stop()
        self._write_report()
        for tabs, index in self.original_tabs.items():
            tabs.setCurrentIndex(index)
        for scroll, value in self.original_scrolls.items():
            scroll.verticalScrollBar().setValue(value)
        if self.theme_combo is not None:
            self.theme_combo.setCurrentIndex(self.original_theme)
        self.window.nav_list.setCurrentRow(self.original_row)
        self.window.resize(self.original_size)
        self.window.setWindowState(self.original_state)
        if error:
            self.failed.emit(error, details)
        else:
            self.completed.emit({'pages': sorted({r['page'] for r in self.records}),
                                 'surface_count': len(self.records), 'evidence': str(self.output / 'geometry.json')})

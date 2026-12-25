"""Prepare the managed film's language through its real General Settings UI."""
from contextlib import ExitStack
from pathlib import Path
from time import monotonic
import traceback
from uuid import uuid4

from PySide6.QtCore import QTimer, QTranslator
from application_test_lab.execution import ScenarioExecution
from application_test_lab.journeys.base import AwaitCondition

SCENARIO_ID = "experimental.intro-film-language"
UI_LANGUAGES = {"ru-RU": "ru_RU", "en-US": "en_US", "zh-CN": "zh_CN"}
LABELS = {"ru_RU": "Язык интерфейса:", "en_US": "Interface language:", "zh_CN": "界面语言："}


def definition():
    from PySide6.QtCore import QCoreApplication
    from application_test_lab.contracts import ScenarioDefinition, ScenarioParameter
    return ScenarioDefinition(SCENARIO_ID, "External", QCoreApplication.translate("ApplicationTestLabCatalog", "Вводный фильм: язык интерфейса"),
        QCoreApplication.translate("ApplicationTestLabCatalog", "Выбор языка в общих настройках перед записью фильма."), 30,
        default_selected=False, parameters=(ScenarioParameter("narration_locale",
            QCoreApplication.translate("ApplicationTestLabCatalog", "Язык фильма"), "choice", "ru-RU", choices=tuple(UI_LANGUAGES)),))


def film_locale(plan):
    locales = {fields.get("narration_locale", "ru-RU")
               for fields in getattr(plan, "parameters", {}).values()}
    if len(locales) > 1 or (locales and not locales.issubset(UI_LANGUAGES)):
        raise ValueError("The film requires one explicit supported locale throughout its plan")
    return next(iter(locales), "ru-RU")


class FilmLanguageExecution(ScenarioExecution):
    def __init__(self, context, parameters=None, parent=None):
        super().__init__(parent)
        self.context = context
        self.parameters = dict(narration_enabled=False, show_hints=False,
                               reduced_motion=True, **(parameters or {}))
        self.scenario_id = SCENARIO_ID
        self.locale = self.parameters.get("narration_locale", "ru-RU")
        self.language = UI_LANGUAGES[self.locale]
        self.window = context.application.main_window
        self.output = context.workspace_root / "film-language" / uuid4().hex[:8]
        self.cleanup = ExitStack()
        self.done = self.cancel_requested = False
        self.flow = self.presentation = self.waiting = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._advance)

    def defer(self, callback, *args, **kwargs):
        self.cleanup.callback(callback, *args, **kwargs)

    def settle(self, seconds):
        started = monotonic()
        target = started + max(0, seconds)
        return AwaitCondition(lambda: monotonic() >= target,
                              "Film language presentation", target + 5, started)

    def start(self):
        self.output.mkdir(parents=True, exist_ok=False)
        self.deadline = monotonic() + 60
        self.flow = self._prepare()
        self.timer.start(0)

    def _prepare(self):
        from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
        manager = self.window.translation_manager
        # English's manager fallback accepts missing catalogs; a film must not.
        catalog = Path(manager.translations_dir) / f"{self.language}_auto.qm"
        translator = QTranslator()
        if not catalog.is_file() or not translator.load(str(catalog)):
            raise RuntimeError(f"Film translation catalog unavailable: {catalog.name}")
        before = manager.current_language
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()
        self.presentation = DemoPresentation(self, self.window)
        page_index = next(i for i, spec in enumerate(self.window._page_specs)
                          if spec["attr"] == "settings_tab")
        row = next(i for i, (_, page) in enumerate(self.window._nav_items) if page == page_index)
        nav = self.window.nav_list
        item = nav.item(row)
        nav.scrollToItem(item)
        yield from self.presentation.click(nav.viewport(),
            position=lambda: nav.visualItemRect(item).center())
        if self.window.pages.currentWidget() is not self.window.settings_tab:
            raise RuntimeError("General Settings did not open through navigation")
        page = self.window.settings_tab
        yield from self.presentation.choose(page.language_combo, self.language)
        after = manager.current_language
        label = page.language_label.text()
        if after != self.language or page.language_combo.currentData() != self.language:
            raise RuntimeError("The displayed language selection was rejected")
        if manager.settings_manager.get_setting("language") != self.language:
            raise RuntimeError("The managed film language was not retained in its settings")
        if label != LABELS[self.language] or not page.language_label.isVisible():
            raise RuntimeError(f"Film language label did not retranslate: {label!r}")
        screenshot = self.output / "language-selected.png"
        if not self.window.grab().save(str(screenshot)):
            raise RuntimeError("Could not capture selected film language")
        return dict(locale=self.locale, language_before=before, language_after=after,
                    interface_label=label, language_choice=page.language_combo.currentText(),
                    ui_choice_performed=True, screenshot=str(screenshot),
                    recording_started=False, retained_for_film=True, settings_language=self.language)

    def _advance(self):
        if self.done:
            return
        try:
            if monotonic() > self.deadline:
                raise TimeoutError("Film language preparation exceeded its bounded timeout")
            if self.waiting is not None:
                if not self.waiting.predicate():
                    if monotonic() > self.waiting.deadline:
                        raise TimeoutError(self.waiting.label)
                    self.timer.start(15)
                    return
                self.waiting = None
            self.waiting = next(self.flow)
            if not isinstance(self.waiting, AwaitCondition):
                raise TypeError("Film presentation must yield an AwaitCondition")
            self.timer.start(15)
        except StopIteration as result:
            self._finish()
            self.completed.emit(result.value)
        except Exception as error:
            details = traceback.format_exc()
            self._finish()
            self.failed.emit(str(error), details)

    def _finish(self):
        self.done = True
        self.timer.stop()
        if self.flow is not None:
            self.flow.close()
        self.cleanup.close()

    def cancel(self):
        if not self.done:
            self.cancel_requested = True
            self._finish()
            self.failed.emit("Film language preparation cancelled", "")

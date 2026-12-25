"""Qt lifecycle for speech preparation before demonstration actions begin."""
from PySide6.QtCore import QCoreApplication, QObject, Signal

from runtime.qt_jobs import QtJobController
from .narration_delivery import prepare_narration


class _ProgressBridge(QObject):
    progress = Signal(int, int)
    completed = Signal()


class NarrationPreparation(QObject):
    progress = Signal(int, int)
    finished = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.jobs = QtJobController(self)
        self.jobs.finished.connect(self.finished)
        jobs = self.jobs
        self.destroyed.connect(lambda _owner: jobs.cancel("Narration preparation owner closed"))

    @property
    def busy(self):
        return self.jobs.is_running

    def start(self, scenario_ids=None, *, include_launch_notice=True, script_documents=None,
              scenario_parameters=None, locale="ru-RU", jokes_enabled=False):
        ids = None if scenario_ids is None else tuple(scenario_ids)
        from copy import deepcopy
        documents = deepcopy(script_documents)
        parameters = deepcopy(scenario_parameters or {})
        from .narration_locales import narration_locale
        locale = narration_locale(locale)
        from .narration_locales import narration_locale_for_parameters
        for values in parameters.values():
            if values.get("narration_locale", "auto") == "auto":
                values["narration_locale"] = narration_locale_for_parameters(values)
        # The worker emits through an application-owned bridge. Destruction of
        # the requesting owner disconnects its signal without deleting a signal
        # object still in use by the worker.
        bridge = _ProgressBridge(QCoreApplication.instance())
        bridge.progress.connect(self.progress)
        bridge.completed.connect(bridge.deleteLater)
        self.jobs.finished.connect(bridge.deleteLater)
        progress = bridge.progress.emit
        completed = bridge.completed.emit

        def execute(_request, token):
            def cancelled():
                token.checkpoint()
                return token.is_cancelled
            try:
                from .narration_catalog import source_texts
                options = {"include_launch_notice": include_launch_notice,
                           "jokes_enabled": bool(jokes_enabled and locale == "ru-RU")}
                if documents:
                    options["script_documents"] = documents
                from .narration_locales import localized_catalogue
                groups = {}
                if parameters and ids:
                    for identity in ids:
                        values = parameters.get(identity, {})
                        if identity == "experimental.shotcut-mcp-workflow" and values.get("narration_asset_root"):
                            from .shotcut_mcp_film.presentation import prepare_narration as prepare_shotcut
                            prepare_shotcut(identity, values, cancelled=cancelled)
                            continue
                        if identity == "experimental.plugin-authoring-film" and values.get("narration_asset_root"):
                            from .plugin_authoring_film.story import prepare as prepare_plugin_film
                            prepare_plugin_film(identity, values, cancelled=cancelled)
                            continue
                        if identity in {"experimental.cnc-vision-demonstration", "experimental.camera-calibration-demonstration", "experimental.cnc-runtime-demonstration"} and values.get("narration_asset_root"):
                            from .cnc_vision.demo import prepare_narration as prepare_cnc
                            prepare_cnc(identity, values, cancelled=cancelled)
                            continue
                        if identity == "experimental.cv-frame-trials-demo":
                            from .journeys.cv_frame_trials_demo import prepare_narration as prepare_frame_trials
                            prepare_frame_trials(identity, values, cancelled=cancelled)
                            continue
                        if identity == "experimental.ros-quick-demo" and values.get("narration_asset_root"):
                            from .ros_quick.speech import prepare
                            prepare(identity, values, cancelled=cancelled)
                            continue
                        if identity == "experimental.ros-film" and values.get("narration_asset_root"):
                            from .ros_film.narration_assets import prepare
                            prepare(identity, values, cancelled=cancelled)
                            continue
                        if identity.startswith("experimental.intro-film-") and values.get("narration_asset_root"):
                            from .intro_film.narration_assets import prepare
                            prepare(identity, values, cancelled=cancelled)
                            continue
                        language = narration_locale(parameters.get(identity, {}).get("narration_locale", locale))
                        selected_options = {"include_launch_notice": False,
                                            "jokes_enabled": bool(values.get("jokes_enabled", False) and language == "ru-RU")}
                        if documents:
                            selected_options["script_documents"] = documents
                        groups.setdefault(language, {}).update(source_texts((identity,), **selected_options))
                    if include_launch_notice:
                        from .launch_notice_content import LAUNCH_NOTICE_SPEECH
                        from .demonstration_speech import russian_speech_text
                        from .narration import text_key
                        notice_texts = tuple(russian_speech_text(text) for text in LAUNCH_NOTICE_SPEECH)
                        groups.setdefault(locale, {}).update({text_key(text): text for text in notice_texts})
                else:
                    groups[locale] = source_texts(ids, **options)
                prepared = {}
                for language, sources in groups.items():
                    report = localized_catalogue(sources, language)
                    if report["unavailable"]:
                        raise RuntimeError(f"Narration translations unavailable ({language}): {report['unavailable']}")
                    prepared[language] = tuple(report["texts"].values())
                total = sum(len(texts) for texts in prepared.values())
                done = 0
                result = ""
                for language, texts in prepared.items():
                    def update(completed, _total, offset=done):
                        progress(offset + completed, total)
                    result = prepare_narration(texts=texts, locale=language,
                                               cancelled=cancelled, progress=update)
                    done += len(texts)
                return result
            finally:
                completed()

        self.jobs.start("demonstration-narration", execute)

    def cancel(self):
        self.jobs.cancel("Narration preparation cancelled")

"""Scoped transport substitution for the real CV button, parser and apply owner."""
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json

import numpy as np
from PySide6.QtCore import QCoreApplication, QObject, Qt

from llm.core.adapters.cv import CVLiteLLMClient, _write_temp_jpeg
from .auto_tune_runtime import CVRecordingRuntime, canonical, digest, safe_profile

USER_GOAL = ("На изображении лежат цилиндрические втулки и прямоугольные пластины. "
    "Нужны замкнутые внешние контуры прямоугольных пластин для определения их границ, "
    "центра, площади и ориентации будущей ROS-программой. Исключи круглые втулки, "
    "внутренние отверстия и мелкую фактуру металла. Пластины заметно крупнее втулок. "
    "Выбери подходящую операцию и её параметры; результат мы проверим визуально. "
    "Координаты и площадь на этом фото измеряются только в пикселях.")


def pixels(image):
    if not isinstance(image, np.ndarray) or image.dtype != np.uint8 or not 0 < image.nbytes <= 128_000_000:
        raise ValueError("Recording requires bounded real uint8 image pixels")
    return {"shape": list(image.shape), "sha256": sha256(np.ascontiguousarray(image).tobytes()).hexdigest()}


class _ObservedCVClient(CVLiteLLMClient):
    parsed = None
    busy = False

    async def suggest_algorithm_with_params(self, *args, **kwargs):
        self.busy = True
        if self.runtime.mode != "record" and kwargs.get("progress_callback"):
            progress = kwargs["progress_callback"]
            def replay_progress(text):
                transport = ("Отправляем VLM", "Client request id:", "Для обычного non-streaming",
                             "LiteLLM вернул ответ", "Request ID поставщика")
                progress(QCoreApplication.translate("RosFilmCVRecording",
                    "Воспроизводим записанный ответ VLM; обращения к модели нет.")
                    if str(text).startswith(transport) else text)
            kwargs["progress_callback"] = replay_progress
        try:
            suggestion, parameters = await super().suggest_algorithm_with_params(*args, **kwargs)
            self.parsed = {"suggestion": asdict(suggestion), "parameters": asdict(parameters)}
            return suggestion, parameters
        finally:
            self.busy = False


class AutoTuneRecordingSession:
    def __init__(self, panel, recording_directory, *, mode="replay", expected_manifest_sha256=None):
        self.panel, self.directory, self.mode = panel, recording_directory, mode
        self.expected_manifest_sha256 = expected_manifest_sha256
        self.installed = False
        self.packets = []
        self.background_ids = set()
        self.background_packets = {}
        self.background_receipts = {}
        self.background_duplicate = False
        self.connections = []
        self.cancelled = False

    def install(self):
        from screen_selector.cv.auto_tune import ui
        from vision.auto_tune.base import AutoTuner
        from vision.auto_tune.config import TuningMode
        from screen_selector.cv.panel.constants import get_current_algo_mode_key
        from llm.core.router import LLMRuntimeRouter
        from llm.core.profiles import LLMProfileService
        if self.installed or not self.cleanup_ready():
            raise ValueError("CV recording requires an idle owner")
        panel = self.panel
        config, _ = ui._resolve_auto_tune_config(panel)
        profile, model = ui._cv_role_profile_and_model(panel)
        goal, prompt_mode, _ = ui._snapshot_auto_tune_prompt(panel)
        if config.mode is not TuningMode.LLM_ONLY or not panel.delegate_algo_chk.isChecked():
            raise ValueError("Select VLM and delegate operation selection before recording")
        if goal != USER_GOAL or profile.kind != "chatgpt" or model != "gpt-6.1-sol":
            raise ValueError("Recording requires the reviewed goal and existing ChatGPT gpt-6.1-sol CV role")
        analysis, request_image, _ = ui.prepare_tuning_images(panel)
        self.snapshot = panel.context_ports.input.capture_selected_roi(panel)
        if self.snapshot is None:
            raise ValueError("CV recording requires a selected source ROI")
        self.element_id = str(panel.current_selection_context_token().element_id)
        self.before = {"method": get_current_algo_mode_key(panel),
                       "parameters": deepcopy(panel.method_params_editor.get_params())}
        local_config = deepcopy(config)
        # The authoring/replay lesson omits stochastic k-means summary fields;
        # the unchanged real JPEG still supplies the model with all pixels.
        local_config.analyze_colors = False
        local_config.llm.retry_count = 0
        binding = {"analysis": pixels(analysis), "request_pixels": pixels(request_image),
            "source_roi": pixels(self.snapshot.image), "roi": list(self.snapshot.rect),
            "owner_config_sha256": digest(config.to_dict()), "effective_config": local_config.to_dict(),
            "route": safe_profile(profile, model),
            "user_goal": goal, "prompt_mode": prompt_mode, "before": self.before}
        jpeg_path = _write_temp_jpeg(request_image)
        try:
            expected_jpeg = sha256(jpeg_path.read_bytes()).hexdigest()
        finally:
            jpeg_path.unlink(missing_ok=True)
        settings = ui._settings_manager_for_panel(panel)
        self.runtime = CVRecordingRuntime(self.directory, mode=self.mode, binding=binding,
            expected_jpeg_sha256=expected_jpeg,
            delegate=LLMRuntimeRouter(LLMProfileService(settings_manager=settings)) if self.mode == "record" else None,
            expected_manifest_sha256=self.expected_manifest_sha256)
        self.client = _ObservedCVClient(local_config.llm, settings_manager=settings,
            frozen_route=(profile, model), runtime=self.runtime)
        # Use the same explicit profile service as the client; no ambient route.
        if self.mode == "record":
            self.runtime.delegate = LLMRuntimeRouter(self.client.profile_service)
        tuner = AutoTuner(local_config, settings_manager=settings, provider=self.client)
        self.old_cache = (getattr(panel, "_auto_tuner", None),
                          getattr(panel, "_auto_tune_config_signature", None))
        self.tuner = tuner
        panel._auto_tuner = tuner
        panel._auto_tune_config_signature = ui._auto_tune_config_signature(config, panel)
        self.connections.append(panel.context_ports.jobs.completed.connect(
            lambda *packet: self.packets.append(packet), Qt.ConnectionType.DirectConnection))
        background = getattr(panel, "background_auto_tune", None)
        if background is not None:
            self.connections.extend((
                background.changed.connect(self._background_changed),
                background.completed.connect(self._background_completed),
                panel.mw.cv_execution_scheduler.job_finished.connect(self._background_processed),
            ))
        self.installed = True
        if ui.get_auto_tuner(panel) is not tuner:
            self.close()
            raise ValueError("Native CV owner rejected the scoped recording provider")
        return self

    def _background_changed(self, status):
        if status.element_id == self.element_id and status.state == "awaiting_description":
            self.background_ids.add(status.request_id)

    def _background_completed(self, receipt):
        if receipt.request_id in self.background_ids:
            self.background_receipts[receipt.request_id] = receipt

    def _background_processed(self, owner, result):
        request_id = str(owner.owner_id).removeprefix("background-roi:")
        if owner.owner_id == "background-roi:" + request_id and request_id in self.background_ids:
            if request_id in self.background_packets:
                self.background_duplicate = True
            self.background_packets[request_id] = result

    def cleanup_ready(self):
        from screen_selector.cv.auto_tune.llm_dialog import LLMProgressDialog
        if getattr(getattr(self, "client", None), "busy", False) or getattr(getattr(self, "runtime", None), "in_flight", False):
            return False
        background = getattr(self.panel, "background_auto_tune", None)
        if background is not None and background.is_running:
            return False
        dispatcher = getattr(self.panel, "_auto_tune_request_dispatcher", None)
        if dispatcher and (dispatcher.active_count or dispatcher.queued_count):
            return False
        for dialog in self.panel.findChildren(LLMProgressDialog):
            thread = getattr(dialog, "_thread", None)
            if thread is not None and thread.isRunning():
                return False
        return not self.panel.context_ports.jobs.is_running

    def request_close(self):
        from screen_selector.cv.auto_tune.llm_dialog import LLMProgressDialog
        self.cancelled = True
        if hasattr(self, "runtime"):
            self.runtime.cancel.set()
        background = getattr(self.panel, "background_auto_tune", None)
        if background is not None:
            for request_id in self.background_ids:
                background.cancel(request_id)
        for dialog in self.panel.findChildren(LLMProgressDialog):
            thread = getattr(dialog, "_thread", None)
            if thread is not None and thread.isRunning():
                dialog._on_cancel()
        jobs = self.panel.context_ports.jobs
        if jobs.is_running:
            jobs.cancel("ROS film CV recording scope closed")

    def finish(self):
        from screen_selector.cv.panel.constants import get_current_algo_mode_key
        from screen_selector.cv.methods.core.param_normalization import normalize_external_cv_params
        if not self.installed or self.cancelled or not self.cleanup_ready() or self.client.parsed is None:
            raise ValueError("CV recommendation and owner processing have not completed")
        if self.background_ids:
            if (len(self.background_ids) != 1 or self.packets or self.background_duplicate
                    or set(self.background_packets) != self.background_ids
                    or set(self.background_receipts) != self.background_ids):
                raise ValueError("Recording requires exactly one fresh background owner publication")
            request_id = next(iter(self.background_ids))
            result = self.background_packets[request_id]
            publication = self.background_receipts[request_id]
            if (result.value is None or publication.element_id != self.element_id
                    or not publication.run_id or not publication.artifact_ref):
                raise ValueError("Background recommendation has no saved original-ROI result")
            request = result.value.request
        else:
            if len(self.packets) != 1:
                raise ValueError("Recording requires exactly one fresh owner publication")
            request, result, publication = self.packets[0]
        current = self.panel.context_ports.input.capture_selected_roi(self.panel)
        after = {"method": get_current_algo_mode_key(self.panel),
                 "parameters": deepcopy(self.panel.method_params_editor.get_params())}
        parsed = self.client.parsed
        suggested = parsed["suggestion"]["algorithm"]
        normalized = normalize_external_cv_params(suggested, parsed["parameters"]["params"])
        if (current is None or current.lineage != self.snapshot.lineage
                or not np.array_equal(current.image, self.snapshot.image)
                or not result.ok or result.value is None or result.value.request is not request
                or not publication or not publication.accepted or not request.force_save or request.live_preview
                or request.mode != suggested or after["method"] != suggested
                or json.loads(request.params_json) != after["parameters"]
                or tuple(request.roi_rect) != tuple(self.snapshot.rect)
                or request.execution_recipe().lineage != self.snapshot.lineage
                or not np.array_equal(request.image, self.snapshot.image)
                or publication.execution_recipe_hash != request.execution_recipe_hash):
            raise ValueError("CV owner result does not match the fresh model recommendation and source")
        # Output presentation modes are explicitly preserved by the native UI.
        ignored = {"output_mode", "output_modes"}
        if any(after["parameters"].get(key) != value for key, value in normalized.items() if key not in ignored):
            raise ValueError("Native CV controls differ from the model's normalized parameters")
        if self.before == after:
            raise ValueError("Recording did not demonstrate a real native method or parameter change")
        frame = result.value.frame
        receipt = {"before": self.before, "after": after, "accepted_publication": True,
            "recipe_sha256": request.execution_recipe_hash, "roi": list(request.roi_rect),
            "metrics": json.loads(canonical(dict(frame.metrics))),
            "contours_count": len(frame.contours) if frame.contours is not None else None}
        # Persist no job IDs, review tokens, selection authority or old source handles.
        evidence = self.runtime.finish(parsed=parsed, receipt=receipt)
        evidence["raw_response_text"] = self.runtime.document["origin"]["response_text"]
        evidence["parsed_recommendation"] = parsed
        return evidence

    def close(self):
        if not self.installed:
            return
        if not self.cleanup_ready():
            self.request_close()
            raise RuntimeError("Drain the owned CV model and processing jobs before restoring its provider")
        for connection in self.connections:
            QObject.disconnect(connection)
        self.connections.clear()
        if self.panel._auto_tuner is self.tuner:
            self.panel._auto_tuner, self.panel._auto_tune_config_signature = self.old_cache
        self.installed = False

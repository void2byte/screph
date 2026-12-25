"""Bind sequence models to the user's selected ML runtime and verified cache.

No model library is imported in the desktop process. A catalog entry describes
an integration; only an explicit worker check or run establishes readiness.
"""
from __future__ import annotations

from pathlib import Path

from runtime.dependencies import RuntimeDependencyService
from vision.sequence_models.assets import (
    install_sequence_model_asset, probe_sequence_model_asset,
    sequence_model_asset, sequence_model_path,
)
from vision.sequence_models.contracts import SequenceModelConfig


class SequenceModelEnvironment:
    def __init__(self, settings_manager=None, *, torch_home=None, runtime_service=None,
                 session_factory=None):
        self.runtime_service = runtime_service or RuntimeDependencyService(
            settings_manager=settings_manager)
        self._resolve_default_settings = runtime_service is None and settings_manager is None
        if torch_home is None:
            from utils.ml_cache_environment import managed_torch_home
            torch_home = managed_torch_home()
        self.torch_home = Path(torch_home)
        self._session_factory = session_factory

    def resolve_python(self, adapter_id):
        """Respect component source and individual package selections, without fallback."""
        if self._resolve_default_settings:
            from settings_modules.process_settings import process_settings_manager
            self.runtime_service.settings_manager = process_settings_manager()
            self._resolve_default_settings = False
        component = self.runtime_service.manifest.component("ml.runtime")
        policy = self.runtime_service.load_policy().get("ml.runtime", {})
        overrides = policy.get("package_overrides", {})
        required = {"torch", "torchvision"}
        if adapter_id.startswith("ultralytics."):
            required.update(("ultralytics", "lap"))
        elif adapter_id == "meta.sam2":
            required.add("sam-2")
        packages = {package.id: package for package in component.packages}
        for package_id in sorted(required):
            package = packages[package_id]
            if not overrides.get(package_id, {}).get("enabled", package.default_checked):
                raise RuntimeError(f"sequence_runtime_package_disabled:{package_id}; ml.runtime")
        return tuple(self.runtime_service.python_command_for_component("ml.runtime"))

    def model_path(self, model_id):
        return sequence_model_path(sequence_model_asset(model_id), self.torch_home)

    def probe_model(self, model_id):
        return probe_sequence_model_asset(sequence_model_asset(model_id), self.torch_home)

    def install_model(self, model_id, download_to):
        return install_sequence_model_asset(
            sequence_model_asset(model_id), self.torch_home, download_to)

    def config(self, model_id, adapter_id, device, parameters=None):
        asset = sequence_model_asset(model_id)
        return SequenceModelConfig(adapter_id, model_id,
            str(self.model_path(model_id).resolve()), asset.sha256, device, parameters or {})

    def create_session(self, config, *, python_command=None, cancellation_check=None):
        factory = self._session_factory
        if factory is None:
            from runtime.ml.sequence_inference import SequenceInferenceSession
            factory = SequenceInferenceSession
        return factory(config, python_command=(python_command or self.resolve_python(config.adapter_id)),
                       cancellation_check=cancellation_check)

    def check_model(self, model_id, adapter_id, device, parameters=None, *, cancellation_callback=None):
        from vision.sequence_models.contracts import SequenceInferenceCancelledError

        def checkpoint():
            if cancellation_callback is not None and cancellation_callback():
                raise SequenceInferenceCancelledError("sequence model check cancelled")

        checkpoint()
        config = self.config(model_id, adapter_id, device, parameters)
        session = self.create_session(config, cancellation_check=checkpoint)
        try:
            receipt = session.open()
            checkpoint()
            return {"status": "valid", "model_id": model_id, "device": device, "receipt": receipt}
        finally:
            session.close("check_finished")

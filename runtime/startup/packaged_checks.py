"""Checks that a build runs inside the compiled executable; each prints one JSON line."""

import json
import logging
import os
from pathlib import Path
import tempfile
import traceback

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def run_packaged_codegen_lsp_smoke() -> int:
    from ide_interaction.codegen.editor_host.external_lsp_smoke import (
        run_python_lsp_stdio_smoke,
    )

    try:
        result = run_python_lsp_stdio_smoke(timeout_seconds=20.0)
    except Exception as exc:
        print(
            json.dumps(
                {
                    "smoke": "packaged-codegen-python-lsp",
                    "runtime_ready": False,
                    "error": f"{type(exc).__name__}: {exc}",
                },
                ensure_ascii=False,
            )
        )
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


def run_packaged_llm_smoke() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        force=True,
    )
    smoke_logger = logging.getLogger("packaged.llm_smoke")
    result = {
        "smoke": "packaged-llm",
        "runtime": "litellm",
        "project_root": str(PROJECT_ROOT),
    }

    try:
        import litellm  # noqa: F401
        from llm.core import LLMInvokeRequest, LLMProfile, LLMProfileService  # noqa: F401

        result["runtime_available"] = True
        result["contracts_available"] = True
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as exc:
        smoke_logger.exception("Packaged LLM smoke failed")
        result["runtime_available"] = False
        result["error_type"] = type(exc).__name__
        result["error"] = str(exc)
        print(json.dumps(result, ensure_ascii=False))
        return 1


def run_packaged_app_contract_smoke() -> int:
    """Exercise critical application contracts inside the compiled executable."""

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        force=True,
    )
    smoke_logger = logging.getLogger("packaged.app_contract_smoke")
    build_profile = str(
        os.environ.get("SCREPH_PACKAGE_PROFILE") or "full"
    ).strip().lower()
    result = {
        "smoke": "packaged-app-contract",
        "build_profile": build_profile,
        "project_root": str(PROJECT_ROOT),
        "checks": {},
    }

    try:
        from gui.app import Application as ScrephApplication
        from optional_features.registry import (
            clear_optional_feature_registry_cache,
            get_optional_feature_registry,
        )
        from screen_selector.selector.application.save_profile_service import (
            get_code_tool_display_name,
            iter_code_tool_options,
        )

        if not isinstance(ScrephApplication, type):
            raise RuntimeError("Packaged GUI application entry point is unavailable.")
        result["checks"]["gui_startup_import"] = True

        if build_profile == "full":
            # Demonstrations load QtTest lazily. GUI startup alone misses a
            # pruned Qt6Test.dll and leaves the installed playback unusable.
            from application_test_lab.journeys.base import LiveJourneyExecution

            if not isinstance(LiveJourneyExecution, type):
                raise RuntimeError("Packaged demonstration engine is unavailable.")
            result["checks"]["demonstration_engine_import"] = True

            from PySide6.QtMultimedia import QMediaPlayer
            from PySide6.QtWidgets import QApplication

            smoke_app = QApplication.instance() or QApplication([])
            media_player = QMediaPlayer(smoke_app)
            if not media_player.isAvailable():
                raise RuntimeError(
                    "Packaged Qt Multimedia backend is unavailable: "
                    + media_player.errorString()
                )
            result["checks"]["demonstration_audio_backend"] = True

        options = iter_code_tool_options()
        normalized_modes = [str(mode or "").strip().lower() for _, mode in options]
        if not normalized_modes or any(not mode for mode in normalized_modes):
            raise RuntimeError("Save-profile code tool options contain an empty mode.")
        if len(normalized_modes) != len(set(normalized_modes)):
            raise RuntimeError("Save-profile code tool options contain duplicate modes.")
        if get_code_tool_display_name("codegen") != "Screph Code":
            raise RuntimeError("Save-profile display name resolution failed for codegen.")
        result["checks"]["save_profile_code_tools"] = {
            "count": len(options),
            "modes": normalized_modes,
        }

        clear_optional_feature_registry_cache()
        optional_features = get_optional_feature_registry()
        removed_monetization_bindings = (
            "monetization_service",
            "balance_widget",
            "voice_monetization_tab",
        )
        if any(hasattr(optional_features, name) for name in removed_monetization_bindings):
            raise RuntimeError("Removed monetization bindings remain in packaged Screph.")
        result["checks"]["monetization_removed"] = True

        from learning_workspace.packaged_smoke import (
            run_learning_gui_cpu_contract,
        )

        with tempfile.TemporaryDirectory(
            prefix="screph-packaged-learning-contract-"
        ) as learning_contract_root:
            result["checks"]["learning_gui_cpu_contract"] = (
                run_learning_gui_cpu_contract(learning_contract_root)
            )

        if build_profile == "full":
            from ide_interaction.codegen.file_runner import (
                CodegenFileRunnerManager,
                FinalCodeFileRunner,
            )
            from ide_interaction.codegen.target_files.resolver import (
                DEFAULT_TARGET_PROFILE,
                resolve_codegen_target_profile,
            )

            runner_manager = CodegenFileRunnerManager()
            if len(runner_manager._runners) != 1 or not isinstance(
                runner_manager._runners[0], FinalCodeFileRunner
            ):
                raise RuntimeError("Unexpected Codegen file-runner registry contents.")
            if resolve_codegen_target_profile() != DEFAULT_TARGET_PROFILE:
                raise RuntimeError("Unexpected default Codegen target profile.")
            result["checks"]["codegen_static_services"] = True

        result["passed"] = True
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as exc:
        smoke_logger.exception("Packaged application contract smoke failed")
        result.update(
            {
                "passed": False,
                "error_type": type(exc).__name__,
                "error": str(exc),
                "traceback": traceback.format_exc(),
            }
        )
        print(json.dumps(result, ensure_ascii=False))
        return 1


def run_packaged_runtime_import_smoke(manifest_path: str | None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        force=True,
    )
    smoke_logger = logging.getLogger("packaged.runtime_import_smoke")
    result = {
        "smoke": "packaged-runtime-import",
        "project_root": str(PROJECT_ROOT),
        "manifest_path": str(manifest_path or ""),
    }

    try:
        if not manifest_path:
            raise ValueError("Runtime import smoke manifest path was not provided.")

        manifest_file = Path(manifest_path)
        payload = json.loads(manifest_file.read_text(encoding="utf-8"))
        modules = [
            str(module).strip()
            for module in payload.get("modules", [])
            if str(module).strip()
        ]
        failures = []
        imported = []

        for module_name in modules:
            try:
                __import__(module_name)
                imported.append(module_name)
            except Exception as exc:
                smoke_logger.warning(
                    "Packaged runtime import smoke failed for module '%s': %s: %s",
                    module_name,
                    type(exc).__name__,
                    exc,
                    exc_info=True,
                )
                failures.append(
                    {
                        "module": module_name,
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                        "traceback": traceback.format_exc(),
                    }
                )

        result["module_count"] = len(modules)
        result["imported"] = imported
        result["failures"] = failures
        print(json.dumps(result, ensure_ascii=False))
        return 0 if not failures else 2
    except Exception as exc:
        smoke_logger.exception("Packaged runtime import smoke failed")
        result["error_type"] = type(exc).__name__
        result["error"] = str(exc)
        print(json.dumps(result, ensure_ascii=False))
        return 1


def run_packaged_codegen_openhands_smoke() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        force=True,
    )
    smoke_logger = logging.getLogger("packaged.codegen_openhands_smoke")
    result = {
        "smoke": "packaged-codegen-openhands",
        "project_root": str(PROJECT_ROOT),
    }

    try:
        from ide_interaction.codegen.agent_core.openhands_action_request_tool import (
            ScrephActionRequestAction,
            ScrephActionRequestObservation,
        )
        from ide_interaction.codegen.agent_core.openhands_probe import (
            load_openhands_runtime_primitives,
            probe_openhands_runtime,
        )
        from ide_interaction.codegen.agent_core.openhands_project_context import (
            build_openhands_agent_context,
            register_openhands_full_mode_subagents,
        )

        probe = probe_openhands_runtime(try_import=True)
        primitives = load_openhands_runtime_primitives()
        with tempfile.TemporaryDirectory(
            prefix="screph-packaged-openhands-context-"
        ) as workspace_dir:
            workspace_root = Path(workspace_dir)
            (workspace_root / "AGENTS.md").write_text(
                "Packaged modern project instruction.\n",
                encoding="utf-8",
            )
            legacy_dir = workspace_root / ".openhands" / "skills"
            legacy_dir.mkdir(parents=True)
            (legacy_dir / "legacy.md").write_text(
                "---\nname: packaged-legacy-sentinel\n---\nLegacy.\n",
                encoding="utf-8",
            )
            _context, context_diagnostics = build_openhands_agent_context(
                primitives=primitives,
                workspace_root=workspace_root,
                system_prompt="Packaged Screph Code system prompt.",
            )
            subagent_diagnostics = register_openhands_full_mode_subagents(
                primitives=primitives,
                workspace_root=workspace_root,
            )

        action_properties = ScrephActionRequestAction.model_json_schema().get(
            "properties", {}
        )
        observation_properties = (
            ScrephActionRequestObservation.model_json_schema().get(
                "properties", {}
            )
        )
        action_fields = tuple(action_properties.keys())
        observation_fields = tuple(observation_properties.keys())
        project_context_ready = bool(
            "agents" in context_diagnostics.skill_names
            and "screph-code-runtime" in context_diagnostics.skill_names
            and "packaged-legacy-sentinel" not in context_diagnostics.skill_names
        )
        feedback_tool_ready = bool(
            "request_kind" in action_fields
            and "request_kind" in observation_fields
            and action_properties.get("kind", {}).get("const")
            == "ScrephActionRequestAction"
            and observation_properties.get("kind", {}).get("const")
            == "ScrephActionRequestObservation"
        )
        result.update(
            {
                "runtime_source": str(getattr(probe.layout, "source", "") or "unknown"),
                "runtime_repo_root": str(probe.layout.repo_root),
                "vendored_repo_root": str(probe.layout.repo_root),
                "source_roots": [str(path) for path in probe.layout.source_roots],
                "runtime_source_present": bool(probe.layout.present),
                "vendored_sdk_present": bool(probe.layout.present),
                "missing_required_imports": list(probe.missing_required_imports),
                "missing_optional_imports": list(probe.missing_optional_imports),
                "import_error": str(probe.import_error or ""),
                "runtime_ready": bool(probe.runtime_ready),
                "reasons": list(probe.reasons),
                "project_context_ready": project_context_ready,
                "project_skill_names": list(context_diagnostics.skill_names),
                "builtin_subagent_names": list(
                    subagent_diagnostics.builtin_agent_names
                ),
                "feedback_tool_ready": feedback_tool_ready,
                "feedback_action_fields": list(action_fields),
                "feedback_observation_fields": list(observation_fields),
            }
        )
        ready = (
            bool(probe.runtime_ready)
            and not probe.missing_required_imports
            and not str(probe.import_error or "").strip()
            and project_context_ready
            and feedback_tool_ready
            and set(subagent_diagnostics.builtin_agent_names)
            == {"screph-code-explorer", "screph-test-runner"}
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0 if ready else 2
    except Exception as exc:
        smoke_logger.exception("Packaged Codegen OpenHands runtime smoke failed")
        result.update(
            {
                "vendored_sdk_present": False,
                "runtime_source_present": False,
                "runtime_source": "unknown",
                "missing_required_imports": [],
                "missing_optional_imports": [],
                "import_error": f"{type(exc).__name__}: {exc}",
                "runtime_ready": False,
                "reasons": ["probe_exception"],
                "error_type": type(exc).__name__,
                "error": str(exc),
                "traceback": traceback.format_exc(),
            }
        )
        print(json.dumps(result, ensure_ascii=False))
        return 1

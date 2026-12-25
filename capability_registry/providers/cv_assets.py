"""Explicit passive-I/O readiness for selected local CV model assets."""

from __future__ import annotations

import os
from pathlib import Path
import stat

from utils.app_paths import get_runtime_file

from capability_registry.contracts import (
    CapabilityBlocker,
    CapabilityDefinition,
    CapabilityEvidence,
    CapabilitySnapshot,
    CapabilityState,
    ProbeClass,
    ProbeRequest,
    utc_now_iso,
)


OMNIPARSER_CAPABILITY_ID = "cv.asset.omniparser"


class CVAssetsPassiveIOProvider:
    provider_id = "cv_assets"
    supported_probe_classes = frozenset({ProbeClass.PASSIVE_IO})

    def __init__(self) -> None:
        from vision.omniparser.models_registry import (
            get_model_info,
            get_recommended_models,
        )

        recommended = get_recommended_models()
        self._detect = get_model_info(recommended["icon_detect"])
        self._caption = get_model_info(recommended["icon_caption"])
        self._definition = CapabilityDefinition(
            capability_id=OMNIPARSER_CAPABILITY_ID,
            title="OmniParser model assets",
            description=(
                "Required local detection files and optional caption files."
            ),
            category="cv.asset",
            owner_id=self.provider_id,
            maturity="experimental",
            required_capability_ids=(
                "runtime.dependency.ml.runtime",
            ),
            repair_action_ids=(
                "select_model:omniparser",
            ),
            task_ids=("cv.map_ui_elements",),
        )

    def definitions(self):
        return (self._definition,)

    def probe(self, request: ProbeRequest):
        if request.is_cancelled():
            return ()
        root = get_runtime_file("ml_models", "omniparser")
        detect_ready, detect_present, detect_required = _model_state(
            root,
            self._detect,
        )
        caption_ready, caption_present, caption_required = _model_state(
            root,
            self._caption,
        )
        if detect_ready and caption_ready:
            state = CapabilityState.READY
            blockers = ()
            warnings = ()
        elif detect_ready:
            state = CapabilityState.DEGRADED
            blockers = ()
            warnings = ("omniparser_caption_model_missing",)
        else:
            state = CapabilityState.NEEDS_SETUP
            blockers = (
                CapabilityBlocker(
                    code="omniparser_detection_model_missing",
                    message="OmniParser detection model files are incomplete.",
                    source_id=self.provider_id,
                    repair_action_id="select_model:omniparser",
                    retryable=True,
                ),
            )
            warnings = (
                ("omniparser_caption_model_missing",)
                if not caption_ready
                else ()
            )
        return (
            CapabilitySnapshot(
                capability_id=OMNIPARSER_CAPABILITY_ID,
                provider_id=self.provider_id,
                state=state,
                checked_at=utc_now_iso(),
                blockers=blockers,
                warnings=warnings,
                evidence=(
                    CapabilityEvidence(
                        probe_id="omniparser_local_files",
                        facts={
                            "detect_required_files": detect_required,
                            "detect_present_files": detect_present,
                            "detect_ready": detect_ready,
                            "caption_required_files": caption_required,
                            "caption_present_files": caption_present,
                            "caption_ready": caption_ready,
                        },
                    ),
                ),
            ),
        )


def _model_state(root: Path, model) -> tuple[bool, int, int]:
    if model is None:
        return False, 0, 0
    required_files = tuple(model.required_local_files)
    folder = root / model.folder_name
    present = sum(
        1
        for relative in required_files
        if _is_plain_file(folder / relative, root=root)
    )
    return (
        bool(required_files) and present == len(required_files),
        present,
        len(required_files),
    )


def _is_plain_file(path: Path, *, root: Path) -> bool:
    absolute_root = Path(os.path.abspath(root))
    absolute_path = Path(os.path.abspath(path))
    if not absolute_root.exists():
        return False
    try:
        root_info = absolute_root.lstat()
    except OSError:
        return False
    if (
        not stat.S_ISDIR(root_info.st_mode)
        or stat.S_ISLNK(root_info.st_mode)
        or _is_reparse(root_info)
    ):
        return False
    try:
        relative = absolute_path.relative_to(absolute_root)
    except ValueError:
        return False
    current = absolute_root
    for part in relative.parts:
        current = current / part
        if not current.exists():
            return False
        try:
            info = current.lstat()
        except OSError:
            return False
        if stat.S_ISLNK(info.st_mode) or _is_reparse(info):
            return False
    try:
        info = absolute_path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode)


def _is_reparse(info: os.stat_result) -> bool:
    attributes = int(getattr(info, "st_file_attributes", 0) or 0)
    flag = int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0) or 0)
    return bool(flag and attributes & flag)


__all__ = [
    "CVAssetsPassiveIOProvider",
    "OMNIPARSER_CAPABILITY_ID",
]

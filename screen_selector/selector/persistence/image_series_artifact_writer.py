from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from screen_selector.selector.domain.models import ImageAnnotationEntry, ScreenElement
from screen_selector.cv.result_store.contracts import ArtifactEnvelope
from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.project_cv_store import (
    build_element_view_artifact_ref,
    build_project_artifact_rel_path,
    write_file_record_to_store,
)
from screen_selector.selector.persistence.write_report import WriteReport


class ImageSeriesArtifactWriter:
    """Writes non-CV image series entries into the project artifact package."""

    def __init__(
        self,
        *,
        artifact_dir_name: str,
        artifact_store: ArtifactStore,
        regions_dict: Dict[str, Any],
    ) -> None:
        self.artifact_dir_name = str(artifact_dir_name or "")
        self.artifact_store = artifact_store
        self.regions_dict = regions_dict

    def write_regular_entry(
        self,
        series_entry_obj: ImageAnnotationEntry,
        series_entry_data: Dict[str, Any],
        element_obj: ScreenElement,
        entry_index: int,
    ) -> Dict[str, Any]:
        write_report = WriteReport.create()
        original_image_path = str(getattr(series_entry_obj, "image_path", "") or "")
        source = Path(original_image_path) if original_image_path else None
        if source is not None and source.exists():
            try:
                artifact_ref = build_element_view_artifact_ref(
                    getattr(element_obj, "id", ""),
                    str(series_entry_data.get("annotation", "") or ""),
                    int(entry_index),
                    original_image_path,
                )
                from screen_selector.cv.image_artifacts.reader import is_image_view
                from screen_selector.cv.image_artifacts.writer import copy_image_artifact

                if is_image_view(source) or source.parent.name == "image_objects":
                    record = copy_image_artifact(source, self.artifact_store, producer="data_manager")
                else:
                    record = write_file_record_to_store(
                        self.artifact_store, artifact_ref, original_image_path, producer="data_manager",
                        metadata={"element_id": getattr(element_obj, "id", ""), "entry_index": int(entry_index)},
                    )
                written_ref = record.artifact_ref
                write_report.add_artifact(
                    "element_view",
                    record=record,
                    path=build_project_artifact_rel_path(
                        self.artifact_dir_name,
                        written_ref,
                    ),
                    role="image_series",
                )
                rel_path = build_project_artifact_rel_path(
                    self.artifact_dir_name,
                    written_ref,
                )
                asset_payload = ArtifactEnvelope.from_record(
                    record,
                    kind="element_view",
                    role="image_series",
                    path=rel_path,
                    metadata={
                        "element_id": str(getattr(element_obj, "id", "") or ""),
                        "annotation": str(
                            series_entry_data.get("annotation", "") or ""
                        ),
                        "entry_index": int(entry_index),
                    },
                ).to_dict()
                series_entry_data["image_path"] = rel_path
                series_entry_data["assets"] = [asset_payload]
                setattr(series_entry_obj, "artifact_ref", written_ref)
                try:
                    setattr(series_entry_obj, "assets", [asset_payload])
                except Exception as exc:
                    write_report.warn(
                        "image_series_assets_state_update_failed",
                        owner=(
                            f"gui_elements[{getattr(element_obj, 'id', '')}]"
                            f".image_series[{entry_index}]"
                        ),
                        error=str(exc),
                    )
            except Exception as exc:
                write_report.warn(
                    "image_series_artifact_write_failed",
                    source_path=original_image_path,
                    error=str(exc),
                )
                series_entry_data["image_path"] = original_image_path
        else:
            if original_image_path:
                write_report.warn(
                    "image_series_source_missing",
                    source_path=original_image_path,
                )
            series_entry_data["image_path"] = original_image_path

        rid = str(
            series_entry_data.get("region_id")
            or getattr(series_entry_obj, "region_id", "")
            or ""
        ).strip()
        if rid and rid not in self.regions_dict:
            self.regions_dict[rid] = {
                "image_path": series_entry_data.get("image_path", original_image_path),
                "annotation": series_entry_data.get("annotation", ""),
                "kind": "element_view",
            }
        report_payload = write_report.to_dict()
        series_entry_data["write_report"] = report_payload
        try:
            setattr(series_entry_obj, "write_report", dict(report_payload))
        except Exception as exc:
            write_report.warn(
                "image_series_write_report_state_update_failed",
                owner=(
                    f"gui_elements[{getattr(element_obj, 'id', '')}]"
                    f".image_series[{entry_index}]"
                ),
                error=str(exc),
            )
            series_entry_data["write_report"] = write_report.to_dict()
        series_entry_data.pop("cv_metadata", None)
        return series_entry_data

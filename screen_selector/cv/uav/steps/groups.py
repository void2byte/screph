from __future__ import annotations


UAV_STEP_GROUPS: dict[str, frozenset[str]] = {
    "preprocessing": frozenset(
        {
            "uav_roi_extract",
            "uav_normalize_image",
            "sample_video_frames",
            "stabilize_frames",
        }
    ),
    "quality_motion": frozenset(
        {
            "quality_check",
            "detect_outlier_frames",
            "compute_frame_similarity",
            "detect_changes",
            "filter_bad_frames",
            "select_keyframes",
        }
    ),
    "detection_tracking": frozenset(
        {
            "detect_objects",
            "segment_regions",
            "track_objects",
        }
    ),
    "markup": frozenset(
        {
            "map_to_markup",
        }
    ),
    "geospatial": frozenset(
        {
            "georeference_frame",
            "project_to_ground",
        }
    ),
    "terminal_exports": frozenset(
        {
            "export_geojson",
            "export_kml",
            "export_geotiff_raster",
            "export_cog_raster",
            "export_stac_static_catalog",
            "export_stac_label_catalog",
            "export_ml_aoi_catalog",
            "export_csv_tables",
            "export_coco_dataset",
            "export_motchallenge_tracks",
            "export_dota_obb",
            "export_visdrone_det",
            "export_visdrone_mot",
            "export_quality_report",
            "export_run_manifest",
            "export_terminal_report",
        }
    ),
    "result": frozenset({"emit_result"}),
}


UAV_TERMINAL_EXPORT_STEP_TYPES = UAV_STEP_GROUPS["terminal_exports"]
UAV_GEO_REQUIRED_STEP_TYPES = UAV_STEP_GROUPS["geospatial"].union(
    {
        "export_geojson",
        "export_kml",
        "export_geotiff_raster",
        "export_cog_raster",
        "export_stac_static_catalog",
        "export_stac_label_catalog",
        "export_ml_aoi_catalog",
    }
)
UAV_TRACKING_REQUIRED_STEP_TYPES = frozenset(
    {"track_objects", "export_motchallenge_tracks", "export_visdrone_mot"}
)


__all__ = [
    "UAV_GEO_REQUIRED_STEP_TYPES",
    "UAV_STEP_GROUPS",
    "UAV_TERMINAL_EXPORT_STEP_TYPES",
    "UAV_TRACKING_REQUIRED_STEP_TYPES",
]

from __future__ import annotations

import base64
import csv
from datetime import datetime, timezone
import io
import json
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import numpy as np

from .step_helpers import (
    frame_index_ref as _frame_index_ref,
    quality_rows as _quality_rows,
)

_VISDRONE_CATEGORY_IDS = {
    "ignored": 0,
    "pedestrian": 1,
    "person": 1,
    "people": 2,
    "bicycle": 3,
    "bike": 3,
    "car": 4,
    "vehicle": 4,
    "van": 5,
    "truck": 6,
    "tricycle": 7,
    "awning-tricycle": 8,
    "awning_tricycle": 8,
    "bus": 9,
    "motor": 10,
    "motorcycle": 10,
    "moto": 10,
    "others": 11,
    "other": 11,
    "object": 11,
}


def _mot_float(value: Any, *, default: float = 0.0) -> float:
    if value in (None, ""):
        return float(default)
    return float(value)


def _mot_track_id(track: dict[str, Any], fallback: int) -> int:
    text = str(track.get("track_id") or "")
    digits = "".join(char for char in text if char.isdigit())
    if digits:
        return int(digits)
    return fallback


def _mot_frame_number(uav: dict[str, Any]) -> int:
    frame = dict(uav.get("frame", {}) or {})
    value = frame.get("frame_index")
    if value not in (None, ""):
        try:
            return int(value) + 1
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"frame_index must be numeric for MOTChallenge export: {exc}"
            ) from exc
    if _frame_index_ref(uav):
        return 1
    raise ValueError(
        "frame_index or frame_index_ref is required for MOTChallenge export."
    )


def _visdrone_category_id(label: Any) -> int:
    normalized = str(label or "object").strip().lower().replace(" ", "_")
    return _VISDRONE_CATEGORY_IDS.get(normalized, 11)


def _visdrone_mot_content(
    uav: dict[str, Any],
    *,
    tracks: list[dict[str, Any]],
    detections: list[dict[str, Any]],
) -> tuple[str, int]:
    detection_by_id = {
        str(item.get("detection_id") or ""): item
        for item in detections
        if str(item.get("detection_id") or "")
    }
    frame_number = _mot_frame_number(uav)
    rows: list[list[Any]] = []
    for index, track in enumerate(tracks, start=1):
        detection_refs = track.get("detection_refs")
        if not isinstance(detection_refs, (list, tuple)) or not detection_refs:
            raise ValueError("track row is missing detection_refs.")
        detection = detection_by_id.get(str(detection_refs[0] or ""))
        if detection is None:
            raise ValueError(
                f"track references unknown detection {detection_refs[0]!r}."
            )
        bbox = dict(detection.get("bbox", {}) or {})
        rows.append(
            [
                frame_number,
                _mot_track_id(track, index),
                _mot_float(bbox.get("x")),
                _mot_float(bbox.get("y")),
                _mot_float(bbox.get("width")),
                _mot_float(bbox.get("height")),
                _mot_float(detection.get("confidence"), default=1.0),
                _visdrone_category_id(detection.get("class_label")),
                -1,
                -1,
            ]
        )
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerows(rows)
    return buffer.getvalue(), len(rows)


def _geojson_feature(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "Feature",
        "id": str(item.get("observation_id") or ""),
        "geometry": dict(item.get("geometry", {}) or {}),
        "properties": {
            **dict(item.get("properties", {}) or {}),
            "observation_id": str(item.get("observation_id") or ""),
            "detection_id": str(item.get("detection_id") or ""),
            "frame_id": str(item.get("frame_id") or ""),
            "timestamp_ms": item.get("timestamp_ms"),
        },
    }


def _geotiff_raster_content(
    *,
    segments: list[dict[str, Any]],
    transform: dict[str, Any],
    shape: Any,
) -> tuple[str, dict[str, Any]]:
    try:
        from PIL import Image, ImageDraw, TiffImagePlugin
    except Exception as exc:  # pragma: no cover - Pillow is a base dependency.
        raise ValueError(
            f"Pillow is required for GeoTIFF raster export: {exc}"
        ) from exc
    try:
        height = int(shape[0])
        width = int(shape[1])
    except (TypeError, ValueError, IndexError) as exc:
        raise ValueError("frame shape must contain height and width.") from exc
    if width <= 0 or height <= 0:
        raise ValueError("frame shape must be positive.")
    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    for segment in segments:
        polygon = segment.get("polygon")
        if not isinstance(polygon, (list, tuple)) or len(polygon) < 3:
            raise ValueError("segment polygon must contain at least three points.")
        points: list[tuple[float, float]] = []
        for point in polygon:
            if not isinstance(point, (list, tuple)) or len(point) < 2:
                raise ValueError("segment polygon point must contain x and y.")
            points.append((float(point[0]), float(point[1])))
        draw.polygon(points, fill=255)
    lon_origin, lat_origin, lon_per_px, lat_per_px = _geotiff_transform_values(
        transform
    )
    tags = TiffImagePlugin.ImageFileDirectory_v2()
    tags[33550] = (abs(lon_per_px), abs(lat_per_px), 0.0)
    tags[33922] = (0.0, 0.0, 0.0, lon_origin, lat_origin, 0.0)
    tags[34735] = (1, 1, 0, 3, 1024, 0, 1, 2, 1025, 0, 1, 1, 4326, 0, 1, 4326)
    tags[34737] = "WGS 84|"
    buffer = io.BytesIO()
    mask.save(buffer, format="TIFF", tiffinfo=tags, compression="tiff_deflate")
    raster_summary = {
        "width": width,
        "height": height,
        "segment_count": len(segments),
        "crs": "EPSG:4326",
        "pixel_scale": [abs(lon_per_px), abs(lat_per_px), 0.0],
        "tiepoint": [0.0, 0.0, 0.0, lon_origin, lat_origin, 0.0],
    }
    return base64.b64encode(buffer.getvalue()).decode("ascii"), raster_summary


def _geotiff_transform_values(
    transform: dict[str, Any],
) -> tuple[float, float, float, float]:
    if isinstance(transform.get("affine"), (list, tuple)):
        values = [float(item) for item in transform["affine"]]
        if len(values) != 6:
            raise ValueError("affine transform must contain 6 values.")
        lon_per_px = values[0]
        lat_per_px = values[4]
        lon_origin = values[2]
        lat_origin = values[5]
    else:
        lon_origin = float(transform.get("origin_lon"))
        lat_origin = float(transform.get("origin_lat"))
        lon_per_px = float(transform.get("lon_per_px"))
        lat_per_px = float(transform.get("lat_per_px"))
    if not all(
        np.isfinite(value) for value in (lon_origin, lat_origin, lon_per_px, lat_per_px)
    ):
        raise ValueError("geo transform values must be finite.")
    if lon_per_px == 0.0 or lat_per_px == 0.0:
        raise ValueError("geo transform pixel scale must be non-zero.")
    return lon_origin, lat_origin, lon_per_px, lat_per_px


def _stac_static_catalog_payload(
    uav: dict[str, Any],
    *,
    observations: list[dict[str, Any]],
    catalog_id: str,
    review_required: bool,
) -> dict[str, Any]:
    items = [
        _stac_item(uav, item, index=index)
        for index, item in enumerate(observations, start=1)
    ]
    bbox = _stac_bbox(items)
    collection_id = f"{catalog_id}-collection"
    collection = {
        "type": "Collection",
        "stac_version": "1.0.0",
        "id": collection_id,
        "description": "Screph UAV derived geospatial observations.",
        "license": "proprietary",
        "extent": {
            "spatial": {"bbox": [bbox]},
            "temporal": {"interval": [[_stac_datetime(uav, observations[0]), None]]},
        },
        "links": [
            {"rel": "root", "href": "catalog.json", "type": "application/json"},
            {
                "rel": "self",
                "href": f"{collection_id}/collection.json",
                "type": "application/json",
            },
        ],
    }
    for item in items:
        item["collection"] = collection_id
        item["links"].append(
            {
                "rel": "collection",
                "href": f"{collection_id}/collection.json",
                "type": "application/json",
            }
        )
    return {
        "schema_version": "uav-stac-static-catalog-export.v1",
        "cv_mode": "uav",
        "dataset_format": "stac_static_catalog",
        "stac_version": "1.0.0",
        "training_performed_by_screph": False,
        "mission_id": str(uav.get("mission_id") or ""),
        "plan_id": str(uav.get("plan_id") or ""),
        "run_id": str(uav.get("run_id") or ""),
        "action_id": str(uav.get("action_id") or ""),
        "review_required": review_required,
        "catalog": {
            "type": "Catalog",
            "stac_version": "1.0.0",
            "id": catalog_id,
            "description": "Screph UAV static STAC catalog.",
            "links": [
                {"rel": "self", "href": "catalog.json", "type": "application/json"},
                {
                    "rel": "child",
                    "href": f"{collection_id}/collection.json",
                    "type": "application/json",
                    "title": collection_id,
                },
            ],
        },
        "collection": collection,
        "items": items,
        "screph": {
            "summary": _uav_summary(uav),
            "geo_observation_count": len(observations),
        },
    }


def _stac_label_catalog_payload(
    uav: dict[str, Any],
    *,
    observations: list[dict[str, Any]],
    detections: list[dict[str, Any]],
    catalog_id: str,
    label_trust: str,
    review_required: bool,
) -> dict[str, Any]:
    base = _stac_static_catalog_payload(
        uav,
        observations=observations,
        catalog_id=catalog_id,
        review_required=review_required,
    )
    coco_payload = _coco_dataset_payload(
        uav,
        detections=detections,
        label_trust=label_trust,
        review_required=review_required,
    )
    dota_content, dota_rows = _dota_obb_content(detections)
    detection_by_id = {
        str(item.get("detection_id") or ""): item
        for item in detections
        if str(item.get("detection_id") or "")
    }
    coco_asset = {
        "href": "labels/coco.json",
        "type": "application/json",
        "roles": ["labels", "annotations", "training-data"],
        "title": "COCO image-space labels",
        "screph:dataset_format": "coco",
        "screph:annotation_count": len(coco_payload["annotations"]),
        "screph:label_trust": label_trust,
    }
    dota_asset = {
        "href": "labels/dota_obb.txt",
        "type": "text/plain",
        "roles": ["labels", "annotations", "training-data"],
        "title": "DOTA OBB image-space labels",
        "screph:dataset_format": "dota_obb",
        "screph:row_count": dota_rows,
        "screph:label_trust": label_trust,
    }
    for item in base["items"]:
        detection_id = str(item.get("properties", {}).get("screph:detection_id") or "")
        if detection_id and detection_id not in detection_by_id:
            raise ValueError(
                f"STAC label item references unknown detection {detection_id!r}."
            )
        item["assets"] = {
            "labels_coco": dict(coco_asset),
            "labels_dota_obb": dict(dota_asset),
        }
        item["properties"]["screph:label_trust"] = label_trust
    base["schema_version"] = "uav-stac-label-catalog-export.v1"
    base["dataset_format"] = "stac_label_catalog"
    base["catalog"]["description"] = "Screph UAV static STAC label catalog."
    base["collection"][
        "description"
    ] = "Screph UAV geospatial observations with label assets."
    base["label_assets"] = {
        "coco": coco_payload,
        "dota_obb": {
            "schema_version": "uav-dota-obb-export.v1",
            "dataset_format": "dota_obb",
            "label_trust": label_trust,
            "review_required": review_required,
            "training_performed_by_screph": False,
            "content": dota_content,
            "row_count": dota_rows,
        },
    }
    base["screph"]["detection_count"] = len(detections)
    base["screph"]["label_asset_count"] = len(base["items"]) * 2
    return base


def _ml_aoi_catalog_payload(
    uav: dict[str, Any],
    *,
    observations: list[dict[str, Any]],
    detections: list[dict[str, Any]],
    catalog_id: str,
    split_ratios: dict[str, float],
    review_required: bool,
) -> dict[str, Any]:
    detection_by_id = {
        str(item.get("detection_id") or ""): item
        for item in detections
        if str(item.get("detection_id") or "")
    }
    aois: list[dict[str, Any]] = []
    for index, observation in enumerate(observations, start=1):
        detection_id = str(observation.get("detection_id") or "")
        detection = detection_by_id.get(detection_id)
        if detection is None:
            raise ValueError(
                f"AOI observation references unknown detection {detection_id!r}."
            )
        geometry = dict(observation.get("geometry", {}) or {})
        coordinates = geometry.get("coordinates")
        if not isinstance(coordinates, (list, tuple)) or len(coordinates) < 2:
            raise ValueError("AOI catalog requires WGS84 Point coordinates.")
        bbox = dict(detection.get("bbox", {}) or {})
        width = _mot_float(bbox.get("width"))
        height = _mot_float(bbox.get("height"))
        if width <= 0.0 or height <= 0.0:
            raise ValueError(
                "AOI catalog requires positive detection bbox width and height."
            )
        aoi_id = str(observation.get("observation_id") or f"aoi_{index:06d}")
        split = _ml_aoi_split(index - 1, split_ratios)
        aois.append(
            {
                "aoi_id": aoi_id,
                "split": split,
                "detection_id": detection_id,
                "frame_id": str(
                    observation.get("frame_id") or detection.get("frame_id") or ""
                ),
                "class_label": str(detection.get("class_label") or "object"),
                "confidence": detection.get("confidence"),
                "geometry": {
                    "type": "Point",
                    "coordinates": [float(coordinates[0]), float(coordinates[1])],
                },
                "image_bbox": {
                    "x": _mot_float(bbox.get("x")),
                    "y": _mot_float(bbox.get("y")),
                    "width": width,
                    "height": height,
                },
                "source": {
                    "source_ref": str(
                        dict(uav.get("frame", {}) or {}).get("source_ref") or ""
                    ),
                    "frame_index": dict(uav.get("frame", {}) or {}).get("frame_index"),
                    "timestamp_ms": observation.get("timestamp_ms"),
                },
            }
        )
    split_counts = {
        split: sum(1 for item in aois if item["split"] == split)
        for split in ("train", "validate", "test")
    }
    return {
        "schema_version": "uav-ml-aoi-catalog-export.v1",
        "cv_mode": "uav",
        "dataset_format": "ml_aoi_catalog",
        "training_performed_by_screph": False,
        "catalog_id": catalog_id,
        "mission_id": str(uav.get("mission_id") or ""),
        "plan_id": str(uav.get("plan_id") or ""),
        "run_id": str(uav.get("run_id") or ""),
        "action_id": str(uav.get("action_id") or ""),
        "review_required": review_required,
        "split_ratios": dict(split_ratios),
        "summary": {
            "aoi_count": len(aois),
            "class_counts": _class_counts(aois),
            "split_counts": split_counts,
        },
        "aois": aois,
        "screph": {
            "summary": _uav_summary(uav),
            "external_ml_lifecycle": True,
        },
    }


def _ml_aoi_split_ratios(params: dict[str, Any]) -> dict[str, float]:
    train = _ratio_param(params.get("train_ratio", 0.7), "train_ratio")
    validate = _ratio_param(params.get("validate_ratio", 0.2), "validate_ratio")
    if train + validate > 1.0:
        raise ValueError("train_ratio + validate_ratio must be <= 1.0.")
    return {"train": train, "validate": validate, "test": 1.0 - train - validate}


def _ratio_param(value: Any, name: str) -> float:
    try:
        ratio = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be numeric.") from exc
    if not np.isfinite(ratio) or ratio < 0.0 or ratio > 1.0:
        raise ValueError(f"{name} must be between 0.0 and 1.0.")
    return ratio


def _ml_aoi_split(index: int, ratios: dict[str, float]) -> str:
    bucket = (index % 100) / 100.0
    if bucket < ratios["train"]:
        return "train"
    if bucket < ratios["train"] + ratios["validate"]:
        return "validate"
    return "test"


def _class_counts(aois: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in aois:
        label = str(item.get("class_label") or "object")
        counts[label] = counts.get(label, 0) + 1
    return counts


def _stac_item(
    uav: dict[str, Any], observation: dict[str, Any], *, index: int
) -> dict[str, Any]:
    geometry = dict(observation.get("geometry", {}) or {})
    coordinates = geometry.get("coordinates")
    if not isinstance(coordinates, (list, tuple)) or len(coordinates) < 2:
        raise ValueError("STAC item requires WGS84 Point coordinates.")
    lon = float(coordinates[0])
    lat = float(coordinates[1])
    item_id = str(observation.get("observation_id") or f"geo_obs_{index:06d}")
    properties = {
        **dict(observation.get("properties", {}) or {}),
        "datetime": _stac_datetime(uav, observation),
        "screph:observation_id": item_id,
        "screph:detection_id": str(observation.get("detection_id") or ""),
        "screph:frame_id": str(observation.get("frame_id") or ""),
        "screph:timestamp_ms": observation.get("timestamp_ms"),
    }
    return {
        "type": "Feature",
        "stac_version": "1.0.0",
        "id": item_id,
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "bbox": [lon, lat, lon, lat],
        "properties": properties,
        "assets": {},
        "links": [
            {"rel": "root", "href": "../catalog.json", "type": "application/json"}
        ],
    }


def _stac_bbox(items: list[dict[str, Any]]) -> list[float]:
    if not items:
        raise ValueError("STAC catalog requires at least one item.")
    boxes = [list(item.get("bbox") or []) for item in items]
    if any(len(box) < 4 for box in boxes):
        raise ValueError("STAC item bbox must contain lon/lat bounds.")
    return [
        min(float(box[0]) for box in boxes),
        min(float(box[1]) for box in boxes),
        max(float(box[2]) for box in boxes),
        max(float(box[3]) for box in boxes),
    ]


def _stac_datetime(uav: dict[str, Any], observation: dict[str, Any]) -> str:
    timestamp = observation.get("timestamp_ms")
    if timestamp in (None, ""):
        timestamp = dict(uav.get("frame", {}) or {}).get("timestamp_ms")
    try:
        if timestamp not in (None, ""):
            seconds = float(timestamp) / 1000.0
            if np.isfinite(seconds) and seconds >= 0:
                return (
                    datetime.fromtimestamp(seconds, tz=timezone.utc)
                    .isoformat()
                    .replace("+00:00", "Z")
                )
    except (TypeError, ValueError, OSError, OverflowError):
        pass
    return "1970-01-01T00:00:00Z"


def _kml_content(observations: list[dict[str, Any]], *, document_name: str) -> str:
    placemarks: list[str] = []
    for item in observations:
        geometry = dict(item.get("geometry", {}) or {})
        coordinates = geometry.get("coordinates")
        if not isinstance(coordinates, (list, tuple)) or len(coordinates) < 2:
            raise ValueError("UAV KML export requires Point geometry coordinates.")
        lon = float(coordinates[0])
        lat = float(coordinates[1])
        name = str(
            item.get("observation_id") or item.get("detection_id") or "observation"
        )
        properties = {
            **dict(item.get("properties", {}) or {}),
            "observation_id": str(item.get("observation_id") or ""),
            "detection_id": str(item.get("detection_id") or ""),
            "frame_id": str(item.get("frame_id") or ""),
            "timestamp_ms": item.get("timestamp_ms"),
        }
        extended = "".join(
            '<Data name="{key}"><value>{value}</value></Data>'.format(
                key=xml_escape(str(key)),
                value=xml_escape(_csv_value(value)),
            )
            for key, value in sorted(properties.items())
        )
        placemarks.append(
            "<Placemark><name>{name}</name><ExtendedData>{extended}</ExtendedData>"
            "<Point><coordinates>{lon},{lat},0</coordinates></Point></Placemark>".format(
                name=xml_escape(name),
                extended=extended,
                lon=lon,
                lat=lat,
            )
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
        f"<name>{xml_escape(document_name)}</name>"
        + "".join(placemarks)
        + "</Document></kml>\n"
    )


def _detection_rows(uav: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in list(uav.get("detections") or []):
        if not isinstance(item, dict):
            continue
        bbox = dict(item.get("bbox", {}) or {})
        centroid = dict(item.get("centroid", {}) or {})
        rows.append(
            {
                "detection_id": item.get("detection_id"),
                "frame_id": item.get("frame_id"),
                "timestamp_ms": item.get("timestamp_ms"),
                "class_label": item.get("class_label"),
                "confidence": item.get("confidence"),
                "bbox_x": bbox.get("x"),
                "bbox_y": bbox.get("y"),
                "bbox_width": bbox.get("width"),
                "bbox_height": bbox.get("height"),
                "centroid_x": centroid.get("x"),
                "centroid_y": centroid.get("y"),
                "area_px2": item.get("area_px2"),
            }
        )
    return rows


def _track_rows(uav: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in list(uav.get("tracks") or []):
        if not isinstance(item, dict):
            continue
        rows.append(
            {
                "track_id": item.get("track_id"),
                "frame_id": item.get("frame_id"),
                "timestamp_ms": item.get("timestamp_ms"),
                "detection_refs": item.get("detection_refs"),
                "class_label": item.get("class_label"),
                "provenance": item.get("provenance"),
            }
        )
    return rows


def _geo_observation_rows(uav: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in list(uav.get("geo_observations") or []):
        if not isinstance(item, dict):
            continue
        geometry = dict(item.get("geometry", {}) or {})
        coordinates = geometry.get("coordinates")
        lon = (
            coordinates[0]
            if isinstance(coordinates, (list, tuple)) and coordinates
            else None
        )
        lat = (
            coordinates[1]
            if isinstance(coordinates, (list, tuple)) and len(coordinates) > 1
            else None
        )
        properties = dict(item.get("properties", {}) or {})
        rows.append(
            {
                "observation_id": item.get("observation_id"),
                "detection_id": item.get("detection_id"),
                "frame_id": item.get("frame_id"),
                "timestamp_ms": item.get("timestamp_ms"),
                "geometry_type": geometry.get("type"),
                "lon": lon,
                "lat": lat,
                "class_label": properties.get("class_label"),
                "confidence": properties.get("confidence"),
                "provenance": item.get("provenance"),
            }
        )
    return rows


def _csv_content(rows: list[dict[str, Any]]) -> str:
    columns = tuple(dict.fromkeys(key for row in rows for key in row.keys()))
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: _csv_value(row.get(key)) for key in columns})
    return buffer.getvalue()


def _csv_value(value: Any) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
    return str(value)


def _uav_summary(uav: dict[str, Any]) -> dict[str, int]:
    return {
        "detections": len(
            [item for item in uav.get("detections", []) if isinstance(item, dict)]
        ),
        "tracks": len(
            [item for item in uav.get("tracks", []) if isinstance(item, dict)]
        ),
        "geo_observations": len(
            [item for item in uav.get("geo_observations", []) if isinstance(item, dict)]
        ),
        "quality_rows": len(
            [item for item in uav.get("quality", []) if isinstance(item, dict)]
        ),
        "artifacts": len(dict(uav.get("artifacts", {}) or {})),
    }


def _json_artifact(
    *,
    role: str,
    content: dict[str, Any],
    review_required: bool,
) -> dict[str, Any]:
    return {
        "artifact_role": role,
        "format": "json",
        "media_type": "application/json",
        "content": json.dumps(content, ensure_ascii=False, indent=2, allow_nan=False),
        "review_required": review_required,
    }


def _with_artifact(
    uav: dict[str, Any],
    artifact_key: str,
    artifact: dict[str, Any],
) -> dict[str, Any]:
    artifacts = dict(uav.get("artifacts", {}) or {})
    artifacts[artifact_key] = dict(artifact)
    out = dict(uav)
    out["artifacts"] = artifacts
    return out


def _artifact_key(params: dict[str, Any], name: str, default: str) -> str:
    return _safe_artifact_key(str(params.get(name, default) or default))


def _safe_artifact_key(value: str) -> str:
    cleaned = "".join(
        char if char.isalnum() or char in {"-", "_"} else "_" for char in value
    )
    return cleaned.strip("_") or "artifact"


def _quality_report_payload(
    uav: dict[str, Any],
    *,
    quality_rows: list[dict[str, Any]],
    review_required: bool,
) -> dict[str, Any]:
    passed = sum(1 for row in quality_rows if bool(row.get("passed")))
    failed = len(quality_rows) - passed
    frame = dict(uav.get("frame", {}) or {})
    return {
        "schema_version": "uav-quality-report.v1",
        "cv_mode": "uav",
        "mission_id": str(uav.get("mission_id") or ""),
        "plan_id": str(uav.get("plan_id") or ""),
        "run_id": str(uav.get("run_id") or ""),
        "action_id": str(uav.get("action_id") or ""),
        "source": {
            "source_ref": str(frame.get("source_ref") or ""),
            "frame_id": str(frame.get("frame_id") or ""),
            "frame_index": frame.get("frame_index"),
            "timestamp_ms": frame.get("timestamp_ms"),
            "content_hash": str(frame.get("content_hash") or ""),
        },
        "summary": {
            "rows": len(quality_rows),
            "passed": passed,
            "failed": failed,
            "usable": failed == 0,
            "outliers": len(
                [
                    item
                    for item in uav.get("quality_outliers", [])
                    if isinstance(item, dict)
                ]
            ),
            "frame_filters": len(
                [
                    item
                    for item in uav.get("frame_filters", [])
                    if isinstance(item, dict)
                ]
            ),
            "keyframes": len(
                [item for item in uav.get("keyframes", []) if isinstance(item, dict)]
            ),
        },
        "quality_rows": quality_rows,
        "quality_outliers": [
            dict(item)
            for item in list(uav.get("quality_outliers") or [])
            if isinstance(item, dict)
        ],
        "frame_filters": [
            dict(item)
            for item in list(uav.get("frame_filters") or [])
            if isinstance(item, dict)
        ],
        "keyframes": [
            dict(item)
            for item in list(uav.get("keyframes") or [])
            if isinstance(item, dict)
        ],
        "review_required": review_required,
        "terminal_side_effect": "export_quality_report",
    }


def _label_trust(value: Any) -> str | None:
    trust = str(value or "").strip().lower()
    if trust in {"unreviewed", "reviewed"}:
        return trust
    return None


def _coco_dataset_payload(
    uav: dict[str, Any],
    *,
    detections: list[dict[str, Any]],
    label_trust: str,
    review_required: bool,
) -> dict[str, Any]:
    frame = dict(uav.get("frame", {}) or {})
    source_bundle = dict(uav.get("source_bundle", {}) or {})
    image_id = _coco_image_id(frame)
    categories = _coco_categories(detections)
    category_ids = {item["name"]: item["id"] for item in categories}
    annotations: list[dict[str, Any]] = []
    for index, detection in enumerate(detections, start=1):
        bbox = dict(detection.get("bbox", {}) or {})
        class_label = str(detection.get("class_label") or "object")
        annotations.append(
            {
                "id": index,
                "image_id": image_id,
                "category_id": category_ids.get(class_label, 1),
                "bbox": [
                    float(bbox.get("x", 0.0) or 0.0),
                    float(bbox.get("y", 0.0) or 0.0),
                    float(bbox.get("width", 0.0) or 0.0),
                    float(bbox.get("height", 0.0) or 0.0),
                ],
                "area": float(detection.get("area_px2") or 0.0),
                "iscrowd": 0,
                "score": detection.get("confidence"),
                "screph_detection_id": str(detection.get("detection_id") or ""),
                "screph_frame_id": str(
                    detection.get("frame_id") or frame.get("frame_id") or ""
                ),
            }
        )
    height, width = _frame_shape(frame)
    return {
        "schema_version": "uav-coco-dataset-export.v1",
        "cv_mode": "uav",
        "dataset_format": "coco",
        "label_trust": label_trust,
        "review_required": review_required,
        "training_performed_by_screph": False,
        "mission_id": str(uav.get("mission_id") or ""),
        "plan_id": str(uav.get("plan_id") or ""),
        "run_id": str(uav.get("run_id") or ""),
        "action_id": str(uav.get("action_id") or ""),
        "source": {
            "source_id": str(source_bundle.get("source_id") or ""),
            "source_kind": str(source_bundle.get("source_kind") or ""),
            "source_ref": str(frame.get("source_ref") or ""),
            "frame_id": str(frame.get("frame_id") or ""),
            "frame_index": frame.get("frame_index"),
            "frame_index_ref": _frame_index_ref(uav),
            "media_ref": str(frame.get("media_ref") or ""),
            "content_hash": str(frame.get("content_hash") or ""),
        },
        "images": [
            {
                "id": image_id,
                "file_name": str(
                    frame.get("media_ref")
                    or frame.get("source_ref")
                    or frame.get("frame_id")
                    or "frame"
                ),
                "width": width,
                "height": height,
                "screph_frame_id": str(frame.get("frame_id") or ""),
                "screph_source_ref": str(frame.get("source_ref") or ""),
                "timestamp_ms": frame.get("timestamp_ms"),
            }
        ],
        "annotations": annotations,
        "categories": categories,
        "screph": {
            "summary": _uav_summary(uav),
            "geo_observations": _geo_observation_rows(uav),
            "quality": _quality_rows(uav),
        },
    }


def _coco_image_id(frame: dict[str, Any]) -> int:
    value = frame.get("frame_index")
    try:
        if value is not None:
            return int(value) + 1
    except (TypeError, ValueError):
        pass
    return 1


def _coco_categories(detections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    labels = sorted(
        {
            str(item.get("class_label") or "object")
            for item in detections
            if isinstance(item, dict)
        }
    )
    if not labels:
        labels = ["object"]
    return [
        {"id": index, "name": label, "supercategory": "uav"}
        for index, label in enumerate(labels, start=1)
    ]


def _frame_shape(frame: dict[str, Any]) -> tuple[int | None, int | None]:
    shape = frame.get("shape")
    if isinstance(shape, (list, tuple)) and len(shape) >= 2:
        try:
            return int(shape[0]), int(shape[1])
        except (TypeError, ValueError):
            return None, None
    return None, None


def _motchallenge_content(
    uav: dict[str, Any],
    *,
    tracks: list[dict[str, Any]],
    detections: list[dict[str, Any]],
) -> tuple[str, int]:
    detection_by_id = {
        str(item.get("detection_id") or ""): item
        for item in detections
        if str(item.get("detection_id") or "")
    }
    frame_number = _mot_frame_number(uav)
    rows: list[list[Any]] = []
    for index, track in enumerate(tracks, start=1):
        detection_refs = track.get("detection_refs")
        if not isinstance(detection_refs, (list, tuple)) or not detection_refs:
            raise ValueError("track row is missing detection_refs.")
        detection = detection_by_id.get(str(detection_refs[0] or ""))
        if detection is None:
            raise ValueError(
                f"track references unknown detection {detection_refs[0]!r}."
            )
        bbox = dict(detection.get("bbox", {}) or {})
        rows.append(
            [
                frame_number,
                _mot_track_id(track, index),
                _mot_float(bbox.get("x")),
                _mot_float(bbox.get("y")),
                _mot_float(bbox.get("width")),
                _mot_float(bbox.get("height")),
                _mot_float(detection.get("confidence"), default=1.0),
                -1,
                -1,
                -1,
            ]
        )
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerows(rows)
    return buffer.getvalue(), len(rows)


def _dota_label(label: Any) -> str:
    cleaned = str(label or "object").strip().replace(" ", "_")
    return cleaned or "object"


def _dota_polygon_from_bbox(bbox: dict[str, Any]) -> list[float]:
    x = _mot_float(bbox.get("x"))
    y = _mot_float(bbox.get("y"))
    width = _mot_float(bbox.get("width"))
    height = _mot_float(bbox.get("height"))
    if width <= 0.0 or height <= 0.0:
        raise ValueError("DOTA OBB export requires positive bbox width and height.")
    return [
        x,
        y,
        x + width,
        y,
        x + width,
        y + height,
        x,
        y + height,
    ]


def _dota_obb_content(detections: list[dict[str, Any]]) -> tuple[str, int]:
    rows: list[list[Any]] = []
    for detection in detections:
        bbox = dict(detection.get("bbox", {}) or {})
        polygon = _dota_polygon_from_bbox(bbox)
        label = _dota_label(detection.get("class_label"))
        rows.append([*polygon, label, 0])
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=" ", lineterminator="\n")
    writer.writerows(rows)
    return buffer.getvalue(), len(rows)


def _visdrone_det_content(detections: list[dict[str, Any]]) -> tuple[str, int]:
    rows: list[list[Any]] = []
    for detection in detections:
        bbox = dict(detection.get("bbox", {}) or {})
        rows.append(
            [
                _mot_float(bbox.get("x")),
                _mot_float(bbox.get("y")),
                _mot_float(bbox.get("width")),
                _mot_float(bbox.get("height")),
                _mot_float(detection.get("confidence"), default=1.0),
                _visdrone_category_id(detection.get("class_label")),
                -1,
                -1,
            ]
        )
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerows(rows)
    return buffer.getvalue(), len(rows)

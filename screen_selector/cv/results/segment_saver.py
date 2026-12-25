from pathlib import Path
from dataclasses import replace
from uuid import uuid4
from screen_selector.cv.image_artifacts.writer import ImageArtifactWriter
from typing import Any, Dict, Optional

from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QImage, QColor, QPainter, QPainterPath
from PySide6.QtWidgets import QWidget
import cv2
from datetime import datetime
from screen_selector.selector.persistence.write_report import WriteReport
from screen_selector.cv.result_store.package_writer import (
    CvResultPackageWriter,
    image_size_px,
    write_png_output,
)
from screen_selector.cv.panel.constants import (
    get_current_algo_mode_key,
    get_current_segment_mode_key,
)
from screen_selector.cv.results.run_snapshot_builder import build_config_snapshot
from screen_selector.selector.persistence.artifact_refs import (
    build_run_artifact_layout,
    sanitize_artifact_part,
)
from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.project_cv_store import qimage_to_png_bytes
from screen_selector.cv.result_store.contracts import (
    ArtifactEnvelope,
    ExtraOutputRecord,
    cv_image_coordinate_contract,
)
from screen_selector.cv.utils.source_image_guard import real_source_pixmap
from .segment_receipt import SegmentTarget, SegmentSaveReceipt
from .segment_attachment import capture_segment_target, make_segment_receipt, retry_segment_attachment
from .cv_saver import (
    _build_pipeline_applied_config,
    _build_pipeline_structured_context,
    _build_result_payloads,
    _get_algo_params,
    _with_result_json_contract,
)


def _safe_segment_part(value: str, fallback: str) -> str:
    return sanitize_artifact_part(str(value or "").strip(), fallback=fallback)


def _build_segment_metrics(
    *,
    segment_mode_key: str,
    segment_index: Optional[int] = None,
    bbox: Optional[tuple[int, int, int, int]] = None,
    contour_count: Optional[int] = None,
    image: Optional[QImage] = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "segment_mode_key": str(segment_mode_key or ""),
    }
    if segment_index is not None:
        payload["segment_idx"] = int(segment_index)
    if bbox is not None:
        payload["bbox"] = [int(v) for v in bbox]
        payload["bbox_coordinate_contract"] = cv_image_coordinate_contract(
            source_kind="canvas",
        )
        if len(bbox) >= 4:
            payload["width"] = int(bbox[2])
            payload["height"] = int(bbox[3])
    if contour_count is not None:
        payload["contours_count"] = int(contour_count)
    if image is not None and not image.isNull():
        payload["saved_image_size"] = [int(image.width()), int(image.height())]
    return payload


def _persist_segment_bundle_for_panel(
    panel: QWidget,
    *,
    image: QImage,
    target: SegmentTarget,
    annotation_text: str,
    series_kind: str,
    primary_output_kind: str,
    source_image: Optional[QImage] = None,
    metrics: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    if image is None or image.isNull():
        return None

    try:
        current_mode = get_current_algo_mode_key(panel)
    except Exception:
        current_mode = ""

    try:
        live_metrics = dict(getattr(panel, "last_metrics", {}) or {})
    except Exception:
        live_metrics = {}

    try:
        if current_mode == "Pipeline":
            applied_config = _build_pipeline_applied_config(panel, live_metrics)
        else:
            applied_config = _get_algo_params(panel, current_mode)
    except Exception:
        applied_config = {}

    runtime_name = ""
    if isinstance(applied_config, dict):
        runtime_name = str(applied_config.get("runtime") or "").strip()
    if not runtime_name:
        runtime_name = str(live_metrics.get("runtime") or "").strip()

    config_snapshot = build_config_snapshot(
        mode=current_mode,
        applied_config=applied_config,
        runtime_name=runtime_name,
    ).to_dict()

    selected_element_id = target.context.element_id
    region_hint = target.region_id

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f") + "_" + uuid4().hex[:12]
    selection_id = "__".join(
        part
        for part in [
            _safe_segment_part(f"segsel_{selected_element_id or 'unknown'}", "selection"),
            _safe_segment_part(series_kind, "segment"),
            _safe_segment_part(region_hint, ""),
            timestamp,
        ]
        if part
    )
    run_id = "__".join(
        [
            _safe_segment_part(f"run_{series_kind}", "run"),
            timestamp,
        ]
    )
    source_kind = "element_region" if region_hint else "element_view"
    layout = build_run_artifact_layout(
        selection_id=selection_id,
        run_id=run_id,
        source_kind=source_kind,
        element_id=str(selected_element_id or ""),
        run_kind="segmentation_export",
        method_key=str(config_snapshot.get("method_key", current_mode) or current_mode or "segment"),
        runtime=str(runtime_name or ""),
    )
    artifact_root = Path(target.artifact_root)
    artifact_store = ArtifactStore(artifact_root)
    output_assets: list[ArtifactEnvelope] = []
    structured_extra_records: list[ExtraOutputRecord] = []
    write_report = WriteReport.create()

    source_saved = False
    source_to_store = source_image if isinstance(source_image, QImage) and not source_image.isNull() else image
    try:
        source_record = ImageArtifactWriter(artifact_store, producer="segment_saver").raster(
            qimage_to_png_bytes(source_to_store),
        )
        layout = replace(layout, source_image_ref=source_record.artifact_ref)
        write_report.add_artifact(
            "source_image",
            source_record,
            path=str(artifact_store.resolve_ref(layout.source_image_ref)),
            role="source",
        )
        source_saved = True
    except Exception as exc:
        write_report.warn("source_image_write_failed", error=str(exc))
        source_saved = False

    metrics_payload = dict(metrics or {})
    metrics_payload.setdefault("annotation", annotation_text)
    metrics_payload.setdefault("series_kind", series_kind)
    metrics_artifact_payload = _with_result_json_contract(
        metrics_payload,
        json_role="cv_segment_metrics",
    )

    try:
        config_record = artifact_store.write_json(
            layout.config_snapshot_ref,
            config_snapshot,
            producer="segment_saver",
        )
        write_report.add_artifact(
            "config_snapshot",
            config_record,
            path=str(artifact_store.resolve_ref(layout.config_snapshot_ref)),
            role="config",
        )
    except Exception as exc:
        write_report.error("config_snapshot_write_failed", error=str(exc))

    try:
        metrics_record = artifact_store.write_json(
            layout.metrics_ref,
            metrics_artifact_payload,
            producer="segment_saver",
        )
        write_report.add_artifact(
            "metrics",
            metrics_record,
            path=str(artifact_store.resolve_ref(layout.metrics_ref)),
            role="metrics",
        )
    except Exception as exc:
        write_report.warn("metrics_write_failed", error=str(exc))

    primary_output_artifact_ref = primary_output_path = ""
    try:
        if primary_output_kind in {"mask", "grayscale", "cutout"}:
            target_ref = {
                "mask": layout.mask_ref,
                "grayscale": layout.grayscale_ref,
                "cutout": layout.cutout_ref,
            }[primary_output_kind]
            written = write_png_output(
                artifact_store,
                target_ref,
                qimage_to_png_bytes(image),
                image_source=source_record if source_saved and primary_output_kind != "mask" else None,
                source_window_px=(0, 0, image.width(), image.height()),
                replace_alpha=True,
                color_mode="grayscale" if primary_output_kind == "grayscale" else "rgba",
                kind=primary_output_kind,
                role="standard_output",
                producer="segment_saver",
                image_size_px_value=image_size_px(image),
                output_coordinate_source_ref=(
                    layout.source_image_ref if source_saved else ""
                ),
            )
            primary_output_artifact_ref = written.artifact_ref
            primary_output_path = written.path
            output_assets.append(written.envelope)
            write_report.add_artifact(
                primary_output_kind,
                artifact_ref=written.artifact_ref,
                path=written.path,
                role="standard_output",
            )
        else:
            target_ref = layout.extra_output_ref(primary_output_kind, file_ext="png")
            written = write_png_output(
                artifact_store,
                target_ref,
                qimage_to_png_bytes(image),
                image_source=source_record if source_saved and primary_output_kind != "mask" else None,
                source_window_px=(0, 0, image.width(), image.height()),
                replace_alpha=True,
                color_mode="grayscale" if primary_output_kind == "grayscale" else "rgba",
                kind=primary_output_kind,
                role="extra_output",
                producer="segment_saver",
                image_size_px_value=image_size_px(image),
                output_coordinate_source_ref=(
                    layout.source_image_ref if source_saved else ""
                ),
                metadata={"series_kind": series_kind},
            )
            primary_output_artifact_ref = written.artifact_ref
            primary_output_path = written.path
            output_assets.append(written.envelope)
            write_report.add_artifact(
                primary_output_kind,
                artifact_ref=written.artifact_ref,
                path=written.path,
                role="extra_output",
            )

    except Exception as exc:
        write_report.error("primary_output_write_failed", error=str(exc))

    result_payloads = None
    try:
        result_payloads = _build_result_payloads(panel)
        structured_results = CvResultPackageWriter(
            artifact_store,
            layout,
            producer="segment_saver",
        ).write_structured_results(
            algo_payload={
                "type": "segment_export",
                "mode_key": current_mode,
                "segment_mode_key": get_current_segment_mode_key(panel),
                **dict(applied_config or {}),
            },
            snapshot_payload=config_snapshot,
            metrics_payload=metrics_artifact_payload,
            mask=None,
            contours=None,
            structured_context=_build_pipeline_structured_context(panel),
            extra_records=structured_extra_records,
            output_assets=output_assets,
            result_payloads=result_payloads,
        )
    except Exception as exc:
        if result_payloads is None or result_payloads:
            write_report.error(
                "canonical_result_payloads_write_failed",
                error=str(exc),
            )
        else:
            write_report.warn("structured_results_write_failed", error=str(exc))
        structured_results = []
    for record in structured_extra_records:
        write_report.add_artifact(
            record.kind,
            artifact_ref=record.artifact_ref,
            path=str(artifact_store.resolve_ref(record.artifact_ref)),
            role=record.role or "extra_output",
        )

    metadata: Dict[str, Any] = {
        "json_role": "cv_segment_metadata",
        "schema_version": 1,
        "schema_version_semver": "0.1.0",
        "producer": "Screph",
        "series_kind": series_kind,
        "mode": current_mode,
        "annotation_summary": annotation_text,
        "annotation_full": annotation_text,
        "applied_config": applied_config,
        "config_snapshot": config_snapshot,
        "run_id": run_id,
        "selection_id": selection_id,
        "run_kind": "segmentation_export",
        "method_key": str(config_snapshot.get("method_key", current_mode) or current_mode),
        "artifact_root": str(artifact_root),
        "source_kind": source_kind,
        "element_id": str(selected_element_id or ""),
        "region_id": region_hint,
        "selection_context": target.context.to_dict(),
        "element_uuid": target.element_uuid,
        "config_snapshot_ref": layout.config_snapshot_ref,
        "config_snapshot_path": str(artifact_store.resolve_ref(layout.config_snapshot_ref)),
        "metrics_ref": layout.metrics_ref,
        "metrics_path": str(artifact_store.resolve_ref(layout.metrics_ref)),
        "metrics": metrics_artifact_payload,
        "assets": [entry.to_dict() for entry in output_assets],
        "structured_results": structured_results,
        "write_report": write_report.to_dict(),
        "primary_output_kind": primary_output_kind,
        "primary_output_artifact_ref": primary_output_artifact_ref,
        "primary_output_path": primary_output_path,
    }
    if runtime_name:
        metadata["runtime"] = runtime_name
    if source_saved:
        metadata["source_image_ref"] = layout.source_image_ref
        metadata["source_image_path"] = str(artifact_store.resolve_ref(layout.source_image_ref))
    return metadata


def _save_segment_entry(
    panel: QWidget,
    *,
    image: QImage,
    target: SegmentTarget,
    annotation_text: str,
    kind: str,
    primary_output_kind: str,
    source_image: Optional[QImage] = None,
    metrics: Optional[Dict[str, Any]] = None,
) -> SegmentSaveReceipt:
    try:
        metadata = _persist_segment_bundle_for_panel(
            panel, target=target, image=image, annotation_text=annotation_text,
            series_kind=kind, primary_output_kind=primary_output_kind,
            source_image=source_image, metrics=metrics)
    except Exception as exc:
        return make_segment_receipt(target, None, error=f"{type(exc).__name__}: {exc}")
    receipt = make_segment_receipt(target, metadata)
    return retry_segment_attachment(panel, receipt) if receipt.can_retry_attachment else receipt


def save_segments_to_results(panel: QWidget):
    from screen_selector.cv.utils.selection_context_guard import (
        require_current_selection_context,
    )

    if not require_current_selection_context(
        panel,
        operation="save_segments_to_results",
        show_dialog=True,
    ):
        return
    if not panel.last_contours or panel.last_roi_rect is None:
        return
    base = real_source_pixmap(
        panel,
        operation="save_segments_to_results",
        show_dialog=True,
    )
    if base is None:
        return
    try:
        dpr = float(base.devicePixelRatio())
    except Exception:
        dpr = 1.0
    session_dir = getattr(
        getattr(panel.mw, "screenshot_manager", None), "session_data_path", None
    )
    if not session_dir:
        return
    ox = int(panel.last_roi_rect.x())
    oy = int(panel.last_roi_rect.y())
    try:
        target = capture_segment_target(panel)
    except Exception as exc:
        from ui_common import notifications
        from PySide6.QtCore import QCoreApplication
        notifications.warning(panel, QCoreApplication.translate("SegmentSaveFeedback", "Сохранение сегментов"),
                              QCoreApplication.translate("SegmentSaveFeedback", "Не удалось определить исходную цель сохранения: {}.").format(exc))
        return ()
    receipts: list[SegmentSaveReceipt] = []

    def save_entry(owner, **kwargs):
        receipts.append(_save_segment_entry(owner, target=target, **kwargs))

    min_area = 0
    max_area = 10_000_000
    try:
        min_area = int(panel.contour_area_min.value())
        max_area = int(panel.contour_area_max.value())
    except Exception:
        pass
    contours = [c for c in (panel.last_contours or []) if c is not None]
    filtered = []
    for c in contours:
        try:
            a = float(cv2.contourArea(c))
            if a >= float(min_area) and a <= float(max_area):
                filtered.append(c)
        except Exception:
            filtered.append(c)
    if not filtered:
        return
    try:
        mode_key = get_current_segment_mode_key(panel)
    except Exception:
        mode_key = "each_full"
    if mode_key == "all_one":
        out = QImage(base.width(), base.height(), QImage.Format_ARGB32_Premultiplied)
        out.fill(QColor(0, 0, 0, 0))
        p = QPainter(out)
        p.setRenderHint(QPainter.Antialiasing, True)
        union_path = QPainterPath()
        try:
            union_path.setFillRule(Qt.FillRule.WindingFill)
        except Exception:
            pass
        try:
            for c in filtered:
                if len(c) > 0:
                    sub = QPainterPath()
                    sub.moveTo(QPointF(ox + float(c[0][0][0]), oy + float(c[0][0][1])))
                    for pt in c[1:]:
                        sub.lineTo(QPointF(ox + float(pt[0][0]), oy + float(pt[0][1])))
                    sub.closeSubpath()
                    union_path.addPath(sub)
        except Exception:
            pass
        if not union_path.isEmpty():
            p.setClipPath(union_path)
            p.drawPixmap(0, 0, base)
        p.end()
        save_entry(
            panel,
            image=out,
            annotation_text="cv_segs_all",
            kind="cv_segs_all",
            primary_output_kind="cutout",
            source_image=base.toImage(),
            metrics=_build_segment_metrics(
                segment_mode_key=mode_key,
                contour_count=len(filtered),
                image=out,
            ),
        )
    elif mode_key == "fill_color":
        out = QImage(base.width(), base.height(), QImage.Format_ARGB32_Premultiplied)
        out.fill(QColor(0, 0, 0, 0))
        p = QPainter(out)
        p.setRenderHint(QPainter.Antialiasing, True)
        use_per_colors = False
        try:
            use_per_colors = bool(panel.per_segment_color_chk.isChecked())
        except Exception:
            use_per_colors = False
        if use_per_colors:
            try:
                for i, c in enumerate(filtered):
                    if len(c) > 0:
                        path = QPainterPath()
                        path.moveTo(
                            QPointF(ox + float(c[0][0][0]), oy + float(c[0][0][1]))
                        )
                        for pt in c[1:]:
                            path.lineTo(
                                QPointF(ox + float(pt[0][0]), oy + float(pt[0][1]))
                            )
                        path.closeSubpath()
                        col = panel._segment_colors.get(i)
                        if not col:
                            col = QColor(
                                panel.color_r.value(),
                                panel.color_g.value(),
                                panel.color_b.value(),
                                panel.alpha_slider.value(),
                            )
                        p.fillPath(path, col)
            except Exception:
                pass
        else:
            color = QColor(
                panel.color_r.value(),
                panel.color_g.value(),
                panel.color_b.value(),
                panel.alpha_slider.value(),
            )
            union_path = QPainterPath()
            try:
                union_path.setFillRule(Qt.FillRule.WindingFill)
            except Exception:
                pass
            try:
                for c in filtered:
                    if len(c) > 0:
                        sub = QPainterPath()
                        sub.moveTo(
                            QPointF(ox + float(c[0][0][0]), oy + float(c[0][0][1]))
                        )
                        for pt in c[1:]:
                            sub.lineTo(
                                QPointF(ox + float(pt[0][0]), oy + float(pt[0][1]))
                            )
                        sub.closeSubpath()
                        union_path.addPath(sub)
            except Exception:
                pass
            if not union_path.isEmpty():
                p.fillPath(union_path, color)
        p.end()
        save_entry(
            panel,
            image=out,
            annotation_text="cv_segs_fill",
            kind="cv_segs_fill",
            primary_output_kind="fill_color",
            source_image=base.toImage(),
            metrics=_build_segment_metrics(
                segment_mode_key=mode_key,
                contour_count=len(filtered),
                image=out,
            ),
        )
    elif mode_key == "mask_all":
        out = QImage(base.width(), base.height(), QImage.Format_Grayscale8)
        out.fill(0)
        p = QPainter(out)
        p.setRenderHint(QPainter.Antialiasing, True)
        try:
            if dpr != 1.0:
                p.scale(dpr, dpr)
        except Exception:
            pass
        try:
            for c in filtered:
                path = QPainterPath()
                if len(c) > 0:
                    path.moveTo(QPointF(ox + float(c[0][0][0]), oy + float(c[0][0][1])))
                    for pt in c[1:]:
                        path.lineTo(QPointF(ox + float(pt[0][0]), oy + float(pt[0][1])))
                    path.closeSubpath()
                    p.fillPath(path, QColor(255, 255, 255, 255))
        except Exception:
            pass
        p.end()
        save_entry(
            panel,
            image=out,
            annotation_text="cv_segs_mask_all",
            kind="cv_segs_mask_all",
            primary_output_kind="mask",
            source_image=base.toImage(),
            metrics=_build_segment_metrics(
                segment_mode_key=mode_key,
                contour_count=len(filtered),
                image=out,
            ),
        )
    elif mode_key == "mask_each":
        for i, c in enumerate(filtered):
            out = QImage(base.width(), base.height(), QImage.Format_Grayscale8)
            out.fill(0)
            p = QPainter(out)
            p.setRenderHint(QPainter.Antialiasing, True)
            try:
                if dpr != 1.0:
                    p.scale(dpr, dpr)
            except Exception:
                pass
            path = QPainterPath()
            try:
                if len(c) > 0:
                    path.moveTo(QPointF(ox + float(c[0][0][0]), oy + float(c[0][0][1])))
                    for pt in c[1:]:
                        path.lineTo(QPointF(ox + float(pt[0][0]), oy + float(pt[0][1])))
                    path.closeSubpath()
            except Exception:
                pass
            if not path.isEmpty():
                p.fillPath(path, QColor(255, 255, 255, 255))
            p.end()
            save_entry(
                panel,
                image=out,
                annotation_text=f"cv_seg_mask_{i}",
                kind="cv_seg_mask",
                primary_output_kind="mask",
                source_image=base.toImage(),
                metrics=_build_segment_metrics(
                    segment_mode_key=mode_key,
                    segment_index=i,
                    contour_count=len(filtered),
                    image=out,
                ),
            )
    elif mode_key == "all_one_ignore_nested":
        mask = QImage(base.width(), base.height(), QImage.Format_ARGB32_Premultiplied)
        mask.fill(QColor(0, 0, 0, 0))
        mp = QPainter(mask)
        mp.setRenderHint(QPainter.Antialiasing, True)
        try:
            if dpr != 1.0:
                mp.scale(dpr, dpr)
        except Exception:
            pass
        try:
            for c in filtered:
                path = QPainterPath()
                if len(c) > 0:
                    path.moveTo(QPointF(ox + float(c[0][0][0]), oy + float(c[0][0][1])))
                    for pt in c[1:]:
                        path.lineTo(QPointF(ox + float(pt[0][0]), oy + float(pt[0][1])))
                    path.closeSubpath()
                    mp.fillPath(path, QColor(255, 255, 255, 255))
        except Exception:
            pass
        mp.end()
        out = QImage(base.width(), base.height(), QImage.Format_ARGB32_Premultiplied)
        out.fill(QColor(0, 0, 0, 0))
        p = QPainter(out)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.drawPixmap(0, 0, base)
        try:
            p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        except Exception:
            pass
        p.drawImage(0, 0, mask)
        p.end()
        save_entry(
            panel,
            image=out,
            annotation_text="cv_segs_all_ignore_nested",
            kind="cv_segs_all_ignore_nested",
            primary_output_kind="cutout",
            source_image=base.toImage(),
            metrics=_build_segment_metrics(
                segment_mode_key=mode_key,
                contour_count=len(filtered),
                image=out,
            ),
        )
    elif mode_key == "bbox":
        for i, c in enumerate(filtered):
            try:
                x, y, w, h = cv2.boundingRect(c)
            except Exception:
                continue
            out = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
            out.fill(QColor(0, 0, 0, 0))
            p = QPainter(out)
            p.setRenderHint(QPainter.Antialiasing, True)
            path = QPainterPath()
            try:
                if len(c) > 0:
                    path.moveTo(
                        QPointF(
                            float(c[0][0][0]) - float(x), float(c[0][0][1]) - float(y)
                        )
                    )
                    for pt in c[1:]:
                        path.lineTo(
                            QPointF(
                                float(pt[0][0]) - float(x), float(pt[0][1]) - float(y)
                            )
                        )
                    path.closeSubpath()
            except Exception:
                pass
            if not path.isEmpty():
                p.setClipPath(path)
                p.drawPixmap(-(ox + x), -(oy + y), base)
            p.end()
            save_entry(
                panel,
                image=out,
                annotation_text=f"cv_seg_bbox_{i}",
                kind="cv_seg_bbox",
                primary_output_kind="cutout",
                source_image=base.copy(ox + x, oy + y, w, h).toImage(),
                metrics=_build_segment_metrics(
                    segment_mode_key=mode_key,
                    segment_index=i,
                    bbox=(ox + x, oy + y, w, h),
                    contour_count=len(filtered),
                    image=out,
                ),
            )
    elif mode_key == "bbox_ignore_nested":
        for i, c in enumerate(filtered):
            try:
                x, y, w, h = cv2.boundingRect(c)
            except Exception:
                continue
            out = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
            out.fill(QColor(0, 0, 0, 0))
            p = QPainter(out)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.drawPixmap(-(ox + x), -(oy + y), base)
            mask = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
            mask.fill(QColor(0, 0, 0, 0))
            mp = QPainter(mask)
            mp.setRenderHint(QPainter.Antialiasing, True)
            try:
                if dpr != 1.0:
                    mp.scale(dpr, dpr)
            except Exception:
                pass
            path = QPainterPath()
            try:
                if len(c) > 0:
                    path.moveTo(
                        QPointF(
                            float(c[0][0][0]) - float(x), float(c[0][0][1]) - float(y)
                        )
                    )
                    for pt in c[1:]:
                        path.lineTo(
                            QPointF(
                                float(pt[0][0]) - float(x), float(pt[0][1]) - float(y)
                            )
                        )
                    path.closeSubpath()
                    mp.fillPath(path, QColor(255, 255, 255, 255))
            except Exception:
                pass
            mp.end()
            try:
                p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
            except Exception:
                pass
            p.drawImage(0, 0, mask)
            p.end()
            save_entry(
                panel,
                image=out,
                annotation_text=f"cv_seg_bbox_ignore_nested_{i}",
                kind="cv_seg_bbox_ignore_nested",
                primary_output_kind="cutout",
                source_image=base.copy(ox + x, oy + y, w, h).toImage(),
                metrics=_build_segment_metrics(
                    segment_mode_key=mode_key,
                    segment_index=i,
                    bbox=(ox + x, oy + y, w, h),
                    contour_count=len(filtered),
                    image=out,
                ),
            )
    elif mode_key == "each_full_ignore_nested":
        for i, c in enumerate(filtered):
            out = QImage(
                base.width(), base.height(), QImage.Format_ARGB32_Premultiplied
            )
            out.fill(QColor(0, 0, 0, 0))
            p = QPainter(out)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.drawPixmap(0, 0, base)
            mask = QImage(
                base.width(), base.height(), QImage.Format_ARGB32_Premultiplied
            )
            mask.fill(QColor(0, 0, 0, 0))
            mp = QPainter(mask)
            mp.setRenderHint(QPainter.Antialiasing, True)
            try:
                if dpr != 1.0:
                    mp.scale(dpr, dpr)
            except Exception:
                pass
            path = QPainterPath()
            try:
                if len(c) > 0:
                    path.moveTo(QPointF(ox + float(c[0][0][0]), oy + float(c[0][0][1])))
                    for pt in c[1:]:
                        path.lineTo(QPointF(ox + float(pt[0][0]), oy + float(pt[0][1])))
                    path.closeSubpath()
                    mp.fillPath(path, QColor(255, 255, 255, 255))
            except Exception:
                pass
            mp.end()
            try:
                p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
            except Exception:
                pass
            p.drawImage(0, 0, mask)
            p.end()
            save_entry(
                panel,
                image=out,
                annotation_text=f"cv_seg_ignore_nested_{i}",
                kind="cv_seg_ignore_nested",
                primary_output_kind="cutout",
                source_image=base.toImage(),
                metrics=_build_segment_metrics(
                    segment_mode_key=mode_key,
                    segment_index=i,
                    contour_count=len(filtered),
                    image=out,
                ),
            )
    else:
        for i, c in enumerate(filtered):
            out = QImage(
                base.width(), base.height(), QImage.Format_ARGB32_Premultiplied
            )
            out.fill(QColor(0, 0, 0, 0))
            p = QPainter(out)
            p.setRenderHint(QPainter.Antialiasing, True)
            path = QPainterPath()
            try:
                if len(c) > 0:
                    path.moveTo(QPointF(ox + float(c[0][0][0]), oy + float(c[0][0][1])))
                    for pt in c[1:]:
                        path.lineTo(QPointF(ox + float(pt[0][0]), oy + float(pt[0][1])))
                    path.closeSubpath()
            except Exception:
                pass
            if not path.isEmpty():
                p.setClipPath(path)
                p.drawPixmap(0, 0, base)
            p.end()
            save_entry(
                panel,
                image=out,
                annotation_text=f"cv_seg_{i}",
                kind="cv_seg",
                primary_output_kind="cutout",
                source_image=base.toImage(),
                metrics=_build_segment_metrics(
                    segment_mode_key=mode_key,
                    segment_index=i,
                    contour_count=len(filtered),
                    image=out,
                ),
            )

    result = tuple(receipts)
    if result:
        from .segment_feedback import present_segment_receipts
        present_segment_receipts(panel, result)
    return result

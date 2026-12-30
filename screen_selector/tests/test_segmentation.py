"""
Unit tests for the segmentation module.

We test:
- SegmentExtractionService: segment extraction
- SegmentPersistenceService: saving to disk
- SegmentUIService: preview and overlay generation
- SegmentClickHandler: contour search and click handling
"""

import ast

import pytest
import numpy as np
import tempfile
import json
from pathlib import Path
from unittest.mock import MagicMock, patch
import cv2

# Import the modules under test
from screen_selector.cv import segmentation
from screen_selector.cv.segmentation.services import (
    SegmentExtractionService,
    SegmentPersistenceService,
    SegmentUIService,
)
from screen_selector.cv.segmentation.models import (
    SegmentationResult,
    ExtractedSegment,
    SegmentationContext,
)


def test_segmentation_modules_do_not_import_from_partial_package():
    """Public re-exports may not exist yet while __init__ loads its modules."""
    violations = []
    for path in Path(segmentation.__file__).parent.glob("*.py"):
        if path.name == "__init__.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for node in tree.body:
            if not isinstance(node, ast.ImportFrom):
                continue
            if (node.level, node.module) in {(1, None), (0, segmentation.__name__)}:
                for alias in node.names:
                    if alias.name in segmentation.__all__ or alias.name == "*":
                        violations.append((path.name, node.lineno, alias.name))
    assert not violations


class TestSegmentExtractionService:
    """Tests for SegmentExtractionService."""

    def test_extract_segment_basic(self):
        """Basic segment extraction test."""
        # Create a 100x100 test image with a red 50x50 square
        image = np.zeros((100, 100, 3), dtype=np.uint8)
        image[25:75, 25:75] = [0, 0, 255]  # Red in BGR

        # Create a square contour
        contour = np.array(
            [[[25, 25]], [[75, 25]], [[75, 75]], [[25, 75]]], dtype=np.int32
        )

        # Extract the segment
        result = SegmentExtractionService.extract_segment(image, contour, 0)

        assert result is not None
        assert isinstance(result, ExtractedSegment)
        assert result.contour_idx == 0
        assert result.bbox[:2] == (25, 25)  # x, y
        assert result.width >= 50  # May be 50 or 51 because of inclusive boundaries
        assert result.height >= 50
        assert result.rgba_image.shape[2] == 4  # 4 channels

    def test_extract_segment_boundary(self):
        """Test of extracting a segment at the image boundary."""
        image = np.zeros((100, 100, 3), dtype=np.uint8)

        # A contour in the corner of the image
        contour = np.array([[[0, 0]], [[10, 0]], [[10, 10]], [[0, 10]]], dtype=np.int32)

        result = SegmentExtractionService.extract_segment(image, contour, 0)

        assert result is not None
        assert result.x >= 0
        assert result.y >= 0
        assert result.width > 0
        assert result.height > 0

    def test_extract_segment_at_edge(self):
        """Test of extracting a segment that goes beyond the boundary."""
        image = np.arange(100 * 100 * 3, dtype=np.uint8).reshape(100, 100, 3)

        # The contour partially goes beyond the boundary (simulation)
        contour = np.array(
            [[[90, 90]], [[110, 90]], [[110, 110]], [[90, 110]]], dtype=np.int32
        )

        result = SegmentExtractionService.extract_segment(image, contour, 0)

        # A contour crossing the boundary keeps the visible part of the image.
        assert result is not None
        assert result.bbox == (90, 90, 10, 10)
        assert result.contour_idx == 0
        assert result.rgba_image.shape == (10, 10, 4)
        assert result.rgba_image.dtype == np.uint8
        np.testing.assert_array_equal(
            result.rgba_image[:, :, :3], image[90:100, 90:100, ::-1]
        )
        np.testing.assert_array_equal(result.rgba_image[:, :, 3], 255)

    def test_extract_segment_rgba_format(self):
        """Test of the correct RGBA format."""
        image = np.zeros((50, 50, 3), dtype=np.uint8)
        image[10:40, 10:40] = [100, 150, 200]  # Bluish gray

        contour = np.array(
            [[[10, 10]], [[40, 10]], [[40, 40]], [[10, 40]]], dtype=np.int32
        )

        result = SegmentExtractionService.extract_segment(image, contour, 0)

        assert result is not None
        rgba = result.rgba_image

        # Check for 4 channels
        assert rgba.shape[2] == 4

        # The alpha channel must be opaque inside the contour
        alpha = rgba[:, :, 3]
        assert np.any(alpha > 0)

    def test_extract_multiple_segments(self):
        """Test of extracting several segments."""
        image = np.zeros((100, 100, 3), dtype=np.uint8)

        contours = [
            np.array([[[10, 10]], [[30, 10]], [[30, 30]], [[10, 30]]], dtype=np.int32),
            np.array([[[60, 60]], [[80, 60]], [[80, 80]], [[60, 80]]], dtype=np.int32),
        ]

        results = SegmentExtractionService.extract_multiple_segments(image, contours)

        assert len(results) == 2
        assert results[0].contour_idx == 0
        assert results[1].contour_idx == 1

    def test_extract_multiple_segments_with_indices(self):
        """Test of extracting selected segments by indices."""
        image = np.zeros((100, 100, 3), dtype=np.uint8)

        contours = [
            np.array([[[10, 10]], [[30, 10]], [[30, 30]], [[10, 30]]], dtype=np.int32),
            np.array([[[40, 40]], [[50, 40]], [[50, 50]], [[40, 50]]], dtype=np.int32),
            np.array([[[60, 60]], [[80, 60]], [[80, 80]], [[60, 80]]], dtype=np.int32),
        ]

        # Extract only 0 and 2
        results = SegmentExtractionService.extract_multiple_segments(
            image, contours, indices=[0, 2]
        )

        assert len(results) == 2
        assert results[0].contour_idx == 0
        assert results[1].contour_idx == 2


class TestSegmentPersistenceService:
    """Tests for SegmentPersistenceService."""

    def test_save_segment_png_cutout(self):
        """Test of saving a segment in cutout mode."""
        with tempfile.TemporaryDirectory() as tmpdir:
            service = SegmentPersistenceService(base_dir=tmpdir)

            # Create a test segment
            rgba = np.zeros((30, 30, 4), dtype=np.uint8)
            rgba[:, :, :3] = [255, 0, 0]  # Red
            rgba[:, :, 3] = 255  # Fully opaque

            segment = ExtractedSegment(
                contour_idx=0,
                rgba_image=rgba,
                bbox=(10, 10, 30, 30),
                area=900.0,
                center=(25, 25),
                contour=np.array([[[10, 10]], [[40, 10]], [[40, 40]], [[10, 40]]]),
            )

            # Save
            filepath = service.save_segment_png(segment, "test_session", "cutout")

            assert filepath is not None
            assert Path(filepath).exists()
            assert Path(filepath).suffix == ".png"
            assert Path(filepath).parent == Path(tmpdir) / "test_session" / "image_objects"
            assert segment.saved_path == filepath
            manifest_path = Path(tmpdir) / "test_session" / "manifests" / "result_manifest.json"
            assert manifest_path.exists()
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            metrics_ref = manifest["cv_runs"][0]["metrics_ref"]
            metrics_payload = json.loads(
                (Path(tmpdir) / "test_session" / metrics_ref).read_text(
                    encoding="utf-8"
                )
            )
            assert metrics_payload["bbox_coordinate_contract"]["space"] == "source_image_px"
            assert metrics_payload["bbox_coordinate_contract"]["units"] == "px"
            assert (Path(tmpdir) / "test_session" / "segments_list.json").exists() is False

    def test_save_segment_png_binary(self):
        """Test of saving in binary mode."""
        with tempfile.TemporaryDirectory() as tmpdir:
            service = SegmentPersistenceService(base_dir=tmpdir)

            rgba = np.zeros((20, 20, 4), dtype=np.uint8)
            rgba[:, :, 3] = 128

            segment = ExtractedSegment(
                contour_idx=1,
                rgba_image=rgba,
                bbox=(0, 0, 20, 20),
                area=400.0,
                center=(10, 10),
                contour=np.array([[[0, 0]], [[20, 0]], [[20, 20]], [[0, 20]]]),
            )

            filepath = service.save_segment_png(segment, "test_session", "binary")

            assert filepath is not None
            assert Path(filepath).exists()
            assert filepath.endswith("mask.png")

    def test_segments_list_json(self):
        """Test of reading the segment list through the manifest."""
        with tempfile.TemporaryDirectory() as tmpdir:
            service = SegmentPersistenceService(base_dir=tmpdir)

            rgba = np.zeros((10, 10, 4), dtype=np.uint8)
            segment = ExtractedSegment(
                contour_idx=0,
                rgba_image=rgba,
                bbox=(0, 0, 10, 10),
                area=100.0,
                center=(5, 5),
                contour=np.array([[[0, 0]]]),
            )

            # Save several segments
            service.save_segment_png(segment, "json_test", "cutout")
            segment.contour_idx = 1
            service.save_segment_png(segment, "json_test", "cutout")

            data = service.get_segments_list("json_test")
            assert len(data) == 2
            assert {item["segment_idx"] for item in data} == {0, 1}
            assert all(
                item["output_kind"] == "cutout"
                and Path(item["path"]).parent == Path(tmpdir) / "json_test" / "image_objects"
                and Path(item["path"]).is_file()
                for item in data
            )
            assert (Path(tmpdir) / "json_test" / "segments_list.json").exists() is False

    def test_get_segments_list(self):
        """Test of getting the list of segments."""
        with tempfile.TemporaryDirectory() as tmpdir:
            service = SegmentPersistenceService(base_dir=tmpdir)

            rgba = np.zeros((12, 14, 4), dtype=np.uint8)
            rgba[:, :, :3] = [10, 20, 30]
            rgba[:, :, 3] = 255
            segment = ExtractedSegment(
                contour_idx=4,
                rgba_image=rgba,
                bbox=(1, 2, 14, 12),
                area=168.0,
                center=(8, 8),
                contour=np.array([[[1, 2]], [[15, 2]], [[15, 14]], [[1, 14]]]),
            )
            service.save_segment_png(segment, "list_test", "grayscale")

            result = service.get_segments_list("list_test")

            assert len(result) == 1
            assert result[0]["segment_idx"] == 4
            assert result[0]["output_kind"] == "grayscale"
            assert result[0]["size"] == [14, 12]

    def test_get_segments_list_empty(self):
        """Test of getting an empty list if the file does not exist."""
        with tempfile.TemporaryDirectory() as tmpdir:
            service = SegmentPersistenceService(base_dir=tmpdir)

            result = service.get_segments_list("nonexistent")

            assert result == []


class TestSegmentUIService:
    """Tests for SegmentUIService."""

    def test_create_preview_qimage_cutout(self):
        """Test of creating a preview in cutout mode."""
        rgba = np.zeros((50, 50, 4), dtype=np.uint8)
        rgba[:, :, :3] = [100, 150, 200]
        rgba[:, :, 3] = 255

        qimg = SegmentUIService.create_preview_qimage(rgba, "cutout")

        assert qimg is not None
        assert qimg.width() == 50
        assert qimg.height() == 50

    def test_create_preview_qimage_binary(self):
        """Test of creating a preview in binary mode."""
        rgba = np.zeros((30, 30, 4), dtype=np.uint8)
        rgba[:, :, 3] = 200

        qimg = SegmentUIService.create_preview_qimage(rgba, "binary")

        assert qimg is not None
        assert qimg.width() == 30

    def test_create_preview_qimage_grayscale(self):
        """Test of creating a preview in grayscale mode."""
        rgba = np.zeros((40, 40, 4), dtype=np.uint8)
        rgba[:, :, :3] = [50, 100, 150]
        rgba[:, :, 3] = 255

        qimg = SegmentUIService.create_preview_qimage(rgba, "grayscale")

        assert qimg is not None
        assert qimg.width() == 40

    def test_create_overlay_image_basic(self):
        """Test of creating an overlay with contours."""
        contours = [
            np.array([[[10, 10]], [[40, 10]], [[40, 40]], [[10, 40]]], dtype=np.int32),
            np.array([[[60, 60]], [[90, 60]], [[90, 90]], [[60, 90]]], dtype=np.int32),
        ]

        qimg = SegmentUIService.create_overlay_image(100, 100, contours)

        assert qimg is not None
        assert qimg.width() == 100
        assert qimg.height() == 100

    def test_create_overlay_image_with_selection(self):
        """Test of creating an overlay with a selected contour."""
        contours = [
            np.array([[[10, 10]], [[40, 10]], [[40, 40]], [[10, 40]]], dtype=np.int32),
        ]

        qimg = SegmentUIService.create_overlay_image(100, 100, contours, selected_idx=0)

        assert qimg is not None

    def test_create_overlay_image_with_hover(self):
        """Test of creating an overlay with a hover effect."""
        contours = [
            np.array([[[10, 10]], [[40, 10]], [[40, 40]], [[10, 40]]], dtype=np.int32),
            np.array([[[50, 50]], [[70, 50]], [[70, 70]], [[50, 70]]], dtype=np.int32),
        ]

        qimg = SegmentUIService.create_overlay_image(100, 100, contours, hover_idx=1)

        assert qimg is not None

    def test_create_single_contour_overlay(self):
        """Test of creating an overlay with one contour."""
        contour = np.array(
            [[[20, 20]], [[80, 20]], [[80, 80]], [[20, 80]]], dtype=np.int32
        )

        qimg = SegmentUIService.create_single_contour_overlay(
            100, 100, contour, fill_color=(0, 255, 0), fill_alpha=150
        )

        assert qimg is not None
        assert qimg.width() == 100
        assert qimg.height() == 100


class TestSegmentationModels:
    """Tests for the data models."""

    def test_segmentation_result_init(self):
        """Test of creating a SegmentationResult."""
        result = SegmentationResult(
            mask=np.zeros((50, 50), dtype=np.uint8),
            contours=[np.array([[[0, 0]]])],
            mode="Seg-YOLO",
        )

        assert result.has_data
        assert result.contours_count == 1
        assert result.mode == "Seg-YOLO"

    def test_segmentation_result_mask_pixels(self):
        """Test of counting the mask pixels."""
        mask = np.zeros((10, 10), dtype=np.uint8)
        mask[3:7, 3:7] = 255  # 16 pixels

        result = SegmentationResult(mask=mask)

        assert result.mask_pixels == 16

    def test_segmentation_result_clear(self):
        """Test of clearing the result."""
        result = SegmentationResult(
            mask=np.zeros((10, 10), dtype=np.uint8),
            contours=[np.array([[[0, 0]]])],
            mode="Test",
        )

        result.clear()

        assert not result.has_data
        assert result.contours_count == 0
        assert result.mode == ""

    def test_extracted_segment_properties(self):
        """Test of the ExtractedSegment properties."""
        segment = ExtractedSegment(
            contour_idx=5,
            rgba_image=np.zeros((30, 40, 4), dtype=np.uint8),
            bbox=(10, 20, 40, 30),
            area=1200.0,
            center=(30, 35),
            contour=np.array([[[0, 0]]]),
        )

        assert segment.x == 10
        assert segment.y == 20
        assert segment.width == 40
        assert segment.height == 30

    def test_segmentation_context_defaults(self):
        """Test of the SegmentationContext default values."""
        ctx = SegmentationContext()

        assert ctx.threshold1 == 50
        assert ctx.threshold2 == 150
        assert ctx.blur == 3
        assert ctx.yolo_model == "yolov8n-seg.pt"
        assert ctx.output_mode == "auto"

    def test_segmentation_context_keeps_legacy_alias_properties(self):
        ctx = SegmentationContext(
            grabcut_iterations=7,
            superpixel_region_size=30,
            superpixel_ruler=12.5,
            kmeans_clusters=4,
            hough_line_min_length=25,
            hough_line_max_gap=9,
            hough_circle_dp=1.4,
            hough_circle_min_dist=22,
            components_area_min=15,
            components_area_max=120,
        )

        assert ctx.gc_iterations == 7
        assert ctx.sp_region == 30
        assert ctx.sp_ruler == 12.5
        assert ctx.kmeans_k == 4
        assert ctx.hough_min_len == 25
        assert ctx.hough_max_gap == 9
        assert ctx.hough_dp == 1.4
        assert ctx.hough_min_dist == 22
        assert ctx.cc_area_min == 15
        assert ctx.cc_area_max == 120


class TestSegmentClickHandler:
    """Tests for SegmentClickHandler."""

    def test_find_contour_in_radius_inside(self):
        """Test of finding a contour when the point is inside."""
        from screen_selector.cv.segmentation.segment_click_handler import (
            SegmentClickHandler,
        )

        # Create a panel mock
        panel = MagicMock()
        panel._full_image_contours = [
            np.array([[[10, 10]], [[50, 10]], [[50, 50]], [[10, 50]]], dtype=np.int32),
        ]

        handler = SegmentClickHandler(panel)
        handler._is_active = True

        # A point inside the contour
        idx = handler._find_contour_in_radius(30, 30, max_radius=50)

        assert idx == 0

    def test_find_contour_in_radius_near(self):
        """Test of finding a contour when the point is nearby."""
        from screen_selector.cv.segmentation.segment_click_handler import (
            SegmentClickHandler,
        )

        panel = MagicMock()
        panel._full_image_contours = [
            np.array([[[10, 10]], [[50, 10]], [[50, 50]], [[10, 50]]], dtype=np.int32),
        ]

        handler = SegmentClickHandler(panel)
        handler._is_active = True

        # A point next to the contour (within a radius of 50)
        idx = handler._find_contour_in_radius(55, 30, max_radius=50)

        assert idx == 0

    def test_find_contour_in_radius_too_far(self):
        """Test for a point too far from any contour."""
        from screen_selector.cv.segmentation.segment_click_handler import (
            SegmentClickHandler,
        )

        panel = MagicMock()
        panel._full_image_contours = [
            np.array([[[10, 10]], [[50, 10]], [[50, 50]], [[10, 50]]], dtype=np.int32),
        ]

        handler = SegmentClickHandler(panel)
        handler._is_active = True

        # A point very far away
        idx = handler._find_contour_in_radius(200, 200, max_radius=50)

        assert idx is None

    def test_handle_click_multi_select(self):
        """Test of multiple selection with Ctrl+Click."""
        from screen_selector.cv.segmentation.segment_click_handler import (
            SegmentClickHandler,
        )

        panel = MagicMock()
        panel._full_image_contours = [
            np.array([[[10, 10]], [[30, 10]], [[30, 30]], [[10, 30]]], dtype=np.int32),
            np.array([[[50, 50]], [[70, 50]], [[70, 70]], [[50, 70]]], dtype=np.int32),
        ]
        panel._full_image_mode = "Seg-YOLO"

        handler = SegmentClickHandler(panel)
        handler._is_active = True

        # First click (plain): select the first segment
        result1 = handler.handle_click(20, 20, ctrl_pressed=False)
        assert result1 == True
        assert handler.selected_segment_idx == 0
        assert handler.selected_segment_indices == [0]

        # Second click with Ctrl: add the second segment
        result2 = handler.handle_click(60, 60, ctrl_pressed=True)
        assert result2 == True
        assert len(handler.selected_segment_indices) == 2
        assert 0 in handler.selected_segment_indices
        assert 1 in handler.selected_segment_indices

        # Ctrl+Click on an already selected one removes it
        result3 = handler.handle_click(20, 20, ctrl_pressed=True)
        assert result3 == True
        assert handler.selected_segment_indices == [1]

    def test_hover_and_click_consistency(self):
        """Test of hover and click consistency."""
        from screen_selector.cv.segmentation.segment_click_handler import (
            SegmentClickHandler,
        )

        panel = MagicMock()
        panel._full_image_contours = [
            np.array([[[10, 10]], [[50, 10]], [[50, 50]], [[10, 50]]], dtype=np.int32),
            np.array([[[60, 60]], [[90, 60]], [[90, 90]], [[60, 90]]], dtype=np.int32),
        ]
        panel._full_image_mode = "Seg-YOLO"

        handler = SegmentClickHandler(panel)
        handler._is_active = True

        # A point inside the first contour
        hover_idx = handler._find_contour_in_radius(30, 30, max_radius=50)
        click_result = handler.handle_click(30, 30)
        click_idx = handler.selected_segment_idx

        # Hover and click must find the same contour
        assert hover_idx == click_idx == 0


# Running the tests
if __name__ == "__main__":
    pytest.main([__file__, "-v"])

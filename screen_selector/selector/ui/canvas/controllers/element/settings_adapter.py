from typing import Any


class GeometrySettingsAccessor:
    def __init__(self, settings_manager: Any):
        self._sm = settings_manager

    def get_handle_size(self) -> float:
        try:
            return float(
                self._sm.get_setting(
                    "selection.geometry.vertex_handle_size", 8, expected_type=int
                )
            )
        except Exception:
            return 8.0

    def get_path_hit_width(self) -> float:
        try:
            return float(
                self._sm.get_setting(
                    "selection.geometry.path_hit_width", 3.0, expected_type=float
                )
            )
        except Exception:
            return 3.0

    def get_close_snap_radius(self) -> float:
        try:
            return float(
                self._sm.get_setting(
                    "selection.geometry.close_snap_radius", 12.0, expected_type=float
                )
            )
        except Exception:
            return 12.0

    def get_simplify_tolerance(self) -> float:
        try:
            return float(
                self._sm.get_setting(
                    "selection.geometry.path_simplify_tolerance",
                    2.0,
                    expected_type=float,
                )
            )
        except Exception:
            return 2.0

    def get_close_polygon_default(self) -> bool:
        try:
            return bool(
                self._sm.get_setting(
                    "selection.geometry.close_polygon_default",
                    False,
                    expected_type=bool,
                )
            )
        except Exception:
            return False

    def get_always_close_lasso(self) -> bool:
        try:
            return bool(
                self._sm.get_setting(
                    "selection.geometry.always_close_lasso", True, expected_type=bool
                )
            )
        except Exception:
            return True

    def get_auto_assign_parent(self) -> bool:
        try:
            return bool(
                self._sm.get_setting(
                    "selection.geometry.auto_assign_parent", False, expected_type=bool
                )
            )
        except Exception:
            return False

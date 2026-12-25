"""Observable restoration contracts, without serializing live Qt objects."""

from copy import deepcopy
import os
import threading

from PySide6.QtCore import QThread, QTimer
from PySide6.QtWidgets import QApplication
import psutil


class StateAudit:
    def __init__(self):
        self._probes = {}

    def watch(self, name, reader):
        if name in self._probes:
            raise ValueError(f"Duplicate restoration owner: {name}")
        self._probes[name] = (reader, deepcopy(reader()))

    def verify(self):
        results = []
        for name, (reader, expected) in self._probes.items():
            actual = reader()
            results.append({"name": name, "expected": expected, "actual": actual, "passed": actual == expected})
        return results


def resource_snapshot():
    app = QApplication.instance()
    process = psutil.Process(os.getpid())
    return {"rss_bytes": process.memory_info().rss,
            "threads": process.num_threads(), "python_threads": len(threading.enumerate()),
            "child_processes": sorted(child.pid for child in process.children(recursive=True)),
            "windows": len(QApplication.topLevelWidgets()),
            "active_timers": sum(timer.isActive() for timer in app.findChildren(QTimer)),
            "running_qthreads": sum(thread.isRunning() for thread in app.findChildren(QThread))}


def canvas_signature(canvas):
    # Sources and durable IDs are stable across UI projections. Volatile view
    # caches, clocks and the intentionally reset test undo stack are excluded.
    elements = {str(key): [value.x1, value.y1, value.x2, value.y2, value.name,
                          value.description_human, deepcopy(value.properties.get("learning_dataset"))]
                for key, value in canvas.elements_map.items()}
    features = {str(key): [value.geometry.type, value.geometry.x, value.geometry.y,
                          value.geometry.w, value.geometry.h]
                for key, value in canvas.features_map.items()}
    return {"elements": elements, "features": features, "edges": sorted(map(str, canvas.edges_map)),
            "hidden_elements": sorted(canvas.hidden_element_ids),
            "hidden_features": sorted(canvas.hidden_feature_ids),
            "hidden_edges": sorted(canvas.hidden_edge_ids),
            # No image and no authored geometry means no source to restore.
            # The fallback runtime token only tracks monotonic generations in
            # that state. With pixels or geometry, preserve its exact affinity.
            "source": (canvas.geometry_source_revision_token()
                       if canvas.image_source is not None or elements or features or canvas.edges_map else None)}

"""Discovery retries inspect real tree rows and share one finite deadline."""
from types import SimpleNamespace as NS

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from application_test_lab.ros_film.navigation import RosFilmNavigation


@pytest.mark.parametrize("outcome", ["success", "missing", "wrong_type", "topic_changed"])
def test_native_graph_refresh_is_bounded_and_validates_rows(qtbot, monkeypatch, outcome):
    now = [100.0]
    monkeypatch.setattr("application_test_lab.ros_film.navigation.monotonic", lambda: now[0])
    host = QWidget()
    graph, button = QTreeWidget(host), QPushButton("Refresh", host)
    QVBoxLayout(host).addWidget(graph)
    host.layout().addWidget(button)
    qtbot.addWidget(host)
    host.show()
    jobs, config = NS(is_running=True), NS(input_topic="/film/input")
    ros = NS(jobs=jobs, service=NS(config=config), graph=graph, graph_button=button)
    counts, waits = [], []
    def refresh():
        assert not jobs.is_running
        counts.append(now[0])
        now[0] += .1
        if outcome == "topic_changed":
            config.input_topic = "/wrong"
        if outcome in {"success", "wrong_type"} and len(counts) == 2:
            item = QTreeWidgetItem(["/film/input", "Image"])
            item.setData(0, Qt.ItemDataRole.UserRole,
                         ("sensor_msgs/msg/Image" if outcome == "success" else "std_msgs/msg/String",))
            graph.addTopLevelItem(item)
    button.clicked.connect(refresh)
    def click(target):
        assert target is button
        QTest.mouseClick(target, Qt.MouseButton.LeftButton)
        yield None
    def wait(predicate, label, seconds):
        waits.append(seconds)
        if not predicate():
            now[0] += .25
            jobs.is_running = False
        assert predicate()
        return None
    def settle(seconds):
        now[0] += seconds
        return None
    ex = NS(final_evidence={}, presentation=NS(click=click), wait=wait, settle=settle)
    flow = RosFilmNavigation._refresh_input_topic(NS(ex=ex, ros=ros))
    try:
        while True:
            next(flow)
    except StopIteration as result:
        assert outcome == "success"
        assert result.value is graph.topLevelItem(0)
    except AssertionError as error:
        assert outcome != "success"
        assert {"missing": "общий срок 20 с", "wrong_type": "not an Image",
                "topic_changed": "changed during graph"}[outcome] in str(error)
    receipt = ex.final_evidence["ros_graph_discovery"]
    assert receipt["refresh_attempts"] == len(counts)
    assert len(counts) <= 40
    assert all(b - a >= .5 for a, b in zip(counts, counts[1:]))
    assert all(a >= b for a, b in zip(waits, waits[1:]))
    if outcome == "success":
        assert receipt["found"] and len(counts) == 2
        assert receipt["observations"][-1]["rows"] == [
            {"name": "/film/input", "types": ["sensor_msgs/msg/Image"]}]
    else:
        assert not receipt["found"]
    if outcome == "missing":
        assert 20 <= receipt["elapsed_seconds"] < 20.6
        assert all(not row["rows"] for row in receipt["observations"])

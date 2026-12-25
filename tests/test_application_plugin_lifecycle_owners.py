"""Application plugin mounts retain every original lifecycle until drain."""

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QWidget

from application_plugins.api import PluginContribution, PluginHandle
from application_plugins.qt_host import QtPluginHost


def make_host(parent, install, *, services=None, slot=None):
    return QtPluginHost(
        parent, host_kind="code", widget_slots={"panel": slot} if slot else {},
        action_slots={}, services=services or {},
        contributions=[PluginContribution("example", "Example", install)],
    )


def test_all_exact_handles_stop_once_and_early_owner_controls_drain(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    effects, saved = [], {}
    state = {"busy": True}
    early = PluginHandle(
        refresh=lambda: effects.append("early-refresh"),
        shutdown=lambda: effects.append("early-stop"),
        transition_blocker=lambda: "early busy" if state["busy"] else None,
    )
    published = PluginHandle(
        refresh=lambda: effects.append("published-refresh"),
        shutdown=lambda: effects.append("published-stop"),
    )

    def install(host):
        saved["port"] = host.service("owned")
        host.own_lifecycle(early)
        host.own_lifecycle(early)
        host.own_lifecycle(published)
        return published

    host = make_host(parent, install, services={"owned": lambda guard: SimpleNamespace(
        check=guard, revoke=lambda: effects.append("revoke"),
    )})
    host.refresh()
    assert effects == ["published-refresh"]
    host.shutdown(lambda: effects.append("closed"))
    host.shutdown()
    assert effects == ["published-refresh", "revoke", "early-stop", "published-stop"]
    assert not host._drained
    assert host.mounts["example"].handles == [early, published]
    with pytest.raises(RuntimeError, match="inactive"):
        saved["port"].check()
    state["busy"] = False
    qtbot.waitUntil(lambda: host._drained)
    assert effects[-1] == "closed"
    assert effects.count("early-stop") == effects.count("published-stop") == 1


def test_partial_install_retains_distinct_equal_handles_until_both_drain(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    effects, state, saved = [], {"busy": True}, {}
    stop = lambda: effects.append("stop")

    def blocker():
        if state["busy"]:
            return "busy"
        if not saved["host"].closed:
            saved["host"].shutdown(lambda: effects.append("closed"))
        return None
    first = PluginHandle(shutdown=stop, transition_blocker=blocker)
    second = PluginHandle(shutdown=stop, transition_blocker=blocker)
    assert first == second and first is not second

    def install(host):
        host.own_lifecycle(first)
        host.own_lifecycle(second)
        host.own_lifecycle(first)
        host.add_widget(QWidget(), slot="panel")
        raise ValueError("partial install failed")

    def slot(widget, _title):
        widget.setParent(parent)
        return lambda: effects.append("unmount")

    host = make_host(parent, install, slot=slot)
    saved["host"] = host
    assert effects == ["stop", "stop"]
    assert "example" in host.mounts and not host.closed
    state["busy"] = False
    qtbot.waitUntil(lambda: host._drained)
    assert effects == ["stop", "stop", "unmount", "closed"]
    host.shutdown()
    assert host._drained and effects == ["stop", "stop", "unmount", "closed"]


def test_reentrant_stop_drain_and_unmount_preserve_cleanup_order(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    effects, saved = [], {}
    reentered = set()

    def reenter(phase):
        effects.append(phase + "-begin")
        saved["host"].shutdown(lambda: effects.append("closed-" + phase))
        assert not saved["host"]._drained
        effects.append(phase + "-end")

    def stop():
        reenter("stop")

    def blocker():
        if "drain" not in reentered:
            reentered.add("drain")
            reenter("drain")
        return None

    def slot(widget, _title):
        widget.setParent(parent)
        return lambda: reenter("unmount")

    def install(host):
        handle = PluginHandle(shutdown=stop, transition_blocker=blocker)
        host.own_lifecycle(handle)
        host.add_widget(QWidget(), slot="panel")
        host.add_widget(QWidget(), slot="panel")
        return handle

    host = make_host(parent, install, slot=slot)
    saved["host"] = host
    host.shutdown(lambda: effects.append("closed-original"))
    assert host._drained
    assert effects[:4] == ["stop-begin", "stop-end", "drain-begin", "drain-end"]
    assert effects[4:8] == ["unmount-begin", "unmount-end"] * 2
    assert all(event.startswith("closed-") for event in effects[8:])
    assert effects.count("stop-begin") == 1
    assert effects.count("unmount-begin") == 2
    assert not host.mounts["example"].cleanup


def test_install_error_cannot_erase_retained_stop_failure(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    effects = []

    def stop():
        effects.append("stop")
        raise RuntimeError("original Stop failed")

    def slot(widget, _title):
        widget.setParent(parent)
        return lambda: effects.append("unmount")

    def install(scoped):
        scoped.own_lifecycle(PluginHandle(shutdown=stop))
        scoped.add_widget(QWidget(), slot="panel")
        scoped._owner.shutdown(lambda: effects.append("closed"))
        raise ValueError("later install failed")

    host = make_host(parent, install, slot=slot)
    host.shutdown()
    host._poll_shutdown()
    assert not host._drained
    assert "shutdown:RuntimeError: original Stop failed" in host.transition_blocker()
    assert effects == ["stop"]
    assert "ValueError: later install failed" == host.errors["example"]

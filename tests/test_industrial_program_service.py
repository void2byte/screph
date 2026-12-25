"""Qt application entry, async preparation and the same Workbench lifecycle."""
import functools
import sys
import time
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMainWindow

from screen_selector.program_mode import ProgramMode
from screen_selector.selector.application import industrial_program_service as service
from ide_interaction.codegen.industrial_package import build_industrial_launch_spec
from test_industrial_runtime import package


class Settings:
    def __init__(self):self.values={}
    def get_setting(self,key,default=None,expected_type=None):return self.values.get(key,default)
    def set_setting(self,key,value):self.values[key]=value


def pump(app,predicate,seconds=15):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        app.processEvents()
        if predicate():return
        time.sleep(.02)
    raise AssertionError("Qt operation did not drain")


def test_direct_entry_stale_start_and_reopen(qt_application,tmp_path,monkeypatch):
    p,_=package(tmp_path)
    owner=QMainWindow();owner.settings_manager=Settings()
    mode=[ProgramMode.GENERAL]
    handler=SimpleNamespace(main_window_ref=owner,_current_program_mode=lambda:mode[0])
    errors=[]
    monkeypatch.setattr(service,"_show_runtime_open_error",lambda owner,error:errors.append(str(error)))
    monkeypatch.setattr(service,"build_industrial_launch_spec",lambda p,root,**kw:build_industrial_launch_spec(p,root,python_command=(sys.executable,)))
    service.open_industrial_program(handler,manifest_path=p.manifest_path)
    assert errors and not getattr(owner,"_industrial_program_preparation",None)
    errors.clear();mode[0]=ProgramMode.INDUSTRIAL
    service.open_industrial_program(handler,manifest_path=p.manifest_path)
    pump(qt_application,lambda:getattr(owner,"_industrial_program_preparation",None) is None)
    assert not errors,errors
    window=owner._run_inspection_window
    controller=window.controller
    def no_gui_inspection(*args):
        raise AssertionError("Package I/O must not run in catalogue/open/Start GUI admission")
    monkeypatch.setattr(service, "inspect_industrial_package", no_gui_inspection)
    controller.open_selected(configuration={})
    assert service.transition_blocker(owner)
    mode[0]=ProgramMode.GENERAL
    with pytest.raises(Exception,match="Industrial"):controller.submit_action("start")
    mode[0]=ProgramMode.INDUSTRIAL
    controller.submit_action("start")
    pump(qt_application,lambda:controller.refresh_state().control_snapshot.state["state"]=="running")
    generation=controller.state.control_snapshot.state["run_generation"]
    window.showMinimized()
    service.open_industrial_program(handler)
    assert owner._run_inspection_window is window
    assert controller.refresh_state().control_snapshot.state["run_generation"]==generation
    controller.submit_action("stop")
    pump(qt_application,lambda:controller.refresh_state().control_snapshot.state["state"] not in ("running","starting","stopping"))
    window.close()
    pump(qt_application,lambda:window._close_owner.cleanup_complete)
    window.close();qt_application.processEvents()
    owner.close()


def test_preflight_close_retains_worker_and_cleans_late_snapshot(qt_application, tmp_path, monkeypatch):
    import threading
    p, _ = package(tmp_path)
    owner = QMainWindow()
    owner.settings_manager = Settings()
    handler = SimpleNamespace(main_window_ref=owner, _current_program_mode=lambda: ProgramMode.INDUSTRIAL)
    entered, proceed = threading.Event(), threading.Event()
    original = service.inspect_industrial_package
    roots = []
    materialize = service.materialize_industrial_package
    def delayed(path):
        entered.set()
        assert proceed.wait(10)
        return original(path)
    def record(package, destination):
        roots.append(destination.parent)
        return materialize(package, destination)
    monkeypatch.setattr(service, "inspect_industrial_package", delayed)
    monkeypatch.setattr(service, "materialize_industrial_package", record)
    monkeypatch.setattr(service, "build_industrial_launch_spec", lambda p, root, **kw: build_industrial_launch_spec(p, root, python_command=(sys.executable,)))
    service.open_industrial_program(handler, manifest_path=p.manifest_path)
    preparation = owner._industrial_program_preparation
    try:
        pump(qt_application, entered.is_set)
        owner.close()
        assert preparation.cancelled.is_set()
        assert not preparation.is_stopped()
        assert owner._industrial_program_preparation is preparation
        assert service.transition_blocker(owner)
    finally:
        proceed.set()
    pump(qt_application, lambda: owner._industrial_program_preparation is None)
    assert preparation.is_stopped()
    assert roots and not roots[0].exists()
    assert not hasattr(owner, "_run_inspection_window")


def test_package_owned_hooks_reuse_session_and_drain_before_snapshot_cleanup(qt_application, tmp_path, monkeypatch):
    import threading
    from dataclasses import replace
    p, _ = package(tmp_path)
    owner = QMainWindow(); owner.settings_manager = Settings()
    handler = SimpleNamespace(main_window_ref=owner, _current_program_mode=lambda: ProgramMode.INDUSTRIAL)
    port = service.IndustrialProgramService(handler)
    assert port.configuration_blocker() is None
    errors = []; calls = []; roots = []
    gui_thread = threading.get_ident()
    monkeypatch.setattr(service, "_show_runtime_open_error", lambda owner, error: errors.append(str(error)))
    monkeypatch.setattr(service, "build_industrial_launch_spec", lambda p, root, **kw: build_industrial_launch_spec(p, root, python_command=(sys.executable,)))

    def prepare(root):
        assert threading.get_ident() != gui_thread
        roots.append(root)
        return p.manifest_path

    def configure(spec, root):
        assert threading.get_ident() != gui_thread
        return replace(spec, environment={**spec.environment, "PACKAGE_TEST": "yes"})

    class Session:
        def request(self, payload):
            assert threading.get_ident() == gui_thread
            calls.append(payload)

        def drain_io(self):
            assert threading.get_ident() != gui_thread
            assert roots[0].is_dir()
            calls.append("drained")

    session = Session()

    def mount(owner_port, workbench, root):
        assert threading.get_ident() == gui_thread
        assert owner_port.parent is owner and root is roots[0]
        assert not hasattr(owner_port, "handler")
        return session

    hooks = service.IndustrialPackageHooks(p.identity, prepare, configure, mount)
    port.open(hooks=hooks, payload={"operation": "configure"})
    pump(qt_application, lambda: owner._industrial_program_preparation is None)
    assert not errors, errors
    window = owner._run_inspection_window
    port.open(hooks=hooks, payload={"operation": "inspect"})
    assert port.configuration_blocker()  # Prepared configuration is frozen before Start too.
    assert calls == [{"operation": "configure"}, {"operation": "inspect"}]
    assert len(roots) == 1 and owner._run_inspection_window is window
    wrong = service.IndustrialPackageHooks("another-package", prepare, configure, mount)
    port.open(hooks=wrong, payload="must not reach session")
    assert errors and len(calls) == 2
    window.close()
    pump(qt_application, lambda: window._close_owner.cleanup_complete)
    assert port.configuration_blocker() is None
    assert calls[-1] == "drained" and not roots[0].exists()
    window.close(); owner.close(); qt_application.processEvents()

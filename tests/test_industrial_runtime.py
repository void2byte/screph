"""Real controlled NDJSON child plus Industrial binding and stale-start gates."""
import dataclasses
import hashlib
import json
import sys
import time

import pytest

from ide_interaction.codegen.industrial_package import inspect_industrial_package, materialize_industrial_package, build_industrial_launch_spec
from ide_interaction.codegen.runtime_target import FinalCodeRuntimeTargetProvider, FINAL_CODE_TARGET_ID
from runtime.workbench import RuntimeCatalogContext, RuntimeTargetCatalog, RunInspectionController
from runtime.process_host import ControlledProcessHost


def package(tmp_path):
    child = """import json,sys
def emit(kind,payload):
 print(json.dumps(dict(protocol='screph.process.v1',type=kind,payload=payload)),flush=True)
emit('ready',{})
line=sys.stdin.readline()
assert json.loads(line)['type']=='stop'
emit('terminal',dict(status='cancelled',summary='drained',result={}))
"""
    (tmp_path/"main.py").write_text(child,encoding="utf-8")
    (tmp_path/"requirements.txt").write_bytes(b"")
    doc={"schema":"screph.industrial-package.v1","identity":"child","title":"Controlled child",
         "mode":"industrial","runtime":{"kind":"python","minimum_version":"3.11","requirements":"requirements.txt"},
         "entrypoint":"main.py","arguments":[],"files":{name:hashlib.sha256((tmp_path/name).read_bytes()).hexdigest() for name in ("main.py","requirements.txt")}}
    path=tmp_path/"industrial-program.json";path.write_text(json.dumps(doc),encoding="utf-8")
    p=inspect_industrial_package(path)
    materialize_industrial_package(p,tmp_path/"snapshot")
    spec=build_industrial_launch_spec(p,tmp_path/"snapshot",python_command=(sys.executable,))
    return p,spec


def test_real_controlled_child_ndjson_stop(tmp_path):
    _,spec=package(tmp_path);ready=[]
    session=ControlledProcessHost().start(spec,on_protocol_event=lambda event:ready.append(event.message_type))
    try:
        deadline=time.monotonic()+10
        while "ready" not in ready and time.monotonic()<deadline:time.sleep(.02)
        assert "ready" in ready
        receipt=session.stop("test owner stop")
        assert receipt.protocol_terminal_status=="cancelled"
        assert receipt.protocol_terminal_summary=="drained"
        assert not receipt.forced_termination
        assert receipt.exit_code==0
    finally:session.close()


def test_industrial_modes_and_stale_start(tmp_path):
    _,spec=package(tmp_path);allowed=[True]
    def guard():
        if not allowed[0]:raise RuntimeError("Industrial mode required")
    provider=FinalCodeRuntimeTargetProvider(spec,project_id="p",project_revision="r",start_guard=guard)
    for mode in ("general","gui_automation","uav"):
        descriptor=provider.descriptors(RuntimeCatalogContext(program_mode=mode,project_id="p",project_revision="r"))[0]
        assert not descriptor.ready
    context=RuntimeCatalogContext(program_mode="industrial",project_id="p",project_revision="r")
    descriptor=provider.descriptors(context)[0]
    assert descriptor.ready and descriptor.metadata["actuation"]
    controller=RunInspectionController(RuntimeTargetCatalog((provider,)),context)
    controller.open_selected(configuration={})
    allowed[0]=False
    with pytest.raises(Exception,match="Industrial mode required"):controller.submit_action("start")
    controller.close()


def test_changed_snapshot_fails_before_execution(tmp_path):
    _,spec=package(tmp_path)
    target=tmp_path/"snapshot"/"main.py";target.chmod(0o600);target.write_text("raise RuntimeError('must never execute')")
    session=ControlledProcessHost().start(spec)
    try:
        receipt=session.wait(timeout=15)
        assert receipt.exit_code!=0
        assert "Industrial integrity failure" in receipt.stderr_tail
        assert "must never execute" not in receipt.stderr_tail
    finally:session.close()


@pytest.mark.parametrize("changed", ["main.py", "requirements.txt", "industrial-program.json"])
def test_changed_source_rejected_at_actual_start(tmp_path, changed):
    _, spec = package(tmp_path)
    target = tmp_path / changed
    target.write_bytes(target.read_bytes() + b"\nchanged")
    events = []
    if changed == "industrial-program.json":
        from runtime.process_host.host import ProcessLaunchError
        with pytest.raises(ProcessLaunchError, match="digest mismatch"):
            ControlledProcessHost().start(spec)
        return
    session = ControlledProcessHost().start(spec, on_protocol_event=lambda event: events.append(event.message_type))
    try:
        receipt = session.wait(timeout=15)
        assert receipt.exit_code != 0
        assert "Industrial integrity failure" in receipt.stderr_tail
        assert "ready" not in events
    finally:
        session.close()

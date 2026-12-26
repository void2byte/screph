"""Generated standalone package integrity, outputs, and bounded worker lifecycle."""
import hashlib
import importlib.util
from importlib.machinery import SourceFileLoader
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import numpy as np
import pytest

from ros_integration.package_export import materialize_ros_package_files
from ros_integration.settings_schema import RosConfig
from tests.test_ros_integration_frames_export import applied_cv_project


def template(name):
    path = Path(__file__).resolve().parents[1] / 'ros_integration/package_templates' / (name + '.py.txt')
    loader = SourceFileLoader('test_portable_' + name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture
def prepared(applied_cv_project):
    from screen_selector.selector.persistence.cv_code_delivery import build_cv_project_delivery
    project, subject = applied_cv_project
    delivery = build_cv_project_delivery(project)
    return delivery, delivery.read_source_files(), subject


def test_package_plan_preserves_verified_bytes_and_runs_without_screph(prepared, tmp_path):
    delivery, sources, subject = prepared
    files = materialize_ros_package_files(delivery=delivery, sources=sources,
        selected_subject_ids=(subject,), config=RosConfig(), package_name='inspection_cv')
    for name, data in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    inventory = json.loads(files['ROS_PACKAGE.json'])
    assert set(inventory['files']) == set(files) - {'ROS_PACKAGE.json'}
    assert all(hashlib.sha256(files[name]).hexdigest() == sha for name, sha in inventory['files'].items())
    for name, data in sources.items():
        assert files['src/inspection_cv/inspection_cv/' + name] == data
    package_root = tmp_path / 'src/inspection_cv'
    script = """
import sys, json, numpy as np
from inspection_cv.node import verified_manifest
from inspection_cv.cv_methods import CV_METHODS
manifest, digest = verified_manifest()
subject = manifest['default_subject_id']
bundle = CV_METHODS[subject](np.zeros(manifest['subjects'][subject]['input']['shape'],dtype=np.uint8))
assert bundle['ports']
assert not {'screen_selector','vision','PySide6','automation_runtime','ros_integration','rclpy'}.intersection(x.split('.')[0] for x in sys.modules)
print(json.dumps({'subject':subject,'ports':list(bundle['ports'])}))
"""
    env = os.environ.copy()
    env.pop('PYTHONPATH', None)
    output = subprocess.run([sys.executable, '-c', script], cwd=package_root, env=env,
                            capture_output=True, text=True, timeout=25)
    assert output.returncode == 0, output.stderr
    assert json.loads(output.stdout)['subject'] == subject


@pytest.mark.parametrize('problem', ['unknown', 'duplicate', 'bytes', 'package'])
def test_invalid_material_plan_fails_closed(prepared, problem):
    delivery, sources, subject = prepared
    selected = ('run:unknown',) if problem == 'unknown' else (subject, subject) if problem == 'duplicate' else (subject,)
    if problem == 'bytes':
        sources = {**sources, 'cv_methods/__init__.py': b'changed'}
    with pytest.raises(ValueError):
        materialize_ros_package_files(delivery=delivery, sources=sources, selected_subject_ids=selected,
                                     config=RosConfig(), package_name='../escape' if problem == 'package' else 'safe')


def test_default_subject_is_explicit_and_must_belong_to_frozen_selection(prepared):
    delivery,sources,subject=prepared
    with pytest.raises(ValueError,match='Default CV subject'):
        materialize_ros_package_files(delivery=delivery,sources=sources,selected_subject_ids=(subject,),
                                     default_subject_id='run:other',config=RosConfig())
    files=materialize_ros_package_files(delivery=delivery,sources=sources,selected_subject_ids=(subject,),
                                       default_subject_id=subject,config=RosConfig())
    manifest=json.loads(files['src/screph_cv_node/screph_cv_node/package_manifest.json'])
    assert manifest['default_subject_id']==subject


def test_native_ros_export_preserves_input_contract_and_build_py_copies_binaries(prepared, tmp_path, monkeypatch):
    from runtime import native_payload
    import ros_integration.package_export as package_export
    delivery, sources, subject = prepared
    binary_name = 'input_contract.cpython-312-x86_64-linux-gnu.so'
    binary = b'\x7fELF\xff\x00native-input-contract'
    monkeypatch.setattr(native_payload, 'payload_files', lambda group: {binary_name: binary} if group == 'ros-export' else None)
    original_resources = package_export.resource_files
    def no_input_source(package):
        assert package != 'ros_integration', 'Native export must not read node_input.py'
        return original_resources(package)
    monkeypatch.setattr(package_export, 'resource_files', no_input_source)
    files = materialize_ros_package_files(delivery=delivery, sources=sources,
        selected_subject_ids=(subject,), config=RosConfig(), package_name='native_cv')
    prefix = 'src/native_cv/native_cv/'
    assert files[prefix + binary_name] == binary
    assert prefix + 'input_contract.py' not in files
    manifest = json.loads(files[prefix + 'package_manifest.json'])
    assert manifest['native_files'][binary_name] == hashlib.sha256(binary).hexdigest()
    assert manifest['native_runtime']['python'] == '3.12'
    assert b"requires CPython 3.12" in files[prefix + '__init__.py']
    for name, data in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    result = subprocess.run([sys.executable, 'setup.py', 'build_py', '--build-lib', str(tmp_path / 'installed')],
                            cwd=tmp_path / 'src/native_cv', capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / 'installed/native_cv' / binary_name).read_bytes() == binary


def test_missing_packed_ros_payload_never_reads_plaintext_input(prepared, monkeypatch):
    from runtime import native_payload
    delivery, sources, subject = prepared
    def missing(group):
        raise native_payload.NativePayloadError('Missing native payload receipt: ' + group)
    monkeypatch.setattr(native_payload, 'payload_files', missing)
    with pytest.raises(ValueError, match='Missing native payload receipt'):
        materialize_ros_package_files(delivery=delivery, sources=sources,
            selected_subject_ids=(subject,), config=RosConfig())


def bundle(kind, value, state='present'):
    binding = {'key':'named:output', 'kind':kind, 'coordinate_space':'base_roi'}
    port = {'kind':kind, 'coordinate_space':'base_roi', 'roi_offset':[7,9], 'units':'px',
            'state':state, 'value':value}
    return {'schema_version':'1.0.0', 'source':{'roi':[7,9,8,6]}, 'ports':{'named:output':port}}, [binding]


def test_contour_output_preserves_fractional_points_and_coordinates():
    codec = template('result_codec')
    points = np.array([[[1.25,2.5]],[[3.5,4.75]],[[6,1]]], dtype=np.float32)
    value, outputs = bundle('contours', [points])
    projected, images = codec.project_bundle(value, outputs, {})
    port = projected['named:output']
    assert port['value'][0]['points'] == points.tolist()
    assert port['value'][0]['shape'] == [3,1,2]
    assert port['roi_offset'] == [7,9] and port['coordinate_space'] == 'base_roi'
    assert not images and 'count' not in port and 'decision' not in port
    value['ports']['named:output']['state'] = 'empty'
    value['ports']['named:output']['value'] = []
    assert codec.project_bundle(value,outputs,{})[0]['named:output']['value'] == []


@pytest.mark.parametrize('kind,shape', [('image',(6,8,3)),('mask',(6,8))])
def test_image_outputs_keep_exact_owned_pixels_and_native_topic_hash(kind,shape):
    codec = template('result_codec')
    image = np.arange(np.prod(shape),dtype=np.uint8).reshape(shape)
    value, outputs = bundle(kind,image)
    projected, images = codec.project_bundle(value,outputs,{'named:output':'/result/image'})
    assert np.array_equal(images['named:output'],image)
    assert not np.shares_memory(images['named:output'],image)
    assert projected['named:output']['sha256'] == hashlib.sha256(image.tobytes()).hexdigest()


@pytest.mark.parametrize('bad', [float('nan'),float('inf')])
def test_nonfinite_contours_rejected(bad):
    codec = template('result_codec')
    value, outputs = bundle('contours',[np.array([[bad,1]])])
    with pytest.raises(ValueError):
        codec.project_bundle(value,outputs,{})


def test_empty_image_is_distinct_from_absent_and_emits_no_invalid_ros_image():
    codec=template('result_codec')
    value,outputs=bundle('image',np.empty((0,0,3),dtype=np.uint8),'empty')
    outputs[0]['empty_allowed']=True
    projected,images=codec.project_bundle(value,outputs,{'named:output':'/out'})
    assert projected['named:output']['state']=='empty'
    assert projected['named:output']['topic'] is None and not images


def test_latest_frame_slot_stop_discards_late_completion_and_drains():
    module = template('processing')
    entered, release = threading.Event(), threading.Event()
    calls = []
    def run(frame):
        calls.append(frame)
        entered.set()
        assert release.wait(3)
        return frame
    processor = module.LatestFrameProcessor(run)
    try:
        processor.submit('A')
        assert entered.wait(2)
        processor.submit('B')
        processor.submit('C')
        assert processor.dropped == 1
        processor.stop()
        processor.submit('D')
        release.set()
        processor.close()
        assert processor.poll() is None
        assert calls == ['A']
    finally:
        release.set()
        processor.close()


def test_latest_frame_runs_only_newest_pending_frame():
    module = template('processing')
    entered, release = threading.Event(), threading.Event()
    calls = []
    def run(frame):
        calls.append(frame)
        if frame == 'A':
            entered.set()
            assert release.wait(3)
        return frame
    processor = module.LatestFrameProcessor(run)
    try:
        processor.submit('A')
        assert entered.wait(2)
        processor.submit('B'); processor.submit('C')
        release.set()
        deadline = time.monotonic()+3
        results = []
        while len(results)<2 and time.monotonic()<deadline:
            ready = processor.poll()
            if ready:
                results.append(ready[1])
            time.sleep(.005)
        assert results == ['A','C'] and calls == ['A','C']
    finally:
        release.set(); processor.close()


def test_open_screph_uses_validated_argv_no_shell(tmp_path,monkeypatch):
    launcher = template('open_screph')
    path=tmp_path/'local.json'
    path.write_text(json.dumps({'schema':'screph.ros.author-launch.v1','executable':'Screph','arguments':['--mode','prod']}))
    calls=[]
    monkeypatch.setenv('QT_PLUGIN_PATH','incompatible-ros-qt')
    monkeypatch.setenv('QT_QPA_PLATFORM_PLUGIN_PATH','incompatible-ros-platform')
    monkeypatch.setattr(launcher.subprocess,'call',lambda argv,**kwargs: calls.append((argv,kwargs)) or 0)
    assert launcher.main(['--profile',str(path)]) == 0
    assert calls[0][0] == ['Screph','--mode','prod'] and calls[0][1]['shell'] is False
    assert 'PYTHONPATH' not in calls[0][1]['env']
    assert 'QT_PLUGIN_PATH' not in calls[0][1]['env'] and 'QT_QPA_PLATFORM_PLUGIN_PATH' not in calls[0][1]['env']
    path.write_text(json.dumps({'schema':'screph.ros.author-launch.v1','executable':'Screph','arguments':['bad\narg']}))
    with pytest.raises(ValueError):
        launcher.main(['--profile',str(path)])
    assert len(calls) == 1

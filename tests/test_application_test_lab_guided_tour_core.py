"""Checks of the artifacts and the algorithm. Not a qualification of Screph GUI/production export."""
from copy import deepcopy
import json
import os
import subprocess
import sys
import cv2
import numpy as np
import pytest
from application_test_lab.guided_tour import scenario
from application_test_lab.guided_tour.clock import ActiveClock
from application_test_lab.guided_tour.detector import locate
from application_test_lab.guided_tour.fixtures import make_images, write_images, verify_matches, SEARCH, TEMPLATE, CASES
from application_test_lab.guided_tour.io_utils import rgba_png, owned_path, write_json, digest
from application_test_lab.guided_tour.launcher import batch_command, create_workspace
from application_test_lab.guided_tour.movie_io import PngWriter, concat_text, srt_text
from application_test_lab.guided_tour.program import materialize


def test_story_and_plan_single_source():
    d = scenario.load()
    assert len(d['steps']) == 26
    assert sum(s['website_s'] for s in d['steps']) == 71
    assert sum(not s['gate'] for s in d['steps']) == 15
    plan = scenario.render_plan(d)
    for s in d['steps']:
        assert s['id'] in plan and s['narration'] in plan
        assert s['screenshot']['name'] in plan
        if s['website_s']:
            assert s['website_narration'] in plan


@pytest.mark.parametrize('defect', ['duplicate', 'future_dependency', 'traversal', 'eval', 'gate_website', 'missing_web_voice'])
def test_story_rejects_invalid_contract(defect):
    d = deepcopy(scenario.load())
    if defect == 'duplicate': d['steps'][1]['id'] = d['steps'][0]['id']
    elif defect == 'future_dependency': d['steps'][0]['requires_steps'] = ['GT-110']
    elif defect == 'traversal': d['steps'][0]['screenshot']['name'] = '../escape.png'
    elif defect == 'eval': d['steps'][0]['action'] = '__import__'
    elif defect == 'gate_website': next(s for s in d['steps'] if s['gate'])['website_s'] = 2
    else: d['steps'][0]['website_narration'] = ''
    with pytest.raises(ValueError): scenario.validate(d)


def test_chapter_runs_real_transitive_setup():
    d = scenario.load()
    steps, recorded = scenario.select(d, 'chapter', 'runtime', 'connected')
    assert {'GT-010', 'GT-030', 'GT-031', 'GT-050', 'GT-051'} <= {s['id'] for s in steps}
    assert 'GT-010' not in recorded and 'GT-052' in recorded
    assert all(not s['gate'] for s in steps)
    complete, _ = scenario.select(d, 'full', scope='complete')
    assert sum(bool(s['gate']) for s in complete) == 11


def test_pause_does_not_fabricate_worker_time():
    now = [10.0]
    clock = ActiveClock(lambda: now[0])
    now[0] = 13; assert clock.elapsed() == 3
    clock.pause(); now[0] = 23
    assert clock.elapsed() == 3 and clock.paused_seconds() == 10
    assert clock.resume() == 10
    now[0] = 25; assert clock.elapsed() == 5
    assert clock.resume() == 0


@pytest.mark.parametrize('seed', [0, 1, 73129, 2147483647])
def test_pixels_and_matching(seed):
    images = make_images(seed)
    assert all(np.array_equal(images[k], make_images(seed)[k]) for k in CASES)
    def mask(image, box):
        x1,y1,x2,y2=box
        gray=cv2.cvtColor(image[y1:y2,x1:x2,:3], cv2.COLOR_RGB2GRAY)
        return cv2.Canny(cv2.GaussianBlur(gray, (3,3), 0), 45, 135)
    template=mask(images['original'], TEMPLATE)
    results=[{'case':k, 'matches':locate(template,mask(images[k],SEARCH),SEARCH[:2])} for k in CASES]
    verify_matches(results, authored_roi=[236,140,240,192])
    raw=rgba_png(768,512,images['original'].tobytes())
    assert np.array_equal(cv2.cvtColor(cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_UNCHANGED), cv2.COLOR_BGRA2RGBA), images['original'])


def test_rejects_empty_template_and_nonfinite_oracle():
    with pytest.raises(ValueError): locate(np.zeros((3,3),np.uint8),np.zeros((9,9),np.uint8),(0,0))
    rows=[{'case':'original','matches':[{'bbox':[float('nan'),140,240,192]}]},
          {'case':'shifted','matches':[{'bbox':[396,288,240,192]}]}, {'case':'absent','matches':[]}]
    with pytest.raises(AssertionError): verify_matches(rows,authored_roi=[236,140,240,192])


def test_json_atomic_no_foreign_temp_removal(tmp_path):
    p=tmp_path/'report.json'
    write_json(p,{'text':'Проверка'})
    assert json.loads(p.read_text(encoding='utf-8'))['text']=='Проверка'
    temp=p.with_name(p.name+'.writing'); temp.write_text('чужой файл')
    with pytest.raises(FileExistsError): write_json(p,{'a':2})
    assert temp.read_text()=='чужой файл'
    with pytest.raises(ValueError): write_json(tmp_path/'nan.json',{'x':float('nan')})


@pytest.mark.parametrize('bad', ['../outside','/tmp/escape','frames/a\n.png',"frames/a'.png",'C:\\escape'])
def test_owned_paths_reject_escape(tmp_path,bad):
    with pytest.raises(ValueError): owned_path(tmp_path,bad)


@pytest.mark.parametrize('kind', ['symlink','junction'])
def test_owned_paths_and_workspace_reject_directory_link(tmp_path,kind):
    target=tmp_path/'real';target.mkdir()
    link=tmp_path/'linked'
    if kind=='junction':
        if os.name!='nt': pytest.skip('Directory junctions exist only on Windows')
        import _winapi
        _winapi.CreateJunction(str(target),str(link))
    else:
        try: link.symlink_to(target, target_is_directory=True)
        except OSError as error:
            if getattr(error,'winerror',None)!=1314: raise
            pytest.skip('This Windows account has no right to create symbolic links')
    with pytest.raises(ValueError): owned_path(link,'a.png')
    with pytest.raises(ValueError): create_workspace(link/'new')


def test_writer_png_and_closed_boundary(tmp_path):
    writer=PngWriter(tmp_path)
    data=bytes([100,20,30,255])*16
    writer.submit('frames/000000.png',4,4,data)
    writer.close();writer.close()
    assert writer.written==1 and not writer.thread.is_alive()
    assert cv2.imread(str(tmp_path/'frames/000000.png')).shape[:2]==(4,4)
    with pytest.raises(RuntimeError): writer.submit('frames/000001.png',4,4,data)


def test_writer_budget_failure_is_not_success(tmp_path):
    writer=PngWriter(tmp_path,max_bytes=1)
    writer.submit('frames/000000.png',2,2,bytes(16))
    with pytest.raises(RuntimeError): writer.close()
    assert writer.written==0 and not writer.thread.is_alive()


def test_concat_and_subtitle_actual_timing():
    text=concat_text([{'file':'frames/000000.png','duration':2.5},{'file':'frames/000001.png','duration':1.25}])
    assert 'duration 2.500000' in text and text.count("file 'frames/000001.png'")==2
    with pytest.raises(ValueError): concat_text([{'file':'../foreign.png','duration':2}])
    srt=srt_text([{'duration':2.5,'narration':'Кадр один'},{'duration':1.25,'narration':'Кадр два'}])
    assert '00:00:02,500 --> 00:00:03,750' in srt


def test_launcher_help_supports_redirected_windows_output():
    result = subprocess.run(
        [sys.executable, "scripts/dev/run_screph_tour.py", "--help"],
        env={**os.environ, "PYTHONIOENCODING": "cp1251"},
        capture_output=True, encoding="cp1251", timeout=30, check=True,
    )
    assert "--script-runtime-path" in result.stdout
    assert "Canvas" in result.stdout and "Screph Code" in " ".join(result.stdout.split())


def test_launcher_delegates_to_existing_lab(tmp_path):
    cmd=batch_command(tmp_path,tmp_path/'run',preset='website',chapter='all',scope='connected',seed=1,
                      platform_name='windows',video=True,reduced_motion=False)
    assert cmd[:4]==[sys.executable,'-m','application_test_lab','run']
    assert '2400' in cmd and 'demo.guided-tour' in cmd
    create_workspace(tmp_path/'fresh')
    assert json.loads((tmp_path/'fresh/workspace/.screph-tour-workspace.json').read_text())['personal_config_imported'] is False
    with pytest.raises(FileExistsError): create_workspace(tmp_path/'fresh')


def test_prepared_program_with_contract_fixture_not_production_export(tmp_path):
    """ONLY the ports contracts of the unit fixture are stubbed; this is not proof of the Screph export."""
    images=tmp_path/'images';write_images(images,73129)
    project=tmp_path/'project';project.mkdir()
    modules={}
    for kind,box in [('template',TEMPLATE),('search',SEARCH)]:
        directory=project/'cv_methods'/kind;directory.mkdir(parents=True)
        x1,y1,x2,y2=box
        (directory/'pipeline.py').write_text(
            'import cv2\ndef run(image):\n'
            f'    crop=image[{y1}:{y2},{x1}:{x2}]\n'
            '    gray=cv2.cvtColor(crop,cv2.COLOR_BGR2GRAY)\n'
            '    value=cv2.Canny(cv2.GaussianBlur(gray,(3,3),0),45,135)\n'
            f'    return {{"ports":{{"result:mask":{{"value":value,"roi_offset":({x1},{y1})}}}}}}\n')
        modules[kind]=f'cv_methods.{kind}.pipeline'
    script,sha,hashes=materialize(project,modules,images)
    assert sha=='sha256:'+digest(script.read_bytes())
    assert '396' not in script.read_text(encoding='utf-8') and 'expected_roi' not in script.read_text(encoding='utf-8')
    result=subprocess.run([sys.executable,str(script)],cwd=project,capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stderr
    report=json.loads((project/'demo-output/summary.json').read_text(encoding='utf-8'))
    verify_matches(report['results'],authored_roi=[236,140,240,192])
    assert report['author']=='prepared-tutorial-code'
    with pytest.raises(FileExistsError): materialize(project,modules,images)


def test_prepared_program_rejects_import_injection(tmp_path):
    with pytest.raises(ValueError): materialize(tmp_path,{'template':'os;bad','search':'cv_methods.x.pipeline'},tmp_path)


def test_writer_backpressure_fails_instead_of_dropping_frames(tmp_path, monkeypatch):
    from threading import Event
    from application_test_lab.guided_tour import movie_io
    entered, release = Event(), Event()
    original = movie_io.rgba_png
    def temporarily_slow(width, height, data):
        entered.set()
        if not release.wait(3):
            raise TimeoutError('unit test release timeout')
        return original(width, height, data)
    monkeypatch.setattr(movie_io, 'rgba_png', temporarily_slow)
    writer=PngWriter(tmp_path,capacity=1)
    try:
        writer.submit('frames/000000.png',2,2,bytes(16))
        assert entered.wait(2)
        writer.submit('frames/000001.png',2,2,bytes(16))
        with pytest.raises(RuntimeError, match='Recording queue is full'):
            writer.submit('frames/000002.png',2,2,bytes(16))
    finally:
        release.set()
        with pytest.raises(RuntimeError): writer.close()
    assert not writer.thread.is_alive()

"""No real models, native window, Capture or input. Exercise lifetime authority."""
import threading
import time
from pathlib import Path

import pytest

from vision.ocr_service_contracts import GameIdentity, ServiceIdentity, budget, OCRServiceError
from vision.ocr_service_session import ModelSession
from screph_process.windows_window_lifetime import WindowGeneration


class Lifetime:
    active = True
    closed = False
    def alive(self): return self.active
    def close(self): self.closed = True


class Engine:
    def __init__(self):
        self.preparations = self.inferences = self.closes = 0
        self.started = threading.Event()
        self.release = threading.Event(); self.release.set()
        self.budgets = []
        self.fail_cleanup = False
    def prepare(self, timeout, cancelled):
        self.preparations += 1; self.budgets.append(('prepare', timeout))
        return {'status': 'ready', 'scope': 'model_preparation_only', 'worker_pid': 123}
    def recognize(self, image, timeout, cancelled):
        self.inferences += 1; self.budgets.append(('recognize', timeout))
        self.started.set()
        while not self.release.wait(.01):
            if cancelled(): raise InterruptedError('exact game ended')
        return {'text': 'fake result'}
    def close(self):
        self.closes += 1
        if self.fail_cleanup: raise RuntimeError('unconfirmed cleanup')


@pytest.fixture
def owner():
    engine, lifetime = Engine(), Lifetime()
    session = ModelSession(engine, lifetime)
    yield session, engine, lifetime
    engine.release.set(); engine.fail_cleanup = False; lifetime.active = False
    deadline = time.monotonic() + 3
    while not session.close_step():
        assert time.monotonic() < deadline


def completed(session, lease, request_id):
    deadline = time.monotonic() + 3
    while True:
        value = session.poll(lease, request_id, consume=True)
        if value['status'] != 'running': return value
        assert time.monotonic() < deadline
        time.sleep(.005)


def prepare(session, lease, request_id='a' * 32):
    assert session.submit(lease, request_id, 'prepare', None, 120)['status'] == 'accepted'
    assert completed(session, lease, request_id)['status'] == 'complete'


def test_prepare_reuse_after_all_clients_detach(owner):
    session, engine, _ = owner
    first = session.attach(); prepare(session, first); session.detach(first)
    assert engine.closes == 0 and session.status()['clients'] == 0
    second = session.attach(); prepare(session, second, 'b' * 32)
    assert engine.preparations == 1
    session.submit(second, 'c' * 32, 'recognize', object(), 60)
    assert completed(session, second, 'c' * 32)['status'] == 'complete'
    assert engine.budgets == [('prepare', 120), ('recognize', 60)]


def test_concurrent_requests_serialize_without_second_model(owner):
    session, engine, _ = owner
    one, two = session.attach(), session.attach(); prepare(session, one)
    engine.release.clear()
    session.submit(one, 'b' * 32, 'recognize', object(), 60)
    assert engine.started.wait(1)
    assert session.submit(two, 'c' * 32, 'recognize', object(), 60)['status'] == 'busy'
    assert engine.inferences == 1
    engine.release.set(); completed(session, one, 'b' * 32)
    session.submit(two, 'c' * 32, 'recognize', object(), 60)
    assert completed(session, two, 'c' * 32)['status'] == 'complete'


@pytest.mark.parametrize('method', ['detach', 'cancel'])
def test_client_stop_drains_without_unloading_model(owner, method):
    session, engine, lifetime = owner
    lease = session.attach(); prepare(session, lease)
    engine.release.clear()
    session.submit(lease, 'b' * 32, 'recognize', object(), 60)
    assert engine.started.wait(1)
    if method == 'detach': session.detach(lease)
    else: session.cancel(lease, 'b' * 32)
    assert lifetime.active and engine.closes == 0
    engine.release.set(); session.thread.join(1)
    assert session.request is None and session.prepared is not None
    assert engine.closes == 0


def test_game_close_revokes_active_work_and_confirms_cleanup(owner):
    session, engine, lifetime = owner
    lease = session.attach(); prepare(session, lease)
    engine.release.clear()
    session.submit(lease, 'b' * 32, 'recognize', object(), 60)
    assert engine.started.wait(1)
    lifetime.active = False
    with pytest.raises(OCRServiceError): session.attach()
    deadline = time.monotonic() + 5
    while not session.close_step():
        assert time.monotonic() < deadline
    assert lifetime.closed and session.cleanup_complete and session.request is None


def test_cleanup_failure_retains_owner(owner):
    session, engine, lifetime = owner
    lease = session.attach(); prepare(session, lease)
    lifetime.active = False; engine.fail_cleanup = True
    assert session.close_step() is False
    assert session.closing and not session.cleanup_complete and not lifetime.closed
    with pytest.raises(OCRServiceError): session.attach()
    engine.fail_cleanup = False
    assert session.close_step() is True


def test_pid_and_hwnd_reuse_are_not_current_generation():
    expected = GameIdentity(20, 30, 100)
    guard = WindowGeneration(expected)
    assert guard.observe(hwnd=20, pid=30, created_at=100)
    assert not guard.observe(hwnd=20, pid=30, created_at=101)
    assert not guard.observe(hwnd=20, pid=30, created_at=100)
    guard = WindowGeneration(expected)
    guard.destroy(99)
    assert guard.observe(hwnd=20, pid=30, created_at=100)
    guard.destroy(20)
    assert not guard.observe(hwnd=20, pid=30, created_at=100)
    assert not WindowGeneration(expected).observe(hwnd=21, pid=30, created_at=100)


def test_runtime_change_cannot_create_parallel_game_model(tmp_path):
    game = GameIdentity(20, 30, 100)
    one = ServiceIdentity(str(tmp_path.resolve()), game, 'a' * 64, 'rapidocr_ppocrv6_small')
    two = ServiceIdentity(str(tmp_path.resolve()), game, 'b' * 64, 'rapidocr_ppocrv6_small')
    assert one.key == two.key and one != two


@pytest.mark.parametrize('value', [True, 0, -1, float('inf'), float('nan'), 3601])
def test_preparation_budget_is_finite(value):
    with pytest.raises(ValueError): budget(value, preparation=True)


def test_expired_client_releases_results_not_model(owner):
    session, engine, _ = owner
    now = [0.0]; session.clock = lambda: now[0]
    lease = session.attach(); prepare(session, lease)
    now[0] = 91
    assert session.status()['clients'] == 0
    assert session.prepared is not None and engine.closes == 0


def test_inference_requires_preparation(owner):
    session, _, _ = owner
    lease = session.attach()
    with pytest.raises(OCRServiceError, match='preparation'):
        session.submit(lease, 'b' * 32, 'recognize', object(), 60)


def test_authenticated_http_transport_reuses_same_model(owner, tmp_path):
    import numpy as np
    from vision.ocr_service_host import LocalServer
    from vision.ocr_service import rpc
    import json, struct, hashlib
    session, engine, _ = owner
    identity = ServiceIdentity(str(tmp_path.resolve()), GameIdentity(1, 2, 3), 'a' * 64, 'rapidocr_ppocrv6_small')
    server = LocalServer(session, identity, 'test-secret', 'e' * 32)
    thread = threading.Thread(target=server.serve_forever); thread.start()
    publication = {'port': server.server_port, 'epoch': 'e' * 32}
    try:
        with pytest.raises(OCRServiceError, match='authentication'):
            rpc(publication, '/status', {}, token='wrong')
        with pytest.raises(OCRServiceError, match='epoch'):
            rpc({**publication, 'epoch': 'f' * 32}, '/status', {}, token='test-secret')
        lease = rpc(publication, '/attach', {}, token='test-secret')['lease']
        def submit(kind, request_id, pixels=b'', shape=None):
            header = dict(lease=lease, kind=kind, request_id=request_id, timeout=120 if kind=='prepare' else 60)
            if shape is not None: header.update(shape=shape, image_sha256=hashlib.sha256(pixels).hexdigest())
            raw = json.dumps(header).encode()
            return rpc(publication, '/submit', None, token='test-secret', raw=struct.pack('!I',len(raw))+raw+pixels)
        assert submit('prepare', 'a'*32)['status'] == 'accepted'
        assert completed(session, lease, 'a'*32)['status'] == 'complete'
        pixels = np.zeros((20,40), np.uint8).tobytes()
        with pytest.raises(OCRServiceError, match='length'):
            submit('recognize','b'*32,pixels,[20,41])
        assert submit('recognize','b'*32,pixels,[20,40])['status'] == 'accepted'
        assert completed(session, lease, 'b'*32)['status'] == 'complete'
        rpc(publication, '/detach', {'lease':lease}, token='test-secret')
        assert session.status()['clients'] == 0 and engine.preparations == 1 and engine.closes == 0
    finally:
        server.shutdown(); server.server_close(); thread.join(2)


def test_cold_deadline_keeps_phase_and_separate_inference_budget(monkeypatch):
    from vision import ocr_neural as owner
    calls=[]
    def recognize(image, **kwargs):
        calls.append(kwargs)
        return dict(worker_pid=15, elapsed_ms=12, model_assets=[], model_reused=False)
    monkeypatch.setattr(owner, '_recognize_neural', recognize)
    assert owner.prepare_neural_ocr(backend='rapidocr_ppocrv6_small',command=['unused'],preparation_timeout_sec=120)['scope']=='model_preparation_only'
    owner.recognize_neural(None,backend='rapidocr_ppocrv6_small',command=['unused'])
    assert [c['timeout_sec'] for c in calls]==[120,30]
    error=owner.NeuralOCRDeadlineExceeded('preparation',{'stage':'onnxruntime_import','elapsed_s':22})
    assert 'onnxruntime_import' in owner.neural_ocr_failure_message(error)
    assert 'transport failed' not in owner.neural_ocr_failure_message(error)
    assert owner.neural_ocr_failure_details(error)['worker_progress']['stage']=='onnxruntime_import'


def test_client_stop_during_response_discards_late_success():
    from vision.ocr_service import GameOCRClient
    from vision.ocr_service_contracts import OCRServiceCancelled
    client=object.__new__(GameOCRClient)
    client.closed=False;client.lease=None;client._request_lock=threading.RLock();stopped=[False];calls=[]
    client.admission_timeout=30;client.transport_timeout=15;client.continue_on_timeout=False
    client.cancelled=lambda:stopped[0]
    def call(route, payload, **kwargs):
        calls.append(route)
        if route=='/attach':return {'lease':'lease'}
        if route=='/submit':return {'status':'accepted'}
        if route=='/poll':
            stopped[0]=True
            return {'status':'complete','report':{'text':'late'}}
        return {'status':'cancelled'}
    client._call=call
    with pytest.raises(OCRServiceCancelled):client._request('prepare',None,120)
    assert calls==['/attach','/submit','/poll','/cancel','/detach']


def test_cached_reader_survives_long_idle_without_leasing_or_reloading_model(owner,tmp_path,monkeypatch):
    import json,struct
    from types import SimpleNamespace
    from vision import ocr_service as service
    session,engine,lifetime=owner;now=[0.0];session.clock=lambda:now[0]
    identity=ServiceIdentity(str(tmp_path.resolve()),GameIdentity(1,2,3),'a'*64,'rapidocr_ppocrv6_small')
    monkeypatch.setattr(service,'read_publication',lambda _:dict(secret_ref='fake',epoch='e'*32,port=1))
    monkeypatch.setattr(service,'secrets_store',lambda:SimpleNamespace(get_secret=lambda _: 'fake'))
    routes=[];leases=[]
    def rpc(publication,route,payload,**kwargs):
        routes.append(route)
        if route=='/attach':
            lease=session.attach();leases.append(lease);return dict(lease=lease)
        if route=='/detach':session.detach(payload['lease']);return dict(status='detached')
        if route=='/cancel':return session.cancel(payload['lease'],payload['request_id'])
        if route=='/poll':return session.poll(payload['lease'],payload['request_id'],consume=payload.get('consume'))
        assert route=='/submit'
        packet=kwargs['raw'];size=struct.unpack('!I',packet[:4])[0]
        header=json.loads(packet[4:4+size])
        return session.submit(header['lease'],header['request_id'],header['kind'],None,header['timeout'])
    monkeypatch.setattr(service,'rpc',rpc)
    client=service.GameOCRClient(identity)
    try:
        assert routes==[] and session.status()['clients']==0
        now[0]=180  # First use can also occur long after constructing the reader.
        assert client.prepare(preparation_timeout_sec=120)['status']=='ready'
        assert client.lease is None and session.status()['clients']==0
        now[0]+=360  # Existing host still has its original hard 90s lease TTL.
        assert client.prepare(preparation_timeout_sec=120)['model_reused'] is True
        assert len(set(leases))==2 and routes.count('/submit')==2
        assert engine.preparations==1 and engine.closes==0 and lifetime.active
        assert session.status()['clients']==0 and session.request is None
    finally:client.close()
    with pytest.raises(service.OCRServiceCancelled):client.prepare(preparation_timeout_sec=120)
    assert len(leases)==2  # Closing cannot silently reattach a reader.


def test_concurrent_close_cancels_late_result_and_releases_only_active_lease():
    from vision.ocr_service import GameOCRClient
    from vision.ocr_service_contracts import OCRServiceCancelled
    client=object.__new__(GameOCRClient)
    client.closed=False;client.lease=None;client._request_lock=threading.RLock()
    client.admission_timeout=30;client.transport_timeout=15;client.continue_on_timeout=False
    client.cancelled=None;calls=[];entered=threading.Event();release=threading.Event();errors=[]
    def call(route,payload,**kwargs):
        calls.append(route)
        if route=='/attach':return {'lease':'active'}
        if route=='/submit':return {'status':'accepted'}
        if route=='/poll':
            entered.set();assert release.wait(3)
            return {'status':'complete','report':{'text':'late'}}
        return {'status':'cancelled'}
    client._call=call
    def request():
        try:client.prepare(preparation_timeout_sec=120)
        except BaseException as error:errors.append(error)
    worker=threading.Thread(target=request);worker.start();assert entered.wait(2)
    closer=threading.Thread(target=client.close);closer.start()
    deadline=time.monotonic()+2
    while not client.closed:
        assert time.monotonic()<deadline;time.sleep(.001)
    release.set();worker.join(3);closer.join(3)
    assert not worker.is_alive() and not closer.is_alive()
    assert len(errors)==1 and isinstance(errors[0],OCRServiceCancelled)
    assert calls==['/attach','/submit','/poll','/cancel','/detach']
    assert client.lease is None


def test_long_poll_replies_when_outcome_exists_and_bounds_running_wait(owner):
    session, engine, _ = owner
    lease = session.attach(); prepare(session, lease)
    engine.release.clear()
    session.submit(lease, 'b' * 32, 'recognize', object(), 60)
    assert engine.started.wait(1)
    started = time.monotonic()
    assert session.poll(lease, 'b' * 32, wait=.05)['status'] == 'running'
    assert time.monotonic() - started >= .04
    threading.Timer(.1, engine.release.set).start()
    started = time.monotonic()
    assert session.poll(lease, 'b' * 32, consume=True, wait=1.0)['status'] == 'complete'
    assert time.monotonic() - started < .6 and session.request is None


def test_busy_admission_waits_for_consumed_slot_without_second_model(owner):
    session, engine, _ = owner
    one, two = session.attach(), session.attach(); prepare(session, one)
    engine.release.clear()
    session.submit(one, 'b' * 32, 'recognize', object(), 60)
    assert engine.started.wait(1)
    assert session.submit(two, 'c' * 32, 'recognize', object(), 60, wait=.05)['status'] == 'busy'
    replies = []
    waiter = threading.Thread(target=lambda: replies.append(
        session.submit(two, 'c' * 32, 'recognize', object(), 60, wait=1.0)))
    waiter.start()
    engine.release.set(); assert completed(session, one, 'b' * 32)['status'] == 'complete'
    waiter.join(2)
    assert replies == [{'status': 'accepted', 'request_id': 'c' * 32}]
    assert completed(session, two, 'c' * 32)['status'] == 'complete' and engine.inferences == 2


def test_game_close_wakes_long_poll_waiter(owner):
    session, engine, lifetime = owner
    lease = session.attach(); prepare(session, lease)
    engine.release.clear()
    session.submit(lease, 'b' * 32, 'recognize', object(), 60)
    assert engine.started.wait(1)
    errors = []
    def wait():
        try: session.poll(lease, 'b' * 32, wait=1.0)
        except OCRServiceError as error: errors.append(error)
    waiter = threading.Thread(target=wait); waiter.start()
    time.sleep(.05); lifetime.active = False
    started = time.monotonic()
    while not session.close_step():
        assert time.monotonic() - started < 3
    waiter.join(2)
    assert not waiter.is_alive() and len(errors) == 1 and 'revoked' in str(errors[0])


@pytest.mark.parametrize('payload', [{'wait_ms': 1001}, {'wait_ms': -1}, {'wait_ms': True},
                                     {'wait_ms': 1.5}, {'wait_ms': '10'}])
def test_host_wait_is_a_bounded_integer(payload):
    from vision.ocr_service_contracts import wait_field
    with pytest.raises(ValueError, match='wait_ms'): wait_field(payload)
    assert wait_field({}) == 0 and wait_field({'wait_ms': 1000}) == 1.0


def _http_owner(owner, tmp_path, monkeypatch, handler=None, idle_timeout=None, **client_options):
    from types import SimpleNamespace
    from vision import ocr_service as service
    from vision.ocr_service_host import LocalServer
    session, engine, _ = owner
    identity = ServiceIdentity(str(tmp_path.resolve()), GameIdentity(1, 2, 3), 'a' * 64, 'rapidocr_ppocrv6_small')
    server = LocalServer(session, identity, 'test-secret', 'e' * 32)
    if handler is not None: server.RequestHandlerClass = handler
    if idle_timeout is not None: server.idle_timeout = idle_timeout
    accepted = []
    original = server.get_request
    def counted():
        connection = original(); accepted.append(connection[1]); return connection
    server.get_request = counted
    thread = threading.Thread(target=server.serve_forever); thread.start()
    publication = dict(identity=identity.to_dict(), port=server.server_port, epoch='e' * 32, secret_ref='fake')
    monkeypatch.setattr(service, 'read_publication', lambda _: publication)
    monkeypatch.setattr(service, 'secrets_store', lambda: SimpleNamespace(get_secret=lambda _: 'test-secret'))
    client = service.GameOCRClient(identity, **client_options)
    def stop():
        client.close(); server.shutdown(); server.server_close(); thread.join(2)
    return client, accepted, publication, stop


def test_kept_connection_long_polls_one_request_without_client_sleep(owner, tmp_path, monkeypatch):
    import numpy as np
    from vision import ocr_service as service
    session, engine, _ = owner
    client, accepted, _, stop = _http_owner(owner, tmp_path, monkeypatch)
    try:
        client.prepare(preparation_timeout_sec=120)
        sleeps = []; real_sleep = time.sleep
        monkeypatch.setattr(service.time, 'sleep', lambda s: (sleeps.append(s), real_sleep(s)))
        engine.release.clear(); threading.Timer(.15, engine.release.set).start()
        before = len(accepted)
        assert client._request('recognize', np.zeros((24, 36), np.uint8), 60.0) == {'text': 'fake result'}
        assert len(accepted) - before == 1 and sleeps == []
        assert client._connection is None and client.lease is None
        assert session.status()['clients'] == 0 and engine.preparations == 1
    finally:
        stop()


def test_client_stall_between_calls_reopens_idle_kept_connection(owner, tmp_path, monkeypatch):
    # The host drops an idle kept stream; a warning callback may stall longer.
    import numpy as np
    from vision import ocr_service as service
    session, engine, _ = owner
    monkeypatch.setattr(service, 'KEEPALIVE_IDLE_S', .05)
    warnings = []
    def warning(details):
        warnings.append(details['kind']); time.sleep(.4)
    client, accepted, _, stop = _http_owner(owner, tmp_path, monkeypatch, idle_timeout=.2,
                                            cancelled=lambda: False, warning=warning, continue_on_timeout=True)
    try:
        client.prepare(preparation_timeout_sec=120)
        engine.release.clear(); threading.Timer(1.6, engine.release.set).start()
        assert client._request('recognize', np.zeros((24, 36), np.uint8), 1.0) == {'text': 'fake result'}
        assert warnings and warnings[0] == 'inference'
        assert session.status()['clients'] == 0 and engine.inferences == 1
    finally:
        stop()


def test_legacy_host_without_features_keeps_sleep_polling(owner, tmp_path, monkeypatch):
    import numpy as np
    from vision import ocr_service as service
    from vision.ocr_service_host import Handler
    class LegacyHandler(Handler):
        protocol_version = 'HTTP/1.0'
        def control(self, payload):
            payload.pop('wait_ms', None)  # The old host ignored unknown fields.
            result = super().control(payload)
            if self.path == '/attach': result = {'lease': result['lease']}
            return result
    session, engine, _ = owner
    client, accepted, _, stop = _http_owner(owner, tmp_path, monkeypatch, LegacyHandler)
    try:
        client.prepare(preparation_timeout_sec=120)
        sleeps = []; real_sleep = time.sleep
        monkeypatch.setattr(service.time, 'sleep', lambda s: (sleeps.append(s), real_sleep(s)))
        engine.release.clear(); threading.Timer(.15, engine.release.set).start()
        assert client._request('recognize', np.zeros((24, 36), np.uint8), 60.0) == {'text': 'fake result'}
        assert sleeps and set(sleeps) == {service.LEGACY_POLL_SLEEP_S}
        assert session.status()['clients'] == 0
    finally:
        stop()


def test_error_reply_closes_kept_connection_and_next_call_reconnects(owner, tmp_path, monkeypatch):
    import http.client
    from vision.ocr_service import rpc
    client, accepted, publication, stop = _http_owner(owner, tmp_path, monkeypatch)
    connection = http.client.HTTPConnection('127.0.0.1', publication['port'], timeout=5)
    try:
        with pytest.raises(OCRServiceError, match='authentication'):
            rpc(publication, '/status', {}, token='wrong', connection=connection)
        assert connection.sock is None
        assert rpc(publication, '/status', {}, token='test-secret', connection=connection)['epoch'] == 'e' * 32
        assert rpc(publication, '/status', {}, token='test-secret', connection=connection)['epoch'] == 'e' * 32
        assert len(accepted) == 2  # The rejected stream plus one reused stream.
    finally:
        connection.close(); stop()


def test_unreachable_occupied_owner_never_spawns_duplicate(tmp_path,monkeypatch):
    import json
    from project_core.locking import AdvisoryFileLock
    from vision import ocr_service as service
    identity=ServiceIdentity(str(tmp_path.resolve()),GameIdentity(1,2,3),'a'*64,'rapidocr_ppocrv6_small')
    publication=dict(identity=identity.to_dict(),port=1,epoch='e'*32,secret_ref='fake')
    (tmp_path/'connection.json').write_text(json.dumps(publication),encoding='utf-8')
    monkeypatch.setattr(service,'service_directory',lambda _:tmp_path)
    def unavailable(*a,**kw):raise ConnectionRefusedError('fixture')
    monkeypatch.setattr(service,'rpc',unavailable)
    from screph_process import windows_broker_launch
    monkeypatch.setattr(windows_broker_launch,'launch_brokered_process',lambda *a,**kw:pytest.fail('duplicate host launch'))
    with AdvisoryFileLock(tmp_path/'owner.lock'):
        with pytest.raises(OCRServiceError,match='still owns'):
            service.ensure_service(identity,command=['unused'])


def test_exited_owner_with_another_runtime_is_retired_live_one_refuses(tmp_path,monkeypatch):
    """Threads/device changed between runs: the old owner's publication no
    longer matches. An exited owner is confirmed and retired and a new host launches; a live
    one refuses the changed runtime."""
    import json
    from project_core.locking import AdvisoryFileLock
    from vision import ocr_service as service
    old=ServiceIdentity(str(tmp_path.resolve()),GameIdentity(1,2,3),'a'*64,'rapidocr_ppocrv6_small')
    new=ServiceIdentity(str(tmp_path.resolve()),GameIdentity(1,2,3),'b'*64,'rapidocr_ppocrv6_small')
    (tmp_path/'connection.json').write_text(json.dumps(dict(identity=old.to_dict(),port=1,epoch='e'*32,
                                                            secret_ref='fake',host_pid=1)),encoding='utf-8')
    monkeypatch.setattr(service,'service_directory',lambda _:tmp_path)
    with AdvisoryFileLock(tmp_path/'owner.lock'):
        with pytest.raises(OCRServiceError,match='still running'):
            service.ensure_service(new,command=['unused'],startup_timeout_sec=1)
    assert (tmp_path/'connection.json').exists()
    confirmed,launched=[],[]
    monkeypatch.setattr(service,'_confirm_previous_exit',lambda directory,publication:confirmed.append(publication))
    from screph_process import windows_broker_launch
    def launch(*a,**kw):
        launched.append(a)
        raise RuntimeError('fixture stops after the launch decision')
    monkeypatch.setattr(windows_broker_launch,'launch_brokered_process',launch)
    with pytest.raises(RuntimeError,match='fixture'):
        service.ensure_service(new,command=['unused'],startup_timeout_sec=1)
    assert confirmed and confirmed[0]['epoch']=='e'*32 and launched
    assert not (tmp_path/'connection.json').exists() and (tmp_path/('connection-retired-'+'e'*32+'.json')).exists()

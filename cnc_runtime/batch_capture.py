"""Process isolation for the shared UI Worker; bounded native-driver teardown."""

if __name__ == "__main__":  # before every other project import: a loaded module cannot be replaced
    try:
        from runtime.program_changes.startup import activate_worker
    except ModuleNotFoundError:
        pass  # an exported CNC Runtime has no received changes
    else:
        activate_worker()

import base64
import copy
import json
import pickle
import zlib
import sys
import threading
import time
from pathlib import Path
from PySide6 import QtCore

MAX_LINE_BYTES=16*1024*1024
MAX_FRAME_BYTES=64*1024*1024


def decode_frame(line):
    if len(line)>MAX_LINE_BYTES:raise ValueError("frame line exceeds limit")
    data=base64.b64decode(line,validate=True)
    if len(data)>MAX_FRAME_BYTES:raise ValueError("oversized frame")
    # Private pipe from our own child, never an external/network input.
    return pickle.loads(data)


class Capture(QtCore.QObject):
    result=QtCore.Signal(object)
    failed=QtCore.Signal(str,int)
    inspection=QtCore.Signal(object)
    def __init__(self,parent=None):
        super().__init__(parent)
        self.process=QtCore.QProcess(self);
        env=QtCore.QProcessEnvironment.systemEnvironment();env.insert("OPENBLAS_NUM_THREADS","1");env.insert("OMP_NUM_THREADS","1");self.process.setProcessEnvironment(env)
        self.process.setWorkingDirectory(str(Path(__file__).resolve().parent.parent))
        self.process.readyReadStandardOutput.connect(self.read)
        self.process.readyReadStandardError.connect(self.read_error)
        self.stderr_tail=b"";self.stop_status="idle";self.halting=False
        self.process.finished.connect(self.finished)
        self.process.started.connect(self.send_once)
        self.process.errorOccurred.connect(self.error)
        self.shutdown_history=[];self.run_id=0;self.buffer=bytearray();self.pending=None;self.scene="normal";self.generation=0;self.stopped=False
        self.active_source=None;self.initial_sent=False;self.source_healthy=True
        self.failed.connect(lambda *_:setattr(self,'source_healthy',False))
        self.stop_event=self
    def start(self):pass
    def inspect_next(self):
        if not self.isRunning() or self.halting:raise ValueError('Сначала подключите живой источник')
        self.process.write(b'{"inspect":true}\n')
    def configure(self,profile,params,generation):
        self.generation=generation;self.stopped=True
        self.pending=None
        self.halt()
    def source(self,kind,value,generation,profile,params):
        from dataclasses import asdict
        self.generation=generation;self.stopped=False
        data=dict(kind=kind,value=value,generation=generation,profile=profile.to_dict(),params=asdict(params),scene=self.scene)
        source_key=(kind,value,self.scene)
        if (kind in ('camera','video','demo','batch_demo','perspective') and self.source_healthy and self.isRunning()
                and not self.halting and source_key==self.active_source):
            if not self.initial_sent:
                self.initial=json.dumps(data).encode()+b'\n'
            else:
                update={k:data[k] for k in ('generation','profile','params')}
                self.process.write(json.dumps({'configure':update}).encode()+b'\n')
            return
        self.pending=data
        if self.isRunning():self.halt()
        else:self.launch()
    def launch(self):
        if self.pending is None or self.stopped:return
        data=self.pending;self.pending=None;self.buffer=bytearray()
        self.stderr_tail=b"";self.stop_status="running";self.halting=False
        self.active_source=(data['kind'],data['value'],data['scene']);self.initial_sent=False;self.source_healthy=True
        self.initial=json.dumps(data).encode()+b"\n";self.run_id+=1
        self.process.start(sys.executable,["-B","-m","cnc_runtime.batch_capture"])
    def send_once(self):
        self.process.write(self.initial);self.initial_sent=True
    def halt(self):
        if self.isRunning() and not self.halting:
            self.halting=True;self.stop_status="eof_requested"
            self.process.closeWriteChannel()
            token=self.run_id
            # Import/startup (8 s), in-flight frame (3 s), processor EOF/drain (3 s).
            QtCore.QTimer.singleShot(15000,lambda:self.escalate(token))
    def escalate(self,token):
        if token!=self.run_id or not self.isRunning():return
        self.stop_status="terminate_required"
        self.failed.emit("Capture: EOF grace истёк; принудительный terminate",self.generation)
        self.process.terminate()
        QtCore.QTimer.singleShot(1000,lambda:self.kill() if token==self.run_id else None)
    def kill(self):
        if self.isRunning():
            self.stop_status="kill_required"
            self.failed.emit("Capture: terminate не завершил процесс; принудительный kill",self.generation)
            self.process.kill()
    def set(self):
        self.stopped=True;self.pending=None;self.halt()
    def isRunning(self):return self.process.state()!=QtCore.QProcess.NotRunning
    def read_error(self):
        self.stderr_tail=(self.stderr_tail+bytes(self.process.readAllStandardError()))[-8192:]
    def finished(self,code,status):
        self.read_error()
        if self.stop_status=="eof_requested":
            self.stop_status="stopped" if code==0 and status==QtCore.QProcess.NormalExit else "stop_failed"
        self.shutdown_history.append({"run_id":self.run_id,"status":self.stop_status,"exit_code":code,"normal_exit":status==QtCore.QProcess.NormalExit})
        if not self.stopped and self.pending is not None:self.launch()
        elif not self.stopped:self.failed.emit("Capture завершился: "+self.stderr_tail.decode(errors="replace")[-2000:],self.generation)
    def error(self,error):
        if error==QtCore.QProcess.FailedToStart:self.failed.emit(self.process.errorString(),self.generation)
    def read(self):
        # QProcess can deliver a multi-megabyte observation in many small chunks.
        # The retained prefix has already been checked for delimiters. Append in
        # place and scan only new bytes; repeated immutable concatenation and
        # rescanning used quadratic GUI time before the frame could be validated.
        scan_from=len(self.buffer)
        self.buffer.extend(bytes(self.process.readAllStandardOutput()))
        consumed=0
        newest=None
        while (end:=self.buffer.find(b"\n",scan_from))>=0:
            line=bytes(self.buffer[consumed:end])
            consumed=scan_from=end+1
            try:
                # Only a private child of this process supplies this protocol.
                kind,payload=decode_frame(line)
                if kind=="result":newest=payload
                elif kind=='inspection':self.inspection.emit(payload)
                else:newest=None;self.failed.emit(*payload)
            except Exception as e:
                self.failed.emit("Capture protocol: "+str(e),self.generation)
                self.buffer.clear();self.set();return
        if consumed:del self.buffer[:consumed]
        # Deliver only the newest complete observation, never replay a queued
        # stale frame before a fresher one already available. Acquisition time is untouched.
        if newest is not None:
            if newest[0]==self.generation:self.source_healthy=True
            self.result.emit(newest)
        if len(self.buffer)>MAX_LINE_BYTES:
            self.failed.emit("Capture protocol: unterminated frame exceeds limit",self.generation)
            self.buffer.clear();self.set()

def child():
    import cv2
    cv2.setNumThreads(1)
    from .capture_worker import Worker
    from .calibration import Profile
    from .vision import Parameters
    config=json.loads(sys.stdin.buffer.readline())
    app=QtCore.QCoreApplication([])
    worker=Worker();worker.scene=config["scene"]
    output_lock=threading.Lock()
    def send(kind,payload):
        if kind=="result" and payload[2] is not None:payload[2].pipeline_timing["encoding_started"]=time.monotonic()
        raw=pickle.dumps((kind,payload),protocol=4)
        with output_lock:
            sys.stdout.buffer.write(base64.b64encode(raw)+b"\n");sys.stdout.buffer.flush()
    worker.result.connect(lambda payload:send("result",payload),QtCore.Qt.DirectConnection)
    worker.failed.connect(lambda message,generation:send("error",(message,generation)))
    worker.inspection.connect(lambda payload:send('inspection',payload))
    worker.source(config["kind"],config["value"],config["generation"],Profile.from_dict(config["profile"]),Parameters(**config["params"]))
    worker.start()
    def configure_until_eof():
        generation=config['generation']
        try:
            while line:=sys.stdin.buffer.readline(MAX_LINE_BYTES+1):
                if len(line)>MAX_LINE_BYTES:raise ValueError('Capture configuration exceeds limit')
                message=json.loads(line)
                if message=={'inspect':True}:
                    worker.inspect_next();continue
                if set(message)!={'configure'}:raise ValueError('Unknown capture command')
                update=message['configure']
                if set(update)!={'generation','profile','params'} or type(update['generation']) is not int or update['generation']<=generation:
                    raise ValueError('Invalid capture configuration generation')
                p=Profile.from_dict(update['profile']);params=Parameters(**update['params'])
                generation=update['generation'];worker.configure(p,params,generation)
        except Exception as error:
            send('error',(str(error),generation))
        finally:worker.stop_event.set()
    threading.Thread(target=configure_until_eof,daemon=True).start()
    timer=QtCore.QTimer();timer.timeout.connect(lambda:app.quit() if not worker.isRunning() else None);timer.start(50)
    app.exec()
if __name__=="__main__":child()

"""One owned receiver process for an explicitly accepted immutable proposal."""
import json
import math
import sys
import time
from pathlib import Path
from PySide6 import QtCore

class ApplyWorker(QtCore.QObject):
    result=QtCore.Signal(object)
    ready=QtCore.Signal()
    def __init__(self,request,parent):
        super().__init__(parent);self.request=request;self.sent=False;self.done=False
        self.process=QtCore.QProcess(self);self.process.setWorkingDirectory(str(Path(__file__).resolve().parent.parent))
        self.buffer=b"";self.started_at=time.monotonic();self.ready_at=None;self.staged=False
        self.process.readyReadStandardOutput.connect(self.read_output)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.failed)
        self.timer=QtCore.QTimer(self);self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.timeout)
    def start(self):
        self.timer.start(30000)
        self.process.start(sys.executable,["-B","-m","cnc_runtime.apply_bridge","--ready"])
    def isRunning(self):
        return not self.done
    def read_output(self):
        self.buffer+=bytes(self.process.readAllStandardOutput())
        if len(self.buffer)>65536:self.abort("Receiver response exceeds limit");return
        while self.ready_at is None and b"\n" in self.buffer:
            line,self.buffer=self.buffer.split(b"\n",1)
            try:
                message=json.loads(line)
                if not self.staged:
                    if message!={"boot":1}:raise ValueError("Invalid receiver startup")
                    self.process.write(json.dumps({'prepare':self.request}).encode('utf-8')+b'\n')
                    self.staged=True
                    continue
                if message!={"prepared":1,"revision":self.request['revision'],"sha256":self.request['sha256'],"target":self.request['target']}:
                    raise ValueError("Receiver did not stage the selected immutable program: "+str(message))
            except Exception as e:
                self.abort(str(e));return
            self.ready_at=time.monotonic();self.ready.emit()
    def dispatch(self,request):
        if self.done or self.sent or self.ready_at is None:raise ValueError("Receiver not ready / already dispatched")
        if any(request[key]!=self.request[key] for key in ('revision','sha256','target')):
            raise ValueError("Commit differs from staged program or target")
        now=time.monotonic();remaining=request['valid_until_monotonic']-now
        if not math.isfinite(remaining) or remaining>.8:raise ValueError('Invalid commit freshness deadline')
        # Leave time for pipe delivery and the receiver's final freshness/file
        # checks. A nearly expired observation must wait for another matching
        # frame BEFORE any commit is sent, never retry an unknown external effect.
        if remaining<.1:return False
        self.sent=True;self.request=request
        self.sent_at=now
        commit={k:request[k] for k in ('revision','sha256','target','valid_until_monotonic')}
        self.process.write(json.dumps({'commit':commit}).encode("utf-8")+b'\n');self.process.closeWriteChannel()
        return True
    def complete(self,result):
        if self.done:return
        self.done=True;self.timer.stop()
        result.update(revision=self.request["revision"],
                      target=self.request["target"],
                      dispatched_monotonic=getattr(self,'sent_at',None),
                      startup_seconds=None if self.ready_at is None else self.ready_at-self.started_at)
        self.result.emit(result)
    def finished(self,code,*_):
        self.read_output()
        if self.done:return
        try:result=json.loads(self.buffer)
        except Exception as e:result={"status":"unknown_or_not_performed","loaded":False,"error":str(e)}
        result["exit_code"]=code;self.complete(result)
    def failed(self,error):
        if error==QtCore.QProcess.FailedToStart:self.abort(self.process.errorString())
    def timeout(self):
        self.abort("Receiver timeout")
    def abort(self,reason):
        self.complete({"status":"unknown_or_not_performed","loaded":False,"error":reason})
        self.process.closeWriteChannel()
        if self.process.state()!=QtCore.QProcess.NotRunning and not self.process.waitForFinished(1500):
            self.process.kill();self.process.waitForFinished(2000)
    def cancel(self):
        self.abort("Apply отменён при закрытии; повтор этой ревизии запрещён")

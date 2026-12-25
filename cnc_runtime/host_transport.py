"""Optional stdlib-only screph.process.v1 transport; no Screph dependency.

Only Stop is accepted. EOF, malformed or oversized input revoke the owned GUI.
Normal window close still owns camera/worker/Apply drain before terminal.
"""
import json
import sys
import threading

PROTOCOL="screph.process.v1"


class HostTransport:
    def __init__(self,app):
        from PySide6 import QtCore
        self.app=app;self.stop=threading.Event();self.reason=None
        self.output=sys.stdout
        # stdout is reserved for protocol; incidental application prints go to stderr.
        sys.stdout=sys.stderr
        self.timer=QtCore.QTimer(app);self.timer.timeout.connect(self.poll);self.timer.start(50)
        threading.Thread(target=self.listen,name="cnc-host-stop",daemon=True).start()
        self.emit("ready",{"application":"CNC Runtime","actuation":"operator-controlled; Start does not Apply or move machine"})
    def emit(self,kind,payload):
        try:
            self.output.write(json.dumps({"protocol":PROTOCOL,"type":kind,"payload":payload},ensure_ascii=True)+"\n");self.output.flush()
        except (OSError,BrokenPipeError):
            self.reason="host output disconnected";self.stop.set()
    def listen(self):
        try:
            line=sys.stdin.buffer.readline(8193)
            if not line:self.reason="host EOF"
            else:
                doc=json.loads(line)
                if len(line)>8192 or set(doc)!={"protocol","type","payload"} or doc["protocol"]!=PROTOCOL or doc["type"]!="stop" or not isinstance(doc["payload"],dict) or set(doc["payload"])!={"reason"} or not isinstance(doc["payload"]["reason"],str):
                    raise ValueError("unsupported host input")
                self.reason=doc["payload"]["reason"]
        except Exception:
            self.reason="invalid host input"
        self.stop.set()
    def poll(self):
        if self.stop.is_set():
            self.timer.setInterval(250)
            # closeEvent implementations revoke proposals and retain ownership until drain.
            for window in self.app.topLevelWidgets():
                revoke=getattr(window,"automatic_revoke",None)
                if callable(revoke):revoke()
                window.close()
    def finish(self,code):
        self.timer.stop()
        self.emit("terminal",{"status":"cancelled" if self.stop.is_set() else ("succeeded" if code==0 else "failed"),"summary":self.reason or "CNC GUI closed after owner drain; this is not a machine emergency stop","result":{"exit_code":code,"machine_emergency_stop":False}})
        sys.stdout=self.output

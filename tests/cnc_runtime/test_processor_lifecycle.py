import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
import numpy as np
from cnc_runtime.vision_processor import Processor,inspect_processor
from vision_fixtures import identity


class Lifecycle(unittest.TestCase):
    def package(self,code):
        root=Path(__file__).resolve().parents[1]
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);p=Path(temp.name)
        data=code.encode();(p/'processor.py').write_bytes(data)
        m={'schema':'cncvision.processor.v1','entrypoint':{'module':'processor','callable':'process'},
           'input':{'shape':[30,40,3]},'outputs':[],
           'files':[{'path':'processor.py','size':len(data),'sha256':hashlib.sha256(data).hexdigest()}]}
        (p/'runtime-vision.json').write_text(json.dumps(m),encoding='utf-8')
        return p,inspect_processor(p)[1]
    def test_import_reason_retained(self):
        root,digest=self.package('import dependency_that_does_not_exist_cnc_runtime\n')
        with self.assertRaisesRegex(ValueError,'dependency_that_does_not_exist_cnc_runtime'):
            Processor(root,digest,{},sys.executable,True,required=())
    def test_descendant_is_drained_on_close(self):
        root,digest=self.package("import subprocess,sys\nchild=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'])\ndef process(frame,context):return {}\n")
        p=Processor(root,digest,{},sys.executable,True,required=());self.addCleanup(p.close)
        # Query descendants only for verification; lifecycle owns an OS Job/session.
        import psutil
        children=psutil.Process(p.pid).children(recursive=True);self.assertGreaterEqual(len(children),1)
        p.close()
        for child in children:
            try:child.wait(timeout=2)
            except psutil.TimeoutExpired:self.fail('Processor descendant survived Stop: '+str(child.pid))
        self.assertIsNotNone(p.process.poll())

if __name__=='__main__':unittest.main()

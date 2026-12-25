"""One verified still of optional nesting, separate from the simple live process."""
import json
from hashlib import sha256
from pathlib import Path
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QDialog,QVBoxLayout,QLabel
from application_test_lab.runtime_cleanup import register_runtime_cleanup
from .module_workflow import Cleanup,check
from .screenshots import capture,document,flush
from .demo import begin,finish


def workflow(ex):
    if not hasattr(ex,'recording'):
        from cnc_runtime.multi_ui import Window
        from .batch_reference import verify_program
        from .nesting_reference import verify_nesting
        window=Window(demo=True);register_runtime_cleanup(ex,Cleanup(window))
        window.resize(1366,768);window.show()
        yield ex.wait(lambda:window.batch.prepared is not None or bool(window.prepare_error),'Optional nesting illustration calculated',180)
        if window.prepare_error:raise AssertionError(window.prepare_error)
        prepared=window.batch.prepared
        check(ex,'Illustration uses the native solver',True,'solver_version' in prepared['manifest']['packing'])
        verify_program(prepared);geometry=verify_nesting(prepared)
        check(ex,'Illustration shows several products on one stock',True,max(geometry['items_per_stock'].values())>=2)
        yield ex.wait(lambda:window.displayed_revision==prepared['revision'],'Optional arrangement painted',10)
        path=ex.output/'nesting-illustration.png'
        capture(ex,window.canvas,path)
        document(ex,ex.output/'nesting-illustration.json',{k:v for k,v in prepared.items() if k!='fixture_preview'})
        window.close();yield ex.wait(lambda:not window.running(),'Illustration workers drained',20)
        yield from flush(ex)
        ex.final_evidence['nesting_illustration']={'file':str(path),'sha256':sha256(path.read_bytes()).hexdigest(),
            'geometry':geometry,'kind':'actual_runtime_canvas_still','program_sha256':prepared['sha256']}
        return
    prior=json.loads(Path(ex.parameters['verified_report']).read_text(encoding='utf-8'))
    row=prior['results'][0]['evidence']['nesting_illustration'];path=Path(row['file'])
    if row['kind']!='actual_runtime_canvas_still' or sha256(path.read_bytes()).hexdigest()!=row['sha256']:
        raise ValueError('Nesting illustration does not match the verified canvas')
    image=QImage(str(path))
    if image.isNull():raise ValueError('Nesting illustration is not an image')
    from cnc_runtime.viewport import ImageViewport
    dialog=QDialog(ex.selector);dialog.setWindowTitle(QCoreApplication.translate('CNCNestingIllustration','Пример дополнительной компоновки'))
    layout=QVBoxLayout(dialog);caption=QLabel(QCoreApplication.translate('CNCNestingIllustration','Компоновку можно включить отдельно · снимок рассчитанного результата'))
    caption.setWordWrap(True);layout.addWidget(caption)
    view=ImageViewport(dialog);view.set_image(image);layout.addWidget(view,1)
    dialog.resize(1366,850);dialog.showMaximized();ex.defer(dialog.close)
    from .presentation import image_point,cue_at
    from cnc_runtime.multi import profile
    prepared=json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
    items=prepared['manifest']['items']
    # Point to actual products in the saved solver result, through the same
    # calibration and the original canvas letterboxing, never invented marks.
    import numpy as np
    from .batch_reference import rotation
    points=[]
    for item in items[:3]:
        pose=item['pose'];local=np.asarray(item['placement']['local'][:2],float)
        points.append(local@rotation(pose['angle']).T+[pose['x'],pose['y']])
    yield from begin(ex,'module_nesting_image',dialog,target=view)
    for i,xy in enumerate(profile().calibration.transform(np.asarray(points),True)):
        yield from cue_at(ex,i/len(points))
        yield from image_point(ex,view,xy,captured_source_size=(1200,800))
    yield from finish(ex)
    ex.final_evidence['nesting_illustration']=row
    ex.set_host(ex.selector);dialog.close()

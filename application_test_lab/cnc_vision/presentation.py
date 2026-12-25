"""Contextual, read-only illustration of the verified CNC workflow."""
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtWidgets import QAbstractItemView, QGraphicsView
import cv2
import numpy as np

from .demo import begin, finish


def point(ex, widget, *, position=None):
    if not hasattr(ex, 'recording'):
        return
    yield from ex.presentation.point(widget, position=position, allow_disabled=True)
    current=ex.recording.current or getattr(ex,'demo_scene',None)
    if current:
        ex.final_evidence.setdefault('narration_cues', []).append({
            'scene':current['id'], 'target':widget.objectName() or type(widget).__name__,
            'at_s':ex.clock.elapsed()-current['start'], 'kind':'point'})


def cue_at(ex, fraction):
    """Distribute meaningful targets across the actual prerecorded utterance."""
    if not hasattr(ex,'recording'):return
    current=ex.recording.current or getattr(ex,'demo_scene',None)
    if not current:return
    duration=ex.demo_narration._expected_duration_s or 0.
    deadline=current['start']+duration*fraction
    yield ex.wait(lambda:ex.clock.elapsed()>=deadline,'Illustrated narration cue',60)


def show(ex, key, host, targets):
    if not hasattr(ex, 'recording'):
        return
    targets=list(targets)
    if not targets:raise ValueError('An explanatory beat needs a visible target')
    yield from begin(ex,key,host,target=targets[0])
    for i,widget in enumerate(targets):
        yield from cue_at(ex,i/len(targets))
        yield from point(ex,widget)
    yield from finish(ex)


def tab(ex, tabs, index):
    if hasattr(ex,'recording'):
        yield from ex.presentation.click(tabs.tabBar(),position=lambda:tabs.tabBar().tabRect(index).center())


def image_point(ex, view, xy, *, captured_source_size=None):
    """Map image coordinates through the actual displayed transform."""
    if not hasattr(ex,'recording'):return
    if isinstance(view,QGraphicsView):
        yield from point(ex,view.viewport(),position=lambda:view.mapFromScene(QPointF(*map(float,xy))))
        return
    def position():
        size=view.image.size();x,y=map(float,xy)
        if captured_source_size:
            # A saved canvas includes its original letterboxing.
            sw,sh=captured_source_size;scale=min(size.width()/sw,size.height()/sh)
            x=(size.width()-sw*scale)/2+x*scale;y=(size.height()-sh*scale)/2+y*scale
        rect=view.image_rect()
        return QPoint(round(rect.x()+x/size.width()*rect.width()),round(rect.y()+y/size.height()*rect.height()))
    yield from point(ex,view,position=position)


def centres(mask, count=3):
    count_labels, _, stats, points=cv2.connectedComponentsWithStats(np.asarray(mask>0,np.uint8),8)
    order=sorted(range(1,count_labels),key=lambda i:-stats[i,cv2.CC_STAT_AREA])
    return [points[i] for i in order[:count]]


def mask_result(ex, key, popup, mask):
    if not hasattr(ex,'recording'):return
    yield from begin(ex,key,popup,target=popup.viewer)
    points=centres(mask)
    for i,xy in enumerate(points):
        yield from cue_at(ex,i/len(points))
        yield from image_point(ex,popup.viewer,xy)
    yield from finish(ex)


def world_points(ex,key,window,points):
    if not hasattr(ex,'recording'):return
    yield from begin(ex,key,window,target=window.canvas)
    for i,xy in enumerate(window.p.calibration.transform(np.asarray(points,float),True)):
        yield from cue_at(ex,i/len(points))
        yield from image_point(ex,window.canvas,xy)
    yield from finish(ex)


def methods(ex):
    """Inspect real catalogue rows without executing or replacing a method."""
    from application_test_lab.ros_film.workflow_actions import NativeQtActions
    actions=ex.presentation if hasattr(ex,'recording') else NativeQtActions(ex)
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE
    combo=ex.panel.single_method_box
    yield from point(ex,combo)
    yield from actions.key(combo,Qt.Key_F4)
    view=combo.view()
    yield ex.wait(view.isVisible,'Processing catalogue is open for explanation',5)
    try:
        for key,scene in [('Color','method_color'),('Contours','method_contours'),
                          ('Before-After-Diff','method_difference'),('Seg-GrabCut','method_segmentation')]:
            row=combo.findData(key,MODE_KEY_ROLE)
            if row<0:raise AssertionError('Missing processing catalogue item: '+key)
            index=combo.model().index(row,combo.modelColumn(),combo.rootModelIndex())
            view.scrollTo(index,QAbstractItemView.PositionAtCenter)
            yield ex.settle()
            ex.check('Explained catalogue row is visible: '+key,True,
                     view.viewport().rect().contains(view.visualRect(index)),
                     matches=view.viewport().rect().contains(view.visualRect(index)))
            yield from begin(ex,scene,ex.selector,target=view.viewport(),activate=False)
            yield from point(ex,view.viewport(),position=lambda index=index:view.visualRect(index).center())
            yield from finish(ex)
    finally:
        # No menu selection: leave the current authored operation intact.
        if hasattr(ex,'recording'):ex.cursor.set_host(ex.selector)
        combo.hidePopup()


def runtime_ready(ex,window):
    points=[[i['pose']['x'],i['pose']['y']] for i in window.batch.prepared['manifest']['items']]
    yield from world_points(ex,'module_ready',window,points[:3])
    if hasattr(ex,'recording'):
        yield from begin(ex,'module_fixtures',window,target=window.canvas)
        for i,xy in enumerate(centres(window.batch.last.obstacle_mask.fixture,2)):
            yield from cue_at(ex,i/2)
            yield from image_point(ex,window.canvas,xy)
        yield from finish(ex)


def runtime_zones(ex,window):
    if not hasattr(ex,'recording'):return
    yield from begin(ex,'module_zones_result',window,target=window.canvas)
    for i,xy in enumerate(centres(window.batch.last.obstacle_mask.material,2)):
        yield from cue_at(ex,i/2)
        yield from image_point(ex,window.canvas,xy)
    yield from finish(ex)


def runtime_settings(ex,window):
    if not hasattr(ex,'recording'):return
    from PySide6.QtWidgets import QTabWidget,QAbstractButton
    tabs=window.setup.findChild(QTabWidget)
    yield from show(ex,'module_setup',window.setup,[window.device,window.setup.findChild(QAbstractButton,'batchCamera')])
    yield from tab(ex,tabs,1)
    yield from show(ex,'module_height',window.setup,[window.height_input,window.radius,window.allowed_angles])
    yield from tab(ex,tabs,4)
    yield from show(ex,'module_receiver',window.setup,[window.receiver,window.setup.findChild(QAbstractButton,'cncReceiverFolder')])
    yield from tab(ex,tabs,0)
    yield from show(ex,'module_save_setup',window.setup,[window.setup.findChild(QAbstractButton,'cncSaveWorkflow')])

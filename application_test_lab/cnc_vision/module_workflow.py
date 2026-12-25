"""Live module qualification. No model requests, authoring or replayed results."""
import json
import copy
from hashlib import sha256
from pathlib import Path
from PySide6.QtWidgets import QAbstractButton,QPushButton,QTabWidget
from application_test_lab.ros_film.workflow_actions import NativeQtActions,NativePanelFocus
from application_test_lab.runtime_cleanup import register_runtime_cleanup
from .screenshots import capture,document,flush
from .demo import begin,finish


class Cleanup:
    def __init__(self,window):self.window=window
    def cleanup_ready(self):
        self.window.setup.close();self.window.close()
        return not self.window.running()
    def cleanup_evidence(self):
        return {"cleanup_complete":not self.window.running(),"drain":self.window.drain_result,
                "capture":self.window.worker.shutdown_history,"receipt":self.window.receipt,"state":self.window.state()}


def check(ex,label,expected,actual):
    ex.check(label,expected,actual,matches=expected==actual)


def workflow(ex):
    from cnc_runtime.multi_ui import Window
    from .batch_reference import verify_poses,verify_program,verify_fixtures
    from .nesting_reference import verify_nesting
    root=Path(__file__).resolve().parents[2]
    ex.final_evidence['module_sources']={str(p.relative_to(root)):sha256(p.read_bytes()).hexdigest() for p in (root/'cnc_runtime').glob('*.py')}
    ex.final_evidence['embedded_agent_requests']=0
    from . import MODULE_DEMO_ID
    if ex.scenario_id==MODULE_DEMO_ID and not hasattr(ex,'recording'):
        from .demo import setup
        yield from setup(ex,ex.final_evidence['module_sources'])
        if ex.parameters.get('integration_only'):
            ex.panel_focus=NativePanelFocus(ex)
            yield from builtin_launch(ex,ex.presentation)
            yield from finish(ex)
            yield from flush(ex)
            ex.final_evidence['qualification']='cnc_runtime_module_presentation_fragment'
            return
    vision_first=ex.parameters.get('vision_first',False)
    window=Window(demo=not vision_first);register_runtime_cleanup(ex,Cleanup(window))
    if vision_first:
        window.source=ex.prepared_cnc_source;window.source_is_demo=True
        window.set_input(ex.prepared_cnc_profile,'batch_demo',None)
    window.resize(1366,768);window.show()
    ex.panel_focus=NativePanelFocus(ex)
    actions=ex.presentation if hasattr(ex,'recording') else NativeQtActions(ex)
    if hasattr(ex,'recording'):window.showMaximized();ex.set_host(window)
    try:
        yield ex.wait(lambda:window.batch.prepared is not None or bool(window.prepare_error),"Actual module prepared camera frames",210)
    finally:
        ex.final_evidence['preparation_state']=window.state()
    if window.prepare_error:raise AssertionError(window.prepare_error)
    yield from actions.click(window.attest)
    yield ex.wait(lambda:window.apply.isEnabled() and window.batch.fresh(),"Current shown proposal is ready",15)
    original=window.batch.prepared
    layout=json.loads((root/'cnc_runtime/assets/operator-three-fixture-layout.json').read_text(encoding='utf-8'))
    geometry=verify_program(original);poses=verify_poses(original,layout['cases']['normal'])
    fixtures=verify_fixtures(layout,'normal',window.batch.last,window.p.calibration)
    nesting=verify_nesting(original)
    check(ex,'Five independently detected stocks',5,len(poses))
    check(ex,'Three detected fixtures per stock',15,fixtures['detected_fixtures'])
    if vision_first:
        check(ex,'Simple positioning without nesting','per_stock',original['manifest']['packing'].get('mode'))
        check(ex,'One original trajectory per stock',[1]*5,sorted(nesting['items_per_stock'].values()))
        check(ex,'Only the detected stock rotates the trajectory',True,all(abs(i['placement']['local'][2])<1e-9 for i in original['manifest']['items']))
    else:
        check(ex,'Native solver used',True,'solver_version' in original['manifest']['packing'])
        check(ex,'Several products on one stock',True,max(nesting['items_per_stock'].values())>=2)
        check(ex,'Narrated batch has seven products on three stocks',(7,3),(nesting['instances'],len(nesting['items_per_stock'])))
    check(ex,'Canvas is the main daily surface',True,window.canvas.width()>=800 and window.canvas.height()>=550)
    yield from inspect_daily_layout(ex,window,actions)
    from .presentation import runtime_ready,runtime_settings,show,point,tab
    yield from runtime_ready(ex,window)
    ex.final_evidence['geometry']={'program':geometry,'fixtures':fixtures,'nesting':nesting,'poses':poses}
    capture(ex,window,ex.output/'cnc-runtime-ready.png')
    document(ex,ex.output/'cnc-runtime-ready.json',{k:v for k,v in original.items() if k!='fixture_preview'})
    ex.final_evidence['ready']=window.state()
    yield from finish(ex)
    # The controls are real widgets, on the same module used by standalone.
    tabs=window.findChild(QTabWidget,'cncInspectorTabs')
    if not vision_first:
        yield from actions.click(tabs.tabBar(),position=lambda:tabs.tabBar().tabRect(1).center())
        yield from begin(ex,'module_nesting',window)
        capture(ex,window,ex.output/'cnc-runtime-nesting.png')
        yield from finish(ex)
        yield from actions.click(tabs.tabBar(),position=lambda:tabs.tabBar().tabRect(2).center())
        yield from begin(ex,'module_manual',window)
        capture(ex,window,ex.output/'cnc-runtime-manual.png')
        yield from finish(ex)
    yield from configure_zones(ex,window,actions)
    if vision_first:yield from inspect_processing(ex,window,actions)
    original=window.batch.prepared
    yield from actions.click(tabs.tabBar(),position=lambda:tabs.tabBar().tabRect(0).center())
    yield from actions.click(window.findChild(QAbstractButton,'batchPlay'))
    yield from begin(ex,'module_playback',window)
    yield from point(ex,window.canvas)
    yield ex.wait(lambda:window.play>.2,'Real trajectory playback advances',15)
    capture(ex,window,ex.output/'cnc-runtime-playback.png')
    yield from finish(ex)
    yield from begin(ex,'module_apply',window)
    yield from actions.click(window.apply)
    yield ex.wait(lambda:window.receipt is not None,'One Apply delivered the reviewed bytes',40)
    receipt=window.receipt
    ex.final_evidence['after_apply']=window.state()
    capture(ex,window,ex.output/'cnc-runtime-receipt.png')
    check(ex,'Teaching receiver receipt', 'teaching_accepted',receipt.get('status'))
    check(ex,'Only reviewed bytes delivered',original['sha256'],sha256(Path(receipt['file']).read_bytes()).hexdigest())
    check(ex,'No machine motion',False,receipt.get('program_started',False))
    yield from finish(ex)
    yield from show(ex,'module_receipt',window,[window.status])
    yield ex.wait(lambda:not window.apply.isEnabled(),'Duplicate transfer blocked',5)
    yield from actions.click(window.findChild(QPushButton,'cncWorkflowSettings'))
    if hasattr(ex,'recording'):ex.set_host(window.setup)
    settings_tabs=window.setup.findChild(QTabWidget)
    yield from actions.click(settings_tabs.tabBar(),position=lambda:settings_tabs.tabBar().tabRect(0).center())
    yield from runtime_settings(ex,window)
    capture(ex,window.setup,ex.output/'cnc-runtime-settings.png')
    yield from finish(ex)
    if hasattr(ex,'recording'):ex.set_host(window)
    window.setup.close()
    yield from tab(ex,tabs,1)
    yield from show(ex,'module_nesting_options',window,[window.nesting_controls.fields['mode'],window.nesting_controls.fields['gap_mm']])
    ex.final_evidence['after_apply']=window.state()
    window.close()
    yield ex.wait(lambda:not window.running(),'All module processes drained',20)
    check(ex,'Normal capture drain',True,all(row['status']=='stopped' for row in window.worker.shutdown_history))
    if not vision_first:yield from builtin_launch(ex,actions)
    yield from finish(ex)
    yield from flush(ex)
    ex.final_evidence['qualification']='cnc_runtime_module_windows_synthetic_verified'


def inspect_daily_layout(ex,window,actions):
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QToolButton
    pairs=[]
    for names in [('nestingRecalculate','nestingCancel'),('batchApply','batchReject')]:
        first,second=[window.findChild(QPushButton,name) for name in names]
        aligned=first.mapTo(window,QPoint()).y()==second.mapTo(window,QPoint()).y()
        compact=all(b.width()<=b.sizeHint().width()+2 for b in (first,second))
        check(ex,'Compact action row: '+names[0],True,aligned and compact)
        pairs.append({'buttons':names,'same_row':aligned,'compact':compact})
    if not hasattr(ex,'recording'):
        before=window.canvas.width()
        toggle=window.findChild(QToolButton,'cncInspectorToggle')
        yield from actions.click(toggle)
        yield ex.wait(lambda:window.canvas.width()>before+200,'Image expands after hiding the inspector',5)
        check(ex,'Hide inspector keeps acceptance available',True,window.apply.isVisible() and window.canvas.width()>before+200)
        capture(ex,window,ex.output/'cnc-runtime-image-expanded.png')
        yield from actions.click(toggle)
        yield ex.wait(lambda:abs(window.canvas.width()-before)<=2,'Inspector restores its previous width',5)
    ex.final_evidence['daily_layout']={'window':[window.width(),window.height()],
        'canvas':[window.canvas.width(),window.canvas.height()],'action_rows':pairs}


def configure_zones(ex,window,actions):
    from PySide6.QtCore import Qt
    import cv2
    import numpy as np
    from .nesting_reference import contour,verify_nesting
    from .batch_reference import rotation,verify_program
    yield from actions.click(window.findChild(QPushButton,'cncWorkflowSettings'))
    if hasattr(ex,'recording'):ex.set_host(window.setup)
    tabs=window.setup.findChild(QTabWidget)
    yield from actions.click(tabs.tabBar(),position=lambda:tabs.tabBar().tabRect(3).center())
    yield from begin(ex,'module_zones',window.setup)
    yield from actions.click(window.zone_controls.holes)
    yield from actions.key(window.zone_controls.margin,Qt.Key_Up)
    yield from actions.key(window.zone_controls.margin,Qt.Key_Up)
    yield from finish(ex)
    yield ex.wait(lambda:window.batch.prepared is not None and window.batch.fresh() and bool(window.zone_controls.rows),
                  'Observed mask holes become active exclusion zones',210)
    prepared=window.batch.prepared
    verify_program(prepared);verify_nesting(prepared)
    obstacle=window.batch.last.obstacle_mask
    overlap=0
    for item in prepared['manifest']['items']:
        x,y,angle=item['placement']['local'];pose=item['pose']
        local=contour(item['source'])@rotation(angle).T+[x,y]
        world=local@rotation(pose['angle']).T+[pose['x'],pose['y']]
        pixels=window.p.calibration.transform(world,True)
        mask=np.zeros_like(obstacle.material)
        cv2.fillPoly(mask,[np.rint(pixels).astype(np.int32)],255)
        overlap+=int(np.count_nonzero((mask>0)&(obstacle.material>0)))
    check(ex,'Filled product areas avoid actual material zones',0,overlap)
    if ex.parameters.get('vision_first'):
        check(ex,'Every stock has a validated trajectory after exclusion-aware rotation',5,len(prepared['manifest']['items']))
    ex.final_evidence['exclusion_zones']={'zones':window.zone_controls.rows,'overlap_pixels':overlap,
                                         'program_sha256':prepared['sha256']}
    capture(ex,window.setup,ex.output/'cnc-runtime-zones-settings.png')
    yield from finish(ex)
    window.setup.close()
    if hasattr(ex,'recording'):ex.set_host(window)
    from .presentation import runtime_zones,show,tab
    yield from runtime_zones(ex,window)
    capture(ex,window,ex.output/'cnc-runtime-zones.png')
    tabs=window.findChild(QTabWidget,'cncInspectorTabs')
    yield from tab(ex,tabs,2)
    yield from show(ex,'module_manual_hint',window,[window.authoring.items,window.authoring.fields['angle']])
    yield from tab(ex,tabs,0)
    yield from finish(ex)


def inspect_processing(ex,window,actions):
    from PySide6.QtCore import Qt
    yield from actions.click(window.findChild(QAbstractButton,'cncInspectProcessing'))
    panel=window.processing_inspector
    yield ex.wait(lambda:panel.snapshot is not None,'Runtime processing trace received for camera frame',30)
    processors=panel.snapshot[3]
    check(ex,'Every connected recipe exposes actual steps',True,
        len(processors)==4 and all(any(row.get('step') and row.get('png') for row in p['entries']) for p in processors))
    target=None
    for i in range(panel.tree.topLevelItemCount()):
        root=panel.tree.topLevelItem(i)
        for j in range(root.childCount()):
            step=root.child(j)
            for k in range(step.childCount()):
                item=step.child(k);row=item.data(0,Qt.UserRole)
                if row and row.get('role')=='stock' and row['kind']=='mask':target=item
    if target is None:raise AssertionError('Stock mask output missing from processing inspector')
    if hasattr(ex,'recording'):ex.set_host(panel)
    from .presentation import show,point
    yield from show(ex,'module_inspection',panel,[panel.tree,panel.view])
    if hasattr(ex,'recording'):
        step=target.parent().parent().child(0)
        panel.tree.scrollToItem(step)
        yield from begin(ex,'module_inspection_step',panel,target=panel.tree)
        yield from actions.click(panel.tree.viewport(),position=lambda:panel.tree.visualItemRect(step).center())
        yield from point(ex,panel.details)
        yield from finish(ex)
    panel.tree.scrollToItem(target)
    yield from begin(ex,'module_inspection_mask',panel,target=panel.tree)
    yield from actions.click(panel.tree.viewport(),position=lambda:panel.tree.visualItemRect(target).center())
    check(ex,'Selected runtime mask is drawn',False,panel.view.image.isNull())
    capture(ex,panel,ex.output/'cnc-runtime-processing-inspector.png')
    yield from point(ex,panel.view)
    ex.final_evidence['processing_inspection']={'sequence':panel.snapshot[2]['sequence'],
        'frame_digest':panel.snapshot[2]['frame_digest'],'publishers':[p['digest'] for p in processors],
        'entry_counts':[len(p['entries']) for p in processors]}
    yield from finish(ex)
    if hasattr(ex,'recording'):
        yield from begin(ex,'module_inspection_overlay',panel,target=panel.overlay)
        yield from actions.click(panel.overlay)
        yield from point(ex,panel.view)
        yield from actions.click(panel.overlay)
        yield from finish(ex)
        values=None
        for k in range(step.childCount()):
            item=step.child(k);row=item.data(0,Qt.UserRole)
            if row and row.get('kind')=='values':values=item
        if values is None:raise AssertionError('Actual processing values missing')
        panel.tree.scrollToItem(values)
        yield from begin(ex,'module_inspection_values',panel,target=panel.tree)
        yield from actions.click(panel.tree.viewport(),position=lambda:panel.tree.visualItemRect(values).center())
        # The selected output includes metadata before its scalar payload.
        # Scroll the real details view to that payload while it is explained.
        from application_test_lab.guided_tour.visibility import scroll_bar
        from PySide6.QtGui import QTextCursor
        cursor=panel.details.document().find('"value"')
        if cursor.isNull():cursor=panel.details.document().find('"values"')
        if cursor.isNull():raise AssertionError('Selected processing output has no numeric payload')
        target_y=panel.details.document().documentLayout().blockBoundingRect(cursor.block()).top()
        bar=panel.details.verticalScrollBar()
        # QPlainTextEdit scrolls in text blocks; QTextEdit uses document pixels.
        from PySide6.QtWidgets import QPlainTextEdit
        value=cursor.blockNumber() if isinstance(panel.details,QPlainTextEdit) else target_y
        yield from scroll_bar(ex.presentation,panel.details,bar,max(0,value-1))
        panel.details.setTextCursor(cursor)
        panel.details.ensureCursorVisible()
        yield from point(ex,panel.details)
        capture(ex,panel,ex.output/'cnc-runtime-processing-values.png')
        yield from finish(ex)
        yield from show(ex,'module_inspection_edit',panel,[panel.edit])
    panel.close()
    if hasattr(ex,'recording'):ex.set_host(window)
    yield ex.wait(lambda:window.batch.fresh() and window.apply.isEnabled(),'Fresh live observation after inspection',20)


def select_workspace(ex,actions):
    """Start the workflow at its real mode menu and processing panel."""
    selector=ex.selector;selector.showNormal()
    if hasattr(ex,'recording'):selector.showMaximized();ex.set_host(selector)
    # Explicit test environment selection through the production policy. The
    # application never guesses this developer interpreter for a real user.
    policy=copy.deepcopy(selector.settings_manager.get_setting('runtime_dependencies.components',{},expected_type=dict))
    python=Path(__file__).resolve().parents[2]/'.venv'/'Scripts'/'python.exe'
    if not python.is_file():python=Path(__file__).resolve().parents[2]/'.venv'/'bin'/'python'
    policy['script.runtime']={**policy.get('script.runtime',{}),'enabled':True,'selected_source':'custom','custom_path':str(python),'use_detected_global':False}
    ex.preserve_setting('runtime_dependencies.components',policy)
    combo=selector.program_mode_combo
    yield from actions.choose(combo,'general')
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QGroupBox
    action=selector.findChild(QAction,'cncRuntimeAction')
    yield ex.wait(lambda:action is None or not action.isVisible(),'CNC entry hidden in General',5)
    from mode_plugins.qt_picker import CONTEXT_ROLE
    from screen_selector.cv.panel.method_catalog import available_single_method_keys
    yield from begin(ex,'module_submode',selector,target=combo)
    yield from actions.choose(combo,'cnc_planar',role=CONTEXT_ROLE)
    check(ex,'Nested CNC submode selected','cnc_planar',selector.program_mode_transition_service.last_result.effective_submode)
    keys=available_single_method_keys(selector.cv_panel_widget)
    check(ex,'Planar catalog retains color recognition',True,'Color' in keys)
    check(ex,'Planar catalog omits depth',False,'Depth' in keys)
    yield ex.wait(lambda:selector.findChild(QAction,'cncRuntimeAction') is not None,'CNC plugin mounted',5)
    action=selector.findChild(QAction,'cncRuntimeAction')
    yield ex.wait(action.isVisible,'CNC entry visible in Industrial',5)
    tabs=selector.capture_tabs
    processing_index=tabs.indexOf(selector.cv_panel_scroll)
    yield from actions.click(tabs.tabBar(),position=lambda:tabs.tabBar().tabRect(processing_index).center())
    cnc=selector.findChild(QGroupBox,'cncPlanarWorkspace')
    if cnc is None:raise AssertionError('CNC plugin workspace is unavailable')
    yield from finish(ex)
    from .presentation import show
    yield from show(ex,'module_roles',selector,[cnc.buttons[role] for role in ('work_area','stock','fixture','exclusion')])
    capture(ex,selector,ex.output/'cnc-runtime-submode.png')
    yield from finish(ex)
    return cnc


def builtin_launch(ex,actions):
    """Use the actual Industrial menu, target and shared process owner."""
    from PySide6.QtCore import Qt
    from .industrial_workflow import payload,OwnedWorkbench
    from application_test_lab.journeys.generated_code_runtime import _plain
    from ide_interaction.codegen.runtime_target import FINAL_CODE_TARGET_ID
    selector=ex.selector
    cnc=yield from select_workspace(ex,actions)
    yield from actions.click(cnc.buttons['fixture'])
    yield ex.wait(lambda:getattr(selector,'_industrial_program_preparation',None) is None and getattr(selector,'_run_inspection_window',None) is not None,'Built-in module opened without choosing a manifest',60)
    workbench=selector._run_inspection_window
    from cnc_runtime.authoring_exchange import read_json
    command=read_json(workbench._industrial_package_session.root/'command.json')
    check(ex,'Selector role reaches configuration bridge','fixture',command['role'])
    register_runtime_cleanup(ex,OwnedWorkbench(workbench));workbench.showNormal()
    if hasattr(ex,'recording'):workbench.showMaximized();ex.set_host(workbench)
    yield from begin(ex,'module_host',workbench)
    target=next(workbench.target_list.item(i) for i in range(workbench.target_list.count()) if workbench.target_list.item(i).data(Qt.UserRole)==FINAL_CODE_TARGET_ID)
    workbench.target_list.scrollToItem(target)
    yield from actions.click(workbench.target_list.viewport(),position=lambda:workbench.target_list.visualItemRect(target).center())
    yield ex.wait(workbench.attach_button.isEnabled,'Built-in runtime target ready',10)
    yield from actions.click(workbench.attach_button)
    yield ex.wait(workbench.start_button.isEnabled,'Built-in session attached',10)
    yield from actions.click(workbench.start_button)
    try:
        yield ex.wait(lambda:payload(workbench).get('running') and payload(workbench).get('protocol_event_count',0)>=1,'The same module runs in the shared process host',30)
    finally:
        ex.final_evidence['industrial_start_result']=payload(workbench)
        ex.final_evidence['industrial_messages']={sample.channel_id:_plain(sample.inline_payload or {}) for sample in workbench.controller.state.inspection_snapshot.latest_samples}
    capture(ex,workbench,ex.output/'cnc-runtime-industrial-host.png')
    check(ex,'Built-in package identity','industrial-package:screph.cnc-runtime',workbench.controller.state.context.project_id)
    ex.final_evidence['industrial_running']=payload(workbench)
    yield from finish(ex)
    yield from begin(ex,'module_stop',workbench)
    yield from actions.click(workbench.stop_button)
    yield ex.wait(lambda:bool(payload(workbench).get('terminal_state')),'Normal module Stop',25)
    stopped=payload(workbench);ex.final_evidence['industrial_stopped']=stopped
    check(ex,'No forced module termination',False,stopped.get('forced_termination'))
    yield from finish(ex)
    if hasattr(ex,'recording'):ex.set_host(selector)
    workbench.close()
    yield ex.wait(lambda:workbench._close_owner.cleanup_complete,'Snapshot and process owner drained',20)

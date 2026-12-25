import copy
import json
import pickle
import threading
import time
import unittest
from pathlib import Path
import cv2
import numpy as np
from vision_fixtures import data,identity
from cnc_runtime.vision_map import adapt,geometry_mask
from cnc_runtime.calibration import demo_profile,Calibration,Profile
from cnc_runtime.vision import detect,Parameters,Pose,synthetic
from cnc_runtime.exclusion_zones import SafetyMask,collect,stock_signature,geometry_digest,project_fixtures
from cnc_runtime import placement
from cnc_runtime.nesting import cam
from cnc_runtime.toolpath import parse


def checked_profile():
    p=demo_profile()
    # Independent analytic controls for this synthetic 4 px/mm test camera.
    p.calibration.check_pixels=[[100,100],[700,100],[100,500]]
    p.calibration.check_machine=[[25,125],[175,125],[25,25]]
    return p


def map_for(frame,stock,kind='mask',exclusion=None):
    ports={}
    for key,value,k in [('work_area',np.full(frame.shape[:2],255,np.uint8),'mask'),('stock',stock,kind),
                         ('fixture',np.zeros(frame.shape[:2],np.uint8),'mask'),
                         ('exclusion',np.zeros(frame.shape[:2],np.uint8) if exclusion is None else exclusion,'mask')]:
        ports[key]={'kind':k,'state':'present' if value.any() else 'empty','coordinate_space':'source_image_px',
                    'units':'px','roi_offset':[0,0],'value':value}
    bundle={'schema_version':'1.0.0','source':{'shape':list(frame.shape),'roi':[0,0,*frame.shape[1::-1]]},'ports':ports}
    outputs=[{'key':k,'kind':v['kind'],'coordinate_space':'source_image_px'} for k,v in ports.items()]
    i=identity(frame)
    return adapt(bundle,outputs,{k:{'role':k,'label':'Adhesive patch' if k=='exclusion' else k} for k in ports},i,frame),i


class AdapterRegression(unittest.TestCase):
    def test_disconnected_stock_masks_preserve_holes_and_edge_pixels(self):
        frame=np.zeros((80,120,3),np.uint8);stock=np.zeros(frame.shape[:2],np.uint8)
        stock[0:24,0:35]=255;stock[7:15,10:20]=0
        stock[40:80,75:120]=255;stock[60:70,85:95]=0
        vm,_=map_for(frame,stock)
        self.assertTrue(vm.document['ready'],vm.document['errors'])
        actual=[vm.object_masks[o['id']] for o in vm.document['objects'] if o['role']=='stock']
        count,labels=cv2.connectedComponents(stock,8)
        expected=[(labels==i).astype(np.uint8)*255 for i in range(1,count)]
        self.assertEqual(len(actual),len(expected))
        self.assertTrue(all(any(np.array_equal(a,e) for a in actual) for e in expected))

    def test_missing_null_and_numeric_array(self):
        f,b,o=data();del b['ports']['null']['value']
        b['ports']['zero']['value']=np.array([0.,1.,2.],np.float32)
        r=adapt(b,o,{},identity(f),f,required=())
        self.assertIn('null',r.document['errors']);self.assertIs(r.document['diagnostics']['false']['value'],False)
        self.assertEqual(r.document['diagnostics']['zero']['value']['type'],'ndarray')
    def test_touching_instances_reach_detector(self):
        f=np.zeros((600,800,3),np.uint8);stock=np.zeros(f.shape[:2],np.uint16)
        stock[200:360,100:340]=7;stock[200:360,340:580]=9
        vm,i=map_for(f,stock,'instance_mask');self.assertTrue(vm.document['ready'])
        objects=[o for o in vm.document['objects'] if o['role']=='stock']
        self.assertEqual({o['instance_label'] for o in objects},{7,9})
        p=demo_profile();p.recognition={'mode':'processor'}
        obs=detect(f,p,Parameters(),1,i['captured_ns']/1e9,vision_map=vm)
        self.assertEqual(len(obs.candidates),2,obs.reasons)
        self.assertEqual({p.source_id for p in obs.candidates},{o['id'] for o in objects})
    def test_hole_parent_and_generic_label(self):
        f=np.zeros((30,40,3),np.uint8);stock=np.zeros(f.shape[:2],np.uint8);stock[3:27,3:37]=255
        zone=np.zeros_like(stock);zone[10:15,12:17]=255;stock[zone>0]=0
        vm,_=map_for(f,stock,exclusion=zone)
        self.assertTrue(vm.document['ready'],vm.document['errors'])
        z=[o for o in vm.document['objects'] if o['role']=='exclusion'][0]
        self.assertEqual(z['label'],'Adhesive patch');self.assertEqual(z['parent_stock_id'],'stock:1')
    def test_hostile_roi_and_nan(self):
        f,b,o=data();b['source']['roi']=[0,0,10**10,10**10]
        with self.assertRaisesRegex(ValueError,'ROI bounds'):geometry_mask(b,'a',[40,30],{})
        f,b,o=data();b['ports']['shape']['value'][0]['data'][0][0]=float('nan')
        r=adapt(b,o,{'shape':{'role':'exclusion'}},identity(f),f,required=('exclusion',))
        self.assertFalse(r.document['ready']);self.assertIn('shape',r.document['errors'])
    def test_image_diagnostic_is_routed_to_processing_inspector(self):
        f,b,o=data();b['ports']['text']['kind']='image';o=[{**p,'kind':'image'} if p['key']=='text' else p for p in o]
        b['ports']['text']['value']=f.copy()
        r=adapt(b,o,{},identity(f),f,required=())
        self.assertEqual(r.document['diagnostics']['text'],{'state':'present','view':'processing_inspector'})
        self.assertNotIn('text',r.document['errors'])


class GeometryRegression(unittest.TestCase):
    def test_channels_survive_ipc_and_copy(self):
        a=np.zeros((20,20),np.uint8);b=a.copy();b[10,10]=255
        mask=SafetyMask(a,b,a,[{'id':'z'}])
        for clone in (copy.deepcopy(mask),pickle.loads(pickle.dumps(mask))):
            self.assertTrue(clone.material[10,10]);self.assertEqual(geometry_digest(mask),geometry_digest(clone))
    def test_roi_collision_matches_full_reference(self):
        from cnc_runtime.clamps import expanded_obstacles,path_clear
        rng=np.random.default_rng(20261016);p=demo_profile();obstacle=np.zeros((600,800),np.uint8)
        obstacle[240:270,280:320]=255
        for _ in range(20):
            points=np.column_stack([rng.uniform([10,10],[190,140],(3,2)),np.zeros(3)])
            radius=float(rng.uniform(0,4));full=expanded_obstacles(points,obstacle,p.calibration,radius)
            trace=np.zeros_like(obstacle);cv2.polylines(trace,[np.rint(p.calibration.transform(points[:,:2],True)).astype(np.int32)],False,255,2)
            self.assertEqual(path_clear(points,obstacle,p.calibration,radius),not np.any((trace>0)&(full>0)))
    def test_manual_filled_area_and_parent_loss(self):
        p=checked_profile();f=synthetic(angle=0);params=Parameters();obs=detect(f,p,params);pose=obs.candidates[0]
        entry={'id':'adhesive','parent_signature':stock_signature(pose),'label':'Adhesive patch','polygon_local_mm':[[-3,-3],[3,-3],[3,3],[-3,3]]}
        p.recognition={'zones':{'manual':[entry]}}
        obs=detect(f,p,params);self.assertEqual(obs.obstacle_mask.zones[0]['source_kind'],'local_stock_mm')
        path=parse(cam([(-10,-10),(10,-10),(10,10),(-10,10),(-10,-10)]))
        with self.assertRaisesRegex(ValueError,'Заполненная'):placement.check(path,pose,p,obs.obstacle_mask,0,0)
        p.recognition['zones']['enabled']=False;free=detect(f,p,params)
        placement.check(path,pose,p,free.obstacle_mask,0,0)
        with self.assertRaisesRegex(ValueError,'parent lost'):detect(synthetic(center=(110,75),angle=0),p,params)
    def test_safe_rapid_over_material(self):
        p=checked_profile();f=synthetic(angle=0);obs=detect(f,p,Parameters());pose=obs.candidates[0]
        p.recognition={'zones':{'manual':[{'id':'patch','parent_signature':stock_signature(pose),'polygon_local_mm':[[-2,-2],[2,-2],[2,2],[-2,2]]}]}}
        obs=detect(f,p,Parameters())
        path=parse('G21 G90 G17 G91.1\nG0 X-20 Y0 Z8\nG0 X20 Y0 Z8\nG1 Z-1 F300\nG1 X23 Y0\nG1 X23 Y3\nG1 X20 Y3\nG1 X20 Y0\nG0 Z8\nM2\n')
        placement.check(path,pose,p,obs.obstacle_mask,0,0)
    def test_zone_threshold_margin_revision_and_profile(self):
        p=demo_profile();mask=np.zeros((600,800),np.uint8);fixture=mask.copy()
        stock=np.zeros_like(mask);stock[100:400,100:600]=255;stock[200:203,200:203]=0;stock[250:270,300:320]=0
        # A rejected table component has a colour hole too, outside the stock.
        stock[450:550,600:750]=255;stock[480:510,650:680]=0
        corners=p.calibration.transform([[100,100],[599,100],[599,399],[100,399]]).tolist()
        pose=Pose(0,0,0,125,75,corners)
        p.recognition={'zones':{'extract_holes':True,'min_area_mm2':4,'margin_mm':0}}
        a,z=collect(p,stock,fixture,poses=[pose]);self.assertEqual(len(z),1)
        self.assertEqual(z[0]['parent_stock_id'],stock_signature(pose))
        self.assertFalse(a[480:510,650:680].any())
        self.assertEqual(collect(p,stock,fixture)[1],[])
        self.assertEqual(collect(p,stock,fixture,poses=[pose,pose])[1],[])
        p.recognition['zones']['margin_mm']=3;b,zz=collect(p,stock,fixture,poses=[pose])
        self.assertGreater(np.count_nonzero(b),np.count_nonzero(a));self.assertNotEqual(geometry_digest(SafetyMask(fixture,a,fixture,z)),geometry_digest(SafetyMask(fixture,b,fixture,zz)))
        self.assertEqual(Profile.from_dict(p.to_dict()).recognition,p.recognition)
    def test_height_interval_projection(self):
        from height_fixtures import scene
        c=Calibration.from_advanced(scene(),0,[0,0,0],[800,600]);c.stock_height_mm=0
        raw=np.zeros((600,800),np.uint8);polygon=np.rint(c.transform([[70,60],[100,60],[100,80],[70,80]],True)).astype(np.int32)
        cv2.fillPoly(raw,[polygon],255)
        projected=project_fixtures(raw,c,{'height_known':True,'height_min_mm':10,'height_max_mm':20})
        self.assertTrue(projected.any())
        for z in (10,20):
            from dataclasses import replace
            ends=c.transform(replace(c,stock_height_mm=z).transform(polygon),True)
            for x,y in np.rint(ends).astype(int):self.assertTrue(projected[y,x])

    def test_processor_mask_holes_coexist_with_explicit_exclusions(self):
        p=demo_profile();stock=np.zeros((600,800),np.uint8);stock[100:400,100:600]=255
        stock[250:270,300:320]=0
        explicit=np.zeros_like(stock);explicit[160:180,200:220]=255
        frame=np.zeros((600,800,3),np.uint8)
        vm,_=map_for(frame,stock,exclusion=explicit)
        self.assertTrue(vm.document['ready'])
        corners=p.calibration.transform([[100,100],[599,100],[599,399],[100,399]]).tolist()
        pose=Pose(0,0,0,125,75,corners,source_id='stock:1')
        p.recognition={'zones':{'extract_holes':False,'min_area_mm2':4}}
        fixture=np.zeros_like(stock)
        _,before=collect(p,stock,fixture,vm,[pose]);self.assertEqual(len(before),1)
        p.recognition['zones']['extract_holes']=True
        material,zones=collect(p,stock,fixture,vm,[pose])
        self.assertEqual(len(zones),2)
        self.assertEqual({z['parent_stock_id'] for z in zones},{'stock:1'})
        self.assertTrue(material[260,310] and material[170,210])
        self.assertEqual(sum(z['id'].startswith('hole:') for z in zones),1)

if __name__=='__main__':unittest.main()

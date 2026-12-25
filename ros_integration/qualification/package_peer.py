"""Explicit opt-in DDS qualification peer, run with the external ROS Python.

This script has no Screph imports. Direct baseline calls and received DDS values
are compared independently; the node under test runs through ros2 run/launch.
"""
import argparse
import hashlib
import importlib
import json
from pathlib import Path
import sys
import time

import cv2
import numpy as np
import rclpy
from rclpy.qos import QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import Image
from std_msgs.msg import String
from std_srvs.srv import Trigger


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--package',required=True)
    parser.add_argument('--subject',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--input-topic',default='/screph/package/input')
    parser.add_argument('--result-topic',default='/screph/package/result')
    parser.add_argument('--image-topic',default='/screph/image')
    args=parser.parse_args()
    package=importlib.import_module(args.package)
    manifest=json.loads(Path(package.__file__).with_name('package_manifest.json').read_bytes())
    contract=manifest['subjects'][args.subject]
    run=importlib.import_module(args.package+'.cv_methods').CV_METHODS[args.subject]
    rclpy.init()
    node=rclpy.create_node('cv_package_independent_receiver')
    qos=QoSProfile(depth=10,reliability=ReliabilityPolicy.RELIABLE)
    received=[]; images={}
    node.create_subscription(String,args.result_topic,lambda message:received.append(json.loads(message.data)),qos)
    def receive_image(key,message):
        channels=1 if message.encoding=='mono8' else 3
        array=np.frombuffer(bytes(message.data),dtype=np.uint8).reshape(message.height,message.step)
        array=array[:,:message.width*channels].reshape((message.height,message.width) if channels==1 else (message.height,message.width,3)).copy()
        images[(key,message.header.stamp.sec)]=array
    for output in contract['outputs']:
        if output['kind'] in {'image','mask'}:
            key=output['key']
            topic=args.image_topic.rstrip('/')+'/port_'+hashlib.sha256(key.encode()).hexdigest()[:12]
            node.create_subscription(Image,topic,lambda message,key=key:receive_image(key,message),qos)
    publisher=node.create_publisher(Image,args.input_topic,qos)
    clients={op:node.create_client(Trigger,'/screph_cv/'+op) for op in ('stop','status','shutdown')}
    def wait(predicate,timeout=25):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            rclpy.spin_once(node,timeout_sec=.02)
            if predicate():
                return
        raise TimeoutError('DDS qualification wait expired')
    def call(op):
        assert clients[op].wait_for_service(timeout_sec=20),op
        future=clients[op].call_async(Trigger.Request())
        wait(future.done)
        response=future.result()
        assert response.success,response.message
        return response.message
    def message(image,sequence):
        result=Image()
        result.height,result.width=image.shape[:2]
        result.encoding='mono8' if image.ndim==2 else 'bgr8'
        result.step=result.width*(1 if image.ndim==2 else 3)
        result.data=image.tobytes()
        result.header.stamp.sec=sequence
        result.header.stamp.nanosec=12345
        result.header.frame_id='calibrated_fixture_camera'
        return result
    report={'package':args.package,'subject':args.subject,'receipts':[],'passed':False}
    try:
        call('status')
        wait(lambda:publisher.get_subscription_count()>0)
        shape=contract['input']['shape']
        x,y,w,h=contract['input']['roi']
        for index in range(3):
            image=np.zeros(shape,dtype=np.uint8)
            center=(x+w//2+index*3,y+h//2)
            radius=max(2,min(w,h)//5)
            cv2.circle(image,center,radius,255 if image.ndim==2 else (255,255,255),-1)
            baseline=run(image)
            sequence=100+index
            publisher.publish(message(image,sequence))
            wait(lambda:any(row['header']['sec']==sequence for row in received))
            actual=next(row for row in received if row['header']['sec']==sequence)
            assert actual['status']=='ok',actual
            assert actual['header']=={'sec':sequence,'nanosec':12345,'frame_id':'calibrated_fixture_camera'}
            assert actual['source_sha256']==hashlib.sha256(image.tobytes()).hexdigest()
            assert actual['subject_id']==args.subject
            assert set(actual['ports'])==set(baseline['ports'])
            for key,expected in baseline['ports'].items():
                port=actual['ports'][key]
                for field in ('kind','state','coordinate_space','units','roi_offset'):
                    assert port[field]==expected[field],(key,field)
                if expected['state']=='absent':
                    assert port['value'] is None
                elif expected['kind']=='contours':
                    assert len(port['value'])==len(expected['value'])
                    for transported,original in zip(port['value'],expected['value']):
                        reconstructed=np.array(transported['points'],dtype=transported['dtype']).reshape(transported['shape'])
                        np.testing.assert_array_equal(reconstructed,original)
                else:
                    wait(lambda:(key,sequence) in images)
                    np.testing.assert_array_equal(images[(key,sequence)],expected['value'])
                    assert port['sha256']==hashlib.sha256(expected['value'].tobytes()).hexdigest()
            report['receipts'].append({'header':actual['header'],'source_sha256':actual['source_sha256'],
                                       'ports':{key:{'kind':value['kind'],'state':value['state']} for key,value in actual['ports'].items()}})
        before_error=json.loads(call('status'))
        invalid=message(image,200);invalid.width+=1
        publisher.publish(invalid)
        wait(lambda:json.loads(call('status'))['errors']>before_error['errors'])
        assert len(received)==3
        report['invalid_frame_rejected']=True
        call('stop')
        before=json.loads(call('status'))
        for sequence in range(300,310):
            publisher.publish(message(image,sequence))
            rclpy.spin_once(node,timeout_sec=.03)
        deadline=time.monotonic()+1
        while time.monotonic()<deadline:
            rclpy.spin_once(node,timeout_sec=.03)
        after=json.loads(call('status'))
        assert not after['enabled'] and after['published']==before['published'] and len(received)==3
        report.update(stop_before=before,stop_after=after,passed=True)
    finally:
        try:
            call('shutdown')
            report['shutdown_ack']=True
        finally:
            node.destroy_node();rclpy.shutdown()
            report['forbidden_imports']=sorted({'screen_selector','vision','PySide6','automation_runtime','application_test_lab','ros_integration'}.intersection(name.split('.')[0] for name in sys.modules))
            Path(args.output).write_text(json.dumps(report,indent=2),encoding='utf-8')
    assert not report['forbidden_imports']
    print(json.dumps({'passed':report['passed'],'receipts':len(report['receipts'])}))


if __name__=='__main__':
    main()

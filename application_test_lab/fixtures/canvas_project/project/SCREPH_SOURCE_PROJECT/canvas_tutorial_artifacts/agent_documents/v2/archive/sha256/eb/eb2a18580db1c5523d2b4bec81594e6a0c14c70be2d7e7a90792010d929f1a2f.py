'Configured CV subject run:run_cv_result__20260926_130447_487573; generated from compiled CV operations.'
from .algorithms import frame_operations, mask_ops
from ._runtime import validate_input, crop_input, next_frame, output_bundle
from ._trace import Trace

SOURCE = {'applied_pipeline_revision': 0, 'color_order': 'BGR', 'config_sha256': '94f71ea3dc3b8e617b118a8453c326d439fca7bc7f94cab013d37d7f923244a5', 'context_revision': 10, 'coordinate_space': 'source_image_px', 'dtype': 'uint8', 'entity_identities': {'gui_elements:1': 'ce9246c0-0cbb-434b-aa3d-284ad96d3bd3'}, 'entity_refs': ['gui_elements:1', 'region:bc4798c8-ce38-4c86-adff-27550cb46c9c'], 'material_revision': 0, 'presentation_id': '', 'roi': [15, 15, 736, 481], 'run_id': 'run_cv_result__20260926_130447_487573', 'shape': [512, 768, 3], 'source_ref': 'asset_34159ec2644b401a9db05f62d845c4c0@asset_revision_086ead91297e4376b11a8634ab4da618', 'source_revision': 8, 'source_sha256': 'sha256:7fe43a881aae784919c20fa3cda0af9434c2b9fa587f9d2e69a0b4f8f2f179bd'}
OUTPUTS = [{'channel': 'result', 'coordinate_space': 'base_roi', 'empty_allowed': True, 'key': 'result:contours', 'kind': 'contours', 'optional': True, 'producer_id': 'method', 'producer_port': 'contours', 'producer_role': 'method', 'sink_port': 'contours'}, {'channel': 'result', 'coordinate_space': 'current', 'empty_allowed': True, 'key': 'result:image', 'kind': 'image', 'optional': True, 'producer_id': 'method', 'producer_port': 'image', 'producer_role': 'method', 'sink_port': 'image'}, {'channel': 'result', 'coordinate_space': 'base_roi', 'empty_allowed': True, 'key': 'result:mask', 'kind': 'mask', 'optional': False, 'producer_id': 'method', 'producer_port': 'mask', 'producer_role': 'method', 'sink_port': 'mask'}]

def run(image, *, trace=False):
    """Process the declared source image; coordinates remain ROI-local with an explicit offset."""
    image = validate_input(image, SOURCE)
    _trace = Trace(trace)
    image = crop_input(image, SOURCE['roi'])
    _base = {'image': image, 'mask': None, 'contours': None}
    _values = {}
    _frame = dict(_base)
    # 'method': canny
    _image = mask_ops.apply_mask_to_image(_frame['image'], _frame.get('mask')) if mask_ops.mask_coverage(_frame.get('mask')) > 0 else _frame['image']
    _result = frame_operations.canny(_image, {'aperture_size': 3, 'blur': 3, 'l2gradient': False, 'output_mode': ['binary'], 'threshold1': 45, 'threshold2': 135})
    _result['image'] = frame_operations.output_image(_image, _result.get('mask'), 'binary')
    _trace.capture('method', 'canny', {'aperture_size': 3, 'blur': 3, 'l2gradient': False, 'output_mode': ['binary'], 'threshold1': 45, 'threshold2': 135}, _result, SOURCE, ())
    _values['result:contours'] = _result.get('contours')
    _values['result:image'] = _result.get('image')
    _values['result:mask'] = _result.get('mask')
    _frame = next_frame({**_frame, 'image': _image}, _result)
    return _trace.finish(output_bundle(_values, OUTPUTS, SOURCE))

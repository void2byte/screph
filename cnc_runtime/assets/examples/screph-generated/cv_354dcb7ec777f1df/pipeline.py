'Configured CV subject cnc-qualification:wood; generated from compiled CV operations.'
from .algorithms import frame_operations, mask_ops
from ._runtime import validate_input, crop_input, next_frame, output_bundle

SOURCE = {'color_order': 'BGR', 'context_revision': 1, 'coordinate_space': 'source_image_px', 'dtype': 'uint8', 'roi': [80, 60, 1040, 680], 'shape': [800, 1200, 3], 'source_ref': 'layered-camera', 'source_revision': 1}
OUTPUTS = [{'channel': 'result', 'coordinate_space': 'base_roi', 'empty_allowed': True, 'key': 'result:contours', 'kind': 'contours', 'optional': True, 'producer_id': 'method', 'producer_port': 'contours', 'producer_role': 'method', 'sink_port': 'contours'}, {'channel': 'result', 'coordinate_space': 'current', 'empty_allowed': True, 'key': 'result:image', 'kind': 'image', 'optional': True, 'producer_id': 'method', 'producer_port': 'image', 'producer_role': 'method', 'sink_port': 'image'}, {'channel': 'result', 'coordinate_space': 'base_roi', 'empty_allowed': True, 'key': 'result:mask', 'kind': 'mask', 'optional': False, 'producer_id': 'method', 'producer_port': 'mask', 'producer_role': 'method', 'sink_port': 'mask'}]

def run(image):
    """Process the declared source image; coordinates remain ROI-local with an explicit offset."""
    image = validate_input(image, SOURCE)
    image = crop_input(image, SOURCE['roi'])
    _base = {'image': image, 'mask': None, 'contours': None}
    _values = {}
    _frame = dict(_base)
    # 'method': hsv_mask
    _image = mask_ops.apply_mask_to_image(_frame['image'], _frame.get('mask')) if mask_ops.mask_coverage(_frame.get('mask')) > 0 else _frame['image']
    _result = frame_operations.hsv_mask(_image, {'close_k': 0, 'contour_area_max': 999999.0, 'contour_area_min': 0.0, 'contour_circ_min': 0.0, 'dilate_k': 0, 'erode_k': 0, 'h_max': 40, 'h_min': 5, 'open_k': 0, 'output_mode': ['binary'], 's_max': 145, 's_min': 10, 'v_max': 255, 'v_min': 165})
    _result['image'] = frame_operations.output_image(_image, _result.get('mask'), 'binary')
    _values['result:contours'] = _result.get('contours')
    _values['result:image'] = _result.get('image')
    _values['result:mask'] = _result.get('mask')
    _frame = next_frame({**_frame, 'image': _image}, _result)
    return output_bundle(_values, OUTPUTS, SOURCE)

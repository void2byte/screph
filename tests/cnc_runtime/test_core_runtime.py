"""Behavioral regressions for exact search geometry and mutation-safe calibration cache."""
import unittest,pickle
import numpy as np
from cnc_runtime import placement
from cnc_runtime.multi import SOURCE,profile
from cnc_runtime.nesting import catalog
from cnc_runtime.toolpath import parse,transform
from cnc_runtime.ncstudio import parse_nc,export_nc
from cnc_runtime.vision_map import adapt
from vision_fixtures import data,identity
from types import SimpleNamespace

class CoreRegression(unittest.TestCase):
 def test_rigid_arc_geometry_and_serialization(self):
  for source in catalog(SOURCE).values():
   original=parse(source)
   for angle in (0,23,90,-41):
    pose=SimpleNamespace(x=12.3,y=-4.2,angle=angle)
    candidate=placement.placed(original,(pose.x,pose.y,angle))
    expected=transform(original.points,pose)
    np.testing.assert_allclose(candidate.points,expected,rtol=0,atol=1e-12)
    emitted=parse_nc(candidate.source)
    reference=parse_nc(export_nc(original,pose,0,True).replace('G54\n','G91.1\n'))
    np.testing.assert_equal(emitted.points,reference.points)
    self.assertEqual(placement.motion_kinds(candidate),placement.motion_kinds(original))
    self.assertEqual([s['kind'] for s in candidate.segments],[s['kind'] for s in original.segments])
 def test_matrix_in_place_mutation_invalidates(self):
  c=profile().calibration;a=c.transform([[100,100]])
  c.machine_points[0][0]+=0.05
  b=c.transform([[100,100]])
  self.assertFalse(np.array_equal(a,b))
  c.units='px'
  with self.assertRaises(ValueError):c.matrix()
 def test_ipc_all_object_bits_and_holes(self):
  f,b,o=data();vm=adapt(b,o,{'a':{'role':'stock'},'b':{'role':'fixture'},'shape':{'role':'exclusion'}},identity(f),f,required=('stock','fixture','exclusion'))
  clone=pickle.loads(pickle.dumps(vm))
  self.assertEqual(vm.document,clone.document)
  for key in vm.object_masks:np.testing.assert_array_equal(vm.object_masks[key],clone.object_masks[key])
  for key in vm.layers:np.testing.assert_array_equal(vm.layers[key],clone.layers[key])

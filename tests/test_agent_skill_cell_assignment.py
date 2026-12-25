from pathlib import Path
import runpy
import pytest

assign = runpy.run_path(str(Path(__file__).resolve().parents[1] /
    'runtime/agent_skills/builtin/gui-tables-grids/references/assignment.py.txt'))['assign_word']

def call(box, cells):
    return assign(box, cells, minimum_coverage=.5, minimum_margin=.1)

def test_small_word_inside_large_cell_uses_word_coverage_not_iou():
    assert call((2,2,4,4), {'wide':(0,0,100,20)})[:2] == ('unique','wide')

def test_straddling_columns_is_ambiguous_independent_of_order():
    cells={'a':(0,0,10,10),'b':(10,0,20,10)}
    assert call((8,2,12,5),cells)[:2] == ('ambiguous',None)
    assert call((8,2,12,5),dict(reversed(list(cells.items()))))[:2] == ('ambiguous',None)

def test_overlapping_merged_cell_model_does_not_pick_first():
    assert call((2,2,4,4),{'a':(0,0,10,10),'b':(0,0,20,10)})[0] == 'ambiguous'

def test_empty_or_outside_remains_unassigned():
    assert call((2,2,4,4),{})[0]=='unassigned'
    assert call((2,2,4,4),{'a':(4,0,10,10)})[0]=='unassigned'

@pytest.mark.parametrize('box',[(0,0,0,2),(0,0,float('nan'),2)])
def test_invalid_geometry_rejected(box):
    with pytest.raises(ValueError): call(box,{'a':(0,0,10,10)})

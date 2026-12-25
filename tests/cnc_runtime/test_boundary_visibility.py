"""Batched visibility must match independent scalar samples, including ROI edges."""
import numpy as np
from cnc_runtime.vision import _visible_edges


def test_all_boundary_samples_match_scalar_reference():
    rng=np.random.default_rng(20261016)
    for _ in range(30):
        distance=rng.choice([0.,2.9,3.,3.1,8.],size=(43,57))
        dx,dy=13,29;corners=rng.uniform([dx-20,dy-20],[dx+77,dy+63],(4,2))
        expected=[]
        for i in range(4):
            edge=[]
            for t in np.linspace(0,1,80):
                x,y=np.rint(corners[i]*(1-t)+corners[(i+1)%4]*t).astype(int)
                edge.append(dx<=x<dx+57 and dy<=y<dy+43 and distance[y-dy,x-dx]<=3)
            expected.append(edge)
        assert np.array_equal(_visible_edges(corners,distance,dx,dy),expected)

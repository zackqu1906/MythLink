"""Check weak-label geometry and local-shape invariants, not model accuracy."""
import sys
from pathlib import Path
import numpy as np

sys.path.append(str(Path(__file__).resolve().parents[1]/'tools'))
from analyze_stroke_relations import direction, signatures, geometry_features


def test_second_horizontal_is_below_but_air_gap_goes_left():
    strokes=[np.array([[0.,0.],[10.,0.]]),np.array([[0.,3.],[10.,3.]])]
    assert signatures(strokes,'relation') == [(1,True)]
    assert signatures(strokes,'gap') == [(2,True)]


def test_diagonal_and_overlapping_centers_are_not_clear():
    assert direction([1.,1.],10.)[1] is False
    assert direction([0.,0.],10.)[1] is False
    assert direction([.1,0.],10.)[1] is False
    assert direction([-2.,.5],10.) == (2,True)


def test_local_geometry_has_no_absolute_position_or_scale():
    a=np.array([[0.,0.],[4.,1.],[6.,0.]])
    b=np.array([[0.,0.],[0.,5.]])
    np.testing.assert_allclose(geometry_features(a,b),geometry_features(a+[50,60],b+[-9,13]))
    np.testing.assert_allclose(geometry_features(a,b),geometry_features(a*3,b*3))

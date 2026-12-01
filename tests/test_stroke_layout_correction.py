import sys
from pathlib import Path
import numpy as np

sys.path.append(str(Path(__file__).resolve().parents[1]/'tools'))
from optimize_stroke_layout import adapt_map, relation_gap_target, apply_exported, features
from analyze_stroke_layout import chain
from analyze_stroke_relations import center


def test_relation_target_places_centers_despite_different_stroke_shapes():
    a=np.array([[0.,0.],[2.,0.]])
    b=np.array([[0.,0.],[4.,0.]])
    item=dict(normalized=[a,b],center_target=np.array([[0.,1.]]))
    gaps=relation_gap_target(item)
    placed=chain(item['normalized'],gaps)
    np.testing.assert_allclose(center(placed[1])-center(placed[0]),[0,1])
    np.testing.assert_allclose(np.diff(placed[1],axis=0),np.diff(b,axis=0))


def test_contact_calibration_recovers_mapping_and_handles_rank_deficiency():
    prior=np.array([[1.,0.,0.],[0.,1.,0.]])
    pairs=[(g,prior@g) for g in np.eye(3)]
    np.testing.assert_allclose(adapt_map(pairs,prior),prior)
    result=adapt_map([(np.array([1.,0.,0.]),np.array([2.,0.]))]*3,prior)
    assert np.isfinite(result).all()
    assert 1 < result[0,0] < 2


def test_exported_inference_needs_no_character_or_template():
    a=np.array([[0.,0.],[1.,0.]])
    item=dict(normalized=[a,a],strokes=[a,a],scale=1.,gyro=np.ones((20,3)),pairs=[],
        sample=dict(windowStartStep=0,contacts=[dict(startStep=0,endStep=3),dict(startStep=10,endStep=14)]))
    mapping=np.array([[1.,0.,0.],[0.,1.,0.]])
    x=features(item,mapping,'adaptive_shape');n=x.shape[1]
    model=dict(mode='adaptive_shape',contact_map=mapping.tolist(),feature_mean=[0]*n,
        feature_scale=[1]*n,coefficients=np.ones((2,n)).tolist(),intercept=[1,2])
    expected=apply_exported(model,item)
    poisoned={**item,'character':'wrong','template':None,'target':np.array([[999,999]])}
    np.testing.assert_allclose(apply_exported(model,poisoned),expected)
    np.testing.assert_allclose(expected,x@np.ones((n,2))+[1,2])

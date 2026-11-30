import sys
from pathlib import Path
import numpy as np
sys.path.append(str(Path(__file__).resolve().parents[1]/'tools'))
from evaluate_historical_layout_correction import verified_contact


def test_contact_requires_matching_recorded_displacements_not_just_time():
    c=dict(start_step=10,end_step=13,accepted=True,mono=5.)
    moves={10:(99,99),11:(1,2),12:(3,-1)}
    result=verified_contact([[0,0],[1,2],[4,1]],[c],moves,5.1)
    assert result['startStep']==10 and result['endStep']==12
    assert [p['step'] for p in result['points']]==[10,11,12]
    assert verified_contact([[0,0],[1,2],[4,2]],[c],moves,5.1) is None


def test_missing_frame_or_old_contact_is_rejected():
    c=dict(start_step=10,end_step=13,accepted=True,mono=5.)
    points=[[0,0],[1,2],[4,1]]
    assert verified_contact(points,[c],{10:(0,0),11:(1,2)},5.1) is None
    assert verified_contact(points,[c],{10:(0,0),11:(1,2),12:(3,-1)},8.) is None


def test_mismatched_count_and_rejected_contact_are_not_aligned():
    c=dict(start_step=10,end_step=13,accepted=False,mono=5.)
    assert verified_contact([[0,0],[1,2],[4,1]],[c],{10:(0,0),11:(1,2),12:(3,-1)},5.1) is None
    c['accepted']=True
    assert verified_contact([[0,0],[1,2]],[c],{10:(0,0),11:(1,2),12:(3,-1)},5.1) is None

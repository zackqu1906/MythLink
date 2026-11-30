import copy
from pathlib import Path
import sys

import numpy as np

sys.path.append(str(Path(__file__).resolve().parents[1] / 'tools'))
from train_web_practice_layout import (
    export_model, match_commits, native_compositions, predict_exported,
    shape_features, train_shape, web_items,
)


def fixtures():
    time = '2026-11-18T09:30:00+00:00'
    strokes = [dict(kind='stroke', session='s', timestamp=time, disposition='recognized',
                    code_before='h' * i, code='h' * (i + 1), recognition=dict(category='h'),
                    input=dict(points=[[0, 0], [1, 0], [2, 0]],
                               contact=dict(complete=True, start_step=10, end_step=13,
                                            stream_id=f'epoch-{i}')))
               for i in range(2)]
    commit = dict(kind='commit', session='s', timestamp=time, code='hh', delivered=True, character='三')
    event = dict(kind='commit', mode='system', sequence=1, timestamp=time, round_number=2,
                 target='三', character='三', delivered=True, correct=True)
    templates = {'三': [np.array([[0, y], [2, y]], float) for y in (0, 2, 4)]}
    return dict(events=[event]), strokes + [commit], {'三': 'hhh'}, templates


def test_partial_canonical_word_keeps_only_observed_geometry_and_no_fake_imu():
    web, rows, codes, templates = fixtures()
    items, audit = web_items(web, rows, codes, templates)
    assert len(items) == 1
    assert audit[0]['status'] == 'included_prefix'
    assert len(items[0]['normalized']) == 2 and len(items[0]['target']) == 1
    assert len(items[0]['template']) == 2
    assert not items[0]['imu_available']
    assert 'gyro' not in items[0]
    # Reset streams are kept as metadata, not misrepresented as continuous IMU.
    assert audit[0]['stream_ids'] == ['epoch-0', 'epoch-1']


def test_missing_or_edited_strokes_are_not_reconstructed_from_code():
    web, rows, codes, templates = fixtures()
    broken = copy.deepcopy(rows)
    broken[1]['code_before'] = ''
    assert not native_compositions(broken)[0]['valid']
    items, audit = web_items(web, broken, codes, templates)
    assert not items and audit[0]['status'] == 'edited_or_incomplete_stroke_chain'
    items, audit = web_items(web, rows[1:], codes, templates)
    assert not items and audit[0]['status'] == 'edited_or_incomplete_stroke_chain'


def test_incorrect_commits_and_noncanonical_codes_are_excluded():
    web, rows, codes, templates = fixtures()
    web['events'][0]['correct'] = False
    assert web_items(web, rows, codes, templates)[1][0]['status'] == 'incorrect_web_commit'
    web['events'][0]['correct'] = True
    assert web_items(web, rows, {'三': 'hsh'}, templates)[1][0]['status'] == 'noncanonical_stroke_sequence'
    rows[0]['input']['contact']['end_step'] += 1
    assert web_items(web, rows, codes, templates)[1][0]['status'] == 'incomplete_contact_points'


def test_matching_rejects_ambiguous_reused_or_remote_commits():
    web, rows, _, _ = fixtures()
    native = native_compositions(rows)
    assert match_commits(web['events'], native)[0][1] is not None
    assert match_commits(web['events'], native * 2)[0][1] is None
    matched = match_commits(web['events'] * 2, native)
    assert matched[0][1] is not None and matched[1][1] is None
    web['events'][0]['timestamp'] = '2026-11-18T09:31:00+00:00'
    assert match_commits(web['events'], native)[0][1] is None


def test_shape_model_export_uses_neither_labels_nor_imu_during_inference():
    web, rows, codes, templates = fixtures()
    items, _ = web_items(web, rows, codes, templates)
    fitted = train_shape(items, 10.)
    artifact = export_model(fitted, items, 10.)
    observation = dict(normalized=items[0]['normalized'])
    result = predict_exported(artifact, observation)
    np.testing.assert_allclose(result, fitted.predict(shape_features(observation)))
    poisoned = dict(observation, character='错', template=None, gyro=np.full((3, 3), np.nan),
                    center_target=np.array([[999, 999]]))
    np.testing.assert_allclose(predict_exported(artifact, poisoned), result)

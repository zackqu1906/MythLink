import copy
import json
from pathlib import Path
import struct
import sys

import numpy as np
import pytest
import torch

sys.path.append(str(Path(__file__).resolve().parents[1] / 'tools'))
from train_penup_tcn import observations, pack_observations, shuffle_sensors, EndpointExpert, SIZES
from evaluate_historical_layout_correction import extract


def observed_item():
    raw = np.zeros((201, 6))
    raw[:, 0] = np.arange(100, 301)
    raw[:, 3:] = [1., 2., 3.]
    return dict(id='example', imu=raw, normalized=[np.array([[0., 0.], [1., 0.]])] * 2,
                sample=dict(windowStartStep=100, windowEndStep=300,
                            contacts=[dict(startStep=110, endStep=149), dict(startStep=200, endStep=250)]))


def test_sequence_context_keeps_contact_air_boundaries_and_six_channels():
    obs = observations(observed_item())[0]
    assert obs['sequence'].shape == (sum(SIZES), 6)
    np.testing.assert_allclose(obs['sequence'][[0, 31, 32, 95, 96, 127], 0], [110, 149, 150, 199, 200, 239])
    np.testing.assert_allclose(obs['sequence'][:, 3:], 0)
    np.testing.assert_allclose(np.expm1(obs['durations']), [.2, .25, .2], atol=1e-7)
    assert obs['bounds'] == (110, 149, 200, 239)


def test_observation_extraction_ignores_character_labels_and_rejects_bad_windows():
    item = observed_item()
    expected = observations(item)[0]['sequence']
    unlabelled = pack_observations([item])
    assert 'target' not in unlabelled and unlabelled['ids'] == ['example']
    item.update(character='错', target=np.array([[999., 999.]]), template=None)
    np.testing.assert_array_equal(observations(item)[0]['sequence'], expected)
    item['sample']['windowEndStep'] += 1
    with pytest.raises(ValueError, match='boundaries'):
        observations(item)
    item = observed_item()
    item['sample']['contacts'][1]['startStep'] = 150
    with pytest.raises(ValueError, match='pen-up'):
        observations(item)


def test_shuffle_changes_only_sensor_assignment_not_shape_timing_or_labels():
    data = dict(ids=['a', 'a', 'b', 'b', 'c', 'c'], sequence=np.arange(72).reshape(6, 2, 6),
                durations=np.arange(18).reshape(6, 3), geometry=np.ones((6, 14)),
                target=np.arange(12).reshape(6, 2), offset=np.zeros((6, 2)))
    changed, order = shuffle_sensors(data, 17)
    assert sorted(order.tolist()) == list(range(6))
    assert all(data['ids'][i] != data['ids'][j] for i, j in enumerate(order))
    np.testing.assert_array_equal(changed['sequence'], data['sequence'][order])
    for key in ('durations', 'geometry', 'target', 'offset'):
        np.testing.assert_array_equal(changed[key], data[key])
    np.testing.assert_array_equal(shuffle_sensors(data, 17)[1], order)


def test_expert_prediction_has_no_target_dependency_and_roundtrips(tmp_path):
    torch.manual_seed(3)
    model = EndpointExpert('context_tcn').eval()
    with torch.no_grad():
        model.head[-1].weight.normal_(std=.1)
    batch = dict(geometry=torch.randn(3, 14), sequence=torch.randn(3, 128, 6),
                 durations=torch.randn(3, 3), prior=torch.randn(3, 2))
    expected = model(batch)
    poisoned = dict(batch, target=torch.full((3, 2), float('nan')), character='错', template=None)
    torch.testing.assert_close(model(poisoned), expected)
    path = tmp_path / 'expert.pt'
    torch.save(model.state_dict(), path)
    other = EndpointExpert('context_tcn').eval()
    other.load_state_dict(torch.load(path, weights_only=True))
    torch.testing.assert_close(other(batch), expected)


def test_opt_in_historical_six_axis_export_preserves_existing_extraction(tmp_path):
    rows = [dict(kind='session', synthetic=False)]
    for seq in range(5):
        values = np.zeros((20, 6))
        values[:, 0] = np.arange(seq*20+1, seq*20+21)*.125
        values[:, 3:] = [1., 2., 3.]
        packet = b'\x21\x05' + struct.pack('<HBIB', seq, 20, seq*100, 1)
        packet += struct.pack('<' + 'e'*120, *values.ravel())
        rows.append(dict(kind='token_packet', hex=packet.hex()))
    moves = [dict(kind='move', step=start+i, dx=float(i > 0), dy=0.)
             for start in (10, 30) for i in range(3)]
    rows.append(dict(kind='sdk_batch', events=moves))
    for i, start in enumerate((10, 30)):
        rows.append(dict(kind='collector_result', start_step=start, end_step=start+3,
                         accepted=True, mono=i+.1))
        rows.append(dict(kind='application_event', event_kind='stroke', mono=i+.2,
                         event=dict(points=[[0., 0.], [1., 0.], [2., 0.]], code='h'*(i+1),
                                    result=dict(category='h'))))
    rows.append(dict(kind='application_event', event_kind='commit', event=dict(character='二', code='hh')))
    path = tmp_path / 'recording.jsonl'
    path.write_text('\n'.join(json.dumps(r) for r in rows), encoding='utf-8')
    original, first_audit = extract(path, {'二': 'hh'})
    full, second_audit = extract(path, {'二': 'hh'}, include_imu=True)
    assert len(original) == len(full) == 1
    assert first_audit == second_audit and 'imu' not in original[0]
    assert full[0]['imu'].shape == (72, 6)
    np.testing.assert_array_equal(full[0]['imu'][:, 0], np.arange(1, 73)*.125)
    np.testing.assert_allclose(full[0]['gyro'], original[0]['gyro'])
    for a, b in zip(full[0]['strokes'], original[0]['strokes']):
        np.testing.assert_array_equal(a, b)

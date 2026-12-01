import json
from pathlib import Path
import tempfile
import unittest
import uuid

from tools.tablet_stroke_lab.server import Lab, transitions, validate_trial


def event(kind, t, x, y):
    return dict(kind=kind, host_ms=t+1000, client_ms=t, x=x, y=y)


class CaptureTests(unittest.TestCase):
    def test_air_is_endpoint_constraint_not_interpolated_path(self):
        events = [event('down', 0, .1, .2), event('up', 100, .3, .2),
                  event('down', 300, .1, .6), event('up', 400, .7, .6)]
        t = transitions(events)[0]
        self.assertAlmostEqual(t['dx'], -.2)
        self.assertAlmostEqual(t['dy'], .4)
        self.assertEqual(t['duration_ms'], 200)
        self.assertIsNone(t['continuous_air_trajectory'])
        self.assertIsNone(t['z'])

    def test_cancel_does_not_create_air_label(self):
        events = [event('down', 0, 0, 0), event('cancel', 10, 0, 0),
                  event('down', 30, 1, 1), event('up', 40, 1, 1)]
        self.assertEqual(transitions(events), [])

    def test_reject_incomplete_and_bad_timestamps(self):
        for events in ([event('down', 1, 0, 0), event('move', 2, 0, 0)],
                       [event('down', 2, 0, 0), event('up', 1, 0, 0)],
                       [event('down', 1, float('nan'), 0), event('up', 2, 0, 0)]):
            with self.assertRaises(ValueError):
                validate_trial(dict(id=str(uuid.uuid4()), events=events))

    def test_retry_is_idempotent_and_session_path_is_checked(self):
        with tempfile.TemporaryDirectory() as d:
            lab = Lab(Path(d))
            (Path(d)/'session').mkdir()
            data = dict(id=str(uuid.uuid4()), session_id='session',
                        events=[event('down', 1, 0, 0), event('up', 2, 0, 0)])
            a = lab.save_trial(data)
            original = Path(a['file']).read_bytes()
            lab.save_trial(data)
            self.assertEqual(Path(a['file']).read_bytes(), original)
            self.assertEqual(json.loads(original)['transitions'], [])
            data['session_id'] = '../outside'
            with self.assertRaises(ValueError):
                lab.save_trial(data)


if __name__ == '__main__':
    unittest.main()

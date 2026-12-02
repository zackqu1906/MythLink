from proximic_ring.ui.proximity.proximity_timeline import ProximityTimeline
from test_proximity import proximity, prepare


def test_history_keeps_original_thresholds_and_distinct_state_events():
    clock = [0.0]
    timeline = ProximityTimeline(clock=lambda: clock[0])
    timeline.record(dict(baseline=-64, threshold=-72, state="normal", raw=-62, smoothed=-63), sample=True)
    first = timeline.points[0]
    clock[0] = 1
    timeline.record_walk(.91, True, False, False, 1000)
    clock[0] = 2
    timeline.record(dict(marker="lock", state="locking"))
    clock[0] = 3
    timeline.record(dict(baseline=-80, threshold=-86, state="normal", raw=-79, smoothed=-78), sample=True)
    assert timeline.points[0] == first
    assert timeline.points[1]["walking"] and timeline.points[2]["marker"] == "lock"
    assert timeline.points[-1]["threshold"] == -86
    assert [p["time"] for p in timeline.window(0, 2000)] == [0, 1000, 2000]


def test_history_retains_old_segments_then_expires_them():
    clock = [0.0]
    timeline = ProximityTimeline(clock=lambda: clock[0])
    for t in (0, 100, 200, 300):
        clock[0] = t
        timeline.record(dict(raw=-65, smoothed=-65), sample=True)
    assert len(timeline.window(0, 100000)) == 2
    clock[0] = 2010
    timeline.record(dict(state="paused", marker="wake"))
    assert all(p["time"] >= 300000 for p in timeline.points)


def test_trace_does_not_duplicate_samples_on_state_or_model_events(proximity):
    c, _ = proximity; prepare(c); c.enabled = True
    trace = dict(event="signal_trace", sample_id=1, raw_rssi=-70, decision_rssi=-70, baseline=-64, near=-70)
    c._process.send(trace | dict(signal_state="normal"))
    c._process.send(trace | dict(signal_state="locking"))
    assert [p["raw"] for p in c.signalTimeline.points if p["sample"]] == [-70]
    c._process.send(dict(event="signal_trace", signal_state="disconnected"))
    c._process.send(trace)
    assert c.signalTimeline.points[-1]["sample"]


def test_manual_capture_plots_before_calibration_and_disable_preserves_history(proximity):
    c, _ = proximity; prepare(c); c.startCalibration()
    c._process.send(dict(event="calibration_sample", sample_id=1, raw_rssi=-78, decision_rssi=-76))
    point = c.signalTimeline.points[-1]
    assert point["sample"] and point["state"] == "calibrating"
    assert point["baseline"] == -64
    c.cancelCalibration()
    assert point in c.signalTimeline.points and c.signalTimeline.state == "paused"


def test_trace_clock_preserves_event_spacing_when_delivery_is_batched(proximity):
    c, _ = proximity; prepare(c); c.enabled = True
    c.signalTimeline.reset()
    clock = [100.0]
    c.signalTimeline._clock = lambda: clock[0]
    trace = dict(event="signal_trace", signal_state="normal", baseline=-64, lock=-72,
                 raw_rssi=-62, decision_rssi=-63)
    c._process.send(trace | dict(sample_id=1, trace_uptime=10.0))
    clock[0] = 102
    c._process.send(trace | dict(sample_id=2, trace_uptime=10.5))
    c._process.send(trace | dict(sample_id=3, trace_uptime=11.0))
    assert [p["time"] for p in c.signalTimeline.points] == [10000, 10500, 11000]

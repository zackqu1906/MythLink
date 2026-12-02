import json
from pathlib import Path

import pytest
from PySide6.QtCore import QObject, QCoreApplication, QSettings, Signal

from proximic_ring.ui.proximity import proximity_controller as module


class Process(QObject):
    readyReadStandardOutput = Signal()
    readyReadStandardError = Signal()
    finished = Signal(int, int)
    errorOccurred = Signal(int)

    def __init__(self, parent):
        super().__init__(parent); self.output = b""; self.writes = []; self.killed = False
    def setProcessChannelMode(self, _): pass
    def start(self, path, args): self.path = path; self.args = args
    def readAllStandardOutput(self):
        output, self.output = self.output, b""; return output
    def readAllStandardError(self): return b""
    def write(self, data): self.writes.append(data)
    def closeWriteChannel(self): pass
    def kill(self): self.killed = True
    def send(self, data):
        self.output += json.dumps(data).encode() + b"\n"; self.readyReadStandardOutput.emit()


@pytest.fixture
def proximity(tmp_path, monkeypatch):
    app = QCoreApplication.instance() or QCoreApplication([])
    helper = tmp_path / "helper"; helper.touch()
    monkeypatch.setattr(module, "helper_path", lambda: helper)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat)
    c = module.ProximityController(settings=settings, process_factory=Process)
    yield c, settings
    c.close()


def prepare(c):
    c.useDevice("a44fbefd-c2d7-46ce-a9a2-731f1d5b2cf3", "Ringo test")
    c.refresh(); proc = c._process
    proc.send(dict(event="status", permission=True, password=True, password_access=True, error=""))
    proc.finished.emit(0, 0)
    calibrate(c)


def calibrate(c, baseline=-64):
    c.startCalibration()
    proc = c._process
    token = c._live_calibration_id
    proc.send(dict(event="calibration_complete", device=c._target, baseline=baseline,
                   samples=[baseline] * 20, duration_seconds=10, capture_id=token))
    if token:
        proc.send(dict(event="calibration_finished", capture_id=token, result="saved"))
    else:
        proc.finished.emit(0, 0)


def test_explicit_opt_in_and_prerequisites(proximity):
    c, settings = proximity
    assert not c.enabled and c._process is None
    c.enabled = True
    assert not c.enabled and "连接戒指" in c.error
    c.useDevice("not-a-uuid", "fake")
    assert not c._target
    prepare(c)
    assert not c.enabled
    c.enabled = True
    assert c.enabled and settings.value("proximity/enabled", type=bool)
    assert c._process.args == ["monitor", c._target, "-64"]
    assert "password" not in settings.allKeys()


def test_lock_ack_only_after_voice_pause_and_ignore_late_messages(proximity, monkeypatch):
    monkeypatch.setattr(module.ProximityController, "lock_connection_ready", property(lambda self: True))
    c, _ = proximity; prepare(c); c.enabled = True
    process = c._process; order = []
    c.lockTriggered.connect(lambda: order.append(("pause", len(process.writes))))
    process.send(dict(event="lock_trigger"))
    assert order == [("pause", 0)] and process.writes == []
    c.enabled = False
    assert process.killed
    process.send(dict(event="lock_trigger"))
    process.send(dict(event="monitor", state="old", permission=True))
    assert len(process.writes) == 0 and c.status == "已关闭"


def test_walk_decisions_reach_diagnostics_with_complete_rssi_and_quiet_score_summary(proximity):
    c, _ = proximity
    prepare(c)
    c.enabled = True
    process = c._process
    logged = []
    c.diagnostic.connect(logged.append)
    for score in (0.39, 0.8, 0.48):
        process.send(dict(event="walk_score", uptime=5, score=score, walking=False, away=False))
    assert not logged
    process.send(dict(event="monitor", connected=True, permission=True, locked=False))
    assert logged[-1]["walk_score_count"] == 3 and logged[-1]["walk_peak_score"] == 0.8
    levels = [-64.5, -65, -64, -65.5]
    process.send(dict(event="walk_decision", phase="walk_window", decision_ms=6050,
                      band_start_ms=5000, window_start_ms=900, window_end_ms=5900,
                      rssi_sample_ms=[1800, 2850, 3900, 4950], wake_window_start_ms=1900,
                      wake_rssi_group_ms=[2850, 3900, 4950], wake_rssi_dbm=levels[1:],
                      rssi_dbm=levels, reason="median_drop_too_small", away=False,
                      near_threshold_dbm=-70, wake_reason="median_rise_too_small", approach=False, other="ignored"))
    row = logged[-1]
    assert row["action"] == "walk_decision" and row["reason"] == "median_drop_too_small"
    assert row["window_end_ms"] - row["window_start_ms"] == 5000 and row["rssi_count"] == len(levels)
    assert row["rssi_sample_ms"] == [1800, 2850, 3900, 4950]
    assert row["wake_window_start_ms"] == 1900 and row["wake_rssi_dbm"] == levels[1:]
    assert row["rssi_dbm"] == levels and row["near_threshold_dbm"] == -70
    assert not row["approach"] and row["wake_reason"] == "median_rise_too_small"
    assert "other" not in row
    process.send(dict(event="monitor", connected=False, permission=True, locked=False))
    assert logged[-1]["walk_score_count"] == 0 and logged[-1]["walk_peak_score"] is None


def test_password_dialog_is_native_no_secret_in_python(proximity):
    c, settings = proximity; prepare(c); c.enabled = True
    old = c._process
    c.configurePassword()
    assert not c.enabled and old.killed
    assert c._process.args == ["password"] and c.busy
    assert all("password" not in key.lower() for key in settings.allKeys())
    c._process.send(dict(event="status", permission=True, password=True, password_access=True))
    c._process.finished.emit(0, 0)
    assert c.passwordConfigured and not c.enabled


def test_monitor_hang_stops_without_retrying_unlock(proximity):
    c, _ = proximity; prepare(c); c.enabled = True
    old = c._process
    c._timeout()
    assert old.killed and c._process is None and "未响应" in c.error
    old.finished.emit(0, 0)
    assert c._process is None


def test_live_signal_uses_each_native_callback_and_expires(proximity):
    c, _ = proximity; prepare(c); c.enabled = True
    proc = c._process
    proc.send(dict(event="calibration_sample", raw_rssi=-82, decision_rssi=-71.24))
    assert c.rawRssi == "-82.0" and c.rssi == "-71.2"
    proc.send(dict(event="monitor", connected=True, rssi=-71, raw_rssi=-82, rssi_age_seconds=0.1))
    assert c.rssi == "-71.2"  # A rounded summary must not replace the real decision value.
    proc.send(dict(event="calibration_sample", raw_rssi=-61, decision_rssi=-67.144))
    assert c.rawRssi == "-61.0" and c.rssi == "-67.1"
    c._signal_timer.timeout.emit()
    assert c.rawRssi == c.rssi == "—"
    assert c.savedCalibration["baseline"] == -64


@pytest.mark.parametrize("ending", ["disconnect", "stale", "invalid", "stop", "exit", "device"])
def test_live_signal_does_not_outlive_its_connection(proximity, ending):
    c, _ = proximity; prepare(c); c.enabled = True
    proc = c._process
    proc.send(dict(event="calibration_sample", raw_rssi=-63, decision_rssi=-64))
    if ending in {"disconnect", "stale"}:
        proc.send(dict(event="monitor", connected=ending != "disconnect", raw_rssi=-63,
                       rssi=-64, rssi_age_seconds=3 if ending == "stale" else 0))
    elif ending == "invalid":
        proc.send(dict(event="calibration_sample", raw_rssi=127, decision_rssi=-64))
    elif ending == "stop":
        c.enabled = False
    elif ending == "exit":
        proc.finished.emit(1, 0)
    else:
        c.useDevice("023cb503-2538-4c12-80a2-e4ed8f214fc1", "other")
    assert c.rawRssi == c.rssi == "—"


def test_live_signal_during_manual_calibration_and_monitor_fallback(proximity):
    c, _ = proximity
    c.useDevice("a44fbefd-c2d7-46ce-a9a2-731f1d5b2cf3", "Ringo test")
    c.startCalibration()
    c._process.send(dict(event="calibration_sample", raw_rssi=-65, decision_rssi=-64.5, collecting=True))
    assert c.rawRssi == "-65.0" and c.rssi == "-64.5"
    c.cancelCalibration()
    assert c.rawRssi == c.rssi == "—"
    prepare(c); c.enabled = True
    c._process.send(dict(event="monitor", connected=True, raw_rssi=-63, rssi=-64, rssi_age_seconds=1))
    assert c.rawRssi == "-63.0" and c.rssi == "-64.0"
    assert 0 < c._signal_timer.remainingTime() <= 2000


def test_protocol_handles_partial_lines_and_bounds_buffer(proximity):
    c, _ = proximity; c.refresh(); proc = c._process
    proc.output = b'{"event":"status",'; proc.readyReadStandardOutput.emit()
    assert not c.passwordConfigured
    proc.output = b'"password":true,"permission":true}\n'; proc.readyReadStandardOutput.emit()
    assert c.passwordConfigured and c.permissionReady
    proc.output = b"x" * 33000; proc.readyReadStandardOutput.emit()
    assert proc.killed and "通信异常" in c.error


def test_follow_main_window_device(proximity):
    c, _ = proximity
    prepare(c); c.enabled = True
    target = c._target
    c.useDevice("023cb503-2538-4c12-80a2-e4ed8f214fc1", "other")
    assert c._target != target
    assert c._process is None and "校准" in c.error


def test_process_failure_and_status_refresh_never_launch_lock_action(proximity):
    c, _ = proximity; c.refresh()
    proc = c._process
    assert proc.args == ["status"]
    proc.errorOccurred.emit(0)
    assert c._process is None and not c.enabled
    assert "无法运行" in c.error


def test_monitor_error_is_visible_and_does_not_restart(proximity):
    c, _ = proximity; prepare(c); c.enabled = True
    proc = c._process
    proc.send(dict(event="error", error="无法读取钥匙串"))
    proc.finished.emit(1, 0)
    assert c.error == "无法读取钥匙串" and c._process is None


def test_same_ring_reconnect_keeps_monitor_and_lock_ownership(proximity):
    c, settings = proximity; prepare(c); c.enabled = True
    proc = c._process
    c.useDevice(c._target, "same ring")
    assert c._process is proc and not proc.killed
    assert not any(key in settings.allKeys() for key in ("proximity/device", "proximity/name"))


def test_settings_corruption_does_not_break_main_ui(tmp_path, monkeypatch):
    app = QCoreApplication.instance() or QCoreApplication([])
    settings = QSettings(str(tmp_path / "bad.ini"), QSettings.IniFormat)
    settings.setValue("proximity/awaySamples", "invalid")
    settings.setValue("proximity/lockRSSI", -30)
    c = module.ProximityController(settings=settings, process_factory=Process)
    assert not settings.contains("proximity/awaySamples")
    assert not settings.contains("proximity/lockRSSI")
    c.close()


def test_retire_departure_durations_without_changing_calibration(proximity):
    c, settings = proximity
    prepare(c)
    target = c._target
    original = settings.value("proximity/calibrations/" + target)
    c.close()
    settings.setValue("proximity/awayDelay", 8)
    settings.setValue("proximity/lostDelay", 20)
    settings.setValue("proximity/walkDurationMs", 60000)
    migrated = module.ProximityController(settings=settings, process_factory=Process)
    try:
        assert not settings.contains("proximity/walkDurationMs")
        assert not settings.contains("proximity/lostDelay")
        assert not settings.contains("proximity/awayDelay")
        migrated.useDevice(target, "same ring")
        assert settings.value("proximity/calibrations/" + target) == original
        assert migrated.savedCalibration["baseline"] == -64
    finally:
        migrated.close()


def test_packaging_probe_does_not_start_saved_enabled_monitor(tmp_path, monkeypatch):
    app = QCoreApplication.instance() or QCoreApplication([])
    settings = QSettings(str(tmp_path / "probe.ini"), QSettings.IniFormat)
    settings.setValue("proximity/enabled", True)
    monkeypatch.setenv("PROXIMIC_STARTUP_PROBE", "1")
    c = module.ProximityController(settings=settings, process_factory=Process)
    app.processEvents()
    assert not c.enabled and c._process is None
    assert settings.value("proximity/enabled", type=bool)  # Probe does not alter user preference.
    c.close()


def test_saved_password_without_keychain_access_cannot_start_monitor(proximity):
    c, _ = proximity
    c.useDevice("a44fbefd-c2d7-46ce-a9a2-731f1d5b2cf3", "Ringo test")
    c.refresh(); c._process.send(dict(event="status", permission=True, password=True, password_access=False))
    c._process.finished.emit(0, 0)
    c.enabled = True
    assert not c.enabled and "允许访问已存密码" in c.error and c._process is None
    c.authorizePassword()
    assert c._process.args == ["authorize-password"] and c.busy
    c._process.send(dict(event="status", permission=True, password=True, password_access=True))
    c._process.finished.emit(0, 0)
    assert c.passwordAccessReady and not c.enabled
    calibrate(c)
    c.enabled = True
    assert c._process.args[0] == "monitor"


def test_automatic_thresholds_are_live_read_only_and_clear_on_disconnect(proximity):
    c, settings = proximity
    assert not settings.contains("proximity/lockRSSI") and not settings.contains("proximity/unlockRSSI")
    prepare(c); c.enabled = True
    c._process.send(dict(event="monitor", permission=True, thresholds_ready=True,
                         baseline=-68, unlock=-74, calibration_samples=40))
    assert c.learnedThresholds["thresholds_ready"] is True
    assert c.learnedThresholds["unlock"] == -74
    c._process.send(dict(event="monitor", permission=True, thresholds_ready=True,
                         baseline=-69, unlock=-75, calibration_samples=41))
    assert c.learnedThresholds["unlock"] == -75
    c.enabled = False
    assert c.learnedThresholds == {}


def test_calibration_trace_preserves_gate_and_effective_boundaries(proximity):
    c, _ = proximity
    prepare(c); c.enabled = True
    events = []
    c.diagnostic.connect(events.append)
    c._process.send(dict(event="calibration_sample", raw_rssi=-65, decision_rssi=-64.5,
                         collecting=False, lock=-80, unlock=-68, sample_interval_seconds=1.05))
    assert events[-1] == dict(action="calibration_sample", raw_rssi=-65, decision_rssi=-64.5,
                             collecting=False, lock=-80, unlock=-68, sample_interval_seconds=1.05)


@pytest.mark.skipif(module.sys.platform != "darwin", reason="macOS startup authorization check")
def test_saved_authorization_is_checked_silently_on_startup(proximity):
    c, settings = proximity
    assert not c.passwordStatusChecked
    QCoreApplication.processEvents()
    assert c._process.args == ["status"]
    c._process.send(dict(event="status", password=True, password_access=True, permission=True))
    c._process.finished.emit(0, 0)
    assert c.passwordStatusChecked and c.passwordAccessReady
    assert not any("password" in key.lower() for key in settings.allKeys())


def test_learning_progress_reaches_settings(proximity):
    c, _ = proximity
    prepare(c); c.enabled = True
    c._process.send(dict(event="monitor", permission=True, baseline=-70.5,
                         calibration_samples=43, calibration_window=23,
                         calibration_active=True, rssi_samples=81, raw_rssi=-72))
    assert c.learnedThresholds["baseline"] == -70.5
    assert c.learnedThresholds["calibration_window"] == 23
    assert c.learnedThresholds["rssi_samples"] == 81
    assert c.learnedThresholds["calibration_active"] is True
    c._process.send(dict(event="monitor", permission=True, calibration_samples=43,
                         calibration_window=23, calibration_active=False, rssi_samples=82))
    assert c.learnedThresholds["calibration_active"] is False
    assert c.learnedThresholds["calibration_window"] == 23
    c.close()

def test_old_unlock_delay_is_removed(tmp_path):
    settings = QSettings(str(tmp_path / "migration.ini"), QSettings.IniFormat)
    settings.setValue("proximity/nearDelay", 3)
    c = module.ProximityController(settings=settings, process_factory=Process)
    assert "proximity/nearDelay" not in settings.allKeys()
    c.close()


@pytest.mark.parametrize("selected", module.GESTURE_LABELS)
def test_locked_gesture_is_consumed_and_sent_only_once(proximity, monkeypatch, selected):
    monkeypatch.setattr(module.ProximityController, "lock_connection_ready", property(lambda self: True))
    import threading
    c, _ = proximity; prepare(c); c.enabled = True
    c.unlockGesture = selected
    proc = c._process
    conn = threading.Event()
    diagnostics = []
    c.diagnostic.connect(diagnostics.append)
    assert not c.filter_gesture(selected, conn)
    proc.send(dict(event="lock_trigger"))
    assert c.filter_gesture(selected, conn)
    token = "a44fbefd-c2d7-46ce-a9a2-731f1d5b2cf3"
    proc.send(dict(event="monitor", locked=True, unlock_token=token, permission=True))
    for gesture in module.GESTURE_LABELS:
        if gesture == selected:
            continue
        assert c.filter_gesture(gesture, conn)
    QCoreApplication.processEvents()
    assert not any(w.startswith(b"gesture-unlock") for w in proc.writes)
    for gesture in [selected, selected]:
        assert c.filter_gesture(gesture, conn)
    QCoreApplication.processEvents()
    assert proc.writes.count(("gesture-unlock " + token + "\n").encode()) == 1
    assert diagnostics[-1] == dict(action="gesture_unlock", gesture=selected)
    proc.send(dict(event="unlocked"))
    assert not c.filter_gesture(selected, conn)


def test_unlock_gesture_is_saved_without_restarting_monitor(proximity):
    c, settings = proximity
    assert c.unlockGesture == "snap"
    prepare(c); c.enabled = True
    proc = c._process
    calibration = c.savedCalibration
    c.unlockGesture = "clench"
    assert c._process is proc and not proc.killed and c.enabled
    assert c.savedCalibration == calibration
    assert settings.value("proximity/unlockGesture") == "clench"
    assert "握拳" in c.lockScreenMessage and "snap" not in c.lockScreenMessage
    for invalid in ("", "empty", "unknown"):
        c.unlockGesture = invalid
        assert c.unlockGesture == "clench"
    restored = module.ProximityController(settings=settings, process_factory=Process)
    try:
        assert restored.unlockGesture == "clench"
    finally:
        restored.close()


@pytest.mark.parametrize("saved", ["empty", "", 1, ["snap"]])
def test_invalid_saved_unlock_gesture_uses_snap(proximity, saved):
    _, settings = proximity
    settings.setValue("proximity/unlockGesture", saved)
    restored = module.ProximityController(settings=settings, process_factory=Process)
    try:
        assert restored.unlockGesture == "snap"
    finally:
        restored.close()


def test_changing_unlock_gesture_discards_queued_previous_choice(proximity):
    import threading
    c, _ = proximity; prepare(c); c.enabled = True
    proc = c._process; conn = threading.Event()
    token = "a44fbefd-c2d7-46ce-a9a2-731f1d5b2cf3"
    proc.send(dict(event="monitor", locked=True, unlock_token=token, permission=True))
    c.filter_gesture("snap", conn)
    c.unlockGesture = "clench"
    c.unlockGesture = "snap"  # Even returning to the same choice requires a fresh gesture.
    QCoreApplication.processEvents()
    assert not any(w.startswith(b"gesture-unlock") for w in proc.writes)
    c.filter_gesture("snap", conn)
    c.unlockGesture = "clench"
    c.filter_gesture("clench", conn)
    QCoreApplication.processEvents()
    c.filter_gesture("clench", conn)
    QCoreApplication.processEvents()
    assert proc.writes.count(("gesture-unlock " + token + "\n").encode()) == 1


def test_monitor_status_describes_selected_unlock_gesture(proximity):
    c, _ = proximity; prepare(c); c.enabled = True
    c.unlockGesture = "clench"
    c._process.send(dict(event="monitor", locked=True, unlock_ready=True, permission=True,
                         state="手势已连接，请弹指（snap）解锁"))
    assert c.status == "手势已连接，请握拳解锁"


def test_queued_gesture_cannot_cross_lock_or_connection(proximity):
    import threading
    c, _ = proximity; prepare(c); c.enabled = True
    proc = c._process; conn = threading.Event()
    token = "a44fbefd-c2d7-46ce-a9a2-731f1d5b2cf3"
    proc.send(dict(event="monitor", locked=True, unlock_token=token, permission=True))
    c.filter_gesture("snap", conn)
    proc.send(dict(event="monitor", locked=True, unlock_token="", permission=True))
    QCoreApplication.processEvents()
    assert not any(w.startswith(b"gesture-unlock") for w in proc.writes)
    proc.send(dict(event="monitor", locked=True, unlock_token=token, permission=True))
    c.filter_gesture("snap", conn); conn.set()
    QCoreApplication.processEvents()
    assert not any(w.startswith(b"gesture-unlock") for w in proc.writes)
    assert c.filter_gesture("tap", conn)  # Never fall through to voice on lock screen.


def test_requires_explicit_calibration_and_saves_per_ring_across_restart(proximity):
    c, settings = proximity
    target = "a44fbefd-c2d7-46ce-a9a2-731f1d5b2cf3"
    other = "023cb503-2538-4c12-80a2-e4ed8f214fc1"
    c.useDevice(target, "ring")
    c.refresh(); proc = c._process
    proc.send(dict(event="status", permission=True, password=True, password_access=True))
    proc.finished.emit(0, 0)
    c.enabled = True
    assert not c.enabled and "校准" in c.error
    calibrate(c, -63.5)
    saved = c.savedCalibration
    assert saved["baseline"] == -63.5 and len(saved["samples"]) == 20
    c.enabled = True
    assert c._process.args[-1] == "-63.5"
    # Live signal and a same-ring reconnect cannot overwrite the saved record.
    c._process.send(dict(event="monitor", baseline=-90, connected=True, permission=True))
    c.useDevice(target.upper(), "returned")
    assert c.savedCalibration == saved
    c.enabled = False
    c.useDevice(other, "other")
    assert not c.savedCalibration
    calibrate(c, -72)
    c.useDevice(target, "returned")
    assert c.savedCalibration == saved
    c.close()
    restarted = module.ProximityController(settings=settings, process_factory=Process)
    restarted.useDevice(target, "ring")
    assert restarted.savedCalibration == saved
    restarted.close()


def test_failed_cancelled_or_late_calibration_never_replaces_saved_data(proximity):
    c, settings = proximity; prepare(c)
    original = c.savedCalibration
    key = "proximity/calibrations/" + c._target
    serialized = settings.value(key)
    c.startCalibration(); proc = c._process
    proc.send(dict(event="calibration_progress", elapsed=4.5, samples=9))
    assert c.calibrating and c.calibrationElapsed == 4.5 and c.calibrationSamples == 9
    proc.send(dict(event="error", error="戒指断连，未保存")); proc.finished.emit(2, 0)
    assert not c.calibrating and c.savedCalibration == original
    c.startCalibration(); old = c._process
    c.cancelCalibration()
    old.send(dict(event="calibration_complete", device=c._target, baseline=-80,
                  samples=[-80] * 20, duration_seconds=10))
    assert c.savedCalibration == original and settings.value(key) == serialized
    c.startCalibration(); proc = c._process
    proc.send(dict(event="calibration_complete", device=c._target, baseline=-80,
                   samples=[-80] * 3, duration_seconds=10))
    assert "无效" in c.error and c.savedCalibration == original
    calibrate(c, -70)
    assert c.savedCalibration["baseline"] == -70


def test_calibration_while_monitoring_rejects_wrong_ring_and_resumes_original_baseline(proximity):
    c, _ = proximity; prepare(c); c.enabled = True
    monitor = c._process
    c.startCalibration()
    assert not monitor.killed and c._process is monitor and c.calibrating and c.enabled
    original = c.savedCalibration
    token = c._live_calibration_id
    c._process.send(dict(event="calibration_complete", device="wrong-device", baseline=-80,
                        samples=[-80] * 20, duration_seconds=10, capture_id=token))
    monitor.send(dict(event="calibration_finished", capture_id=token, result="cancelled"))
    assert c.savedCalibration == original and "无效" in c.calibrationStatus
    assert c._process.args == ["monitor", c._target, "-64"]


@pytest.mark.parametrize("enabled", [False, True])
def test_calibration_available_with_either_switch_state_and_restores_that_state(proximity, enabled):
    c, settings = proximity; prepare(c); c.enabled = enabled
    monitor = c._process
    preference = settings.value("proximity/enabled")
    c.startCalibration(); capture = c._process
    token = c._live_calibration_id
    assert c.calibrating
    if not enabled:
        assert capture.args == ["calibrate", c._target]
    assert c.enabled == enabled and settings.value("proximity/enabled") == preference
    if monitor:
        assert not monitor.killed and capture is monitor
        assert monitor.writes[-1].startswith(b"calibration-start ")
    capture.send(dict(event="calibration_complete", device=c._target, baseline=-70,
                      samples=[-70] * 20, duration_seconds=10, capture_id=token))
    if enabled:
        capture.send(dict(event="calibration_finished", capture_id=token, result="saved"))
    else:
        capture.finished.emit(0, 0)
    assert not c.calibrating and c.savedCalibration["baseline"] == -70
    assert "已保存" in c.calibrationStatus
    assert c.enabled == enabled and settings.value("proximity/enabled") == preference
    if enabled:
        assert c._process is monitor and not monitor.killed
        assert c.learnedThresholds["unlock"] == -76
    else:
        assert c._process is None


@pytest.mark.parametrize("outcome", ["cancel", "error", "exit", "timeout", "process_error", "storage", "protocol"])
def test_unsuccessful_calibration_restores_monitor_with_old_baseline(proximity, monkeypatch, outcome):
    c, settings = proximity; prepare(c); c.enabled = True
    original = c.savedCalibration
    c.startCalibration(); capture = c._process
    token = c._live_calibration_id
    if outcome == "cancel":
        c.cancelCalibration()
    elif outcome == "error":
        capture.send(dict(event="calibration_finished", capture_id=token, result="failed", error="戒指断连，校准未保存"))
    elif outcome == "exit":
        capture.finished.emit(0, 0)
    elif outcome == "timeout":
        c._timeout()
    elif outcome == "process_error":
        capture.errorOccurred.emit(0)
    elif outcome == "storage":
        monkeypatch.setattr(settings, "status", lambda: QSettings.AccessError)
        capture.send(dict(event="calibration_complete", device=c._target, baseline=-70,
                          samples=[-70] * 20, duration_seconds=10, capture_id=token))
    else:
        capture.output = b"x" * 33000
        capture.readyReadStandardOutput.emit()
    if outcome in {"cancel", "timeout", "storage"}:
        capture.send(dict(event="calibration_finished", capture_id=token, result="cancelled"))
    assert c.enabled and not c.calibrating and c.savedCalibration == original
    assert c.calibrationStatus
    resumed = c._process
    assert resumed.args == ["monitor", c._target, "-64"]
    capture.send(dict(event="calibration_complete", device=c._target, baseline=-80,
                      samples=[-80] * 20, duration_seconds=10, capture_id=token))
    if resumed is not capture:
        capture.finished.emit(0, 0)
    assert c._process is resumed and c.savedCalibration == original


def test_finishing_process_cannot_clear_monitor_started_while_draining_invalid_result(proximity):
    c, _ = proximity; prepare(c); c.enabled = True
    c.startCalibration(); capture = c._process
    capture.output = json.dumps(dict(event="calibration_complete", device="wrong-device",
                                     baseline=-70, samples=[-70] * 20, duration_seconds=10,
                                     capture_id=c._live_calibration_id)).encode() + b"\n"
    capture.finished.emit(0, 0)
    assert c.enabled and c._command == "monitor" and c._process is not capture
    assert c._process.args[-1] == "-64" and "无效" in c.calibrationStatus


def test_disabled_or_closed_during_calibration_cannot_restart_monitor(proximity):
    c, settings = proximity; prepare(c); c.enabled = True
    c.startCalibration(); capture = c._process
    c.enabled = False
    capture.finished.emit(0, 0)
    assert c._process is None and not settings.value("proximity/enabled", type=bool)
    c.enabled = True
    c.startCalibration(); capture = c._process
    c.close(); capture.finished.emit(0, 0)
    assert c._process is None


def test_corrupt_saved_calibration_requires_new_capture(proximity):
    c, settings = proximity
    target = "a44fbefd-c2d7-46ce-a9a2-731f1d5b2cf3"
    settings.setValue("proximity/calibrations/" + target,
                      json.dumps(dict(version=1, baseline=-20, samples=[-80] * 20, duration_seconds=10)))
    c.useDevice(target, "ring")
    assert not c.savedCalibration


def test_reconnect_request_requires_locked_live_ready_helper(proximity, monkeypatch):
    c, _ = proximity; prepare(c); c.enabled = True
    requests = []
    c.reconnectRequested.connect(requests.append)
    valid = dict(event="monitor", owned=False, locked=True, connected=True, permission=True,
                 reconnect_allowed=True, return_confirmed=False)
    for override in (dict(locked=False), dict(connected=False), dict(permission=False),
                     dict(reconnect_allowed=False), dict(error="failed")):
        c._process.send({**valid, **override})
        assert not c.reconnect_target
    assert requests == []
    c._process.send(valid)
    assert requests == [c._target] and c.reconnect_target == c._target
    monkeypatch.setattr(module.time, "monotonic", lambda: c._monitor_received_at + 4)
    assert not c.reconnect_target
    c.enabled = False
    assert not c.reconnect_target


def test_return_diagnostics_record_transition_without_waiting_for_log_interval(proximity, monkeypatch):
    c, _ = proximity; prepare(c); c.enabled = True
    events = []
    c.diagnostic.connect(events.append)
    monkeypatch.setattr(module.time, "monotonic", lambda: 100.0)
    pending = dict(event="monitor", owned=True, locked=True, connected=True, permission=True,
                   state="same status", awaiting_return=True, return_confirmed=False,
                   reconnect_allowed=False, departure_samples=2, required_departure_samples=2,
                   rssi_age_seconds=0.2)
    c._process.send(pending)
    c._process.send(pending)  # Unchanged state is still throttled.
    c._process.send({**pending, "awaiting_return": False, "return_confirmed": True,
                     "reconnect_allowed": True, "departure_samples": 0})
    assert len(events) == 2
    assert events[0]["rssi_age_seconds"] == 0.2 and not events[0]["reconnect_allowed"]
    assert events[1]["owned"] and events[1]["locked"] and events[1]["reconnect_allowed"]
    assert "unlock_token" not in events[1]


def test_storage_failure_does_not_report_or_keep_new_calibration(proximity, monkeypatch):
    c, settings = proximity; prepare(c)
    original = c.savedCalibration
    key = "proximity/calibrations/" + c._target
    serialized = settings.value(key)
    monkeypatch.setattr(settings, "status", lambda: QSettings.AccessError)
    c.startCalibration()
    c._process.send(dict(event="calibration_complete", device=c._target, baseline=-80,
                        samples=[-80] * 20, duration_seconds=10))
    assert "无法保存" in c.error
    assert c.savedCalibration == original and settings.value(key) == serialized
    assert not c.calibrating


@pytest.mark.parametrize("success", [True, False])
def test_return_display_wake_is_diagnostic_only_and_keeps_lock_and_token(proximity, success):
    c, _ = proximity; prepare(c); c.enabled = True
    proc = c._process
    token = "023cb503-2538-4c12-80a2-e4ed8f214fc1"
    proc.send(dict(event="monitor", locked=True, permission=True, unlock_token=token))
    state, writes = c._gesture_state, list(proc.writes)
    events, unlocks = [], []
    c.diagnostic.connect(events.append)
    c.unlocked.connect(lambda: unlocks.append(True))
    proc.send(dict(event="return_wake", success=success, result=0 if success else -1))
    assert c._gesture_state == state and c.gestures_blocked
    assert proc.writes == writes and not unlocks
    assert events == [dict(action="return_wake", success=success, result=0 if success else -1)]


def test_return_latency_diagnostics_preserve_measured_callback_to_wake_time(proximity):
    c, _ = proximity; prepare(c); c.enabled = True
    events = []
    c.diagnostic.connect(events.append)
    c._process.send(dict(event="return_wake", success=True, result=0, owned=True, unlock_ready=True))
    assert events == [dict(action="return_wake", success=True, result=0, owned=True, unlock_ready=True)]

"""Opt-in proximity lock. All Bluetooth, Keychain and OS actions run out of process."""
from __future__ import annotations

import json
import math
import os
import statistics
from datetime import datetime, timezone
from pathlib import Path
import sys
import time
import threading
from uuid import UUID, uuid4

from PySide6.QtCore import QObject, Property, Qt, QProcess, QTimer, QCoreApplication, QSettings, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QGuiApplication

from ...gestures.gesture_settings import GESTURE_LABELS
from .proximity_timeline import ProximityTimeline


def helper_path() -> Path:
    root = (Path(sys.executable).resolve().parent.parent / "Helpers" if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parents[4] / ".build/proximity")
    return root / "ProxiMicPresence.app/Contents/MacOS/ProxiMicPresence"


class ProximityController(QObject):
    changed = Signal()
    _walkScore = Signal(object, object, object, object)
    diagnostic = Signal(object)
    walkStreamStarted = Signal()
    lockTriggered = Signal()
    locked = Signal()
    unlocked = Signal()
    reconnectRequested = Signal(str)
    _unlockGesture = Signal(object, object, float, int)
    _activityEvidence = Signal(str, object, float, object, int)

    def __init__(self, parent=None, *, settings, process_factory=QProcess):
        super().__init__(parent)
        self._gesture_state = (False, "")  # Immutable snapshot read by model worker.
        self._input_resume_allowed = False
        self._walk_source = None
        self._walk_connection = None
        self._walk_epoch = ""
        self._walk_worker = None
        self._walkScore.connect(self._send_walk_score, Qt.QueuedConnection)
        self._gesture_guard = threading.Lock()
        self._claimed_token = ""
        self._unlockGesture.connect(self._apply_unlock_gesture, Qt.QueuedConnection)
        self._activityEvidence.connect(self._apply_activity_evidence, Qt.QueuedConnection)
        self._settings = settings
        saved_gesture = settings.value("proximity/unlockGesture", "snap")
        self._unlock_gesture = (saved_gesture if isinstance(saved_gesture, str)
                                and saved_gesture in GESTURE_LABELS else "snap")
        self._lock_message = str(settings.value("proximity/lockScreenMessage", "") or "")
        self._unlock_gesture_revision = 0
        self._factory = process_factory
        self._process = None
        self._command = ""
        self._buffer = bytearray()
        self._enabled = (sys.platform == "darwin" and os.environ.get("PROXIMIC_STARTUP_PROBE") != "1"
                         and settings.value("proximity/enabled", False, type=bool))
        self._target = ""
        self._name = ""
        self._password = False
        self._password_access = False
        self._password_status_checked = False
        self._permission = False
        self._status = "尚未开启"
        self._error = ""
        self._lock_screen_message_status = ""
        self._rssi = "—"
        self._raw_rssi = "—"
        self._signal_from_samples = False
        self._signal_timer = QTimer(self)
        self._signal_timer.setSingleShot(True)
        self._signal_timer.setTimerType(Qt.PreciseTimer)
        self._signal_timer.timeout.connect(self._expire_signal)
        self._timeline = ProximityTimeline(self)
        self._trace_protocol = False
        self._trace_sample_id = None
        self._closed = False
        self._manually_disconnected = False
        self._last_monitor_state = None
        self._monitor_logged_at = 0.0
        self._walk_score_count = 0
        self._walk_peak_score = None
        self._baseline_options = {key: settings.value("proximity/baseline/" + key, default, type=bool)
                                  for key, default in dict(enabled=False, keyboardMouse=True,
                                                           gestures=False, voice=False).items()}
        self._baseline_revision = 0
        self._sent_baseline_options = None
        self._last_voice_evidence = None
        self._thresholds = {}
        self._calibration = {}
        self._calibration_elapsed = 0.0
        self._calibration_samples = 0
        self._calibration_complete = False
        self._live_calibration_id = ""
        self._live_calibration_cancelling = False
        self._calibration_status = ""
        self._reconnect_target = ""
        self._monitor_received_at = 0.0
        for retired in ("lockRSSI", "unlockRSSI", "automaticThresholds", "nearDelay", "oneSecondUnlockMigrated",
                        "awayDelay", "awaySamples", "lostDelay", "walkDurationMs"):
            settings.remove("proximity/" + retired)
        self._watchdog = QTimer(self)
        self._watchdog.setSingleShot(True)
        self._watchdog.timeout.connect(self._timeout)
        app = QCoreApplication.instance()
        if app:
            app.aboutToQuit.connect(self.close)
        if sys.platform == "darwin" and os.environ.get("PROXIMIC_STARTUP_PROBE") != "1":
            QTimer.singleShot(0, self.refresh)

    @Property(bool, notify=changed)
    def enabled(self): return self._enabled

    @enabled.setter
    def enabled(self, value):
        if bool(value) == self._enabled:
            return
        if value and not self._ready():
            self.changed.emit(); return
        self._enabled = bool(value)
        self._settings.setValue("proximity/enabled", self._enabled)
        self._stop()
        if self._enabled:
            self._start_monitor()
        else:
            self._status = "已关闭"; self._error = ""; self._rssi = "—"
        self.changed.emit()

    @Property(bool, notify=changed)
    def busy(self): return self.calibrating or (self._process is not None and self._command != "monitor")
    @Property(str, notify=changed)
    def deviceName(self): return self._name or "请先在主界面连接戒指"
    @Property(bool, notify=changed)
    def passwordConfigured(self): return self._password
    @Property(bool, notify=changed)
    def permissionReady(self): return self._permission
    @Property(bool, notify=changed)
    def passwordAccessReady(self): return self._password_access
    @Property(bool, notify=changed)
    def passwordStatusChecked(self): return self._password_status_checked
    @Property(str, notify=changed)
    def status(self): return self._status
    @Property(str, notify=changed)
    def error(self): return self._error
    @Property(str, notify=changed)
    def rssi(self): return self._rssi
    @Property(str, notify=changed)
    def rawRssi(self): return self._raw_rssi
    @Property(QObject, constant=True)
    def signalTimeline(self): return self._timeline
    @Property(str, notify=changed)
    def baselineLearningStatus(self):
        if self.calibrating:
            return "正在采集 10 秒桌前校准，完成后更新基线。"
        if not self._enabled:
            return "开启离开锁屏后显示实时信号；已保存的校准仍会保留。"
        if self._command != "monitor" or self._process is None:
            return "距离监测已暂停。"
        if self._raw_rssi == "—":
            return "等待新的 RSSI 读数；超过 3 秒未更新的信号不再显示。"
        if not self._baseline_options["enabled"]:
            return "自动适应已关闭，保留当前基线。"
        if not any(self._baseline_options[k] for k in ("keyboardMouse", "gestures", "voice")):
            return "请在高级设置中至少开启一种自动采样来源。"
        if self._thresholds.get("activity_calibration_active"):
            samples = self._thresholds.get("activity_calibration_samples") or 0
            return f"正在自动采样：{samples} / 5 个有效读数，跨度至少 2 秒后更新。"
        return "等待所选操作后的信号；仅采集操作后 3 秒内的读数。"
    @Property("QVariantMap", notify=changed)
    def baselineOptions(self): return dict(self._baseline_options)
    @Property("QVariantMap", notify=changed)
    def learnedThresholds(self): return dict(self._thresholds)
    @Property("QVariantMap", notify=changed)
    def savedCalibration(self): return dict(self._calibration)
    @Property(bool, notify=changed)
    def calibrating(self): return self._command == "calibrate" or bool(self._live_calibration_id)
    @Property(float, notify=changed)
    def calibrationElapsed(self): return self._calibration_elapsed
    @Property(int, notify=changed)
    def calibrationSamples(self): return self._calibration_samples
    @Property(str, notify=changed)
    def calibrationStatus(self): return self._calibration_status
    @Property(str, constant=True)
    def componentPath(self): return str(helper_path().parents[2])

    def _clear_signal(self):
        self._signal_timer.stop()
        self._raw_rssi = self._rssi = "—"

    def _expire_signal(self):
        self._clear_signal()
        if self._timeline.state != "locked":
            self._timeline.record(dict(state="stale"))
        self.changed.emit()

    def _update_signal(self, raw, smoothed, age=0):
        # Display the native decision value; never apply a second UI-side filter.
        if (any(type(v) not in (int, float) or not math.isfinite(v) for v in (raw, smoothed, age))
                or not -110 <= raw < 0 or not -110 <= smoothed < 0 or not 0 <= age < 3):
            self._clear_signal()
            return
        self._raw_rssi = f"{raw:.1f}"
        self._rssi = f"{smoothed:.1f}"
        self._signal_timer.start(math.ceil((3 - age) * 1000))

    @Property("QVariantList", constant=True)
    def unlockGestureOptions(self):
        return [dict(value=key, label=label) for key, label in GESTURE_LABELS.items()]

    @Property(str, notify=changed)
    def unlockGesture(self): return self._unlock_gesture

    @unlockGesture.setter
    def unlockGesture(self, value):
        if value not in GESTURE_LABELS or value == self._unlock_gesture:
            return
        with self._gesture_guard:
            self._unlock_gesture = value
            self._unlock_gesture_revision += 1
            self._claimed_token = ""
        self._settings.setValue("proximity/unlockGesture", value)
        self._lock_screen_message_status = ""
        self.changed.emit()

    @Property(str, notify=changed)
    def unlockGestureLabel(self): return GESTURE_LABELS[self._unlock_gesture]

    @Property(str, notify=changed)
    def lockScreenMessage(self):
        return self._lock_message or f"Ring 已连接且手势解锁功能开启时，可{self.unlockGestureLabel}解锁"

    @Slot(str)
    def setLockScreenMessage(self, value):
        value = value.strip()
        if value == self.lockScreenMessage:
            return
        self._lock_message = value
        self._settings.setValue("proximity/lockScreenMessage", value)
        self._lock_screen_message_status = ""
        self.changed.emit()

    @Property(str, notify=changed)
    def lockScreenMessageStatus(self): return self._lock_screen_message_status

    @Slot()
    def copyLockScreenMessage(self):
        QGuiApplication.clipboard().setText(self.lockScreenMessage)
        self._lock_screen_message_status = "提示已复制，请在系统锁屏设置中粘贴并保存。"
        self.changed.emit()

    @Slot()
    def openLockScreenSettings(self):
        opened = QDesktopServices.openUrl(QUrl("x-apple.systempreferences:com.apple.Lock-Screen-Settings.extension"))
        self._lock_screen_message_status = (
            "请开启“锁定时显示信息”，点击“设定”，粘贴提示并保存；如已有留言，请保留原文并追加。"
            if opened else "请手动打开系统设置 → 锁定屏幕 → 锁定时显示信息。")
        self.changed.emit()

    @property
    def gestures_blocked(self):
        return self._gesture_state[0]

    @property
    def input_resume_allowed(self):
        return (self._enabled and self._command == "monitor" and self._process is not None
                and self._input_resume_allowed and not self.gestures_blocked
                and time.monotonic() - self._monitor_received_at < 3)

    def syncGestureReadiness(self):
        """Push live health, then acknowledge that the offered unlock route is installed."""
        if self._closed or not self._enabled or self._command != "monitor" or self._process is None:
            return
        owner = self.parent()
        ready = bool(owner is not None and getattr(owner, "proximity_gesture_ready", False))
        self._process.write(b"gesture-ready 1\n" if ready else b"gesture-ready 0\n")
        blocked, token = self._gesture_state
        if ready and blocked and token:
            # Set _gesture_state before acknowledging: the native helper may
            # wake the display as soon as this command reaches it.
            self._process.write(("gesture-installed " + token + "\n").encode("ascii"))

    @property
    def lock_connection_ready(self):
        owner = self.parent()
        return (not self._manually_disconnected and owner is not None
                and bool(getattr(owner, "proximity_lock_connected", False)))

    def syncConnectionState(self):
        """Keep the native client's connection separate from permission to lock."""
        if self._walk_connection is not None and self._walk_connection.is_set():
            self._stop_walk_worker()
            self._walk_source = self._walk_connection = None
        if not self._closed and self._enabled and self._command == "monitor" and self._process is not None:
            self._sync_walk_worker()
            self._process.write(b"host-connected 1\n" if self.lock_connection_ready else b"host-connected 0\n")

    def pauseForDisconnect(self):
        """An explicit disconnect stops both monitoring and its independent BLE retries."""
        if self.calibrating:
            self._calibration_status = "设备已手动断开，校准已取消，原校准数据已保留"
        self._manually_disconnected = True
        self._stop()
        self._status = "设备已手动断开，距离功能已暂停；重新连接后恢复"
        self._error = ""; self._rssi = "—"
        self.changed.emit()

    def filter_gesture(self, name, connection):
        """Consume every gesture while locking/locked; enqueue the selected gesture."""
        with self._gesture_guard:
            blocked, token = self._gesture_state
            if not blocked:
                if name and name != "empty":
                    self.record_activity("gestures", connection)
            if not blocked:
                return False
            if name == self._unlock_gesture and token and token != self._claimed_token:
                self._claimed_token = token
                self._unlockGesture.emit(token, connection, time.monotonic(), self._unlock_gesture_revision)
        return True

    def record_activity(self, source, connection):
        """Worker-safe: bind evidence to the current helper, options and connection."""
        if self._baseline_options["enabled"] and self._baseline_options.get(source, False):
            self._activityEvidence.emit(source, connection, time.monotonic(),
                                        self._process, self._baseline_revision)

    def record_voice_activity(self, text, session_id, connection):
        text = str(text or "").strip()
        key = (connection, session_id, text)
        if text and key != self._last_voice_evidence:
            self._last_voice_evidence = key
            self.record_activity("voice", connection)

    @Slot(str, object, float, object, int)
    def _apply_activity_evidence(self, source, connection, created, process, revision):
        owner = self.parent()
        if (source not in {"gestures", "voice"} or self._closed or not self._enabled
                or self._command != "monitor" or process is None or process is not self._process
                or revision != self._baseline_revision or not self._baseline_options["enabled"]
                or not self._baseline_options[source] or self.gestures_blocked
                or not 0 <= time.monotonic() - created < 5 or connection.is_set()
                or (owner is not None and (connection is not owner._disconnect_event
                    or not owner._connected or str(owner._selector).lower() != self._target))):
            return
        self._sync_baseline_options()
        # A brief UI stall may outlast the helper's connection heartbeat. Renew
        # the verified live connection before forwarding the queued operation.
        self.syncConnectionState()
        process.write(f"baseline-activity {revision} {source}\n".encode("ascii"))

    @Slot(str, bool)
    def setBaselineOption(self, key, value):
        if self._closed or self.busy or key not in self._baseline_options:
            return
        value = bool(value)
        if self._baseline_options[key] == value:
            return
        self._baseline_options = {**self._baseline_options, key: value}
        self._baseline_revision += 1
        self._settings.setValue("proximity/baseline/" + key, value)
        self._last_voice_evidence = None
        self._sync_baseline_options()
        self.changed.emit()

    def _sync_baseline_options(self, *, force=False):
        if self.calibrating or self._command != "monitor" or self._process is None or not self._calibration:
            return
        mask = (sum(bit for key, bit in (("keyboardMouse", 1), ("gestures", 2), ("voice", 4))
                    if self._baseline_options[key]) if self._baseline_options["enabled"] else 0)
        state = (self._baseline_revision, mask)
        if not force and (state == self._sent_baseline_options or (mask == 0 and self._sent_baseline_options is None)):
            return
        baseline = self._calibration["baseline"]
        result = self._process.write(f"baseline-options {state[0]} {mask} {baseline}\n".encode("ascii"))
        if result is None or result >= 0:
            self._sent_baseline_options = state

    @Slot(object, object, float, int)
    def _apply_unlock_gesture(self, token, connection, created, revision):
        owner = self.parent()
        if (self._closed or not self._enabled or self._command != "monitor"
                or self._process is None or self._gesture_state != (True, token)
                or revision != self._unlock_gesture_revision
                or time.monotonic() - created > 1.0 or connection.is_set()
                or (owner is not None and connection is not owner._disconnect_event)):
            with self._gesture_guard:
                if self._claimed_token == token and revision == self._unlock_gesture_revision:
                    self._claimed_token = ""
            return
        self._process.write(("gesture-unlock " + token + "\n").encode("ascii"))
        self.diagnostic.emit({"action": "gesture_unlock", "gesture": self._unlock_gesture})

    def _ready(self):
        if self._manually_disconnected:
            self._error = "请先在主界面重新连接戒指"
        elif not self._target:
            self._error = "请先在主界面连接戒指"
        elif not self._password_status_checked:
            self.refresh()
            self._error = "正在检查已保存的密码授权，请稍候"
        elif not self._password:
            self._error = "请先设置本机解锁密码"
        elif not self._password_access:
            self._error = "请先点击允许访问已存密码，并在钥匙串弹窗中选择始终允许"
        elif not self._permission:
            self._error = "请先授权距离锁屏组件，再点击检查状态"
        elif not self._calibration:
            self._error = "请先在设置中为当前戒指完成 10 秒校准"
        else:
            return True
        return False

    def useDevice(self, identifier, name):
        """Follow a confirmed main-window connection; retain it during link loss."""
        try:
            identifier = str(UUID(identifier))
        except ValueError:
            self._error = "当前设备没有有效的蓝牙标识"; self.changed.emit(); return
        changed = identifier != self._target
        resuming = self._manually_disconnected
        self._manually_disconnected = False
        if changed:
            self._stop()
            self._timeline.reset()
        self._target = identifier; self._name = name or "当前戒指"
        if changed:
            self._load_calibration()
            self._calibration_status = ""
        self._error = ""
        if self._enabled and (changed or resuming) and not self.busy:
            if self._password and self._password_access and self._permission:
                self._start_monitor()
            else:
                self.refresh()
        self.changed.emit()

    @staticmethod
    def _valid_calibration(record):
        if not isinstance(record, dict):
            return False
        if record.get("version") == 2:
            duration, sources = record.get("duration_seconds"), record.get("sources")
            if (record.get("method") != "activity" or type(duration) not in (int, float)
                    or not math.isfinite(duration) or not 2 <= duration <= 120
                    or not isinstance(sources, list) or not sources
                    or any(s not in ("keyboardMouse", "gestures", "voice") for s in sources)):
                return False
        elif record.get("version") != 1 or record.get("duration_seconds") != 10:
            return False
        samples, baseline = record.get("samples"), record.get("baseline")
        minimum = 5 if record.get("version") == 2 else 10
        if not isinstance(samples, list) or not minimum <= len(samples) <= 100:
            return False
        if any(type(v) not in (int, float) or not math.isfinite(v) or not -100 <= v <= -20 for v in samples):
            return False
        return (type(baseline) in (int, float) and math.isfinite(baseline)
                and baseline == statistics.median(samples))

    def _save_calibration(self, record):
        key = "proximity/calibrations/" + self._target
        previous = self._settings.value(key)
        self._settings.setValue(key, json.dumps(record))
        self._settings.sync()
        if self._settings.status() != QSettings.NoError:
            if previous is None:
                self._settings.remove(key)
            else:
                self._settings.setValue(key, previous)
            self._error = "无法保存校准，请检查设置目录的写入权限后重试"
            self._stop_failed_operation()
            return False
        self._calibration = record
        baseline = record["baseline"]
        self._timeline.record(dict(baseline=baseline, threshold=baseline - 6))
        return True

    def _load_calibration(self):
        try:
            record = json.loads(self._settings.value("proximity/calibrations/" + self._target, ""))
        except (ValueError, TypeError):
            record = {}
        self._calibration = record if self._valid_calibration(record) else {}
        baseline = self._calibration.get("baseline")
        self._timeline.record(dict(baseline=baseline, threshold=baseline - 6 if baseline is not None else None))

    @Slot()
    def startCalibration(self):
        if self._closed or self.busy:
            return
        if not self._target or self._manually_disconnected:
            self._error = "请先在主界面连接戒指后再校准"
            self.changed.emit(); return
        if self.gestures_blocked:
            self._error = "请先解锁屏幕后再校准"
            self.changed.emit(); return
        self._calibration_elapsed = 0.0
        self._calibration_samples = 0
        self._calibration_complete = False
        self._calibration_status = ""
        if self._enabled and self._command == "monitor" and self._process is not None:
            self._live_calibration_id = str(uuid4())
            self._live_calibration_cancelling = False
            self._error = ""
            self._timeline.record(dict(state="calibrating"))
            self._status = "等待下一次 RSSI，开始采集 10 秒…"
            result = self._process.write(f"calibration-start {self._live_calibration_id}\n".encode("ascii"))
            if result is not None and result < 0:
                self._finish_live_calibration("校准请求发送失败，原校准数据已保留")
                return
            self._watchdog.start(15000)
            self.changed.emit()
            return
        self._launch("calibrate", [self._target])

    @Slot()
    def cancelCalibration(self):
        if self._live_calibration_id:
            # A result already saved to settings has an acceptance queued. Let
            # that acknowledgement finish instead of racing it with cancellation.
            if not self._calibration_complete and not self._live_calibration_cancelling:
                self._live_calibration_cancelling = True
                self._process.write(f"calibration-cancel {self._live_calibration_id}\n".encode("ascii"))
                self._watchdog.start(5000)
            return
        if self.calibrating:
            self._finish_calibration("校准已保存，重连和重启后沿用" if self._calibration_complete
                                     else "校准已取消，原校准数据已保留")

    def _finish_live_calibration(self, message):
        self._live_calibration_id = ""
        self._live_calibration_cancelling = False
        self._calibration_status = message
        self._status = message
        if self._timeline.state == "calibrating":
            self._timeline.record(dict(state="unknown"))
        self._watchdog.start(10000)
        self._sync_baseline_options(force=True)
        self.changed.emit()

    def _restart_after_calibration_failure(self, message):
        """Only a broken helper/transport needs replacement, never a capture boundary."""
        self._stop()
        self._calibration_status = message
        if self._enabled and not self._closed:
            self._start_monitor()
        self.changed.emit()

    def _finish_calibration(self, message):
        """End the exclusive capture and restore the user's current monitoring setting."""
        self._stop()
        self._calibration_status = message
        self._status = message
        if self._enabled and not self._closed:
            self._start_monitor()
        self.changed.emit()

    def _stop_failed_operation(self):
        if self._live_calibration_id:
            self.cancelCalibration()
            self._calibration_status = self._error
            self.changed.emit()
        elif self.calibrating:
            self._finish_calibration(self._error)
        else:
            self._stop(); self.changed.emit()

    @property
    def reconnect_target(self):
        if (self._enabled and self._command == "monitor" and not self._closed
                and time.monotonic() - self._monitor_received_at < 3):
            return self._reconnect_target
        return ""

    @Slot()
    def refresh(self):
        if self._closed or self.busy: return
        if self._command == "monitor" and self._process is not None:
            return  # The running monitor already publishes fresh status once a second.
        self._launch("status")

    @Slot()
    def configurePassword(self):
        if self.busy: return
        self.enabled = False
        self._launch("password")

    @Slot()
    def authorizePassword(self):
        if self.busy: return
        self.enabled = False
        self._launch("authorize-password")

    @Slot()
    def forgetPassword(self):
        if self.busy: return
        self.enabled = False
        self._launch("forget")

    @Slot()
    def requestPermissions(self):
        if self.busy: return
        self.enabled = False
        self._launch("authorize")

    @Slot()
    def revealComponent(self):
        # Show the exact helper for the Accessibility pane's '+' picker.
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(helper_path().parents[3])))

    def _start_monitor(self):
        if not self._enabled or self._closed or self._manually_disconnected: return
        if not self._ready():
            self._status = "需要完成设置"; self.changed.emit(); return
        self._launch("monitor", [self._target, str(self._calibration["baseline"])])

    @Slot(object, object)
    def attach_walk_source(self, source, connection):
        if connection is not self.parent()._disconnect_event or connection.is_set():
            return
        self._stop_walk_worker()
        self._walk_source, self._walk_connection = source, connection
        self._sync_walk_worker()

    @property
    def reserves_walk_imu(self):
        return (self._enabled and self._command == "monitor" and self._walk_source is not None
                and self._walk_connection is not None and not self._walk_connection.is_set()
                and getattr(self._walk_source, "ring_family", "") != "R1")

    def _stop_walk_worker(self):
        if self._walk_worker is not None:
            if self._walk_source is not None:
                self._walk_source.walk_observer = None
            self._walk_worker.close()
            self._walk_worker = None

    def _sync_walk_worker(self):
        source, connection = self._walk_source, self._walk_connection
        if (not self._walk_epoch or not self.lock_connection_ready or source is None
                or connection is not self.parent()._disconnect_event or connection.is_set()
                or getattr(source, "ring_family", "") == "R1"):
            self._stop_walk_worker()
        elif self._walk_worker is None:
            from .walk_worker import WalkWorker
            self._walk_worker = WalkWorker(self._walkScore.emit)
            source.walk_observer = self._walk_worker.submit
            self.walkStreamStarted.emit()

    @Slot(object, object, object, object)
    def _send_walk_score(self, worker, ms, score, end):
        if (worker is not self._walk_worker or not self._walk_epoch or self._process is None
                or self._walk_connection.is_set() or not self.lock_connection_ready or self.calibrating):
            return
        if ms == 0:
            self._error = "5 秒步态模型加载或推理失败"
            self._status = self._error
            self._stop_failed_operation()
            return
        if time.monotonic_ns() // 1_000_000 - ms <= 1500:
            self._process.write(f"walk {self._walk_epoch} {ms} {end or 0} {score if score is not None else -1}\n".encode("ascii"))

    def _launch(self, command, args=()):
        if self._closed: return
        self._stop()
        path = helper_path()
        if not path.is_file():
            self._error = "缺少距离锁屏组件；源码运行请先执行 scripts/build-proximity.sh"
            self._status = "组件未安装"; self.changed.emit(); return
        self._last_monitor_state = None
        self._monitor_logged_at = 0.0
        self._error = ""; self._command = command
        self._timeline.record(dict(state="calibrating" if command == "calibrate" else "unknown" if command == "monitor" else "paused"))
        self._status = ("正在启动距离监测…" if command == "monitor" else
                        "正在连接戒指，连接后开始采集 10 秒…" if command == "calibrate" else "正在检查或设置…")
        proc = self._factory(self); self._process = proc
        proc.setProcessChannelMode(QProcess.SeparateChannels)
        proc.readyReadStandardOutput.connect(lambda: self._read(proc))
        # Do not forward native stderr; only the allowlisted JSON status enters the UI.
        proc.readyReadStandardError.connect(lambda: proc.readAllStandardError())
        proc.finished.connect(lambda code, *_: self._finished(proc, code))
        proc.errorOccurred.connect(lambda *_: self._process_error(proc))
        proc.start(str(path), [command, *args])
        self._watchdog.start(10000 if command == "monitor" else 300000 if command in {"password", "authorize-password"} else 15000)
        self.changed.emit()

    def _read(self, proc):
        if proc is not self._process: return
        self._buffer.extend(bytes(proc.readAllStandardOutput()))
        if len(self._buffer) > 32768:
            self._error = "距离监测通信异常"
            if self._live_calibration_id:
                self._restart_after_calibration_failure(self._error)
            else:
                self._stop_failed_operation()
            return
        while b"\n" in self._buffer:
            raw, _, self._buffer = self._buffer.partition(b"\n")
            try:
                message = json.loads(raw)
            except (ValueError, UnicodeError):
                continue
            if isinstance(message, dict): self._accept(message, proc)

    def _accept(self, message, proc):
        if proc is not self._process: return
        kind = message.get("event")
        if kind in {"calibration_progress", "calibration_complete", "calibration_finished"} and self._command == "monitor":
            if not self._live_calibration_id or message.get("capture_id") != self._live_calibration_id:
                return
            if kind == "calibration_finished":
                result = message.get("result")
                if result == "failed":
                    self._error = str(message.get("error", "校准未完成，原校准数据已保留"))[:250]
                status = ("校准已保存，重连和重启后沿用" if result == "saved" and self._calibration_complete
                          else self._error or "校准已取消，原校准数据已保留")
                self._finish_live_calibration(status)
                return
            if self._live_calibration_cancelling or self._calibration_complete:
                return
        if self._command == "monitor" and kind == "walk_epoch":
            self._stop_walk_worker()
            self._walk_score_count = 0
            self._walk_peak_score = None
            self._walk_epoch = str(message.get("epoch", ""))
            self._timeline.record_walk(None, False, False, False, self._timeline.clockNow())
            self._sync_walk_worker()
            return
        if self._command == "monitor" and kind == "walk_score":
            score = message.get("score")
            if self._timeline.valid_number(score) and 0 <= score <= 1:
                self._walk_score_count += 1
                if self._walk_peak_score is None or score > self._walk_peak_score:
                    self._walk_peak_score = score
            self._timeline.record_walk(score, message.get("walking"), message.get("away"),
                                       message.get("approach"), message["uptime"] * 1000)
            return
        if self._command == "monitor" and kind == "walk_decision":
            fields = {k: message[k] for k in (
                "phase", "reason", "band_start_ms", "last_positive_ms", "decision_ms", "imu_end_ms",
                "score", "score_threshold", "window_start_ms", "window_end_ms", "rssi_sample_ms", "rssi_group_ms",
                "wake_window_start_ms", "wake_rssi_group_ms", "wake_rssi_dbm",
                "away", "rising", "near", "approach", "near_threshold_dbm", "wake_reason",
                "median_drop_db", "end_separation_db", "last_step_db",
            ) if k in message}
            levels = message.get("rssi_dbm")
            if isinstance(levels, list):
                fields["rssi_count"] = len(levels)
                fields["rssi_dbm"] = levels
            self.diagnostic.emit({"action": kind, **fields})
            return
        if kind == "signal_trace" and self._command == "monitor":
            self._trace_protocol = True
            sample_id = message.get("sample_id")
            new_sample = type(sample_id) is int and sample_id != self._trace_sample_id
            if new_sample:
                self._trace_sample_id = sample_id
            elif type(sample_id) is not int:
                self._trace_sample_id = None  # A reconnect restarts the helper's sample counter.
            stamp = message.get("sample_uptime" if new_sample and "sample_uptime" in message else "trace_uptime")
            self._timeline.record(dict(
                state=message.get("signal_state"), baseline=message.get("baseline"), threshold=message.get("near"),
                raw=message.get("raw_rssi"), smoothed=message.get("decision_rssi")), sample=new_sample,
                at=stamp * 1000 if self._timeline.valid_number(stamp) else None)
            return
        if kind == "baseline_updated" and self._command == "monitor" and self._enabled and not self.calibrating:
            if (message.get("revision") != self._baseline_revision
                    or not self._baseline_options["enabled"]):
                return
            record = {key: message.get(key) for key in ("baseline", "samples", "duration_seconds", "sources")}
            record.update(version=2, method="activity", calibrated_at=datetime.now(timezone.utc).isoformat())
            if (message.get("device") != self._target or not self._valid_calibration(record)
                    or any(not self._baseline_options[source] for source in record["sources"])):
                self._error = "自动基线数据无效，距离监测已停止"
                self._stop_failed_operation(); return
            if not self._save_calibration(record):
                return
            baseline = record["baseline"]
            self._thresholds.update(baseline=baseline, unlock=baseline - 6)
            self._calibration_status = "已根据所选操作更新桌前基线和靠近门槛"
            self.diagnostic.emit({"action": kind, "baseline": baseline, "unlock": baseline - 6, "sources": record["sources"],
                                  "samples": len(record["samples"]), "duration_seconds": record["duration_seconds"]})
            self.changed.emit(); return
        if kind == "return_wake" and self._command == "monitor":
            if message.get("success"):
                self._timeline.record(dict(marker="wake"), at=message.get("uptime", time.monotonic()) * 1000)
            self.diagnostic.emit({"action": "return_wake", "success": bool(message.get("success")),
                                  "result": message.get("result"),
                                  **{k: message[k] for k in ("owned", "unlock_ready", "return_to_wake_ms",
                                                             "decision_ms", "band_start_ms") if k in message}})
            return  # Display wake does not change lock ownership or gesture state.
        if kind == "calibration_progress" and self.calibrating:
            self._calibration_elapsed = max(0, min(10, float(message.get("elapsed", 0))))
            self._calibration_samples = int(message.get("samples", 0))
            self._status = (f"正在校准：{self._calibration_elapsed:.1f} / 10 秒，请保持正常坐姿"
                            if self._calibration_elapsed else "正在连接戒指，连接后开始采集 10 秒…")
            self._watchdog.start(10000)
            if self._live_calibration_id:
                self._monitor_received_at = time.monotonic()
                # Progress replaces periodic monitor reports during capture.
                # Keep the real host connection lease alive so its expiry cannot
                # toggle native locking availability and reset the ongoing EMA.
                self.syncConnectionState()
            self.changed.emit(); return
        if kind == "calibration_complete" and self.calibrating and not self._calibration_complete:
            record = {key: message.get(key) for key in ("baseline", "samples", "duration_seconds")}
            record.update(version=1, calibrated_at=datetime.now(timezone.utc).isoformat())
            if message.get("device") != self._target or not self._valid_calibration(record):
                self._error = "校准结果无效，原校准数据已保留"
                self._stop_failed_operation(); return
            if not self._save_calibration(record):
                return
            self._calibration_complete = True
            self._calibration_elapsed = 10.0
            self._calibration_samples = len(record["samples"])
            self._thresholds.update(baseline=record["baseline"], unlock=record["baseline"] - 6)
            self._status = "校准已保存，重连和重启后沿用"
            if self._live_calibration_id:
                sent = proc.write(f"calibration-accept {self._live_calibration_id}\n".encode("ascii"))
                if sent is not None and sent < 0:
                    self._error = "校准已保存，但监测通信中断；请重新开启距离监测"
                    self._stop()
            self.changed.emit(); return
        if kind in {"lock_trigger", "locked", "unlocked", "unlock_attempt", "error"}:
            self.diagnostic.emit({"action": kind, "error": str(message.get("error", ""))[:250],
                                  "reason": str(message.get("reason", ""))[:80],
                                  **{k: message[k] for k in ("decision_ms", "band_start_ms") if k in message},
                                  "lock": message.get("lock"), "unlock": message.get("unlock")})
        if kind == "monitor":
            self._monitor_received_at = time.monotonic()
            self._input_resume_allowed = (message.get("locked") is False and not message.get("lock_pending")
                                          and bool(message.get("permission")) and not message.get("error"))
            self._reconnect_target = (self._target if message.get("locked") and message.get("permission")
                                      and message.get("connected") and message.get("reconnect_allowed")
                                      and not message.get("error") else "")
            token = str(message.get("unlock_token", ""))
            try:
                token = str(UUID(token)) if token else ""
            except ValueError:
                token = ""
            self._gesture_state = (bool(message.get("locked") or message.get("lock_pending")), token)
            if not token:
                self._claimed_token = ""
            self._thresholds = {k: message.get(k) for k in
                                ("thresholds_ready", "baseline", "unlock", "walk_thresholds", "calibration_samples", "calibration_window",
                                 "calibration_active", "rssi_samples", "raw_rssi", "activity_calibration_samples",
                                 "activity_calibration_active", "activity_calibration_sources")}
            self._sync_baseline_options()
        if kind == "calibration_reset":
            self.diagnostic.emit({"action": kind})
            return
        if kind == "calibration_sample":
            fields = {k: message.get(k) for k in
                      ("raw_rssi", "decision_rssi", "collecting", "lock", "unlock", "sample_interval_seconds")}
            if self._timeline.valid_number(message.get("uptime")):
                fields["sample_ms"] = int(message["uptime"] * 1000)
            self.diagnostic.emit({"action": kind, **fields})
            if self._command in ("monitor", "calibrate"):
                self._signal_from_samples = True
                self._update_signal(message.get("raw_rssi"), message.get("decision_rssi"))
                if self._command == "calibrate" or ("sample_id" not in message and not self._trace_protocol):
                    # New helpers send post-decision trace immediately after this
                    # callback. Older helpers can still plot measurements, without
                    # inventing a departure count from the return-wake counter.
                    self._timeline.record(dict(raw=message.get("raw_rssi"), smoothed=message.get("decision_rssi"),
                                               state="calibrating" if self.calibrating else self._timeline.state), sample=True)
                self.changed.emit()
            return
        if kind in ("status", "monitor"):
            if kind == "status": self._password_status_checked = True
            self._permission = bool(message.get("permission", False))
            if "password" in message: self._password = bool(message["password"])
            if "password_access" in message: self._password_access = bool(message["password_access"])
            self._error = str(message.get("error", ""))[:250]
            if kind == "monitor":
                fingerprint = tuple(message.get(k) for k in
                                    ("connected", "armed", "permission", "state", "error", "owned", "locked",
                                     "locking_enabled", "reconnect_allowed", "gesture_eligible", "gesture_ready", "unlock_ready"))
                now = time.monotonic()
                if fingerprint != self._last_monitor_state or now - self._monitor_logged_at >= 10:
                    self._last_monitor_state = fingerprint; self._monitor_logged_at = now
                    self.diagnostic.emit({"action": "monitor_state", "connected": bool(message.get("connected")),
                                          "armed": bool(message.get("armed")), "permission": self._permission,
                                          "walk_score_count": self._walk_score_count, "walk_peak_score": self._walk_peak_score,
                                          "rssi": message.get("rssi"), "state": str(message.get("state", ""))[:100],
                                          "lock": message.get("lock"), "unlock": message.get("unlock"),
                                          "thresholds_ready": bool(message.get("thresholds_ready")),
                                          **{k: message.get(k) for k in
                                             ("owned", "locked", "locking_enabled", "reconnect_allowed",
                                              "rssi_age_seconds",
                                              "gesture_eligible", "gesture_ready", "unlock_ready")},
                                          "error": self._error})
                    self._walk_score_count = 0
                    self._walk_peak_score = None
                self._status = str(message.get("state", "正在监测距离"))[:100]
                if not self._trace_protocol:
                    state = ("locked" if message.get("locked") else "disconnected" if message.get("connected") is False
                             else "paused" if message.get("error")
                             else "locking" if message.get("lock_pending")
                             else "unknown")
                    self._timeline.record(dict(state=state))
                if message.get("locked") and message.get("unlock_ready") and not self._error:
                    self._status = f"手势已连接，请{self.unlockGestureLabel}解锁"
                if self._walk_source is not None and self._walk_epoch and not message.get("locked") and not self._error:
                    if getattr(self._walk_source, "ring_family", "") == "R1":
                        self._status = "当前 R1 连接不提供步态所需的原始 IMU"
                    elif getattr(self._walk_source, "touchpad_active", False):
                        self._status = "触摸板正在使用 IMU，停止触摸板后自动恢复步态检测"
                age = message.get("rssi_age_seconds")
                if (message.get("connected") is not True or type(age) not in (int, float)
                        or not math.isfinite(age) or not 0 <= age < 3
                        or message.get("rssi") is None):
                    self._clear_signal()
                elif not self._signal_from_samples:
                    # Older helpers may only report once per second. Do not
                    # overwrite callback precision with their rounded summary.
                    self._update_signal(message.get("raw_rssi"), message.get("rssi"), age)
                self.syncConnectionState()
                self.syncGestureReadiness()
                if self.reconnect_target:
                    self.reconnectRequested.emit(self.reconnect_target)
                self._watchdog.start(10000)
            else:
                self._status = ("可以开启" if self._target and self._password and self._password_access
                                and self._permission and self._calibration else "请连接戒指并完成校准及下方设置")
        elif kind == "lock_trigger" and self._enabled and self._command == "monitor":
            self._input_resume_allowed = False
            self._gesture_state = (True, "")
            self._timeline.record(dict(state="locking", marker="lock"), at=message.get("uptime", time.monotonic()) * 1000)
            self.lockTriggered.emit()
        elif kind == "locked" and self._enabled:
            self._input_resume_allowed = False
            self._gesture_state = (True, "")
            self._timeline.record(dict(state="locked"))
            self.locked.emit()
        elif kind == "unlocked" and self._enabled:
            self._input_resume_allowed = True
            self._monitor_received_at = time.monotonic()
            self._gesture_state = (False, "")
            self._timeline.record(dict(state="unknown"))
            self.unlocked.emit()
        elif kind == "error":
            self._timeline.record(dict(state="paused"))
            self._error = str(message.get("error", "距离监测异常"))[:250]
        self.changed.emit()

    def _finished(self, proc, code):
        if proc is not self._process: return
        self._read(proc)
        if proc is not self._process: return  # Reading can finish calibration and launch a new monitor.
        command = self._command
        if self._live_calibration_id:
            self._process = None
            proc.deleteLater()
            self._restart_after_calibration_failure(
                "校准已保存，监测组件已重启" if self._calibration_complete else self._error or "校准组件已退出，原校准数据已保留")
            return
        if command == "calibrate":
            if not self._calibration_complete:
                self._error = self._error or "校准未完成，原校准数据已保留"
            self._finish_calibration(self._error or "校准已保存，重连和重启后沿用")
            proc.deleteLater()
            return
        self._process = None; self._command = ""; self._watchdog.stop(); proc.deleteLater()
        if command == "monitor":
            self._clear_signal()
            self._timeline.record(dict(state="paused"))
            self._walk_epoch = ""
            self._stop_walk_worker()
            self._status = "距离监测已停止"
            self._error = self._error or "监测组件已退出，请关闭后重新开启此功能"
        elif code != 0:
            self._error = self._error or "组件未完成操作，请重新检查"
        elif self._enabled and command == "status" and not self._error:
            self._start_monitor()
        self.changed.emit()

    def _process_error(self, proc):
        if proc is not self._process: return
        self._error = "距离锁屏组件无法运行，请重新构建或安装"
        if self._live_calibration_id:
            self._restart_after_calibration_failure(self._error); return
        self._stop_failed_operation()

    def _timeout(self):
        self._error = ("校准组件未响应，原校准数据已保留" if self.calibrating
                       else "距离锁屏组件未响应，已停止自动操作")
        self.diagnostic.emit({"action": "timeout", "error": self._error})
        if self._live_calibration_cancelling or (self._live_calibration_id and self._calibration_complete):
            self._restart_after_calibration_failure(self._error); return
        self._stop_failed_operation()

    def _stop(self):
        self._walk_score_count = 0
        self._walk_peak_score = None
        self._live_calibration_id = ""
        self._live_calibration_cancelling = False
        self._walk_epoch = ""
        self._stop_walk_worker()
        self._clear_signal()
        self._signal_from_samples = False
        self._trace_protocol = False
        self._trace_sample_id = None
        self._timeline.record(dict(state="paused"))
        self._input_resume_allowed = False
        self._gesture_state = (False, "")
        self._claimed_token = ""
        self._reconnect_target = ""
        self._sent_baseline_options = None
        self._last_voice_evidence = None
        self._watchdog.stop()
        proc, self._process = self._process, None
        self._command = ""; self._buffer.clear(); self._thresholds = {}
        if proc:
            proc.closeWriteChannel()
            proc.kill()  # No synchronous wait on the UI/gesture thread.
            proc.finished.connect(proc.deleteLater)

    @Slot()
    def close(self):
        self._closed = True; self._stop()

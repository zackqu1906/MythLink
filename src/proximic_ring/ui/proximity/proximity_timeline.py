"""Bounded session history on the same monotonic clock as native BLE timestamps."""
from collections import deque
import math
import time

from PySide6.QtCore import QObject, Property, Signal, Slot


class ProximityTimeline(QObject):
    changed = Signal()
    WINDOW_MS = 30 * 60_000
    MAX_POINTS = 45_000
    LABELS = dict(normal="正在监测", calibrating="正在校准",
                  locking="正在锁屏", locked="屏幕已锁定", disconnected="已断连",
                  stale="等待新读数", paused="监测已暂停", unknown="等待判定")

    def __init__(self, parent=None, *, clock=time.monotonic):
        super().__init__(parent)
        self._clock = clock
        self._points = deque(maxlen=self.MAX_POINTS)
        self.reset()

    def reset(self):
        self._points.clear()
        self._context = dict(baseline=None, threshold=None, state="paused")
        self._last_walk = (None, False, False, False)
        self._last_score_at = 0
        self.changed.emit()

    @staticmethod
    def valid_number(value):
        return type(value) in (int, float) and math.isfinite(value)

    @Slot(result=float)
    def clockNow(self):
        return self._clock() * 1000

    @Property(float, notify=changed)
    def oldest(self):
        return self._points[0]["time"] if self._points else self.clockNow()

    @Property(str, notify=changed)
    def state(self):
        return self._context["state"]

    @Property(str, notify=changed)
    def stateLabel(self):
        return self.LABELS[self.state]

    @Property(str, notify=changed)
    def scoreLabel(self):
        score = self._last_walk[0]
        return f"{score:.2f}" if score is not None and self.clockNow() - self._last_score_at <= 1500 else "—"

    @Property("QVariantList", notify=changed)
    def points(self):
        return list(self._points)

    @Slot(float, float, result="QVariantList")
    def window(self, start, end):
        rows = []
        for row in reversed(self._points):
            if row["time"] <= end:
                rows.append(row)
            if row["time"] < start - 3000:
                break
        rows.reverse()
        return rows

    def _append(self, at, **values):
        stamp = at if self.valid_number(at) else self.clockNow()
        while self._points and self._points[0]["time"] < self.clockNow() - self.WINDOW_MS:
            self._points.popleft()
        point = dict(self._context, time=stamp, **values)
        # Inference may finish after an RSSI callback with a later timestamp.
        if self._points and stamp < self._points[-1]["time"]:
            index = len(self._points)
            for other in reversed(self._points):
                if other["time"] <= stamp:
                    break
                index -= 1
            if len(self._points) == self.MAX_POINTS:
                if index == 0:
                    return
                self._points.popleft()
                index -= 1
            self._points.insert(index, point)
        else:
            self._points.append(point)
        self.changed.emit()

    def record_walk(self, score, walking, away, approach, at):
        state = (score if self.valid_number(score) else None, bool(walking), bool(away), bool(approach))
        self._last_walk = state
        self._last_score_at = at
        self._append(at, prediction=True, walking=state[1], away=state[2], approach=state[3], score=state[0], sample=False)

    def record(self, values, *, sample=False, at=None):
        context = dict(self._context)
        for key in ("baseline", "threshold"):
            if key in values:
                context[key] = values[key] if self.valid_number(values[key]) else None
        if values.get("state") in self.LABELS:
            context["state"] = values["state"]
        sample = sample and self.valid_number(values.get("raw"))
        if not sample and not values.get("marker") and context == self._context and self._points:
            return
        self._context = context
        self._append(at, sample=sample, raw=values.get("raw"), smoothed=values.get("smoothed"),
                     marker=values.get("marker"))

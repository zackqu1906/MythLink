"""Offer transient polish suggestions for a verified macOS keyboard target."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from PySide6.QtCore import QObject, Qt, Signal


class KeyboardPolishController(QObject):
    _result = Signal(object, object)

    def __init__(self, owner, generate):
        super().__init__(owner)
        self._owner = owner
        self._inline = owner._inline_input
        self._generate = generate
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="KeyboardPolish")
        self._seen = deque(maxlen=32)
        self._current = None
        self._pending = None
        self._running = False
        self._closed = False
        self._inline.keyboardPolishEvent.connect(self._event)
        self._inline.changed.connect(self._target_changed)
        self._inline.keyboardPreferences.changed.connect(self._target_changed)
        self._result.connect(self._deliver, Qt.ConnectionType.QueuedConnection)

    def _cancel(self):
        self._current = None
        self._pending = None

    def _target_changed(self):
        if self._current and not self._inline.keyboard_polish_target(*self._current[:2]):
            self._cancel()

    def _event(self, message):
        request_id = message.get("request_id")
        if self._closed or not isinstance(request_id, str) or not 0 < len(request_id) <= 128:
            return
        key = (message["epoch"], message["client_id"], request_id)
        if message["type"] == "keyboard_polish_cancel":
            if key == self._current:
                self._cancel()
            return
        if key in self._seen:
            return
        self._seen.append(key)
        text = message.get("text")
        before = message.get("context_before", "")
        after = message.get("context_after", "")
        if (not isinstance(text, str) or not text.strip() or len(text) > 160
                or any(not isinstance(context, str) or len(context) > 120 for context in (before, after))):
            return
        self._current = key
        self._pending = (key, text, before, after)
        self._start_pending()

    def _start_pending(self):
        if self._closed or self._running or self._pending is None:
            return
        key, *parts = self._pending
        self._pending = None
        if not self._inline.keyboard_polish_target(*key[:2]):
            self._cancel()
            return
        settings = replace(self._owner._llm_settings(), enabled=True)
        self._running = True
        self._pool.submit(self._run, key, settings, parts)

    def _run(self, key, settings, parts):
        try:
            suggestions = self._generate(settings, *parts)
        except Exception:
            suggestions = []
        if not self._closed:
            self._result.emit(key, suggestions)

    def _deliver(self, key, suggestions):
        self._running = False
        if not self._closed and key == self._current:
            self._cancel()
            self._inline.send_keyboard_polish_result(*key, suggestions)
        self._start_pending()

    def close(self):
        self._closed = True
        self._cancel()
        self._pool.shutdown(wait=False, cancel_futures=True)

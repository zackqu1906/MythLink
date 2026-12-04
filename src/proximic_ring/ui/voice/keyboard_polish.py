"""Offer transient polish suggestions for a verified macOS keyboard target."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from threading import Event
from time import monotonic

from PySide6.QtCore import QObject, Qt, Signal

from ...desktop.desktop_target import DesktopTargetRef
from ...text_processing.context_preparation import PreparedContext, resolve_model_context


_OFFER_MAX_AGE = 20.0
_SCREEN_OFFER_MAX_AGE = 32.0
_SCREEN_CONTEXT_MAX_WAIT = 10.0


@dataclass(frozen=True)
class _Request:
    key: tuple[str, str, str]
    foreground: tuple[str, int]
    supports_status: bool
    screen_context_enabled: bool
    cancelled: Event = field(default_factory=Event)


class KeyboardPolishController(QObject):
    _result = Signal(object, object)
    _context_ready = Signal(object, object, object, object)

    def __init__(self, owner, generate, *, prepare_screen_context=None, settings_provider=None):
        super().__init__(owner)
        self._owner = owner
        self._inline = owner._inline_input
        self._generate = generate
        self._prepare_screen_context = prepare_screen_context
        self._settings = settings_provider or (lambda: owner._llm_settings())
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="KeyboardPolish")
        self._seen = deque(maxlen=32)
        self._current = None
        self._pending = None
        self._gesture_offer = None
        self._running = False
        self._closed = False
        self._inline.keyboardPolishEvent.connect(self._event)
        self._inline.changed.connect(self._target_changed)
        self._inline.keyboardPreferences.changed.connect(self._target_changed)
        self._result.connect(self._deliver, Qt.ConnectionType.QueuedConnection)
        self._context_ready.connect(self._generate_after_context, Qt.ConnectionType.QueuedConnection)

    def _cancel(self, *, dismiss=False):
        offer = self._gesture_offer
        self._gesture_offer = None
        if self._current is not None:
            self._current.cancelled.set()
        self._current = None
        self._pending = None
        if dismiss and offer is not None:
            self._send("keyboard_polish_dismiss", offer[0])

    def _send(self, kind, request, **fields):
        return self._inline.send_keyboard_polish(kind, *request.key, **fields)

    def _target_matches(self, request):
        return (self._inline.keyboard_polish_target(*request.key[:2]) == request.foreground
                and (not request.screen_context_enabled or self._inline.keyboardPreferences.polish_screen_context_enabled()))

    def _gesture_request(self, created):
        offer = self._gesture_offer
        if offer is None:
            return None
        request, started = offer
        max_age = _SCREEN_OFFER_MAX_AGE if request.screen_context_enabled else _OFFER_MAX_AGE
        if 0 <= created - started < max_age and request.key[:2] == (self._inline._epoch, self._inline._client_id):
            return request
        return None

    def can_cancel_for_gesture(self, created):
        # The gesture producer uses this read-only snapshot before entering Qt.
        return self._gesture_request(created) is not None

    def cancel_for_gesture(self, created):
        request = self._gesture_request(created)
        if request is None or not self._target_matches(request) or request is not self._current:
            return False
        self._cancel(dismiss=True)
        return True

    def _target_changed(self):
        request = self._current
        if request is not None and not self._target_matches(request) and request is self._current:
            self._cancel(dismiss=True)

    def _event(self, message):
        request_id = message.get("request_id")
        if self._closed or not isinstance(request_id, str) or not 0 < len(request_id) <= 128:
            return
        key = (message["epoch"], message["client_id"], request_id)
        if message["type"] == "keyboard_polish_cancel":
            if self._current is not None and key == self._current.key:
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
        foreground = self._inline.keyboard_polish_target(*key[:2])
        if foreground is None:
            return
        self._cancel(dismiss=True)
        supports_status = message.get("supports_polish_status") is True
        screen_context_enabled = (supports_status and message.get("supports_polish_screen_context") is True
                                  and self._prepare_screen_context is not None
                                  and self._inline.keyboardPreferences.polish_screen_context_enabled())
        request = _Request(key, foreground, supports_status, screen_context_enabled)
        self._current = request
        self._pending = (request, text, before, after)
        self._start_pending()

    def _start_pending(self):
        if self._closed or self._running or self._pending is None:
            return
        request, *parts = self._pending
        self._pending = None
        if not self._target_matches(request):
            if request is self._current:
                self._cancel(dismiss=True)
            return
        if request is not self._current:
            return
        settings = replace(self._settings(), enabled=True)
        if request.supports_status:
            fields = {"screen_context_enabled": True} if request.screen_context_enabled else {}
            if not self._send("keyboard_polish_started", request, **fields):
                self._cancel()
                return
            self._gesture_offer = (request, monotonic())
        self._running = True
        if not request.screen_context_enabled:
            self._pool.submit(self._run, request, settings, parts)
            return

        deadline = monotonic() + _SCREEN_CONTEXT_MAX_WAIT

        def capture_cancelled():
            return request.cancelled.is_set() or monotonic() >= deadline

        bundle, pid = request.foreground
        target = DesktopTargetRef(0, 0, bundle, process_id=pid, process_name=bundle)
        try:
            prepared = self._prepare_screen_context(target, cancelled=capture_cancelled)
        except Exception:
            prepared = None
        self._pool.submit(self._wait_for_context, request, settings, parts, prepared, capture_cancelled)

    def _wait_for_context(self, request, settings, parts, prepared, capture_cancelled):
        context = None
        if isinstance(prepared, PreparedContext):
            try:
                compact = resolve_model_context(prepared, cancelled=capture_cancelled)
                if (not capture_cancelled() and isinstance(compact, dict)
                        and compact.get("status") == "ok" and compact.get("processing") == "llm_compact"):
                    sections = {name: compact[name] for name in ("scene", "topic", "context", "uncertainties")
                                if isinstance(compact.get(name), str) and compact[name].strip()}
                    if sections.get("context"):
                        context = {"status": "ok", "processing": "llm_compact", **sections}
                        if type(compact.get("uncertain")) is bool:
                            context["uncertain"] = compact["uncertain"]
            except Exception:
                pass
        if not self._closed:
            self._context_ready.emit(request, settings, parts, context)

    def _generate_after_context(self, request, settings, parts, context):
        # Capture may run while the user changes editors or turns off OCR.
        # Recheck the live IME + foreground before dispatching the model.
        if request is self._current and self._target_matches(request) and not request.cancelled.is_set():
            self._pool.submit(self._run, request, settings, parts, context)
        else:
            self._deliver(request, [])

    def _run(self, request, settings, parts, context=None):
        suggestions = []
        if not self._closed and not request.cancelled.is_set():
            try:
                if context is None:
                    suggestions = self._generate(settings, *parts)
                else:
                    suggestions = self._generate(settings, *parts, screen_context=context)
            except Exception:
                pass
        if not self._closed:
            self._result.emit(request, suggestions)

    def _deliver(self, request, suggestions):
        self._running = False
        if not self._closed and request is self._current:
            valid = self._target_matches(request)
            if request is self._current:
                delivered = valid and self._send("keyboard_polish_result", request, suggestions=suggestions)
                if not (delivered and request.supports_status and suggestions):
                    self._cancel(dismiss=not delivered)
        self._start_pending()

    def close(self):
        self._closed = True
        self._cancel(dismiss=True)
        self._pool.shutdown(wait=False, cancel_futures=True)

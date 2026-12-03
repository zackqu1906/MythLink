"""Keep the first-use instructions beside the editor for the whole lesson."""
import math
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QRect, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtQuick import QQuickView

from ..shared.overlay_stacking import OverlayVisibilityGuard


def _rect(values):
    if (isinstance(values, (list, tuple)) and len(values) == 4 and
            all(isinstance(n, (float, int)) and abs(n) < 2**30 for n in values)):
        return QRect(*(round(n) for n in values))
    return QRect()


def _fit(rect, area):
    x = max(area.left(), min(rect.x(), area.right() - rect.width() + 1))
    y = max(area.top(), min(rect.y(), area.bottom() - rect.height() + 1))
    return QRect(x, y, rect.width(), rect.height())


def guide_placement(area, size, anchor, *, field=QRect(), panel=QRect()):
    """Choose a spot once. Prefer space outside the field and clear of its text line."""
    safe = area.adjusted(8, 8, -8, -8)
    x = max(field.left(), anchor.left() - 24) if field.intersects(anchor) else anchor.left()
    gap = 10
    # Allow room for the normal voice palette even when the first caret
    # report arrives just before the palette opens.
    band = anchor.adjusted(0, -4, 0, 4)
    if anchor == panel:
        band = panel.adjusted(0, -28, 0, 28)
    elif panel.intersects(anchor.adjusted(-32, -56, 32, 56)):
        band = band.united(panel)
    elif panel.isEmpty():
        band.adjust(0, 0, 0, 38)
    candidates = []
    for edge in (field, band):
        if edge.isEmpty():
            continue
        for y in (edge.top() - size.height() - gap, edge.bottom() + 1 + gap):
            rect = _fit(QRect(x, y, size.width(), size.height()), safe)
            distance = max(0, anchor.top() - rect.bottom(), rect.top() - anchor.bottom())
            if edge == field and distance > 106:
                continue
            overlap = rect.intersected(field)
            score = (rect.intersects(anchor) or rect.intersects(panel), rect.intersects(band),
                     max(0, overlap.width()) * max(0, overlap.height()), distance)
            candidates.append((score, rect))
    return min(candidates, key=lambda item: item[0])[1]


class FirstUseVoiceOverlay(QObject):
    fieldLocated = Signal(object, object)

    def __init__(self, guide, app):
        super().__init__(app)
        self.guide = guide
        self.window = None
        self._closed = False
        self._editor = self._key = self._frame_key = self._lookup = None
        self._pin = self._frame = self._field = self._caret = self._host = QRect()
        self._compare_field = False
        self._host_id = None
        self._focused = True
        self._channel = None
        self._poll = QTimer(self, interval=1000)
        self._poll.timeout.connect(self._locate_field)
        # Give the external editor a moment to supply its geometry before using
        # the native palette as a fallback. Once visible, never chase the caret.
        self._fallback = QTimer(self, interval=150, singleShot=True)
        self._fallback.timeout.connect(self._show)
        self.fieldLocated.connect(self._set_field, Qt.QueuedConnection)
        guide.inline.voicePanelPositioned.connect(self._positioned)
        guide.changed.connect(self.refresh)
        app.aboutToQuit.connect(self.close)

    def _positioned(self, values):
        frame = _rect(values)
        if frame.isEmpty():
            return
        self._frame_key, self._frame = self.guide.current_key(), frame
        if self._frame_key != self.guide.key or not self.guide.step:
            return
        if not self._pin.isEmpty():
            # Without editor metadata, a different monitor is still a reliable
            # window move. Ignore all in-monitor palette movement.
            other = QGuiApplication.screenAt(frame.center())
            if self._host.isEmpty() and self._field.isEmpty() and other and other != self.window.screen():
                self._pin = self._caret = QRect()
                self._show()
            return
        self._show_when_located()

    def _show_when_located(self):
        if self._lookup is None:
            self._show()
        elif not self._fallback.isActive():
            self._fallback.start()

    def _create_window(self):
        self.window = QQuickView()
        self.window.setTitle('MythLink · 语音输入')
        self.window.setFlags(Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                             | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.window.setColor(QColor('transparent'))
        self.window.setResizeMode(QQuickView.SizeRootObjectToView)
        self.window.setSource(QUrl.fromLocalFile(str(Path(__file__).parents[1] / 'qml/FirstUseVoiceGuide.qml')))
        if self.window.status() == QQuickView.Error:
            raise RuntimeError('语音引导加载失败：' + '\n'.join(map(str, self.window.errors())))
        self._visibility = OverlayVisibilityGuard(self.window, self)

    def refresh(self):
        hint = self.guide.hint()
        if not hint:
            self._poll.stop()
            self._fallback.stop()
            self._editor = self._key = None
            self._pin = self._host = self._field = self._caret = QRect()
            if self.window:
                self.window.hide()
            return
        if self.window is None:
            self._create_window()
        inline = self.guide.inline
        key = self.guide.key
        desktop = None if inline.enabled else self.guide.owner._speech_start_target
        if inline.enabled:
            # Reactivating the IME for the edit can create a new native client
            # in the very same editor. Use the host identity when available.
            editor = inline._sentence_origin or key[:2]
        else:
            editor = (desktop.window_handle, desktop.control_handle) if desktop else key
        if editor != self._editor:
            self._pin = self._field = self._caret = self._host = QRect()
            self._editor = editor
            self._host_id = None
            self._focused = True
            self.window.hide()
        self.window.rootObject().setProperty('hint', hint)
        if key != self._key:
            self._compare_field = not self._pin.isEmpty() and not self._field.isEmpty()
            self._key = key
            self._locate_field()
        if not self._poll.isActive():
            self._poll.start()
        if self._pin.isEmpty() and self._field.isEmpty() and self._caret.isEmpty():
            if self._frame_key == key:
                self._show_when_located()
        else:
            self._show()

    def _locate_field(self):
        key = self.guide.key
        if key is None or not self.guide.step or self._closed or self._lookup is not None:
            return
        platform = QGuiApplication.platformName()
        inline = self.guide.inline
        desktop = None if inline.enabled else self.guide.owner._speech_start_target
        if platform == 'cocoa':
            origin = inline._sentence_origin
            pid = origin[1] if origin else getattr(desktop, 'process_id', 0)
            if not pid:
                return
            if self._channel is None:
                from ...platforms.macos.native_access import NativeAccessChannel
                self._channel = NativeAccessChannel()
            self._lookup = key
            need_caret = self._pin.isEmpty() or self._compare_field
            def locate():
                try:
                    result = self._channel.call('voice_field_frame', pid=pid, need_caret=need_caret)
                except (OSError, RuntimeError):
                    result = None
                if not self._closed:
                    self.fieldLocated.emit(key, result)
            threading.Thread(target=locate, name='VoiceGuideField', daemon=True).start()
        elif platform == 'windows':
            from ctypes import byref, sizeof, wintypes
            from ...desktop.windows_applications import GuiThreadInfo, api
            from ..shared.windows_caret import screen_caret

            def logical(bounds):
                match = screen_caret(bounds)
                if match:
                    left, top, right, bottom = map(round, match[0])
                    return left, top, max(1, right-left), bottom-top
                return None

            data = {}
            user = api()[0]
            info = GuiThreadInfo(cbSize=sizeof(GuiThreadInfo))
            bounds = wintypes.RECT()
            if user.GetGUIThreadInfo(0, byref(info)):
                expected_pid = inline._sentence_origin[1] if inline._sentence_origin else getattr(desktop, 'process_id', 0)
                if info.active and expected_pid:
                    pid = wintypes.DWORD()
                    if user.GetWindowThreadProcessId(wintypes.HWND(info.active), byref(pid)) and pid.value != expected_pid:
                        self._set_field(key, {'focused': False})
                        return
                data['window_id'] = info.active
                for name, hwnd in (('field', info.focus), ('window', info.active)):
                    if hwnd and user.GetWindowRect(wintypes.HWND(hwnd), byref(bounds)):
                        data[name] = logical((bounds.left, bounds.top, bounds.right, bounds.bottom))
            caret = inline._view.get('caret') if inline.enabled else None
            if desktop and desktop.caret_height > 0:
                x, y = desktop.caret_x, desktop.caret_y
                caret = (x, y, x + desktop.caret_width, y + desktop.caret_height)
            if caret and len(caret) == 4 and caret[3] > caret[1]:
                data['caret'] = logical(caret)
            self._set_field(key, data)

    def _set_field(self, key, data):
        if key == self._lookup:
            self._lookup = None
        if self._closed or key != self.guide.key or not self.guide.step or not isinstance(data, dict):
            return
        self._focused = data.get('focused', True)
        host, field, caret = (_rect(data.get(k)) for k in ('window', 'field', 'caret'))
        host_id = data.get('window_id')
        if host_id and self._host_id and host_id != self._host_id:
            self._pin = self._host = self._field = self._caret = self._frame = QRect()
        if host_id:
            self._host_id = host_id
        if not host.isEmpty() and not self._host.isEmpty() and not self._pin.isEmpty():
            # A real host-window move carries the card with it. Line wrapping,
            # a growing input box and the changing palette never translate it.
            delta = host.topLeft() - self._host.topLeft()
            self._pin.translate(delta)
            self._field.translate(delta)
        if not host.isEmpty():
            self._host = host
        if not field.isEmpty():
            if self._compare_field and not self._field.intersects(field):
                self._pin = self._caret = QRect()
            self._compare_field = False
            self._field = field
        if not caret.isEmpty():
            self._caret = caret
        if self._focused and self._pin.isEmpty() and self._field.isEmpty() and self._caret.isEmpty() and self._fallback.isActive():
            return
        self._show()

    def _show(self):
        if self._closed or not self.window or not self.guide.step:
            return
        if not self._focused:
            self.window.hide()
            return
        frame = self._frame if self._frame_key == self.guide.key else QRect()
        if self._pin.isEmpty():
            anchor = self._caret if not self._caret.isEmpty() else frame
            if not self._field.isEmpty() and (anchor.isEmpty() or not self._field.adjusted(-32, -60, 32, 60).intersects(anchor)):
                anchor = QRect(self._field.left() + min(16, self._field.width() // 2),
                               self._field.top(), 1, min(22, self._field.height()))
            if anchor.isEmpty():
                return
            screen = QGuiApplication.screenAt(anchor.center())
        else:
            screen = QGuiApplication.screenAt(self._pin.center())
            if screen is None:
                screen = QGuiApplication.screenAt(self._field.center()) if not self._field.isEmpty() else None
                screen = screen or self.window.screen()
        if screen is None:
            return
        area = screen.availableGeometry()
        if self._pin.isEmpty():
            root = self.window.rootObject()
            root.setProperty('widthLimit', area.width() - 16)
            size = QSize(math.ceil(root.implicitWidth()), math.ceil(root.implicitHeight()))
            self._pin = guide_placement(area, size, anchor, field=self._field, panel=frame)
        else:
            self._pin = _fit(self._pin, area.adjusted(8, 8, -8, -8))
        if self.window.screen() != screen:
            self.window.setScreen(screen)
        if self.window.geometry() != self._pin:
            self.window.setGeometry(self._pin)
        if not self.window.isVisible():
            self.window.show()
            if QGuiApplication.platformName() == 'cocoa':
                self._visibility.refresh()

    def close(self):
        self._closed = True
        self._fallback.stop()
        self._poll.stop()
        if self._channel:
            self._channel.close()
        if self.window:
            self.window.close()

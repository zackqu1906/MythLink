"""Qt-facing controller for native input-method transactions."""
from __future__ import annotations

from pathlib import Path
import json
import os
import sys
import threading
import time
import uuid

from PySide6.QtCore import QObject, Property, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QGuiApplication

from ...desktop.desktop_target import DesktopTargetRef
from ...voice.hotwords import STROKE_CONTEXT_CHARS
from ...voice.ime.ime_bridge import IMEBridge, IMEBridgeInUseError
from ...voice.ime.input_method_install import BUNDLE_ID
from ..permissions.mac_permissions_controller import MacPermissionsController
from .input_source_activation import INPUT_ACTIVATION_TIMEOUT_MS, InputSourceActivation, warm_input_method
from .gesture_source_activation import GestureSourceActivation
from .input_source_return import InputSourceReturn
from .keyboard_input_settings import KeyboardInputSettings


DEFAULT_HISTORY_ACTION_MODE = "system_retry"
DEFAULT_AUTOMATIC_POLISH = False
_PENDING_ACTIVATION_MESSAGE = "组件已安装，等待系统启用。"


class InlineInputController(QObject):
    _UNDO_FOREGROUND_TIMEOUT = 0.050
    changed = Signal()
    began = Signal()
    diagnostic = Signal(object)
    _received = Signal(object)
    _installationFinished = Signal(str, object)
    _inputMethodChecked = Signal(object)
    keyboardSettingsRequested = Signal()
    editIntentConfirmed = Signal(int)
    editRequested = Signal(object, str, str, object)
    dictationPreviewEvent = Signal(object)
    keyboardPolishEvent = Signal(object)
    polishRequested = Signal(object, str, object, int)
    audioEndRequested = Signal()
    interrupted = Signal()
    settled = Signal(str, str)
    transactionSettled = Signal(object, str, str, str, bool)
    actionRequested = Signal(str)
    strokeCommitted = Signal(str, bool, str)
    strokeInvalidated = Signal()
    strokeEvent = Signal(object)
    clipboardEvent = Signal(object)
    voicePanelPositioned = Signal(object)

    def __init__(self, parent=None, *, enabled=None, bridge_factory=None, source_switch_factory=None):
        super().__init__(parent)
        self._windows = sys.platform == "win32" and os.environ.get("MYTHLINK_WINDOWS_TSF") == "1"
        self._enabled = (sys.platform == "darwin" or self._windows) if enabled is None else bool(enabled)
        self._windows = self._windows and self._enabled
        self._permissions = MacPermissionsController(self, enabled=self._enabled and not self._windows)
        self._permissions.diagnostic.connect(self.diagnostic.emit)
        self._closed = False
        self._keyboard_polish_sources = None
        self.stroke_mode = False
        self.stroke_target = None  # (transport epoch, native client, stroke session)
        self.stroke_context = None  # Verified text before the caret after the last stroke commit.
        self._view = {"phase": "idle", "ready": False}
        self._epoch = ""
        self._client_id = ""
        self._utterance_id = ""
        self._session_id = 0
        self._seq = 0
        self._final_sent = False
        self.automatic_mode = False
        self.session_automatic = False
        self.session_basic_dictation = False
        self.routed_edit_mode = False
        self.session_routed_edit = False
        self._first_text_update_sent = False
        self._last_state_diagnostic = None
        self._requested = set()
        self._settled = set()
        self._compatibility_requests = set()
        from ...gestures.gesture_settings import GestureBindings
        self._gesture_hints = GestureBindings().as_dict()
        self.configured_automatic_polish = DEFAULT_AUTOMATIC_POLISH
        self._guided_manual = False
        self._hud_scale_percent = 80
        self._redo_enabled = False
        self._history_action_mode = DEFAULT_HISTORY_ACTION_MODE
        self._edit_replays = {}
        self._edit_request_sources = {}
        self._utterance_sessions = {}
        self._edit_intents = {}
        self.settled_session_id = None
        self._bridge = None
        if self._windows and bridge_factory is None:
            from ...voice.ime.windows_bridge import WindowsIMEBridge
            bridge_factory = WindowsIMEBridge
        self._bridge_factory = bridge_factory or IMEBridge
        self._transport_busy = False
        self._transport_retry_delay = 1000
        self._transport_retry_timer = QTimer(self)
        self._transport_retry_timer.setSingleShot(True)
        self._transport_retry_timer.timeout.connect(self._start_bridge)
        self._stroke_request = None
        self._stroke_timer = QTimer(self)
        self._stroke_timer.setSingleShot(True)
        self._stroke_timer.timeout.connect(self._stroke_timed_out)
        self._transport_error = ""
        self._installing = False
        self._input_method_version = dict(state="unknown", text="版本待确认", current=False, detail="")
        self._keyboard_settings_available = False
        self._keyboard_preferences = KeyboardInputSettings(self)
        self._installation_message = ""
        self._install_settings = getattr(parent, "_settings", None)
        self._last_install_report = {}
        if self._install_settings is not None:
            try:
                saved = json.loads(self._install_settings.value("diagnostics/lastIMEInstall", "{}"))
                if isinstance(saved, dict):
                    self._last_install_report = saved
            except (ValueError, TypeError):
                pass
        self._checking_input_method = False
        self._check_input_method_again = False
        self._inputMethodChecked.connect(self._input_method_checked)
        self._installationFinished.connect(self._installation_finished)
        self._reply_stage = ""
        from .input_source_activation import WindowsInputSourceActivation
        self._source_switch_factory = source_switch_factory or (WindowsInputSourceActivation if self._windows else InputSourceActivation)
        self._gesture_source_activation = GestureSourceActivation(self, foreground=lambda: self._foreground_identity())
        self._warm_enabled = bridge_factory is None and not self._windows
        self._source_activation = None
        self._source_pending = False
        self._focus_recovery_attempted = False
        self._startup_probe = None
        self._startup_deadline = 0.0
        self._startup_clients = set()
        self._pending_gesture_focus = None
        self._startup_focus_target = None
        self._startup_focus_request = ""
        self._activation_timer = QTimer(self)
        self._activation_timer.setInterval(150)
        self._activation_timer.timeout.connect(self._refresh_activation)
        self._begin_origin = None
        self._sentence_origin = None
        self._undo_foreground_lock = threading.Lock()
        self._input_preparation = None
        self._startup_buffering = False
        self._pending_update = None
        self._pending_finish = False
        self._finish_as_dictation = False
        self._action_pending = None
        self._action_timer = QTimer(self)
        self._action_timer.setSingleShot(True)
        self._action_timer.timeout.connect(self._clear_action_pending)
        self._reply_timer = QTimer(self)
        self._reply_timer.setSingleShot(True)
        self._reply_timer.timeout.connect(self._reply_timed_out)
        self._source_return = InputSourceReturn(self)
        self._received.connect(self._accept)
        self._start_bridge()

    def _start_bridge(self):
        if not self._enabled or self._closed or self._bridge is not None:
            return
        self._transport_retry_timer.stop()
        previous_error = self._transport_error
        bridge = None
        try:
            # A failed start closes the transport permanently. Each retry
            # needs a fresh instance and must acquire the same exclusive lock.
            bridge = self._bridge_factory(self._received.emit)
            bridge.start()
        except Exception as exc:
            if bridge is not None:
                bridge.close()
            self._transport_busy = isinstance(exc, IMEBridgeInUseError)
            self._transport_error = str(exc)
            if self._transport_busy:
                self._transport_retry_timer.start(self._transport_retry_delay)
                self._transport_retry_delay = min(self._transport_retry_delay * 2, 5000)
            if self._transport_error != previous_error:
                self._diagnose("transport_unavailable", error=self._transport_error,
                               reason="bridge_in_use" if self._transport_busy else "bridge_start_failed")
                self.changed.emit()
            return
        self._bridge = bridge
        self._transport_error = ""
        self._transport_busy = False
        self._transport_retry_delay = 1000
        if previous_error:
            self._diagnose("transport_recovered")
            self.changed.emit()
        if self._warm_enabled:
            QTimer.singleShot(0, self._warm_input_method)

    def _warm_input_method(self):
        if not self._closed and not self._installing and self._enabled and self._warm_enabled:
            warm_input_method()

    @Property(bool, constant=True)
    def enabled(self):
        return self._enabled

    @Property(QObject, constant=True)
    def permissions(self):
        return self._permissions

    @Property(bool, notify=changed)
    def installing(self):
        return self._installing

    @Property(str, notify=changed)
    def installationMessage(self):
        return self._installation_message

    @Property("QVariantMap", notify=changed)
    def inputMethodVersion(self):
        return self._input_method_version

    @Property(bool, notify=changed)
    def keyboardSettingsAvailable(self):
        return self._keyboard_settings_available

    @Property(QObject, constant=True)
    def keyboardPreferences(self):
        return self._keyboard_preferences

    @Property(bool, constant=True)
    def windowsInputMethodSetup(self):
        if sys.platform != "win32":
            return False
        from ...voice.ime.windows_install import component_dir
        return (component_dir() / "MythlinkInputSetup.exe").is_file()

    @Property(bool, notify=changed)
    def hasInstallDiagnostics(self):
        return bool(self._last_install_report or self._input_method_version.get("code"))

    @Slot(result=bool)
    def copyInstallDiagnostics(self):
        app = QGuiApplication.instance()
        if not self.hasInstallDiagnostics or not isinstance(app, QGuiApplication):
            return False
        from ...voice.ime.install_diagnostics import environment
        from ..shared.clipboard import internal_clipboard_write
        report = {"copied_on": environment(), "last_install": self._last_install_report or None,
                  "current_check": self._input_method_version}
        with internal_clipboard_write():
            app.clipboard().setText(json.dumps(report, ensure_ascii=False, indent=2))
        return True

    @Slot()
    def refreshInputMethodVersion(self):
        if self.windowsInputMethodSetup and not (self._closed or self._installing):
            from ...voice.ime.windows_install import version_status
            self._set_input_method_version(version_status())
            return
        if not self._enabled or self._windows or self._closed or self._installing:
            return
        from ...voice.ime.input_method_install import InputMethodInstaller
        if self._checking_input_method:
            self._check_input_method_again = True
            return
        installer = InputMethodInstaller()
        available = installer.keyboard_settings_available
        if self._keyboard_settings_available != available:
            self._keyboard_settings_available = available
            self.changed.emit()
        state = installer.version_status()
        if not state["current"]:
            self._set_input_method_version(state)
            return
        # Reading TIS starts a native helper. Keep it off the GUI thread and
        # coalesce refreshes from focus, settings and installation completion.
        self._checking_input_method = True
        if self._input_method_version["state"] not in {
                "current", "newer", "activation_pending", "activation_unknown"}:
            self._set_input_method_version(dict(state="checking", text="正在确认启用状态",
                                                current=False, detail=state["detail"]))

        def check():
            result = installer.activation_status(state)
            try:
                self._inputMethodChecked.emit(result)
            except RuntimeError:
                pass  # Window closed during the read-only probe.

        threading.Thread(target=check, name="MythlinkIMEStatus", daemon=True).start()

    @Slot(object)
    def _input_method_checked(self, state):
        self._checking_input_method = False
        if self._check_input_method_again:
            self._check_input_method_again = False
            self.refreshInputMethodVersion()
        elif not self._installing and not self._closed:
            self._set_input_method_version(state)

    def _set_input_method_version(self, state):
        if state["current"] and self._installation_message == _PENDING_ACTIVATION_MESSAGE:
            self._installation_message = ""
        if state != self._input_method_version:
            self._input_method_version = state
            self.changed.emit()

    @Slot()
    def installInputMethod(self):
        windows_setup = self.windowsInputMethodSetup
        if (not windows_setup and (not self._enabled or self._windows)) or self._installing or self._closed:
            self._diagnose("installation_blocked", reason=(
                "disabled" if not self._enabled else "already_installing" if self._installing else "closed"))
            return
        if (self.active or self._begin_origin is not None or self._input_preparation
                or self.stroke_mode or self._stroke_request or self._view.get("awaiting_readback")):
            self._installation_message = "请先结束当前语音或笔画输入，再更新输入法；无需手动切换输入法。"
            self._diagnose("installation_blocked", reason="input_session_active")
            self.changed.emit()
            return
        if getattr(getattr(self.parent(), "_app_gestures", None), "_source_busy", False):
            self._installation_message = "正在切换输入法，请稍后再点击更新。"
            self._diagnose("installation_blocked", reason="source_switch_busy")
            self.changed.emit()
            return
        self._installing = True
        self._installation_message = ("请确认 Windows 管理员授权，随后会为当前用户启用输入法。" if windows_setup
            else "正在构建并更新输入法，请稍候…"
            if self._input_method_version.get("state") == "needs_build"
            else "正在更新输入法，使用中的 Mythlink 会临时切换到系统键盘…")
        self._diagnose("installation_started", reason="user_request")
        self.changed.emit()

        def work():
            installer = None
            try:
                if windows_setup:
                    from ...voice.ime.windows_install import repair
                    repair()
                    self._installationFinished.emit(
                        "已安装并启用。可回到原文本框继续听写。"
                        if self._windows else "已安装并启用。请重新打开 MythLink 和正在输入的应用。", {})
                    return
                from ...voice.ime.input_method_install import InputMethodInstaller
                installer = InputMethodInstaller()
                result = installer.install()
                if result.get("activation_pending"):
                    message = _PENDING_ACTIVATION_MESSAGE
                elif result.get("input_source_restore_error"):
                    message = "已安装并启用，但未能自动恢复输入法 [IME-RESTORE]。请点入文本框后触发开始语音手势，或从菜单栏选择 MythLink输入法。"
                elif result.get("input_source_restored"):
                    message = "已安装并启用，已恢复 Mythlink 输入法。"
                elif result.get("input_source_switched"):
                    message = "已安装并启用；应用或输入法已变化，保留当前选择。点入文本框后可通过开始语音手势切入。"
                else:
                    message = "已安装并启用。请点入目标文本框并触发开始语音手势，程序会自动切入语音输入法。"
            except Exception as exc:
                message = "安装未完成：" + str(exc)
            try:
                self._installationFinished.emit(message, installer.diagnostic if installer else {})
            except RuntimeError:
                pass  # The window may have closed; the atomic installation is complete.

        # Finish the short atomic installation even if the app is closed.
        threading.Thread(target=work, name="ProxiMicIMEInstaller", daemon=False).start()

    @Slot(str, object)
    def _installation_finished(self, message, report=None):
        self._installing = False
        self._installation_message = message
        if report:
            self._last_install_report = report
            if self._install_settings is not None:
                self._install_settings.setValue("diagnostics/lastIMEInstall", json.dumps(report, ensure_ascii=False))
        self._diagnose("installation_finished", reason=message)
        self.refreshInputMethodVersion()
        self.changed.emit()

    @Slot()
    def openInputSettings(self):
        if sys.platform == "darwin":
            QDesktopServices.openUrl(QUrl("x-apple.systempreferences:com.apple.Keyboard-Settings.extension"))
        elif sys.platform == "win32":
            QDesktopServices.openUrl(QUrl("ms-settings:typing"))

    @Slot()
    def openKeyboardSettings(self):
        if self._keyboard_settings_available and not self._installing and not self._closed:
            self.keyboardSettingsRequested.emit()

    def _routing_version_error(self, mode):
        if not self._windows:
            return f"请先在设置中更新输入法组件，再使用{mode}"
        from ...voice.ime.windows_install import version_status
        installed = version_status()
        self._set_input_method_version(installed)
        if installed["current"]:
            return f"当前文本框未确认{mode}。请重新点入文本框后重试；仍然失败时，请保存工作并重开这个应用。"
        return "请在 MythLink 的「设置 → 设备与权限 → 系统权限」中修复输入法，或重新运行安装包并勾选「添加 MythLink 输入法」。"

    @Slot()
    def openAccessibilitySettings(self):
        self._permissions.openSettings()

    @Property(bool, notify=changed)
    def ready(self):
        return bool(self._epoch and self._view.get("ready"))

    @Property(str, notify=changed)
    def connectionStatus(self):
        if self._transport_busy:
            return "输入法通道被另一个 Mythlink 实例占用 · 关闭另一个实例后将自动连接"
        if self._transport_error:
            return "输入法连接失败：" + self._transport_error
        if self._windows:
            return "Mythlink 输入法已就绪" if self.ready else "点入文本框后开始听写或笔画输入，将自动切换到 Mythlink"
        if self._epoch:
            return "输入法已连接 · 已就绪" if self.ready else "输入法已连接 · 点入文本框后触发开始语音手势"
        installed = [Path.home() / "Library/Input Methods/ProxiMicInput.app", Path("/Library/Input Methods/ProxiMicInput.app")]
        if not any(path.exists() for path in installed):
            return "语音输入法未安装"
        return "语音输入法待连接 · 点入文本框后通过开始语音手势切入"

    @Property(bool, notify=changed)
    def active(self):
        return (self.ready or self._begin_origin is not None) and self._view.get("phase") in {"starting", "listening", "finishing", "dictated", "editing", "edited", "polishing"}

    def _awaiting_settlement(self):
        # Committed text stays active for undo/conversion. Losing its client
        # later does not turn a successful input into a failed transaction.
        return bool(self._reply_stage or self._action_pending or self._view.get("awaiting_readback")
                    or self._view.get("phase") in {"starting", "listening", "finishing", "editing", "polishing"})

    @Property(bool, notify=changed)
    def visible(self):
        return self.active and bool(self._view.get("visible", True))

    @Property(bool, notify=changed)
    def canUndo(self):
        if self._windows and self._view.get("phase") in {"dictated", "undone"}:
            return bool(self.ready and self._utterance_id and self._view.get("can_cancel"))
        return bool(self.active or (self.ready
                    and self._view.get("phase") == "undone"
                    and (self._view.get("undo_history_depth", 0) > 0 or self._view.get("can_system_undo"))))

    @Property(bool, notify=changed)
    def canRedo(self):
        return bool(self._redo_enabled and self.ready and self._utterance_id and not self.stroke_mode
                    and not self._awaiting_settlement() and not self._view.get("has_composition")
                    and self._view.get("phase") in {"dictated", "edited", "undone"}
                    and self._view.get("can_redo", False))

    @Property(bool, notify=changed)
    def canRetryEdit(self):
        return bool(self._history_action_mode in {"retry", "system_retry"} and self.ready and self._utterance_id
                    and not self.stroke_mode and not self._awaiting_settlement()
                    and not self._view.get("has_composition")
                    and (self._view.get("phase") == "dictated" or
                         (self._view.get("system_undo_trial") and self._view.get("phase") == "undone"))
                    and self._view.get("edit_retry_version") == 1 and self._view.get("can_retry_edit")
                    and self._view.get("retry_source_utterance_id", self._utterance_id) in self._edit_replays)

    @Property(bool, notify=changed)
    def canHistoryForward(self):
        return self.canRedo or self.canRetryEdit

    @Property(str, notify=changed)
    def status(self):
        if self.session_automatic and not self.error:
            phase = self._view.get("phase")
            stage = self._view.get("automatic_stage", "")
            labels = {"modify": "修改", "insert": "插入", "polish": "润色", "format": "整理格式", "translate": "翻译", "compose": "创作"}
            tasks = "、".join(labels[k] for k in self._view.get("automatic_tasks", []) if k in labels)
            if self._view.get("awaiting_readback") and phase in {"dictated", "edited"}:
                return "正在写入"
            if phase == "dictated":
                return {"route_failed": "路由失败 · 已保留听写", "dictation_failed": "整理失败 · 已保留听写"}.get(stage, "已听写")
            if phase in {"listening", "finishing", "editing"}:
                if stage == "routing": return "正在判断"
                if stage == "routed": return "正在" + (tasks or "准备听写")
                if stage == "generating": return "正在编辑" + (" · " + tasks if tasks else "")
                if stage == "dictation": return "正在听写"
                if stage == "route_failed": return "路由失败 · 正在保留听写"
                if stage == "dictation_failed": return "整理失败 · 正在保留听写"
                return "请说话" if phase == "listening" else "正在识别"
        return {"starting": "正在准备", "listening": "听写中", "finishing": "编辑 · 正在收尾" if self._view.get("edit_requested") else "正在定稿", "dictated": "已润色" if self._view.get("polished") else "已听写", "polishing": "正在润色", "editing": "正在编辑", "edited": "已编辑", "undone": "已撤销", "interrupted": "已停止", "error": "输入停止"}.get(self._view.get("phase"), self.connectionStatus)

    @Property(str, notify=changed)
    def error(self):
        return str(self._view.get("error", "") or self._transport_error)

    @Property(bool, notify=changed)
    def canConvert(self):
        return bool(not self.session_automatic and self.active and self._view.get("can_convert", False) and
                    self._view.get("phase") in {"listening", "finishing"})

    @Property(bool, notify=changed)
    def canRequestConversion(self):
        # A manual request must reach the IME so an unavailable capability can
        # produce a specific explanation instead of silently ignoring a swipe.
        return bool(not self.session_automatic and self.active and self._view.get("has_composition") and
                    (not self._windows or "can_convert" in self._view) and
                    not self._view.get("edit_requested") and
                    self._view.get("phase") in {"listening", "finishing"})

    @Property(str, notify=changed)
    def cancelLabel(self):
        if self._view.get("phase") == "edited" or self._view.get("polish_restore_available"):
            return "还原听写"
        if self._view.get("phase") in {"starting", "listening", "finishing", "editing", "polishing"}:
            return "取消"
        return "撤销"

    def target_reference(self):
        if not self.ready or not self._client_id:
            return None
        return DesktopTargetRef(0, 0, str(self._view.get("application", "")),
                                process_name=str(self._view.get("application", "")),
                                accessibility_id=f"ime:{self._epoch}:{self._client_id}")

    def keyboard_polish_target(self, epoch, client_id):
        if (self._closed or self._windows or not self.enabled or not self.ready or not self._bridge
                or not client_id or (epoch, client_id) != (self._epoch, self._client_id) or epoch != self._bridge.epoch
                or self._begin_origin is not None or self._awaiting_settlement()
                or self._view.get("has_composition") or self.stroke_mode):
            return None
        if not self.keyboardPreferences.polish_enabled():
            return None
        foreground = self._foreground_identity()
        if foreground is None or foreground[0] != self._view.get("application"):
            return None
        from ...voice.ime.system_input_source import BUNDLE_ID, SystemInputSources

        try:
            if self._keyboard_polish_sources is None:
                self._keyboard_polish_sources = SystemInputSources()
            if self._keyboard_polish_sources.current() in {BUNDLE_ID, BUNDLE_ID + ".dictation"}:
                return foreground
        except Exception:
            pass
        return None

    def send_keyboard_polish(self, kind, epoch, client_id, request_id, **fields):
        # Dismiss can still retire a native offer after the preference or
        # foreground target changes. The bridge pins the original epoch.
        if self._closed or not self._bridge or epoch != self._epoch:
            return False
        return self._bridge.send(dict(type=kind, epoch=epoch, client_id=client_id, request_id=request_id, **fields))

    def history_application(self):
        """Resolve a display owner without changing the IME's target identity."""
        if not self.ready or not self._client_id:
            return ""
        application = str(self._view.get("application", "") or "")
        origin = self._sentence_origin
        if origin and origin[0] != application:
            # A cached ready state can still belong to the preceding app while
            # BEGIN is activating the current target. Wait for its acknowledgment.
            return ""
        if origin and origin[0] == application:
            # Source-launched Qt has no bundle ID. Every editor in our process,
            # including Agent drafts, belongs to Mythlink rather than Python.
            if origin[1] == os.getpid():
                return "com.proximic.voice"
            if not application and sys.platform == "darwin":
                try:
                    from AppKit import NSRunningApplication
                    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(origin[1])
                    return str(app.bundleIdentifier() or app.localizedName() or "") if app else ""
                except Exception:
                    return ""
        return application

    def context_provider(self):
        if self._bridge is None:
            return {"status": "unavailable", "source": "input_method", "reason": "bridge_unavailable"}
        return self._bridge.asr_context(foreground=self._foreground_identity)

    def capture_gesture_target(self):
        """Use the active IMK client when an app does not expose AX focus."""
        if (not self.enabled or not self.ready or not self._bridge
                or not self._client_id or self.stroke_mode):
            return None
        expected = (self._epoch, self._client_id, self._utterance_id,
                    str(self._view.get("application", "")))
        front = self._foreground_identity()
        if front is None or front[0] != expected[3]:
            return None
        probe = getattr(self._bridge, "gesture_target", None)
        if not callable(probe):
            return None
        try:
            if probe() != expected:
                return None
        except Exception:
            return None
        target = (*expected, front[1])
        return target if self.same_gesture_target(target) else None

    def capture_start_focus(self, *, native_fallback=None, allow_activation=True, require_editable=False):
        """Prefer live IMK text; confirmed shows may tolerate unavailable focus."""
        from ...voice.ime.focus_probe import probe_input_focus, InputFocus
        if self._windows:
            if self._closed or self.stroke_mode or not self._bridge:
                return InputFocus("unavailable", reason="windows_tsf_not_selected")
            from ...voice.ime.input_source_switch import select_voice_input_source
            proof = probe_input_focus(self._bridge, self._foreground_identity,
                                      select_voice_input_source if allow_activation else None,
                                      native_fallback=native_fallback, reconnect_on_selection=True)
            return (InputFocus("unavailable", reason="windows_tsf_not_selected", elapsed_ms=proof.elapsed_ms)
                    if proof.reason == "unknown_focus" else proof)
        from ...voice.ime.system_input_source import activate_voice_input_source
        if (not self.enabled or self._closed or self._installing or self.stroke_mode
                or not callable(getattr(self._bridge, "focus_state", None))):
            if native_fallback is not None and not self._closed:
                front = self._foreground_identity()
                target = native_fallback(front) if front and front[1] > 0 else None
                if target is not None and self._foreground_identity() == front:
                    return InputFocus("outside", ("", "", "", *front, ()),
                                      "presentation_focus_fallback" if allow_activation else "passive_nontext_focus",
                                      native_target=target)
            return InputFocus("unavailable", reason="input_method_not_ready")
        borrowed_origin = None
        gate = self._gesture_source_activation
        ticket = gate.invalidate_restore() if allow_activation else None
        def native_activate(origin, **options):
            self.diagnostic.emit({"type": "gesture_source_activation",
                                  "reason": "guarded_selection" if options.get("expected_source") else "system_shortcut_unavailable",
                                  "application": origin[0], "pid": origin[1]})
            return self._gesture_source_activation.activate(origin, **options)
        previous_source = ""
        borrowed_source = BUNDLE_ID + '.dictation'
        def remember_borrow(source):
            nonlocal previous_source
            if source is not None and not gate.owns_restore(ticket):
                raise RuntimeError("输入目标已变化")
            previous_source = source
        def remember_selected(source):
            nonlocal borrowed_source
            if not gate.owns_restore(ticket):
                raise RuntimeError("输入目标已变化")
            borrowed_source = source
        def select_source(pid, **options):
            nonlocal previous_source, borrowed_origin
            borrowed_origin = self._foreground_identity()
            if not borrowed_origin or borrowed_origin[1] != pid:
                raise RuntimeError("输入目标已变化")
            if require_editable:
                # Record the loan before selection, including switches whose
                # receipt times out. Never depend on AX exposing an editor.
                options["on_borrow"] = remember_borrow
                options["on_selected"] = remember_selected
            if self._source_return.enabled or require_editable:
                options["remember_source"] = True
            reported = activate_voice_input_source(pid, native_activate=native_activate, **options)
            if reported or not require_editable:
                previous_source = reported
        def refresh_context(origin, *, state, timeout):
            prepared = self._bridge.prepare_focus(origin, foreground=self._foreground_identity,
                                                  timeout=timeout, known_state=state)
            self.diagnostic.emit(prepared.diagnostics)
            return prepared
        proof = probe_input_focus(self._bridge, self._foreground_identity,
                                  select_source if allow_activation else None, native_fallback=native_fallback,
                                  require_selection=not require_editable,
                                  refresh_context=refresh_context if require_editable and allow_activation else None)
        restored = None
        if proof and proof.status == "text":
            self._source_return.remember_probe(proof.target, previous_source)
        elif (require_editable and borrowed_origin and previous_source and previous_source != borrowed_source
              and (self._source_return._external(previous_source) or self._source_return._external(borrowed_source))):
            restored = gate.restore_if_unused(borrowed_origin, previous_source, ticket,
                                              expected_source=borrowed_source)
        if require_editable:
            self.diagnostic.emit({"type": "input_method_focus_probe", "success": bool(proof and proof.status == "text"),
                                  "status": proof.status, "reason": proof.reason,
                                  "application": proof.target[3] if proof.target else borrowed_origin[0] if borrowed_origin else "",
                                  "borrowed": self._source_return._external(previous_source),
                                  "restore_attempted": restored is not None, "restored": bool(restored)})
        return proof

    def empty_undo_after_return(self):
        return self.enabled and self._source_return.enabled and self._source_return.saved is None and not self.canUndo

    def empty_redo_after_return(self):
        saved = self._source_return.saved
        view = saved["view"] if saved else {}
        retained = (self._redo_enabled and view.get("can_redo", False)) or (
            self._history_action_mode in {"retry", "system_retry"} and view.get("can_retry_edit", False)
            and view.get("retry_source_utterance_id", view.get("utterance_id")) in (saved or {}).get("edit_replays", {}))
        return self.enabled and self._source_return.enabled and not retained and not self.canHistoryForward

    def set_auto_return_input_source(self, enabled):
        self._source_return.configure(enabled)

    def resume_for_gesture(self):
        return self.resume_gesture_failure() is None

    def resume_gesture_failure(self):
        return self._source_return.resume_gesture_failure()

    def finish_resumed_gesture(self):
        self._source_return.gesture_finished()

    def same_input_focus(self, proof):
        from ...voice.ime.focus_probe import same_input_focus
        return bool(proof and not self._closed and (proof.native_target is not None or (self.enabled and not self.stroke_mode))
                    and same_input_focus(self._bridge, self._foreground_identity, proof))

    def pin_start_focus(self, target, created):
        self._pending_gesture_focus = (target, created) if target is not None else None

    def gesture_target_is_current(self, target):
        """Cheap identity guard after a worker has verified the live selection."""
        return bool(target and len(target) in {5, 6} and not self._closed
                    and self.enabled and self.ready and not self.stroke_mode
                    and tuple(target[:4]) == (self._epoch, self._client_id, self._utterance_id,
                                             str(self._view.get("application", "")))
                    and self._foreground_identity() == (target[3], target[4]))

    def same_gesture_target(self, target):
        if target and len(target) == 6:
            from ...voice.ime.focus_probe import InputFocus
            if (target[2] or self._utterance_id) and tuple(target[:4]) != (
                    self._epoch, self._client_id, self._utterance_id, str(self._view.get("application", ""))):
                return False
            return self.same_input_focus(InputFocus("text", target))
        matches = bool(target and self.enabled and self.ready and not self.stroke_mode
                    and tuple(target[:4]) == (self._epoch, self._client_id, self._utterance_id,
                                             str(self._view.get("application", "")))
                    and self._foreground_identity() == (target[3], target[4]))
        if not matches or target[2]:
            return matches
        # WeChat can reuse the same client after focus leaves its editor.
        # Before a sentence exists, recheck selection instead of cached ready.
        return bool(self._bridge and self._bridge.gesture_target() == tuple(target[:4])
                    and self._foreground_identity() == (target[3], target[4]))

    def set_gesture_hints(self, bindings):
        """Publish display metadata without touching shortcuts or voice state."""
        snapshot = {action: list(names) for action, names in bindings.items()}
        if snapshot == self._gesture_hints:
            return
        self._gesture_hints = snapshot
        self._publish_gesture_hints()

    @property
    def automatic_polish(self):
        return self.configured_automatic_polish and not self._guided_manual

    @automatic_polish.setter
    def automatic_polish(self, value):
        self.configured_automatic_polish = bool(value)

    def set_guided_manual(self, enabled):
        if self._guided_manual != enabled:
            self._guided_manual = enabled
            if self.configured_automatic_polish:
                self.configure()

    def set_automatic_polish(self, value):
        self.automatic_polish = value
        self.configure()

    def _publish_gesture_hints(self):
        if self._bridge is not None and not self._closed:
            self._bridge.send({"type": "configure_hud", "gesture_hints": self._gesture_hints,
                               "scale_percent": self._hud_scale_percent})

    def set_hud_scale(self, percent: int):
        percent = max(80, min(140, int(percent)))
        if percent != self._hud_scale_percent:
            self._hud_scale_percent = percent
            self._publish_gesture_hints()

    def configure(self, *, multi_undo_enabled=None, redo_enabled=None, history_action_mode=None):
        if history_action_mode is None and redo_enabled is not None:
            history_action_mode = "next" if redo_enabled else "undo"
        if history_action_mode is not None:
            if history_action_mode not in {"undo", "next", "retry", "system_retry"}:
                raise ValueError("未知历史操作模式")
            self._history_action_mode = history_action_mode
            self._redo_enabled = history_action_mode == "next"
            if not self._redo_enabled:
                self._view.update(can_redo=False, redo_history_depth=0)
                if self._source_return.saved:
                    self._source_return.saved["view"].update(can_redo=False, redo_history_depth=0)
        if self._bridge is not None:
            self._bridge.send({"type": "configure",
                               "cancel_shortcut": "Esc", "multi_undo_enabled": True,
                               "redo_enabled": self._redo_enabled,
                               "history_action_mode": "retry" if self._history_action_mode == "system_retry" else self._history_action_mode,
                               "automatic_polish": self.automatic_polish})
        self.changed.emit()

    def _send(self, operation, **fields):
        if not self._bridge or not self._epoch or not self._client_id:
            return False
        self._seq += 1
        return self._bridge.send({"type": operation, "client_id": self._client_id,
                                  "utterance_id": self._utterance_id, "seq": self._seq, **fields})

    def show_notice(self, text):
        """Presentation-only IME feedback, without altering any input transaction."""
        if self._closed or not self._bridge or not self._epoch or not str(text).strip():
            return False
        import os
        origin = self._foreground_identity()
        return self._bridge.send({'type': 'input_notice', 'text': str(text)[:512],
            'foreground_pid': origin[1] if origin else os.getpid(),
            'client_id': self._client_id, 'utterance_id': self._utterance_id})

    @Slot(object, object)
    def stroke_update(self, code, candidates, selected, prediction=False, visuals=None):
        if self._installing:
            return False
        glyphs = []
        if visuals:
            from ..touchpad.stroke_glyph_images import native_glyph_images
            glyphs = native_glyph_images(visuals)
        if self.stroke_target is not None:
            return self.send_stroke("stroke_update", code=str(code)[:64], candidates=list(candidates)[:6],
                                    selected=int(selected), prediction=bool(prediction), glyphs=glyphs)
        if (not self.ready or not self._bridge or self._begin_origin is not None
                or self._view.get("phase") in {"starting", "listening", "finishing", "editing", "polishing"}):
            return False
        return self._bridge.send({"type": "stroke_update", "client_id": self._client_id,
                                  "code": str(code)[:64], "candidates": list(candidates)[:6],
                                  "selected": int(selected), "glyphs": glyphs})

    def stroke_selection(self, state, select_distance):
        """Live hold-to-select feedback for the native 3×3 palette (display only)."""
        display = state.get('display') or {}
        return self.send_stroke("stroke_selection", phase=str(state.get('phase') or 'idle'),
                                progress=float(state.get('progress') or 0), direction=state.get('direction') or '',
                                origin=list(display.get('origin') or []), points=list(display.get('points') or [])[:201],
                                select_distance=float(select_distance), clear_armed=bool(state.get('clear_armed')),
                                clear_distance=float(state.get('clear_distance') or 30.),
                                clear_progress=float(state.get('clear_progress') or 0.),
                                correction_armed=bool(state.get('correction_armed')),
                                correction_progress=float(state.get('correction_progress') or 0.),
                                punctuation_pull=state.get('punctuation_pull') or {})

    def stroke_backspace(self, origin, *, to_start=False):
        """Request deletion only with fresh proof of this stroke target."""
        from ...voice.ime.focus_probe import valid_selection
        target = self.stroke_target
        if (self._installing or not self.stroke_mode or not target or not self._bridge
                or self._stroke_request or not origin or self._foreground_identity() != origin):
            if self._windows:
                self._diagnose("stroke_delete", reason="no_active_target")
            return False
        if self._windows:
            # The native service rechecks the pinned context and its writable
            # selection at execution time. Avoid a separate synchronous ping.
            sent = self.send_stroke("stroke_delete", to_start=to_start, request_id=uuid.uuid4().hex)
            self._diagnose("stroke_delete", reason="sent" if sent else "send_failed")
            return sent

        def selection():
            state = self._bridge.focus_state(timeout=.2)
            if (not state or not state.get('ready') or not valid_selection(state.get('selection'))
                    or target != self.stroke_target or target[:2] != (state.get('epoch'), state.get('client_id'))
                    or state.get('application') != origin[0] or self._foreground_identity() != origin):
                return None
            return tuple(state['selection'])

        before = selection()
        if before is None:
            return False
        if to_start:
            end = sum(before)
            if end == 0:
                return True
            expected = (0, end)
            if before != expected:
                from ...platforms.macos.wechat_native_keys import send_stroke_select_to_start
                send_stroke_select_to_start(*origin)
                deadline = time.monotonic() + .5
                while True:
                    observed = selection()
                    if observed == expected:
                        break
                    if observed is None or observed != before or time.monotonic() >= deadline:
                        raise RuntimeError('未能确认前文选区，未执行删除')
                    # Posting a key is not delivery; wait for this client's exact range.
                    time.sleep(.02)
        from ...platforms.macos.wechat_native_keys import send_stroke_backspace
        send_stroke_backspace(*origin)
        return True

    def stroke_clear(self):
        if not self._windows:
            if self.stroke_target is not None:
                self.send_stroke("stroke_clear")
            elif self._bridge and self._client_id:
                self._bridge.send({"type": "stroke_clear", "client_id": self._client_id})
        self._stroke_request = None
        self._stroke_timer.stop()

    def stroke_commit(self, char, *, prefix=""):
        if (self._installing or (self.stroke_target is None and not self.ready) or not self._bridge or self._stroke_request or self._begin_origin is not None
                or self._view.get("phase") in {"starting", "listening", "finishing", "editing", "polishing"}):
            return False
        request = uuid.uuid4().hex
        client = self.stroke_target[1] if self.stroke_target else self._client_id
        completion = {"word_prefix": prefix} if prefix else {}
        sent = (self.send_stroke("stroke_commit", request_id=request, text=str(char), **completion) if self.stroke_target else
                self._bridge.send({"type": "stroke_commit", "client_id": client,
                                   "request_id": request, "text": str(char)}))
        if sent:
            self._stroke_request = (request, str(char), client)
            self._stroke_timer.start(5000)
        if self._windows:
            self._diagnose("stroke_commit", reason="sent" if sent else "send_failed")
        return sent

    def send_stroke(self, kind, **fields):
        target = self.stroke_target
        if self._installing or not target or target[0] != self._epoch or not self._bridge:
            return False
        return self._bridge.send({"type": kind, "client_id": target[1], "stroke_session": target[2], **fields})

    def finish_for_stroke(self):
        """Used only when a voice sentence is already in progress."""
        if self._startup_buffering:
            if not (self._pending_update and self._pending_update[0]):
                self.reset()
                self.interrupted.emit()
            else:
                self._finish_as_dictation = True
                self._pending_finish = True
            return
        self._send("finish_dictation")

    def _stroke_timed_out(self):
        if self._stroke_request is not None:
            if self._windows:
                self._diagnose("stroke_commit", reason="no_reply")
            _, char, _ = self._stroke_request
            self._stroke_request = None
            self.strokeCommitted.emit(char, False, "输入法未确认本次输入，请检查目标文本框")

    def _diagnose(self, kind, *, characters=None, error=None, reason=None):
        """Publish an explicit metadata allowlist, never editor or ASR text."""
        from ...voice.ime.edit_diagnostics import body_read_metadata, edit_readback_metadata, edit_request_metadata, snapshot_metadata
        readback = self._view.get("readback_diagnostics", {})
        safe_readback = edit_readback_metadata(readback)
        client_read = self._view.get("client_read_diagnostics", {})
        safe_client_read = {}
        if isinstance(client_read, dict):
            if client_read.get("query") in {"snapshot", "probe", "range"}:
                safe_client_read["query"] = client_read["query"]
            for key in ("document_length", "returned_characters", "context_returned_characters", "context_queries", "context_characters"):
                if type(client_read.get(key)) is int:
                    safe_client_read[key] = client_read[key]
            for key in ("document_access", "text_queried", "marked_text_queried", "composition_geometry_only"):
                if type(client_read.get(key)) is bool:
                    safe_client_read[key] = client_read[key]
            for key in ("selection", "reported_selection", "marked_range", "actual_range", "requested_range", "context_requested_range", "context_actual_range", "context_readable_range"):
                value = client_read.get(key)
                if isinstance(value, list) and len(value) == 2 and all(type(item) is int for item in value):
                    safe_client_read[key] = value
            # [DEBUG-netmail-range] Exact native integers, never normalized or
            # converted through floating point; retain only diagnostic metadata.
            if client_read.get("selection_trace") == "DEBUG-netmail-range":
                safe_client_read["selection_trace"] = client_read["selection_trace"]
                value = client_read.get("raw_selection")
                if isinstance(value, list) and len(value) == 2 and all(type(item) is int for item in value):
                    safe_client_read["raw_selection"] = value
                if type(client_read.get("ns_not_found")) is int:
                    safe_client_read["ns_not_found"] = client_read["ns_not_found"]
                for key in ("raw_location_not_found", "raw_length_not_found", "raw_location_negative",
                            "raw_length_negative", "raw_sum_overflow", "raw_range_valid"):
                    if type(client_read.get(key)) is bool:
                        safe_client_read[key] = client_read[key]
        safe_client_read.update(snapshot_metadata(client_read))
        safe_client_read.update(body_read_metadata(client_read))
        handoff = self._view.get("handoff_diagnostics", {})
        safe_handoff = {}
        if isinstance(handoff, dict):
            if handoff.get("action") in {"waiting", "commit_previous", "reset_stale", "ready", "failed", "cancelled"}:
                safe_handoff["action"] = handoff["action"]
            if handoff.get("write_action") in {"", "commit_previous", "reset_stale"}:
                safe_handoff["write_action"] = handoff["write_action"]
            for key in ("writes", "marked_characters"):
                if type(handoff.get(key)) is int:
                    safe_handoff[key] = handoff[key]
            for key in ("document_access", "text_queried"):
                if type(handoff.get(key)) is bool:
                    safe_handoff[key] = handoff[key]
            for key in ("selection", "marked_range"):
                value = handoff.get(key)
                if isinstance(value, list) and len(value) == 2 and all(type(item) is int for item in value):
                    safe_handoff[key] = value
        event = {
            "type": kind,
            "phase": str(self._view.get("phase", "idle")),
            "ready": self.ready,
            "application": str(self._view.get("application", "")),
            "client_id": self._client_id,
            "utterance_id": self._utterance_id,
            "revision": self._view.get("revision", 0),
            "characters": len(str(self._view.get("raw", ""))) if characters is None else characters,
            "error": self.error if error is None else str(error),
            "reason": str(self._view.get("reason", "")) if reason is None else str(reason),
            "lifecycle_event": str(self._view.get("lifecycle_event", "")),
            "has_composition": bool(self._view.get("has_composition", False)),
            "awaiting_readback": bool(self._view.get("awaiting_readback", False)),
            "readback_stage": str(self._view.get("readback_stage", "")),
            "readback_diagnostics": safe_readback,
            "client_read_diagnostics": safe_client_read,
            "handoff_state": str(self._view.get("handoff_state", "")) if self._view.get("handoff_state", "") in {"pending", "ready", "failed"} else "",
            "handoff_diagnostics": safe_handoff,
        }
        edit = edit_request_metadata(self._view.get("edit_diagnostics"))
        if edit:
            event["edit_diagnostics"] = edit
        for key in ("edit_trace_version", "native_pid"):
            if type(self._view.get(key)) is int:
                event[key] = self._view[key]
        build = self._view.get("native_build")
        if isinstance(build, str) and 0 < len(build) <= 40 and all(c in "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ._-" for c in build):
            event["native_build"] = build
        if kind == "state":
            if event == self._last_state_diagnostic:
                return
            self._last_state_diagnostic = event.copy()
        self.diagnostic.emit(event)

    def _foreground_identity(self):
        if self._windows:
            from ...voice.ime.windows_bridge import foreground_identity
            return foreground_identity()
        if sys.platform != "darwin":
            return None
        try:
            from ...platforms.macos.mac_workspace import frontmost_application
            app = frontmost_application()
            if app and int(app.processIdentifier()) > 0:
                # A terminal-launched Qt host has no bundle ID. Its PID is
                # still a real foreground identity, shared by voice/strokes.
                return (str(app.bundleIdentifier() or ""), int(app.processIdentifier()))
        except Exception:
            pass
        return None

    def _startup_context(self):
        return (self._epoch, self._client_id, self._utterance_id, self._begin_origin,
                self._source_activation, self._source_pending, self._reply_stage, self._closed)

    def _startup_focus_matches(self, *, allow_source=True):
        """Return None if callbacks advanced/replaced startup during the read."""
        context = self._startup_context()
        origin = self._begin_origin
        foreground = self._foreground_identity()
        if context != self._startup_context():
            return None
        if foreground == origin:
            return True
        source = self._source_activation
        matches = bool(allow_source and self._source_pending and source is not None
                       and getattr(source, "owns_foreground", lambda: False)())
        if context != self._startup_context():
            return None
        if not matches:
            self.diagnostic.emit({"type": "startup_focus_changed",
                                  "expected_application": origin[0] if origin else "",
                                  "expected_pid": origin[1] if origin else 0,
                                  "actual_application": foreground[0] if foreground else "",
                                  "actual_pid": foreground[1] if foreground else 0,
                                  "utterance_id": self._utterance_id})
        return matches if context == self._startup_context() else None

    def _recover_selected_source(self):
        if self._windows or self._focus_recovery_attempted or self._source_activation is None:
            return
        self._focus_recovery_attempted = True
        self._source_activation.cancel()
        source = self._source_switch_factory(self)
        self._source_activation = source
        self._source_pending = True
        source.event.connect(lambda message: self._source_event(source, message))
        self._diagnose("auto_input_source", reason="refreshing_input_context")
        source.recover(self._begin_origin)

    def _refresh_activation(self):
        if self._closed or self._begin_origin is None:
            self._activation_timer.stop()
            return
        focus_matches = self._startup_focus_matches()
        if focus_matches is None:
            return
        if not focus_matches:
            self._transport_failed("已切换应用，本句已取消")
            return
        if time.monotonic() >= self._startup_deadline:
            self._reply_timed_out()
            return
        if self._source_pending:
            return
        if not self._bridge or not self._epoch:
            return
        if self._reply_stage == "begin":
            # Recover a delayed/lost BEGIN acknowledgment without replaying the
            # command or resetting the native input source.
            self._bridge.send({"type": "ping"})
            return
        if self._reply_stage != "ready":
            return
        # Observe readiness only. Never switch to ABC and back: that creates
        # another lifecycle transition which can outlive this Tap request.
        if self._startup_focus_target is not None:
            self._request_start_focus()
        else:
            self._bridge.send({"type": "ping"})

    def _request_start_focus(self):
        # Metadata probes never read text. Correlate this response so delayed
        # readiness notifications cannot authorize a different startup.
        self._startup_focus_request = "start:" + self._utterance_id
        self._bridge.send({"type": "ping", "request_id": self._startup_focus_request,
                           "capture_context": False})

    def _source_event(self, source, message):
        if self._closed or source is not self._source_activation or self._begin_origin is None:
            return
        focus_matches = self._startup_focus_matches(allow_source=False)
        if focus_matches is None:
            return
        if not focus_matches:
            self._transport_failed("已切换应用，本句已取消")
            return
        kind = message.get("event")
        self._diagnose("auto_input_source", reason=str(kind), error=str(message.get("error", "")))
        if kind == "error":
            self._transport_failed(str(message.get("error") or "自动切换输入法失败"))
        elif kind == "selected":
            self._source_return.selected(message)
            self._source_pending = False
            self._focus_recovery_attempted |= message.get("focus_restored") is True
            # Selection, focus recovery and native readiness share the original
            # deadline. Finishing a stage must not restart the waiting budget.
            switched = message.get("already_selected") is not True
            self._diagnose("source_selection", reason="switched" if switched else "already_selected")
            self.diagnostic.emit({"type": "input_source_result",
                                  "focus_restored": message.get("focus_restored", False),
                                  "elapsed_ms": message.get("elapsed_ms")})
            # Request a fresh native state; never begin against the cached
            # ready flag from before the system-source check.
            self._wait_for_reply("ready")
            self._bridge.send({"type": "ping"})
            self.changed.emit()

    def _clear_startup(self):
        source, self._source_activation = self._source_activation, None
        self._source_pending = False
        self._focus_recovery_attempted = False
        self._startup_probe = None
        if source is not None:
            source.cancel()
        self._activation_timer.stop()
        self._startup_deadline = 0.0
        self._startup_clients.clear()
        self._startup_focus_target = None
        self._startup_focus_request = ""
        self._begin_origin = None
        self._input_preparation = None
        self._startup_buffering = False
        self._pending_update = None
        self._pending_finish = False
        self._finish_as_dictation = False

    def _start_input_activation(self, origin, *, auto_select, buffering):
        """Shared source selection/readiness transaction for voice and strokes."""
        self._begin_origin = origin
        self._startup_buffering = buffering
        self._startup_deadline = time.monotonic() + (2.3 if self._windows else INPUT_ACTIVATION_TIMEOUT_MS / 1000)
        self._activation_timer.start()
        if auto_select:
            if not self._epoch and not self._windows:
                self._warm_input_method()
            self._source_pending = True
            source = self._source_switch_factory(self)
            self._source_activation = source
            source.event.connect(lambda message: self._source_event(source, message),
                                 Qt.QueuedConnection if self._windows else Qt.AutoConnection)
            self._wait_for_reply("ready")
            self._diagnose("begin", reason="checking_input_source")
            self.changed.emit()
            source.start(origin)

    def prepare_input_method(self, token, origin, ready, failed):
        """Use Tap's activation path without opening an audio/voice sentence."""
        if self._installing:
            failed("输入法正在更新，请稍后重试")
            return
        self._gesture_source_activation.invalidate_restore()
        self._source_return.discard()
        self._stop_reply_wait()
        self._clear_startup()
        if not self._enabled or self._closed or not origin or self._transport_error or not self._bridge:
            failed(self.error or "输入法尚未连接")
            return
        self._input_preparation = (token, ready, failed)
        try:
            self._start_input_activation(origin, auto_select=True, buffering=False)
        except Exception as exc:
            self._transport_failed(str(exc))

    def cancel_input_preparation(self, token):
        if self._input_preparation and self._input_preparation[0] == token:
            self._stop_reply_wait()
            self._clear_startup()

    def _input_client_ready(self, message):
        target = self._startup_focus_target
        if target is not None:
            if (not message.get("ready") or
                    (message.get("epoch"), message.get("client_id"), message.get("application"))
                    != (target[0], target[1], target[3])):
                self._transport_failed("输入目标已变化，本句已取消")
                return False
        if not message.get("ready"):
            if self._reply_stage == "ready":
                self._recover_selected_source()
            return False
        return bool(self._begin_origin and message.get("client_id")
                    and message.get("application") == self._begin_origin[0])

    @staticmethod
    def _previous_input_settled(message):
        """A failed edit may leave a healthy client ready for a new sentence."""
        return (message.get("phase") in {"dictated", "edited", "undone", "interrupted"}
                or (message.get("phase") == "error"
                    and message.get("has_composition") is False
                    and message.get("awaiting_readback") is False))

    @property
    def session_routing_mode(self):
        from ...text_processing.model import INPUT_ROUTING_AUTO, INPUT_ROUTING_MANUAL, INPUT_ROUTING_ROUTED_EDIT
        return (INPUT_ROUTING_AUTO if self.session_automatic else
                INPUT_ROUTING_ROUTED_EDIT if self.session_routed_edit else INPUT_ROUTING_MANUAL)

    def _send_begin(self):
        history = self._source_return.begin_history
        focus = self._startup_focus_target
        expected = {"selection_revision": focus[5][0]} if self._windows and focus else {}
        # An editor can keep its previous TSF DLL loaded after an upgrade.
        # Negotiate with this focused client's state for each new transaction.
        self.session_basic_dictation = self._windows and (
            (self.session_automatic and self._view.get("automatic_routing_version") != 3)
            or (self.session_routed_edit and self._view.get("routed_edit_version") != 1))
        return self._send("begin", automatic_mode=self.session_automatic and not self.session_basic_dictation,
                          routed_edit_mode=self.session_routed_edit and not self.session_basic_dictation,
                          **({"system_undo_trial": True, "host_posts_undo": True} if self._history_action_mode == "system_retry"
                             and not self._source_return.enabled else {}),
                          **expected,
                          **({"undo_history_token": history["token"]} if history else {}))

    def begin(self, target=None, *, auto_select=False):
        if self._installing or self.stroke_mode or self._input_preparation:
            return False
        if not self._enabled or self._closed:
            return False
        guide = getattr(self.parent(), "firstUseVoiceGuide", None)
        if guide and guide.awaiting_polish_here():
            return False
        self._gesture_source_activation.invalidate_restore()
        self.actionRequested.emit("begin")
        self._clear_action_pending()
        self._stop_reply_wait()
        self._clear_startup()
        # BEGIN is a new attempt even when activation fails before audio starts.
        # Clear the previous settlement identity before emitting any callbacks.
        self.settled_session_id = 0
        self._session_id = 0
        origin = self._foreground_identity()
        self.session_automatic = bool(self.automatic_mode and not self._guided_manual)
        self.session_routed_edit = bool(self.routed_edit_mode and not self.session_automatic)
        self.session_basic_dictation = False
        pending_focus, self._pending_gesture_focus = self._pending_gesture_focus, None
        if pending_focus is not None:
            focus, created = pending_focus
            if time.monotonic() - created > 1.0 or origin != (focus[3], focus[4]):
                self._transport_failed("输入目标已变化或手势已超时，请重新开始")
                return False
            self._startup_focus_target = focus
        if not self._windows:
            self._source_return.begin(origin, self._startup_focus_target)
        auto_select = auto_select or self._windows or self._source_return.enabled
        self._sentence_origin = origin
        needs_activation = auto_select or not self.ready or bool(origin and self._view.get("application") != origin[0])
        if needs_activation and (origin is None or self._transport_error or self._bridge is None):
            self._source_return.discard()
            reason = "暂时无法确认输入目标，请重新点入文本框" if origin is None else self._transport_error or self.connectionStatus
            self._utterance_id = ""
            self._view = {**self._view, "phase": "error", "error": reason}
            self._diagnose("begin", reason="input_method_not_ready")
            self.changed.emit()
            self.interrupted.emit()
            self.settled.emit("error", "")
            return False
        self._utterance_id = uuid.uuid4().hex
        self.settled_session_id = 0
        self._session_id = 0
        self._seq = 0
        self._final_sent = False
        self._first_text_update_sent = False
        self._requested.clear()
        self._settled.clear()
        self._view = {**self._view, "phase": "starting", "error": "", "reason": "", "raw": "", "edit_requested": False}
        if origin is not None:
            # Fence startup through BEGIN acknowledgment, including a cached
            # ready state. No text goes to a client before this handshake.
            self._start_input_activation(origin, auto_select=auto_select and self._startup_focus_target is None,
                                         buffering=True)
        if self._startup_focus_target is not None:
            # The gesture already selected the source and proved its client.
            # Re-running the legacy focus-window helper could dismiss a popup
            # or select a new source after the user changed it. Only ping/BEGIN.
            self._wait_for_reply("ready")
            self._request_start_focus()
            self.changed.emit()
            return True
        if auto_select:
            return True
        if needs_activation:
            # Source activation/IPC can trail the first tap. Keep this same
            # audio sentence within the startup budget; never switch the input source or app.
            self._begin_origin = origin
            self._startup_buffering = True
            self._wait_for_reply("ready")
            self._bridge.send({"type": "ping"})
            self._diagnose("begin", reason="waiting_for_input_method")
            self.changed.emit()
            return True
        self.changed.emit()
        self._startup_clients.add(self._client_id)
        sent = self._send_begin()
        if not sent:
            self._transport_failed("输入法连接已断开")
            self._diagnose("begin", reason="send_failed")
        else:
            self._diagnose("begin", reason="requested")
            self._wait_for_reply("begin")
        return sent

    def _wait_for_reply(self, stage):
        self._reply_stage = stage
        remaining = (max(1, int((self._startup_deadline - time.monotonic()) * 1000))
                     if self._begin_origin is not None else
                     INPUT_ACTIVATION_TIMEOUT_MS if stage in {"ready", "begin"} else 3000)
        self._reply_timer.start(remaining)

    def _stop_reply_wait(self):
        self._reply_timer.stop()
        self._reply_stage = ""

    def _transport_failed(self, reason):
        if self._input_preparation:
            failed = self._input_preparation[2]
            self._stop_reply_wait()
            self._clear_startup()
            failed(reason)
            return
        startup_failed = self._startup_buffering
        if startup_failed:
            self._send("reset")
        self._stop_reply_wait()
        self._clear_startup()
        self._view = {**self._view, "phase": "error", "error": reason}
        self._final_sent = True
        self._diagnose("interrupted", reason="input_method_reply_failed")
        self.settled_session_id = self._session_id
        self._utterance_id = ""
        self._session_id = 0
        self._requested.clear()
        self.changed.emit()
        self.interrupted.emit()
        self.settled.emit("error", "")
        if startup_failed:
            self._source_return.finish()

    def _reply_timed_out(self):
        stage = self._reply_stage
        if not stage or self._closed:
            return
        if self._input_preparation:
            self._transport_failed("未能连接目标文本框，请用 Win+空格选中 Mythlink 后重试" if self._windows else
                                   "输入法未确认当前文本框，请重新点入文本框")
            return
        # Retire this exact transaction; never retry its text write.
        self._send("reset")
        self._utterance_id = ""
        self._transport_failed("输入法未连接到当前文本框，请重新点入文本框" if stage == "ready" else
                               "输入法未确认开始听写，请重新点入文本框" if stage == "begin"
                               else "输入法未确认定稿，已停止本句后续处理")

    def bind_session(self, session_id):
        """Bind at audio START, before an older worker can deliver a late result."""
        if self.active and self._utterance_id:
            self._session_id = int(session_id)
            self._remember_session()

    def _confirm_edit_intent(self, source=None):
        utterance = source or self._utterance_id
        if not utterance:
            return
        session_id = (self._session_id if utterance == self._utterance_id
                      else self._utterance_sessions.get(utterance, 0))
        recorded_session = self._edit_intents.setdefault(utterance, 0)
        if session_id and recorded_session != session_id:
            self._edit_intents[utterance] = session_id
            self.editIntentConfirmed.emit(session_id)
        while len(self._edit_intents) > 256:
            self._edit_intents.pop(next(iter(self._edit_intents)))

    def _remember_session(self):
        if self._utterance_id and self._session_id:
            self._utterance_sessions[self._utterance_id] = self._session_id
            if self._utterance_id in self._edit_intents:
                self._confirm_edit_intent()

    def update(self, text, final, session_id, error="", *, automatic_task=""):
        if (self._closed or not self.active or self._final_sent or
                self._view.get("phase") not in {"starting", "listening", "finishing"}):
            return False
        if self._session_id and session_id and self._session_id != session_id:
            return False
        self._session_id = session_id or self._session_id
        self._remember_session()
        if self._startup_buffering:
            # Coalesce partials; a buffered final/error always wins.
            if self._pending_update and (self._pending_update[1] or self._pending_update[3]):
                return False
            self._pending_update = (str(text), bool(final), self._session_id, str(error), str(automatic_task))
            return True
        fields = dict(text=str(text), final=bool(final), error=str(error))
        if automatic_task and self.session_automatic and final:
            fields["automatic_task"] = automatic_task
        accepted = self._send("update", **fields)
        if not accepted:
            self._transport_failed("输入法连接已断开，已停止本句")
            return False
        if accepted and (final or error or (text and not self._first_text_update_sent)):
            self._diagnose("update", characters=len(str(text)), error=error,
                           reason="error" if error else "final" if final else "first_partial")
        if accepted and text:
            self._first_text_update_sent = True
        if accepted and (final or error):
            self._final_sent = True
            self._wait_for_reply("final")
        return accepted

    def automatic_progress(self, stage, tasks=()):
        if (self.session_automatic and self.active and not self._startup_buffering
                and self._view.get("phase") in {"listening", "finishing", "editing"}):
            if self._windows:
                # The TSF pipe exchanges scalar fields. The host owns these labels.
                self._view["automatic_tasks"] = list(tasks)
            return self._send("automatic_progress", stage=str(stage), tasks=list(tasks))
        return False

    def finish(self):
        if self._startup_buffering:
            self._pending_finish = True
            return
        if self.active and self._view.get("phase") in {"starting", "listening"}:
            self._send("finish_dictation" if self._finish_as_dictation else "finish")
            self._finish_as_dictation = False

    @Slot()
    def convert(self):
        guide = getattr(self.parent(), "firstUseVoiceGuide", None)
        if guide and guide.key and not guide.allows_conversion():
            return
        if self.session_automatic:
            self.finish()
            return
        if self.stroke_mode:
            return
        if self.canRequestConversion:
            self._mark_action_pending("convert")
            self._send("convert")

    def direct_system_undo_tag(self):
        if (self.ready and self._utterance_id and self._view.get("phase") in {"dictated", "edited", "undone"}
                and self._view.get("can_system_undo") and self._view.get("system_undo_trial")):
            return self._view.get("host_undo_tag", 0)
        return 0

    def system_undo_foreground(self):
        # NSWorkspace has no per-call timeout. A late read can only release the
        # slot; it never posts a key or supplies the result of a later swipe.
        deadline = time.monotonic() + self._UNDO_FOREGROUND_TIMEOUT
        if not self._undo_foreground_lock.acquire(blocking=False):
            return None, "foreground_check_busy"
        done = threading.Event()
        front = None

        def read():
            nonlocal front
            try:
                front = self._foreground_identity()
            finally:
                self._undo_foreground_lock.release()
                done.set()

        worker = threading.Thread(target=read, name="UndoForeground", daemon=True)
        try:
            worker.start()
        except RuntimeError:
            self._undo_foreground_lock.release()
            return None, "foreground_unavailable"
        if not done.wait(max(0, deadline - time.monotonic())) or time.monotonic() >= deadline:
            return None, "foreground_check_timeout"
        return front, "" if front else "foreground_unavailable"

    def post_system_undo(self, target, tag, *, record_id=""):
        from ...platforms.macos.wechat_native_keys import post_system_undo
        error = ""
        started = time.monotonic()
        try:
            post_system_undo(target[4], tag)
        except Exception as exc:
            error = str(exc)
            self._permissions.report_error(exc)
        posted_ms = round((time.monotonic() - started) * 1000, 2)
        # Only feedback belongs to the old sentence; delivery has already finished.
        self.diagnostic.emit({"type": "system_undo_posted", "application": target[3], "record_id": record_id,
                              "elapsed_ms": posted_ms, "error": error})
        if tuple(target[:3]) == (self._epoch, self._client_id, self._utterance_id):
            self._send("system_undo_posted", event_tag=tag, error=error)
            self.actionRequested.emit("cancel")
        return not error

    @Slot()
    def cancel(self):
        tag = self.direct_system_undo_tag()
        if tag:
            origin = self._sentence_origin
            front, reason = self.system_undo_foreground()
            if origin and front == origin:
                self.post_system_undo((self._epoch, self._client_id, self._utterance_id, *origin), tag)
            else:
                self._diagnose("system_undo_skipped", reason=reason or "foreground_changed")
            return
        self.actionRequested.emit("cancel")
        if self._startup_buffering:
            session_id = self._session_id
            self.reset(return_source=True)
            self.settled_session_id = session_id
            self._view = {**self._view, "phase": "undone", "error": ""}
            self.changed.emit()
            self.interrupted.emit()
            self.settled.emit("undone", "")
            return
        if self.canUndo:
            self._mark_action_pending("cancel")
            self._send("cancel")

    def _mark_action_pending(self, action):
        self.actionRequested.emit(action)
        self._action_pending = (self._utterance_id, self._view.get("revision", 0), self._view.get("phase"))
        self._action_timer.start(4000)
        self.changed.emit()

    @Slot()
    def redo(self):
        if self.canRedo:
            self._mark_action_pending("redo")
            self._send("redo")

    @Slot()
    def retry_edit(self):
        if self.canRetryEdit:
            self._mark_action_pending("retry_edit")
            self._send("retry_edit")

    def _clear_action_pending(self):
        self._action_timer.stop()
        if self._action_pending is not None:
            self._action_pending = None
            self.changed.emit()

    @Property(bool, notify=changed)
    def canPolish(self):
        return bool(not self.automatic_polish and not self.session_automatic and self.ready and self._utterance_id and self._view.get("phase") == "dictated"
                    and (not self._windows or self._view.get("can_polish", False))
                    and (self._view.get("raw") or self._view.get("can_polish_previous")) and not self._view.get("polished")
                    and not self._view.get("awaiting_readback") and not self._action_pending)

    @Slot(result=bool)
    def polish(self, *, restore_raw_on_undo=True):
        if self.canPolish and (restore_raw_on_undo or self._view.get("raw")):
            self._mark_action_pending("polish")
            self._send("polish", restore_raw_on_undo=bool(restore_raw_on_undo))
            return True
        return False

    def accept_dictation_preview(self, token, revision):
        if not self.automatic_polish or self._view.get("phase") != "dictated" or self._view.get("revision") != revision:
            return False
        self._mark_action_pending("accept_dictation_preview")
        if self._send("accept_dictation_preview", token=token, revision=revision):
            return True
        self._clear_action_pending()
        return False

    def apply_polish(self, key, text, error):
        current = (self._epoch, self._client_id, self._utterance_id, self._view.get("revision", 0))
        if tuple(key) == current and self._view.get("phase") == "polishing":
            self._send("polish_result", revision=current[-1], text=str(text), error=str(error))

    def accepts_edit_result(self, key):
        current = (self._epoch, self._client_id, self._utterance_id, self._view.get("revision", 0))
        return tuple(key) == current and self._view.get("phase") == "editing"

    def apply_edit(self, key, text, error):
        if self.accepts_edit_result(key):
            self._send("edit_result", revision=key[-1], text=str(text), error=str(error))

    @Slot(object)
    def _accept(self, message):
        if self._closed or not isinstance(message, dict):
            return
        if not self._windows and self._source_return.handle(message):
            return
        kind = message.get("type")
        if kind in {"dictation_preview_requested", "dictation_preview_state"}:
            if message.get("epoch") == self._epoch:
                self.dictationPreviewEvent.emit(message)
            return
        if kind in {"keyboard_polish_request", "keyboard_polish_cancel"}:
            if (self._epoch and self._client_id and message.get("epoch") == self._epoch
                    and message.get("client_id") == self._client_id):
                self.keyboardPolishEvent.emit(message)
            return
        if kind == 'clipboard_offer_state':
            if message.get('epoch') == self._epoch:
                self.clipboardEvent.emit(dict(message))
            return
        if str(kind).startswith('stroke_correction_'):
            if message.get('epoch') == self._epoch:
                self.strokeEvent.emit(dict(message))
            return
        if kind in {"state", "stroke_ready", "stroke_delete_result", "stroke_cleared", "stroke_ink_cleared", "disconnected", "connected"}:
            if kind == "connected" or message.get("epoch") == self._epoch:
                self.strokeEvent.emit(dict(message))
        if kind == "stroke_delete_result":
            target = (message.get("epoch"), message.get("client_id"), message.get("stroke_session"))
            if self._windows and target == self.stroke_target:
                reason = "unconfirmed" if message.get("sent") else "rejected"
                if message.get("success"):
                    reason = "changed" if message.get("changed") else "no_change"
                self._diagnose("stroke_delete", reason=reason, error=str(message.get("error") or ""))
            return
        if kind == "stroke_cleared":
            # Token-bound sessions are handled by StrokeSessionController.
            # A delayed clear for the previous token must not end a new one
            # in the same native client. Keep legacy unbound composition clears.
            if (not message.get("stroke_session") and message.get("epoch") == self._epoch
                    and message.get("client_id") == self._client_id):
                self.strokeInvalidated.emit()
            return
        if kind == "stroke_result":
            pending = self._stroke_request
            if (pending and message.get("epoch") == self._epoch
                    and message.get("client_id") == pending[2]
                    and message.get("request_id") == pending[0]):
                self._stroke_request = None
                self._stroke_timer.stop()
                if self._windows:
                    self._diagnose("stroke_commit", reason="accepted" if message.get("success") else "rejected",
                                   error=str(message.get("error") or ""))
                context = message.get("context")
                self.stroke_context = (
                    context[-STROKE_CONTEXT_CHARS:] if isinstance(context, str) and message.get("success") else None
                )
                self.strokeCommitted.emit(pending[1], bool(message.get("success")),
                                          str(message.get("error") or ""))
            return
        if kind == "connected":
            session_id = self._session_id
            if self._stroke_request is not None:
                self._stroke_timed_out()
            self._utterance_sessions.clear()
            self._edit_replays.clear()
            self._edit_request_sources.clear()
            self.settled_session_id = None
            self._compatibility_requests.clear()
            if self._begin_origin is not None:
                self._epoch = str(message.get("epoch", ""))
                self._client_id = ""
                self._startup_clients.clear()
                self._wait_for_reply("ready")
                self._transport_error = ""
                self._publish_gesture_hints()
                self.configure()
                self._diagnose("connected")
                self.changed.emit()
                return
            had_transaction = self._awaiting_settlement()
            self._clear_startup()
            self._stop_reply_wait()
            self._epoch = str(message.get("epoch", ""))
            self._client_id = self._utterance_id = ""
            self._view = {"phase": "idle", "ready": False}
            if had_transaction:
                self._view["error"] = "输入法连接已重新建立，请重新开始本句"
            self._transport_error = ""
            self._last_state_diagnostic = None
            self._publish_gesture_hints()
            self.configure()
            self._diagnose("connected")
            self.changed.emit()
            if had_transaction:
                self.settled_session_id = session_id
                self.interrupted.emit()
                self.settled.emit("error", "")
            return
        if message.get("epoch") != self._epoch:
            return
        request = message.get("request_id")
        if isinstance(request, str) and request.startswith("start:"):
            if (not self._startup_focus_target or self._reply_stage != "ready"
                    or request != self._startup_focus_request):
                return
        if kind == "activation_trace":
            allowed = {"type", "event", "controller", "lease", "client_id", "activated", "preparing",
                       "native_read", "state_read", "phase", "application", "front_application", "sender", "bound_sender",
                       "utterance_id", "revision"}
            self.diagnostic.emit({"lifecycle_event" if key == "event" else key: value
                                  for key, value in message.items()
                                  if key in allowed and isinstance(value, (str, int, bool))})
            return
        if kind == "disconnected":
            session_id = self._session_id
            self.strokeInvalidated.emit()
            if self._stroke_request is not None:
                self._stroke_timer.stop()
                _, char, _ = self._stroke_request
                self._stroke_request = None
                self.strokeCommitted.emit(char, False, "输入法连接已断开")
            if self._begin_origin is not None and (self._startup_buffering or self._input_preparation):
                # No ASR text has been released yet. Keep the same sentence
                # through a cold IME reconnect, bounded by its existing deadline.
                self._epoch = self._client_id = ""
                self._startup_clients.clear()
                self._view = {**self._view, "phase": "idle" if self._input_preparation else "starting", "ready": False}
                self._wait_for_reply("ready")
                self._warm_input_method()
                self._diagnose("disconnected", reason="startup_reconnecting")
                self.changed.emit()
                return
            self._utterance_sessions.clear()
            self._edit_replays.clear()
            self._edit_request_sources.clear()
            self.settled_session_id = None
            had_transaction = self._awaiting_settlement()
            self._stop_reply_wait()
            self._clear_startup()
            self._epoch = self._client_id = self._utterance_id = ""
            self._view = {"phase": "idle", "ready": False, "error": "输入法连接已断开"}
            self._last_state_diagnostic = None
            self._diagnose("disconnected", reason="transport_disconnected")
            self.changed.emit()
            if had_transaction:
                self.settled_session_id = session_id
                self.interrupted.emit()
                self.settled.emit("error", "")
            return
        client_id = str(message.get("client_id", ""))
        utterance_id = str(message.get("utterance_id", ""))
        if kind == "activation_recovery":
            return  # Ignore obsolete native replies from the removed cycling path.
        if kind == "state":
            if self._input_preparation:
                preparation = self._input_preparation
                focus_matches = self._startup_focus_matches()
                if focus_matches is None or preparation is not self._input_preparation:
                    return
                if not focus_matches:
                    self._transport_failed("已切换应用，输入法唤起已取消")
                    return
                if self._source_pending:
                    return
                if utterance_id and not self._previous_input_settled(message):
                    return
                if not self._input_client_ready(message):
                    return
                ready = preparation[1]
                self._stop_reply_wait()
                self._clear_startup()
                self._client_id = client_id
                self._view = {**message, "phase": "idle", "raw": "", "error": ""}
                ready(dict(message))
                return
            if self._begin_origin is not None:
                focus_matches = self._startup_focus_matches()
                if focus_matches is None:
                    return
                if not focus_matches:
                    self._transport_failed("已切换应用，本句已取消")
                    return
                if self._source_pending:
                    return
                if (self._startup_focus_target is not None and self._reply_stage == "ready"
                        and message.get("request_id") != self._startup_focus_request):
                    # Ordinary state notifications still describe the previous
                    # sentence snapshot; only our live response can authorize BEGIN.
                    return
                # Record transitions that startup intentionally buffers. The
                # ordinary state log only records accepted states, hiding the
                # activation/deactivation sequence behind a startup timeout.
                probe = {key: message.get(key) for key in (
                    "client_id", "utterance_id", "phase", "ready", "application",
                    "lifecycle_event", "handoff_state", "error")}
                if probe != self._startup_probe:
                    self._startup_probe = probe
                    self.diagnostic.emit({"type": "startup_state", **probe,
                                          "expected_utterance_id": self._utterance_id})
                acknowledged = (client_id == self._client_id and utterance_id == self._utterance_id
                                and message.get("ready") and message.get("phase") == "listening")
                if acknowledged:
                    if self._startup_focus_target is not None and not self._input_client_ready(message):
                        return
                    # Only this exact BEGIN ack can release buffered ASR.
                    self._begin_origin = None
                    self._activation_timer.stop()
                elif utterance_id and not (
                        (self._source_activation is not None
                         or (self._startup_focus_target is not None
                             and utterance_id == self._startup_focus_target[2])) and message.get("ready")
                        and self._previous_input_settled(message)
                        and utterance_id != self._utterance_id and client_id not in self._startup_clients):
                    # An obsolete controller may report its empty BEGIN as
                    # interrupted during activation churn. It received no ASR.
                    if (client_id == self._client_id and utterance_id == self._utterance_id
                            and message.get("phase") == "error"):
                        self._transport_failed(str(message.get("error") or "输入法未能开始本句"))
                    return
                else:
                    if (self._reply_stage == "begin" and client_id in self._startup_clients
                            and message.get("ready") and message.get("phase") == "idle"
                            and "selection" not in message):
                        # Native BEGIN invalidates the old empty session first.
                        # Its intermediate idle notification has no snapshot;
                        # only the subsequent BEGIN ack can confirm the target.
                        return
                    if not self._input_client_ready(message):
                        if not message.get("ready") and (not client_id or client_id == self._client_id):
                            self._wait_for_reply("ready")
                        return
                    if client_id in self._startup_clients:
                        return  # queued idle ping or retired activation
                    self._startup_clients.add(client_id)
                    self._client_id = client_id
                    self._view = {**message, "phase": "starting", "raw": "", "error": ""}
                    if self._send_begin():
                        self._wait_for_reply("begin")
                        self._diagnose("begin", reason="ready_after_activation")
                        self.changed.emit()
                    else:
                        self._transport_failed("输入法连接已断开")
                    return
            # Idle activation/state messages may switch the active session.
            # Old non-empty transaction IDs can never replace the current one.
            if utterance_id and (client_id != self._client_id or utterance_id != self._utterance_id):
                return
            if (not utterance_id and self._utterance_id and (self.active or self._reply_stage)
                    and client_id == self._client_id
                    and message.get("ready") and message.get("phase") == "idle"):
                # An idle ping captured before BEGIN may arrive afterwards.
                # It cannot retire the new transaction or its acknowledgment timer.
                return
            begin_acknowledged = (self._reply_stage == "begin" and client_id == self._client_id
                                  and utterance_id == self._utterance_id and message.get("ready")
                                  and message.get("phase") == "listening")
            if begin_acknowledged and self.session_basic_dictation:
                if message.get("automatic_mode") or message.get("routed_edit_mode"):
                    self._transport_failed(self._routing_version_error("基础听写"))
                    return
                self.session_automatic = self.session_routed_edit = False
                self._diagnose("begin", reason="windows_editor_basic_dictation")
            if (begin_acknowledged and self.session_automatic
                    and (not message.get("automatic_mode") or message.get("automatic_routing_version") != 3)):
                self._transport_failed(self._routing_version_error("自动判断"))
                return
            if (begin_acknowledged and self.session_routed_edit
                    and (not message.get("routed_edit_mode") or message.get("routed_edit_version") != 1)):
                self._transport_failed(self._routing_version_error("手动＋编辑路由"))
                return
            if begin_acknowledged and not self._windows:
                self._source_return.begin_acknowledged(message)
            previous_active = self.active
            changed_client = client_id != self._client_id
            if changed_client:
                if self._stroke_request is not None:
                    self._stroke_timer.stop()
                    _, char, _ = self._stroke_request
                    self._stroke_request = None
                    self.strokeCommitted.emit(char, False, "已切换输入框")
                self._utterance_sessions.clear()
                self._edit_replays.clear()
                self._edit_request_sources.clear()
                self._client_id = client_id
                self._utterance_id = ""
                self._view = {}
            if not utterance_id and self._utterance_id and message.get("phase") == "idle":
                self._utterance_id = ""
            self._view = {**self._view, **message}
            if utterance_id == self._utterance_id and (message.get("edit_requested") or message.get("phase") in {"editing", "edited"}):
                self._confirm_edit_intent(message.get("retry_source_utterance_id"))
            if self._action_pending is not None:
                pending_id, pending_revision, pending_phase = self._action_pending
                if (utterance_id != pending_id or self._view.get("revision", 0) != pending_revision
                        or self._view.get("phase") != pending_phase
                        or self._view.get("error") or not self.ready):
                    self._clear_action_pending()
            if (changed_client or not self.ready
                    or (self._reply_stage == "begin" and self._view.get("phase") != "starting")
                    or self._view.get("phase") in {"dictated", "editing", "edited", "undone", "interrupted", "error"}):
                self._stop_reply_wait()
            if not message.get("ready"):
                self._view.pop("original", None)
                self._view["context_complete"] = False
                self._view["error"] = str(message.get("error") or message.get("reason") or self.connectionStatus)
            elif previous_active and changed_client:
                self._view["error"] = str(message.get("error") or message.get("reason") or "已切换输入框")
            self._diagnose("state")
            if changed_client or not self.ready:
                self.strokeInvalidated.emit()
            self.changed.emit()
            if previous_active and (changed_client or not self.ready or self._view.get("phase") == "error"):
                self._clear_startup()
                self.interrupted.emit()
            elif self._startup_buffering and utterance_id and self._view.get("phase") == "listening":
                pending, finish, as_dictation = self._pending_update, self._pending_finish, self._finish_as_dictation
                self._clear_startup()
                if pending:
                    self.update(*pending[:4], automatic_task=pending[4])
                if finish and not self._final_sent:
                    self._finish_as_dictation = as_dictation
                    self.finish()
            if begin_acknowledged and self.ready and self._view.get("phase") == "listening":
                self.began.emit()
            return
        if self._begin_origin is not None:
            if (kind == "interrupted" and client_id == self._client_id
                    and utterance_id == self._utterance_id):
                reason = str(message.get("reason") or message.get("error") or "")
                if reason and reason not in {"已切换输入框", "已切换输入法或输入框",
                                             "输入法已重新激活", "输入会话已关闭"}:
                    self._transport_failed(reason)
            return
        if client_id != self._client_id or utterance_id != self._utterance_id:
            return
        if kind == "voice_panel_frame":
            self.voicePanelPositioned.emit(message.get("frame"))
            return
        if kind == "preview_undo_caret":
            origin = self._sentence_origin
            tag = self.direct_system_undo_tag()
            expires = message.get("expires")
            # A retry writes another edit in the same utterance. Each undo
            # revision can collapse its selection exactly once.
            receipt = (self._epoch, client_id, utterance_id, "preview_undo_caret", self._view.get("revision"))
            if (not tag or not origin or self._view.get("application") != origin[0]
                    or self._view.get("phase") != "undone" or self._view.get("revision") != message.get("revision")
                    or message.get("host_undo_tag") != tag or message.get("event_tag") != (1 << 52) + tag
                    or type(expires) not in (float, int) or not 0 < expires - time.monotonic() <= .3
                    or receipt in self._compatibility_requests):
                return
            self._compatibility_requests.add(receipt)
            from ...platforms.macos.native_access import native_access
            try:
                moved = native_access().call("preview_undo_caret", pid=origin[1],
                                              event_tag=message["event_tag"], expires=expires)
                self._diagnose(kind, reason="posted" if moved else "expired_or_changed")
            except Exception as exc:
                self._permissions.report_error(exc)
                self._diagnose(kind, error=str(exc))
            return
        if kind == "wechat_key":
            request_id = message.get("request_id")
            key = (self._epoch, client_id, utterance_id, request_id)
            application = message.get("application")
            system_undo = message.get("command") == "system_undo"
            if (not isinstance(request_id, str) or not request_id or key in self._compatibility_requests
                    or not (self.active or (system_undo and self._view.get("phase") == "undone"))
                    or not self._utterance_id or not isinstance(application, str)
                    or self._view.get("application") != application
                    or (application != "com.tencent.xinWeChat"
                        and message.get("command") in {"select_all", "select_to_start", "caret_from_end", "caret_to_end", "caret_backward", "caret_forward"}
                        and self._view.get("phase") not in {"editing", "edited", "polishing"})):
                return
            self._compatibility_requests.add(key)
            error = ""
            try:
                from ...platforms.macos.wechat_native_keys import send_wechat_key, send_input_method_key
                args = (message.get("command"), message.get("count"), message.get("event_tag"))
                if system_undo:
                    from ...platforms.macos.wechat_native_keys import send_system_undo
                    origin = self._sentence_origin
                    if (not self._view.get("system_undo_trial") or not self._view.get("system_undo_pending")
                            or self._view.get("phase") not in {"dictated", "edited", "undone"}
                            or not origin or origin[0] != application
                            or self._foreground_identity() != origin):
                        raise RuntimeError("撤销目标已变化，未发送 ⌘Z")
                    send_system_undo(application, *args[1:], expected_pid=origin[1])
                elif application == "com.tencent.xinWeChat":
                    send_wechat_key(*args)
                elif not application:
                    # Unbundled Qt clients share an empty bundle ID. Pin the
                    # PID captured at begin, never resolve a new target here.
                    origin = self._sentence_origin
                    if not origin or origin[0] or self._foreground_identity() != origin:
                        raise RuntimeError("输入目标已切换，未发送快捷键")
                    send_input_method_key(application, *args, expected_pid=origin[1])
                else:
                    send_input_method_key(application, *args)
            except Exception as exc:
                error = str(exc)
                self._permissions.report_error(exc)
            self._send("wechat_key_result", request_id=request_id, error=error)
            self._diagnose("wechat_key", error=error, reason=str(message.get("command", "")))
        elif kind == "finish_audio":
            self.audioEndRequested.emit()
        elif kind == "interrupted":
            self._edit_replays.clear()
            self._edit_request_sources.clear()
            self._stop_reply_wait()
            reason = str(message.get("reason") or message.get("error") or self.error or "输入会话已结束")
            self._view = {**self._view, "error": reason, "reason": reason}
            if "lifecycle_event" in message:
                self._view["lifecycle_event"] = str(message["lifecycle_event"])
            if "has_composition" in message:
                self._view["has_composition"] = bool(message["has_composition"])
            for field in ("edit_diagnostics", "readback_diagnostics"):
                if field in message:
                    self._view[field] = message[field]
            self._diagnose("interrupted", reason=reason)
            self.changed.emit()
            self.interrupted.emit()
        elif kind == "polish_requested":
            key = (self._epoch, client_id, utterance_id, message.get("revision", 0))
            if (key not in self._requested and self._view.get("phase") == "polishing"
                    and key[-1] == self._view.get("revision")):
                self._requested.add(key)
                source = message.get("source_utterance_id", utterance_id)
                session_id = self._session_id if source == utterance_id else self._utterance_sessions.get(source, 0)
                self.polishRequested.emit(key, str(message.get("text", "")), self.target_reference(), session_id)
        elif kind == "edit_requested":
            revision = message.get("revision", 0)
            key = (self._epoch, client_id, utterance_id, revision)
            if (key not in self._requested and self._view.get("phase") == "editing"
                    and revision == self._view.get("revision")
                    and message.get("edit_context_available", self._view.get("context_complete"))):
                self._requested.add(key)
                source = message.get("source_utterance_id", utterance_id)
                self._edit_request_sources[key] = (source, bool(message.get("retry_edit")))
                if not message.get("retry_edit"):
                    self._confirm_edit_intent()
                original = message.get("original", self._view.get("original", ""))
                self.editRequested.emit(key, str(message.get("instruction", "")), str(original), self.target_reference())
        elif kind == "settled":
            self._stop_reply_wait()
            self._clear_action_pending()
            phase = str(message.get("phase", ""))
            key = (utterance_id, phase, message.get("revision", self._view.get("revision", 0)), str(message.get("text", "")))
            if key not in self._settled:
                self._settled.add(key)
                if "error" in message:
                    self._view["error"] = str(message.get("error") or "")
                source = message.get("source_utterance_id", utterance_id)
                self.settled_session_id = (self._session_id if source == utterance_id
                                           else self._utterance_sessions.get(source, 0))
                self.transactionSettled.emit(
                    (self._epoch, client_id, source, message.get("revision", self._view.get("revision", 0))),
                    phase, str(message.get("text", "")), str(message.get("error") or ""), source != utterance_id)
                self.settled.emit(phase, str(message.get("text", "")))
                if not self._windows:
                    self._source_return.schedule()

    def reset(self, *, return_source=False):
        if return_source:
            self._source_return.finish()
        else:
            self._source_return.discard()
        self.actionRequested.emit("reset")
        self._clear_action_pending()
        self._stop_reply_wait()
        self._clear_startup()
        self._finish_as_dictation = False
        if self._utterance_id:
            self._send("reset")
        self._utterance_id = ""
        self._sentence_origin = None
        self._session_id = 0
        self._utterance_sessions.clear()
        self._edit_replays.clear()
        self._edit_request_sources.clear()
        self.settled_session_id = None
        self._view = {**self._view, "phase": "idle", "raw": ""}
        self._requested.clear()
        self.changed.emit()

    def release_completed_shortcut(self, *, reset_native=False, sent=False):
        """Retire host bookkeeping after native send/navigation takes over.

        Ordinary keys already invalidate the native composition. A local editor
        replaced programmatically must explicitly retire it before clearing text.
        """
        if self._view.get("phase") in {"starting", "listening", "finishing", "editing", "polishing"} or self._view.get("awaiting_readback"):
            return
        if reset_native or sent:
            if self._view.get("has_composition") or self.stroke_mode or self._input_preparation:
                return
            if self._utterance_id:
                self._send("end_input", outcome="sent" if sent else "replaced")
                self._diagnose("session_retired", reason="sent" if sent else "editor_context_changed")
            self._clear_startup()
        self._source_return.finish()
        self._stop_reply_wait()
        self._clear_action_pending()
        self._utterance_id = ""
        self._session_id = 0
        self._utterance_sessions.clear()
        self._edit_replays.clear()
        self._edit_request_sources.clear()
        self.settled_session_id = None
        self._requested.clear()
        self._settled.clear()
        self._view = {**self._view, "phase": "idle", "raw": "", "error": "",
                      "has_composition": False, "edit_requested": False,
                      "utterance_id": "", "revision": 0, "polished": False,
                      "can_polish": False, "polish_restore_available": False,
                      "undo_history_depth": 0, "redo_history_depth": 0, "can_redo": False,
                      "can_cancel": False, "can_convert": False}
        self.changed.emit()

    def close(self):
        if self._closed:
            return
        self.reset()
        self._clear_startup()
        self._closed = True
        self._gesture_source_activation.close()
        self._transport_retry_timer.stop()
        self._permissions.close()
        from ...platforms.macos.native_access import native_access
        native_access().close()
        if self._bridge:
            self._bridge.close()

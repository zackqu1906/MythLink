from pathlib import Path

import pytest

from proximic_ring.text_processing import TextProcessingResult


class FakeBridge:
    def __init__(self, callback):
        self.callback = callback
        self.messages = []
        self.epoch = "connection-one"

    def start(self):
        pass

    def send(self, message):
        self.messages.append({**message, "epoch": self.epoch})
        return True

    def close(self):
        pass

    def asr_context(self, *, foreground):
        return {"status": "unavailable", "source": "input_method"}


def test_app_gesture_settings_layout_and_shortcut_recorder(inline_ui, tmp_path, monkeypatch):
    from PySide6.QtCore import QObject, QMetaObject, QPointF, Qt, Q_ARG
    from PySide6.QtQuick import QQuickItem
    from PySide6.QtTest import QTest
    import proximic_ring.ui.gestures.app_gesture_controller as app_gestures

    controller, _, _, root, event = inline_ui
    dialog = root.findChild(QObject, "runtimeSettingsDialog")
    section = root.findChild(QQuickItem, "appGestureSettingsSection")
    picker = root.findChild(QObject, "appGestureAppPicker")
    root.show()
    QMetaObject.invokeMethod(dialog, "open")
    QTest.qWait(150)
    assert dialog.property("currentPage") == 0
    assert not section.isVisible()
    assert root.grabWindow().save("/private/tmp/proximic-settings-home.png")
    QMetaObject.invokeMethod(dialog, "close")
    root.setProperty("currentPage", 2)
    QTest.qWait(30)
    # The legacy editor remains covered independently of the new menu mapping UI.
    QMetaObject.invokeMethod(root, "showSettings", Q_ARG("QVariant", 7))
    QTest.qWait(200)  # Let the preferences close transition finish.
    assert root.property("currentPage") == 2 and not dialog.property("visible")
    QMetaObject.invokeMethod(dialog, "navigate", Q_ARG("QVariant", 7))
    QMetaObject.invokeMethod(dialog, "open")
    QTest.qWait(30)
    assert dialog.property("currentPage") == 7
    section_pos = section.mapToScene(QPointF(0, 0))
    assert 0 <= section_pos.y() < root.height()
    def visual_child(item, name):
        if item.objectName() == name:
            return item
        for child in item.childItems():
            found = visual_child(child, name)
            if found is not None:
                return found
        return None
    # ComboBox.currentValue changes the actual repeater model for all three apps.
    for index, app in enumerate(["codex", "workbuddy", "wechat"]):
        picker.setProperty("currentIndex", index)
        QTest.qWait(30)
        assert section.property("selectedApp") == app
        for action in controller.appGestures._profiles[app]:
            if action == "send":
                assert visual_child(section, "appGestureShortcut_send") is None
                continue
            field = visual_child(section, "appGestureShortcut_" + action)
            assert field is not None and field.width() >= 140
            pos = field.mapToItem(section, QPointF(0, 0))
            assert 0 <= pos.x() and pos.x() + field.width() <= section.width()
    assert root.grabWindow().save("/private/tmp/proximic-settings-shortcuts.png")
    QMetaObject.invokeMethod(root.findChild(QObject, "openWeChatGuideButton"), "click")
    QTest.qWait(30)
    guide = root.findChild(QQuickItem, "wechatShortcutGuide")
    assert dialog.property("currentPage") == 8 and guide.isVisible() and not section.isVisible()
    assert root.grabWindow().save("/private/tmp/proximic-settings-wechat.png")
    assert root.findChild(QObject, "openAppShortcutsButton") is not None
    calls = []
    monkeypatch.setattr(app_gestures.QDesktopServices, "openUrl", lambda url: calls.append(url.toString()) or True)
    QMetaObject.invokeMethod(root.findChild(QObject, "openAppShortcutsButton"), "click")
    assert calls == ["x-apple.systempreferences:com.apple.Keyboard-Settings.extension"]
    QTest.qWait(30)
    assert "App 快捷键" in controller.appGestures.systemSettingsStatus
    assert controller.appGestures.wechatInfo["language"] == "en"
    assert guide.property("previousMenu") == "Show Previous Chat"
    language_picker = root.findChild(QObject, "wechatMenuLanguagePicker")
    language_picker.setProperty("currentIndex", 1)
    assert guide.property("previousMenu") == "显示上一个聊天"
    language_picker.setProperty("currentIndex", 0)
    assert root.findChild(QObject, "wechatShortcutsVerified") is None
    QTest.qWait(30)
    assert "不能自行起名" in root.findChild(QObject, "wechatSetupInstructions").property("text")
    assert "Show Previous Chat" in visual_child(guide, "wechatMenuInstruction_previous").property("text")
    assert "Show Next Chat" in visual_child(guide, "wechatMenuInstruction_next").property("text")
    assert "⌘ Command + ⇧ Shift + [" in visual_child(guide, "wechatShortcutInstruction_previous").property("text")
    controller.appGestures.setBinding("wechat", "next", "circle-clockwise", "Cmd+Alt+]", True)
    QTest.qWait(30)
    assert "⌘ Command + ⌥ Option + ]" in visual_child(guide, "wechatShortcutInstruction_next").property("text")
    language_picker.setProperty("currentIndex", 1)
    QTest.qWait(30)
    assert "显示上一个聊天" in visual_child(guide, "wechatMenuInstruction_previous").property("text")
    language_picker.setProperty("currentIndex", 0)
    labels = [child.property("text") for child in section.findChildren(QObject) if child.property("text")]
    assert "测试上一个聊天" not in labels and "测试下一个聊天" not in labels
    value = controller.appGestures.shortcutFromKey(int(Qt.Key_BracketLeft), Qt.ControlModifier.value | Qt.ShiftModifier.value)
    assert value == "Cmd+Shift+["
    QMetaObject.invokeMethod(root.findChild(QObject, "settingsBackButton"), "click")
    QTest.qWait(30)
    assert dialog.property("currentPage") == 7
    field = visual_child(section, "appGestureShortcut_next")
    point = field.mapToScene(QPointF(field.width() / 2, field.height() / 2)).toPoint()
    QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, point)
    assert field.property("activeFocus") and controller.appGestures.recording
    QTest.keyClick(root, Qt.Key_Return, Qt.ControlModifier)
    QTest.qWait(30)
    assert controller.appGestures._profiles["wechat"]["next"].shortcut == "Cmd+Return"
    assert not controller.appGestures.recording
    # Render the QML component itself (not the user's desktop) for visual QA.
    grab = section.grabToImage()
    QTest.qWait(100)
    image = grab.image()
    assert not image.isNull()
    image.save("/private/tmp/proximic-app-gesture-settings.png")
    QMetaObject.invokeMethod(dialog, "close")


def test_shortcut_settings_reports_fallback_without_claiming_success(inline_ui, monkeypatch):
    import proximic_ring.ui.gestures.app_gesture_controller as module
    controller, *_ = inline_ui
    calls = []
    monkeypatch.setattr(module.QDesktopServices, "openUrl", lambda url: calls.append(url.toString()) or False)
    controller.appGestures.openSystemShortcuts()
    assert len(calls) == 1
    assert "未能打开" in controller.appGestures.systemSettingsStatus


def test_shortcut_click_capture_cancel_invalid_key_and_shortcut_override(inline_ui):
    from PySide6.QtCore import QCoreApplication, QEvent, QMetaObject, QObject, QPointF, Qt, Q_ARG
    from PySide6.QtGui import QKeyEvent, QKeySequence, QShortcut
    from PySide6.QtTest import QTest
    c, _, _, root, _ = inline_ui
    root.show()
    dialog = root.findChild(QObject, "runtimeSettingsDialog")
    QMetaObject.invokeMethod(dialog, "open")
    QTest.qWait(150)
    QMetaObject.invokeMethod(dialog, "close")
    root.setProperty("currentPage", 2)
    QTest.qWait(30)
    QMetaObject.invokeMethod(root, "showSettings", Q_ARG("QVariant", 7))
    QTest.qWait(200)  # Let the preferences close transition finish.
    assert root.property("currentPage") == 2 and not dialog.property("visible")
    QMetaObject.invokeMethod(dialog, "navigate", Q_ARG("QVariant", 7))
    QMetaObject.invokeMethod(dialog, "open")
    QTest.qWait(150)
    def field():
        section = root.findChild(QObject, "appGestureSettingsSection")
        def find(item):
            if item.objectName() == "appGestureShortcut_next":
                return item
            for child in item.childItems():
                result = find(child)
                if result is not None:
                    return result
        return find(section)
    def click_field():
        f = field()
        p = f.mapToScene(QPointF(f.width()/2, f.height()/2)).toPoint()
        QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, p)
        assert f.property("activeFocus") and c.appGestures.recording
        return f
    click_field()
    QTest.keyClick(root, Qt.Key_A)
    assert c.appGestures.recording and c.appGestures.recordingError
    assert c.appGestures._profiles["codex"]["next"].shortcut == "Cmd+Shift+]"
    QTest.keyClick(root, Qt.Key_Escape)
    assert not c.appGestures.recording and dialog.property("opened")
    assert c.appGestures._profiles["codex"]["next"].shortcut == "Cmd+Shift+]"
    conflict = QShortcut(QKeySequence("Ctrl+N"), root)
    activated = []
    conflict.activated.connect(lambda: activated.append(True))
    click_field()
    QTest.keyClick(root, Qt.Key_N, Qt.ControlModifier)
    QTest.qWait(20)
    assert c.appGestures._profiles["codex"]["next"].shortcut == "Cmd+N"
    assert not activated and not c.appGestures.recording
    click_field()
    event = QKeyEvent(QEvent.KeyPress, Qt.Key_BraceLeft, Qt.ControlModifier | Qt.ShiftModifier,
                      0, 33, 0x120000, "{")
    QCoreApplication.sendEvent(root, event)
    QCoreApplication.sendEvent(root, QKeyEvent(QEvent.KeyRelease, Qt.Key_BracketLeft,
                                               Qt.NoModifier, 0, 33, 0, "["))
    QTest.qWait(20)
    assert c.appGestures._profiles["codex"]["next"].shortcut == "Cmd+Shift+["
    click_field()
    QMetaObject.invokeMethod(root.findChild(QObject, "settingsBackButton"), "click")
    QTest.qWait(150)  # Returning to the gesture page closes the dialog with its exit transition.
    assert not dialog.property("visible") and not c.appGestures.recording
    QMetaObject.invokeMethod(root.findChild(QObject, "settingsApplyButton"), "click")
    QTest.qWait(150)
    assert not dialog.property("visible") and not c.appGestures.recording
    conflict.deleteLater()


def test_settings_pages_and_sidebar_fit_small_window(inline_ui):
    from PySide6.QtCore import Q_ARG, QMetaObject, QObject, QPointF
    from PySide6.QtQuick import QQuickItem
    from PySide6.QtTest import QTest
    from test_ui_shell import visual_child
    _, _, _, root, _ = inline_ui
    root.resize(940, 700)
    root.show()
    dialog = root.findChild(QObject, "runtimeSettingsDialog")
    QMetaObject.invokeMethod(dialog, "open")
    QTest.qWait(150)
    QMetaObject.invokeMethod(visual_child(root.contentItem(), "advancedSettingsButton"), "clicked")
    QTest.qWait(160)
    advanced = root.findChild(QObject, "advancedSettingsPage")
    assert advanced.property("visible") and dialog.property("opened")
    assert root.findChild(QQuickItem, "modelCatalog").isVisible()
    QMetaObject.invokeMethod(visual_child(root.contentItem(), "modelToolsButton"), "clicked")
    for index in (4, 5):
        assert root.findChild(QQuickItem, f"settingsPage{index}").isVisible()
    done = visual_child(root.contentItem(), "preferencesNav1")
    p = done.mapToScene(QPointF(0, 0))
    assert 0 <= p.y() and p.y() + done.height() <= root.height()
    QMetaObject.invokeMethod(done, "clicked")
    QTest.qWait(160)
    assert dialog.property("visible")
    QMetaObject.invokeMethod(root, "showSettings", Q_ARG("QVariant", 6))
    QTest.qWait(25)
    assert dialog.property("currentPage") == 0
    assert root.findChild(QQuickItem, "settingsPage6") is None
    assert not root.findChild(QQuickItem, "settingsBackButton").isVisible()
    button = root.findChild(QQuickItem, "openScreenRecordingPermissionsButton")
    p = button.mapToScene(QPointF())
    assert 0 <= p.y() and p.y() + button.height() <= root.height()
    QMetaObject.invokeMethod(dialog, "close")


@pytest.fixture
def inline_ui(tmp_path, monkeypatch, request):
    from PySide6.QtCore import QCoreApplication, QSettings, QUrl, QEvent
    from PySide6.QtWidgets import QApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickWindow
    import proximic_ring.ui.controller as module
    import proximic_ring.ui.voice.inline_controller as inline
    import proximic_ring.ui.gestures.app_gesture_controller as gesture_setup
    from proximic_ring.ui.proximity.proximity_controller import ProximityController
    monkeypatch.setattr(ProximityController, "_launch", lambda self, command, args=(): None)
    from proximic_ring.platforms.macos.wechat_setup import menu_details
    from types import SimpleNamespace
    monkeypatch.setattr(gesture_setup, "detect_wechat_menu", lambda: menu_details(
        ["Show Previous Chat", "Show Next Chat"], version="4.1.11"))
    monkeypatch.setattr(gesture_setup, "KeyboardShortcutsNavigator", lambda: SimpleNamespace(run=lambda cancel: "ready"))
    app = QCoreApplication.instance()
    if app is not None and not isinstance(app, QApplication):
        pytest.skip("QML requires a QApplication process")
    app = app or QApplication(["ime-tests", "-platform", "offscreen"])
    monkeypatch.setattr(module, "app_data_root", lambda: tmp_path)
    monkeypatch.setattr(module, "QSettings", lambda *args: QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))
    initial_settings = module.QSettings()
    # Existing interaction scenarios exercise an explicitly selected manual lane.
    # Default/migration tests use None to leave a preference absent.
    preferences = {"input/routingMode": "manual", **getattr(request, "param", {})}
    for key, value in preferences.items():
        if value is None:
            initial_settings.remove(key)
        else:
            initial_settings.setValue(key, value)
    monkeypatch.setattr(inline, "IMEBridge", FakeBridge)
    monkeypatch.setattr(inline, "warm_input_method", lambda: None)
    monkeypatch.setattr(inline.InlineInputController, "_foreground_identity", lambda self: None)
    controller = module.AppController(inline_input_enabled=True)
    controller._text_processing_worker.close(wait=True)
    controller._desktop_output = True
    component = controller._inline_input
    component._accept({"type": "connected", "epoch": "connection-one"})
    component._accept({"type": "state", "epoch": "connection-one", "client_id": "client-one", "utterance_id": "", "phase": "idle", "ready": True, "application": "test.editor", "original": "明天三点开会", "selection": [6, 0], "context_complete": True})
    requests = []
    monkeypatch.setattr(controller._text_processing_worker, "submit", requests.append)
    monkeypatch.setattr(controller._text_processing_worker, "submit_routing", lambda _: pytest.fail("automatic routing must not run"))
    monkeypatch.setattr(controller, "_desktop_target_adapter", lambda: pytest.fail("IME must not access AX"))
    engine = QQmlApplicationEngine()
    from proximic_ring.ui.desktop.application_icons import install_application_icons
    install_application_icons(engine)
    warnings = []
    engine.warnings.connect(lambda items: warnings.extend(str(item) for item in items))
    engine.rootContext().setContextProperty("appController", controller)
    engine.load(QUrl.fromLocalFile(str(Path(module.__file__).parent / "qml/Main.qml")))
    assert engine.rootObjects(), warnings
    root = engine.rootObjects()[0]
    from proximic_ring.ui.shared.notifications import install_gesture_notice
    install_gesture_notice(root, controller)
    root.setProperty("currentPage", 1)  # Existing interaction tests exercise the voice page.
    root.hide()
    controller._recognition_enabled = True
    controller._apply_runtime_status("[ASR] START t=1.000s")

    def event(kind="state", **fields):
        component._accept({"type": kind, "epoch": component._epoch, "client_id": component._client_id, "utterance_id": component._utterance_id, **fields})

    event(phase="listening", ready=True, revision=0, original="明天三点开会", selection=[6, 0], context_complete=True,
          routed_edit_mode=controller.inputRoutingMode == "manual_routed_edit", routed_edit_version=1)
    yield controller, component._bridge, requests, root, event
    controller.voicePractice.cancel()
    controller.proximity.close()
    controller.appGestures.close()
    component.close()
    controller._close_voice_history()
    engine.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert not warnings


def test_native_component_is_only_input_route_and_qml_has_no_overlay(inline_ui):
    from PySide6.QtQuick import QQuickWindow
    controller, bridge, requests, root, event = inline_ui
    controller._apply_runtime_update("你好", False, "", 1)
    assert bridge.messages[-1]["text"] == "你好"
    assert bridge.messages[-1]["type"] == "update"
    assert root.findChild(QQuickWindow, "inlineActionWindow") is None
    assert root.findChild(QQuickWindow, "inlineUnderlineWindow") is None
    assert root.findChild(QQuickWindow, "transcriptOverlay") is None
    assert root.findChild(QQuickWindow, "appliedActionOverlay") is None
    assert requests == []
    assert controller._speech_start_target.accessibility_id.startswith("ime:")
    assert controller._desktop_target is None
    controller._apply_runtime_status("[ASR] END user")
    assert bridge.messages[-1]["type"] == "finish"


@pytest.mark.parametrize('result,expected', [
    ({'installed': True}, '已安装并启用'),
    ({'installed': True, 'input_source_restored': True}, '已恢复 Mythlink'),
    ({'installed': True, 'input_source_switched': True, 'input_source_restored': False}, '保留当前选择'),
    ({'installed': True, 'input_source_restore_error': 'test'}, '但未能自动恢复输入法'),
])
def test_input_method_setup_installs_asynchronously_and_displays_result(inline_ui, monkeypatch, result, expected):
    import threading
    from PySide6.QtCore import QObject, QMetaObject
    from PySide6.QtTest import QTest
    from proximic_ring.voice.ime.input_method_install import InputMethodInstaller
    controller, _, _, root, event = inline_ui
    component = controller._inline_input
    event(phase="idle", ready=False)
    released = threading.Event()
    calls = []
    diagnostics = []
    component.diagnostic.connect(diagnostics.append)
    def install(_):
        calls.append(True)
        assert released.wait(2)
        return result
    monkeypatch.setattr(InputMethodInstaller, "install", install)
    monkeypatch.setattr(InputMethodInstaller, "version_status", lambda _: {
        "state": "outdated", "text": "待更新", "current": False, "detail": "测试旧版输入法",
    })
    dialog = root.findChild(QObject, "runtimeSettingsDialog")
    button = root.findChild(QObject, "settingsInputMethodButton")
    QMetaObject.invokeMethod(dialog, "open")
    QTest.qWait(200)
    assert dialog.property("visible")
    assert dialog.property("currentPage") == 0
    assert root.findChild(QObject, "inputMethodSetupDialog") is None
    QMetaObject.invokeMethod(button, "click")
    QTest.qWait(20)
    assert component.installing and not button.property("enabled")
    assert not component.begin(auto_select=True)
    assert not component.stroke_commit('一')
    errors = []
    component.prepare_input_method('update-test', ('test.editor', 123),
                                   lambda: pytest.fail('must not activate during update'), errors.append)
    assert errors == ['输入法正在更新，请稍后重试']
    assert dialog.property("visible") and dialog.property("currentPage") == 0
    component.installInputMethod()  # Double click cannot launch a second installer.
    released.set()
    for _ in range(100):
        QTest.qWait(10)
        if not component.installing:
            break
    assert calls == [True]
    install_events = [d for d in diagnostics if d.get('type', '').startswith('installation_')]
    assert [d['type'] for d in install_events] == ['installation_started', 'installation_blocked', 'installation_finished']
    assert install_events[1]['reason'] == 'already_installing'
    assert expected in install_events[-1]['reason']
    assert "已安装并启用" in component.installationMessage
    assert expected in component.installationMessage
    assert "已安装并启用" in root.findChild(QObject, "inputMethodInstallationMessage").property("text")
    assert button.property("enabled")
    QMetaObject.invokeMethod(dialog, "close")


def test_input_method_setup_does_not_install_during_live_dictation(inline_ui, monkeypatch):
    from proximic_ring.voice.ime.input_method_install import InputMethodInstaller
    controller, _, _, _, _ = inline_ui
    diagnostics = []
    controller._inline_input.diagnostic.connect(diagnostics.append)
    monkeypatch.setattr(InputMethodInstaller, "install", lambda _: pytest.fail("live sentence must not be interrupted"))
    controller._inline_input.installInputMethod()
    assert not controller._inline_input.installing
    assert "先结束当前语音" in controller._inline_input.installationMessage
    assert diagnostics[-1]['type'] == 'installation_blocked'
    assert diagnostics[-1]['reason'] == 'input_session_active'


@pytest.mark.parametrize('pending', ['activation', 'stroke', 'source_gesture'])
def test_input_method_update_waits_for_pending_input_operations(inline_ui, monkeypatch, pending):
    from proximic_ring.voice.ime.input_method_install import InputMethodInstaller
    controller, _, _, _, event = inline_ui
    component = controller._inline_input
    event(phase='idle', ready=False)
    if pending == 'activation':
        component._begin_origin = ('test.editor', 123)
    elif pending == 'stroke':
        component.stroke_mode = True
    else:
        controller.appGestures._source_busy = True
    monkeypatch.setattr(InputMethodInstaller, 'install', lambda _: pytest.fail('pending operation must finish first'))
    component.installInputMethod()
    assert not component.installing
    assert '请' in component.installationMessage


@pytest.mark.parametrize("size", [(1080, 820), (940, 700)])
@pytest.mark.parametrize("connected,recognizing", [(False, False), (True, False), (True, True)])
def test_voice_controls_stay_inside_card_and_history_remains_accessible(
    inline_ui, size, connected, recognizing
):
    from PySide6.QtCore import QPointF
    from PySide6.QtQuick import QQuickItem
    from PySide6.QtTest import QTest

    controller, _, _, root, _ = inline_ui
    controller._connected = connected
    controller.connectedChanged.emit()
    controller._recognition_enabled = recognizing
    controller.recognitionEnabledChanged.emit()
    controller._apply_runtime_battery(71, 3900, 0)
    root.resize(*size)
    root.show()
    card = root.findChild(QQuickItem, "voiceInputCard")
    history = root.findChild(QQuickItem, "voiceHistoryCard")
    # Wrapped status text must grow the card without pushing actions out.
    for detail in ["本句已取消", "输入法已连接，请选择语音输入法并点入当前应用的文本框。" * 4]:
        controller._set_status("听写已停止", detail, "ready")
        QTest.qWait(60)
        for name in ["voiceRecognitionButton", "voiceHomeButton"]:
            button = root.findChild(QQuickItem, name)
            if not button.isVisible():
                continue
            position = button.mapToItem(card, QPointF(0, 0))
            assert position.x() >= 20
            assert position.x() + button.width() <= card.width() - 20
            assert position.y() + button.height() <= card.height() - 20
            assert button.mapToScene(QPointF(0, button.height())).y() <= root.height()
            assert button.height() >= (30 if name == "voiceRecognitionButton" else 40)
        assert not history.isVisible()  # Figma separates history into its own route.

    root.setProperty("currentPage", 4)
    QTest.qWait(60)
    assert history.isVisible() and history.height() >= 250
    page = root.findChild(QQuickItem, "mainPageScroll")
    flickable = page.property("contentItem")
    flickable.setProperty("contentY", max(0, page.property("contentHeight") - page.property("availableHeight")))
    QTest.qWait(60)
    history_list = root.findChild(QQuickItem, "voiceHistoryList")
    assert history_list.mapToScene(QPointF(0, 0)).y() >= 78
    assert history_list.mapToScene(QPointF(0, history_list.height())).y() <= root.height() - 24
    for name in ("smartAssociationSwitch", "openAssociationCenterButton"):
        assert not root.findChild(QQuickItem, name).isVisible()


def test_runtime_log_does_no_hidden_layout_and_coalesces_visible_bursts(inline_ui):
    from PySide6.QtCore import QObject, QMetaObject
    from PySide6.QtTest import QTest
    controller, _, _, root, _ = inline_ui
    dialog = root.findChild(QObject, "runtimeLogDialog")
    area = root.findChild(QObject, "logArea")
    before = area.property("text")
    for index in range(60):
        controller._append_log(f"hidden event {index}")
    QTest.qWait(200)
    assert area.property("text") == before
    QMetaObject.invokeMethod(dialog, "open")
    QTest.qWait(250)
    assert area.property("text") == controller.readDiagnosticLog()
    before = area.property("text")
    for index in range(60):
        controller._append_log(f"visible event {index}")
    assert area.property("text") == before
    QTest.qWait(200)
    assert area.property("text") == controller.readDiagnosticLog()
    QMetaObject.invokeMethod(dialog, "close")
    QTest.qWait(250)
    before = area.property("text")
    controller.clearLog()
    QTest.qWait(200)
    assert area.property("text") == before
    QMetaObject.invokeMethod(dialog, "open")
    QTest.qWait(250)
    assert area.property("text") == "暂无日志"


def test_partial_geometry_is_persisted_without_growing_live_log(inline_ui):
    controller, _, _, _, _ = inline_ui
    before = controller.logText
    controller._log_inline_diagnostic({"phase": "listening", "characters": 4321})
    assert controller.logText == before
    diagnostic = Path(controller.diagnosticLogPath).read_text()
    assert 'characters=4321' in diagnostic


@pytest.mark.parametrize("inline_ui", [{"input/modeCorrectionShortcut": "F7"}], indirect=True)
def test_retired_conversion_shortcut_is_removed_from_settings_and_protocol(inline_ui):
    from PySide6.QtCore import QObject
    controller, bridge, _, root, _ = inline_ui
    assert root.findChild(QObject, "modeCorrectionShortcutCombo") is None
    assert not controller._settings.contains("input/modeCorrectionShortcut")
    assert controller.metaObject().indexOfProperty("modeCorrectionShortcut") == -1
    controller._inline_input._accept({"type": "connected", "epoch": "shortcut-retired"})
    configurations = [message for message in bridge.messages if message["type"] == "configure"]
    assert len(configurations) >= 2
    assert all("mode_switch_shortcut" not in message for message in configurations)


@pytest.mark.parametrize("inline_ui", [{"input/multiUndoEnabled": False}], indirect=True)
def test_history_is_always_enabled_and_retired_setting_is_removed(inline_ui):
    from PySide6.QtCore import QObject
    controller, bridge, _, root, event = inline_ui
    assert root.findChild(QObject, "multiUndoSwitch") is None
    assert not controller._settings.contains("input/multiUndoEnabled")
    assert [m for m in bridge.messages if m["type"] == "configure"][-1]["multi_undo_enabled"] is True
    event(phase="undone", ready=True, undo_history_depth=2)
    assert controller.nativeUndoAvailable
    controller.undoLastApplied()
    assert bridge.messages[-1]["type"] == "cancel"


@pytest.mark.parametrize("inline_ui,expected", [
    ({}, "system_retry"), ({"input/redoEnabled": True}, "retry"),
    ({"input/redoEnabled": False}, "undo"),
    ({"input/historyActionMode": "next", "input/redoEnabled": True}, "next"),
], indirect=["inline_ui"])
def test_history_mode_migration_and_persistence_keep_undo(inline_ui, expected):
    from PySide6.QtCore import QObject
    controller, bridge, _, root, event = inline_ui
    control = root.findChild(QObject, "historyActionModeCombo")
    assert control is not None
    assert control.property("currentIndex") == ["undo", "next", "retry", "system_retry"].index(expected)
    assert controller.historyActionMode == expected
    assert not controller._settings.contains("input/redoEnabled")
    event(phase="undone", ready=True, undo_history_depth=2, can_redo=True, redo_history_depth=1)
    for mode in ["next", "retry", "undo"]:
        controller.historyActionMode = mode
        assert controller._settings.value("input/historyActionMode") == mode
        assert [m for m in bridge.messages if m["type"] == "configure"][-1]["history_action_mode"] == mode
        assert [m for m in bridge.messages if m["type"] == "configure"][-1]["redo_enabled"] == (mode == "next")
        assert [m for m in bridge.messages if m["type"] == "configure"][-1]["multi_undo_enabled"] is True and controller.nativeUndoAvailable


@pytest.mark.parametrize(
    "inline_ui, expected",
    [({}, False), ({"input/autoReturnInputSource": True}, True)],
    indirect=["inline_ui"],
)
def test_auto_return_setting_loads_persists_and_updates_inline(inline_ui, expected, monkeypatch):
    from PySide6.QtCore import QObject, QMetaObject, QSettings
    from PySide6.QtTest import QSignalSpy

    controller, _, _, root, _ = inline_ui
    control = root.findChild(QObject, "autoReturnInputSourceSwitch")
    assert control is not None
    assert controller.autoReturnInputSource is expected
    assert control.property("checked") is expected
    updates = []
    monkeypatch.setattr(controller._inline_input, "set_auto_return_input_source", updates.append)
    changes = QSignalSpy(controller.settingsChanged)
    before = {key: controller._settings.value(key) for key in controller._settings.allKeys()}
    QMetaObject.invokeMethod(control, "click")
    assert controller.autoReturnInputSource is not expected
    assert control.property("checked") is not expected
    assert updates == [not expected]
    assert changes.count() == 1
    controller._settings.sync()
    saved = QSettings(controller._settings.fileName(), QSettings.IniFormat)
    assert saved.value("input/autoReturnInputSource", type=bool) is not expected
    after = {key: controller._settings.value(key) for key in controller._settings.allKeys()}
    assert {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)} == {"input/autoReturnInputSource"}
    controller.autoReturnInputSource = not expected
    assert updates == [not expected]
    assert changes.count() == 1
    controller.autoReturnInputSource = expected
    assert updates == [not expected, expected]
    assert changes.count() == 2
    assert control.property("checked") is expected
    assert controller._settings.value("input/autoReturnInputSource", type=bool) is expected


def test_historical_undo_records_previous_session_without_reassigning_active_audio(inline_ui, monkeypatch):
    controller, _, _, _, event = inline_ui
    controller._latest_asr_session_id = 12
    controller._inline_input.settled_session_id = 11
    recorded = []
    monkeypatch.setattr(controller._modification_dataset, "record_application", lambda **kw: recorded.append(kw))
    controller._settle_inline_input("undone", "")
    assert recorded[-1]["session_id"] == 11
    assert controller._latest_asr_session_id == 12


def test_final_is_sent_once_and_native_settlement_resumes_audio(inline_ui):
    controller, bridge, _, _, event = inline_ui
    controller._connected = True
    controller._recognition_event.set()
    controller._apply_runtime_update("定稿", True, "", 1)
    assert not controller._recognition_event.is_set()
    count = len(bridge.messages)
    controller._apply_runtime_update("重复定稿", True, "", 1)
    assert len(bridge.messages) == count
    event(phase="dictated", ready=True, raw="定稿", revision=0)
    event("settled", phase="dictated", text="定稿")
    assert controller._recognition_event.is_set()
    assert controller.statusTitle == "已听写"
    controller._apply_runtime_update("重复定稿", True, "", 1)
    assert controller._recognition_event.is_set()


def test_old_result_cannot_rebind_new_sentence_or_close_its_gate(inline_ui):
    controller, bridge, _, _, event = inline_ui
    controller._connected = True
    controller._recognition_event.set()
    controller._apply_runtime_session_started(12)
    count = len(bridge.messages)
    controller._apply_runtime_update("旧句迟到结果", True, "", 11)
    assert controller._latest_asr_session_id == 12
    assert len(bridge.messages) == count
    assert controller._recognition_event.is_set()
    controller._apply_runtime_update("本句", False, "", 12)
    assert bridge.messages[-1]["text"] == "本句"


def test_cancel_ack_reopens_gate_when_audio_end_races_ui_cancellation(inline_ui):
    controller, _, _, _, event = inline_ui
    controller._connected = True
    controller._recognition_event.set()
    controller._apply_runtime_session_started(2)
    event("interrupted", reason="已切换输入框")
    assert controller._cancel_utterance_event.is_set()
    controller._suspend_recognition_for_interaction()  # END already in flight.
    assert not controller._recognition_event.is_set()
    controller._apply_runtime_status("[ASR] END reason=gesture-tap")
    controller._apply_runtime_status("[ASR] CANCELLED reason=user-request")
    assert controller._recognition_event.is_set()


def test_final_asr_error_does_not_reclose_cancelled_recognition_gate(inline_ui):
    controller, _, _, _, _ = inline_ui
    controller._connected = True
    controller._recognition_event.set()
    controller._apply_runtime_session_started(2)
    controller._suspend_recognition_for_interaction()
    controller._apply_runtime_update("", True, "识别服务超时", 2)
    assert controller._recognition_event.is_set()


def test_silent_capture_error_reaches_native_hud_and_releases_next_sentence(inline_ui):
    controller, bridge, requests, _, event = inline_ui
    controller._connected = True
    controller._recognition_event.set()
    controller._apply_runtime_session_started(2)
    controller._suspend_recognition_for_interaction()
    reason = "本句录音全为静音，请检查麦克风或重新连接"
    controller._apply_runtime_update("", True, reason, 2)
    update = bridge.messages[-1]
    assert update["type"] == "update" and update["final"]
    assert update["error"] == reason and update["text"] == ""
    assert controller._recognition_event.is_set()
    assert not requests
    event(phase="dictated", ready=True, raw="", revision=1, error=reason)
    event("settled", phase="dictated", text="", error=reason, revision=1)
    assert controller._inline_input.error == reason
    assert controller._recognition_event.is_set()
    # A fresh utterance cannot inherit the previous failure's closed gate.
    controller._apply_runtime_status("[ASR] START t=2.000s")
    controller._apply_runtime_session_started(3)
    event(phase="listening", ready=True, raw="", revision=0, error="")
    controller._apply_runtime_update("下一句", True, "", 3)
    assert bridge.messages[-1]["text"] == "下一句"
    assert bridge.messages[-1]["error"] == ""


def test_begin_failed_before_session_id_still_retires_that_id(inline_ui):
    controller, _, _, _, event = inline_ui
    event(phase="idle", ready=False, original="", context_complete=False)
    controller._apply_runtime_status("[ASR] START gesture")
    controller._apply_runtime_session_started(12)
    assert 12 in controller._cancelled_asr_session_ids


def test_conversion_uses_sentence_snapshot_and_native_revision(inline_ui):
    controller, bridge, requests, _, event = inline_ui
    event(phase="listening", ready=True, has_composition=True, can_convert=True)
    controller.switchCurrentInputMode()
    assert bridge.messages[-1]["type"] == "convert"
    assert not controller._finish_utterance_event.is_set()
    event(phase="finishing", ready=True, revision=1, edit_requested=True)
    event("finish_audio")
    assert controller._finish_utterance_event.is_set()
    controller._apply_runtime_update("把三点改成四点", True, "", 1)
    assert not requests
    event(phase="editing", ready=True, revision=1, edit_requested=True)
    event("edit_requested", revision=1, instruction="把三点改成四点", original="明天三点开会")
    event("edit_requested", revision=1, instruction="把三点改成四点", original="明天三点开会")
    assert len(requests) == 1
    request = requests[0]
    assert request.target_text == "明天三点开会"
    assert request.raw_text == "把三点改成四点"
    controller._apply_text_processed(TextProcessingResult(request.request_id, 1, "edit", request.raw_text, "明天四点开会", .1, True))
    assert bridge.messages[-1]["type"] == "edit_result"
    assert bridge.messages[-1]["revision"] == 1
    assert bridge.messages[-1]["text"] == "明天四点开会"


@pytest.mark.parametrize("subtask", ["dictation", "modify", "compose", "insert"])
@pytest.mark.parametrize("cleanup,preview", [(True, False), (False, False), (True, True)])
def test_automatic_lane_has_no_conversion_or_speculative_edit(inline_ui, monkeypatch, subtask, cleanup, preview):
    from proximic_ring.text_processing.task_routing import EditPlan
    task = "dictation" if subtask == "dictation" else "edit"
    plan = None if task == "dictation" else EditPlan((subtask,))
    from proximic_ring.text_processing import InputModeRoutingResult
    controller, bridge, requests, _, event = inline_ui
    controller.automaticPolish = preview
    component = controller._inline_input
    routes = []
    context = {"source": "screen_ocr", "status": "ok", "coverage": "visible_only",
               "messages": [{"speaker": "other", "text": "明天有空吗？"}]}
    monkeypatch.setattr(controller._text_processing_worker, "warmup_router", lambda: None)
    monkeypatch.setattr(controller._text_processing_worker, "capture_context", lambda target: context)
    monkeypatch.setattr(controller._text_processing_worker, "submit_routing", routes.append)
    controller.inputRoutingMode = "auto"
    controller.automaticDictationCleanupEnabled = cleanup
    # The setting takes effect at the next native BEGIN.
    event(phase="dictated", ready=True, revision=1, raw="", error="")
    event("settled", phase="dictated", revision=1, text="")
    controller._apply_runtime_status("[ASR] START t=2.000s")
    assert bridge.messages[-1]["type"] == "begin" and bridge.messages[-1]["automatic_mode"]
    # ASR can finish before BEGIN is acknowledged. It must be buffered, not
    # committed as dictation or cancelled when the native acknowledgment lands.
    controller._apply_runtime_update("帮我处理这句话", True, "", 2)
    assert not routes and not requests
    event(phase="listening", ready=True, revision=0, automatic_mode=True, automatic_routing_version=3,
          edit_source_text="明天三点", can_convert=True, has_composition=True)
    assert len(routes) == 1 and routes[0].target_text == "明天三点"
    assert not component.canConvert and not component.canRequestConversion
    before = len(bridge.messages)
    controller.switchCurrentInputMode()
    assert len(bridge.messages) == before
    controller._apply_runtime_update("帮我处理这句话", True, "", 2)
    assert len(routes) == 1 and not requests
    r = routes[0]
    controller._apply_input_mode_routed(InputModeRoutingResult(r.request_id, 2, r.raw_text,
        "dictation" if task == "dictation" else "edit", .1, task_type=task, screen_context=context, edit_plan=plan))
    if task == "dictation" and (preview or not cleanup):
        assert not requests and not controller._automatic_dictations
        assert not controller._pending_mode_routes and not controller._pending_text_requests
        assert bridge.messages[-1]["type"] == "update" and bridge.messages[-1]["final"]
        assert bridge.messages[-1]["automatic_task"] == "dictation"
        assert bridge.messages[-1]["text"] == r.raw_text
        return
    if task != "dictation":
        assert not requests  # The IME still owns the authoritative source.
        assert bridge.messages[-1]["automatic_task"] == task
        event(phase="editing", ready=True, revision=1, edit_requested=True)
        assert "automatic_allow_empty" not in bridge.messages[-1]
        source = ""
        event("edit_requested", revision=1, instruction=r.raw_text, original=source)
    assert len(requests) == 1
    request = requests[0]
    assert request.task_type == task and request.screen_context == context
    assert request.settings.enabled
    assert request.edit_plan == plan
    if plan:
        assert request.target_text == ""
    controller._apply_text_processed(TextProcessingResult(request.request_id, 2, request.mode,
        request.raw_text, "处理后的文字", .1, True, task_type=task))
    assert bridge.messages[-1]["text"] == "处理后的文字"
    assert bridge.messages[-1]["type"] == ("update" if task == "dictation" else "edit_result")


def test_automatic_mode_rejects_old_native_component(inline_ui, monkeypatch):
    controller, bridge, requests, _, event = inline_ui
    monkeypatch.setattr(controller._text_processing_worker, "warmup_router", lambda: None)
    controller.inputRoutingMode = "auto"
    event(phase="dictated", ready=True, revision=1, raw="", error="")
    event("settled", phase="dictated", revision=1, text="")
    controller._apply_runtime_status("[ASR] START t=2.000s")
    event(phase="listening", ready=True, revision=0)
    assert "更新输入法组件" in controller._inline_input.error
    assert not requests


def test_cancel_invalidates_late_model_and_old_connection_events(inline_ui):
    controller, bridge, requests, _, event = inline_ui
    event(phase="editing", ready=True, revision=1, edit_requested=True)
    event("edit_requested", revision=1, instruction="修改", original="明天三点开会")
    request = requests[0]
    controller.cancelCurrentUtterance()
    assert bridge.messages[-1]["type"] == "cancel"
    event(phase="dictated", ready=True, revision=2, edit_requested=False)
    event("settled", phase="dictated", revision=2, text="修改")
    count = len(bridge.messages)
    controller._apply_text_processed(TextProcessingResult(request.request_id, 1, "edit", "修改", "不能应用", .1, True))
    assert len(bridge.messages) == count
    component = controller._inline_input
    component._accept({"type": "state", "epoch": "old-connection", "ready": False, "phase": "error"})
    assert component.ready
    event("interrupted", reason="manual_input")
    assert controller._cancel_utterance_event.is_set()


def test_missing_input_method_stops_sentence_without_accessibility(inline_ui):
    controller, bridge, requests, _, event = inline_ui
    event(phase="idle", ready=False, original="", context_complete=False)
    count = len(bridge.messages)
    controller._apply_runtime_status("[ASR] START t=2.000s")
    assert controller._cancel_utterance_event.is_set()
    assert controller._inline_input._view["phase"] == "error"
    assert len(bridge.messages) == count


def test_cancel_live_dictation_discards_audio_and_late_final(inline_ui):
    controller, bridge, _, _, event = inline_ui
    controller._connected = True
    controller._recognition_event.set()
    controller._apply_runtime_update("正在说", False, "", 1)
    controller.cancelCurrentUtterance()
    event(phase="undone", ready=True, revision=1)
    event("finish_audio")
    event("settled", phase="undone", revision=1, text="")
    assert controller._cancel_utterance_event.is_set()
    assert not controller._finish_utterance_event.is_set()
    count = len(bridge.messages)
    controller._apply_runtime_update("取消后的结果", True, "", 1)
    assert len(bridge.messages) == count
    assert controller._recognition_event.is_set()


def test_final_reaches_editor_before_history_refresh(inline_ui):
    from types import SimpleNamespace
    import numpy as np

    controller, bridge, _, _, _ = inline_ui
    controller._modification_dataset.record_audio(1, np.zeros(320, np.float32))
    notified = []
    controller._voiceHistorySaved.connect(lambda _: notified.append(
        any(message.get("type") == "update" and message.get("final") for message in bridge.messages)))
    controller._publish_update(SimpleNamespace(session_id=1, text="定稿", is_final=True, error=""))
    assert notified == [True]
    assert controller.voiceHistoryCount == 1
    assert controller.recentVoiceHistoryEntries == controller.voiceHistoryEntries[:10]


def test_publish_duplicate_final_does_not_suspend_recognition_again(inline_ui):
    from types import SimpleNamespace
    controller, _, _, _, event = inline_ui
    controller._connected = True
    controller._recognition_event.set()
    controller._apply_runtime_update("定稿", True, "", 1)
    event(phase="dictated", ready=True, raw="定稿", revision=0)
    event("settled", phase="dictated", text="定稿")
    controller._publish_update(SimpleNamespace(session_id=1, text="重复", is_final=True, error=""))
    assert controller._recognition_event.is_set()


def test_listening_feedback_waits_for_input_method_confirmation(inline_ui, monkeypatch):
    from test_input_source_activation import FakeSource
    controller, _, _, _, event = inline_ui
    inline = controller._inline_input
    monkeypatch.setattr(inline, '_foreground_identity', lambda: ('test.editor', 123))
    inline._source_switch_factory = FakeSource
    controller._apply_runtime_status("[ASR] START gesture t=2.000s")
    assert controller.statusTitle == "正在准备"
    inline._source_activation.event.emit({'event': 'selected', 'already_selected': True})
    event(phase='idle', ready=True, utterance_id='', application='test.editor')
    event(phase="listening", ready=True, raw="", revision=0)
    assert controller.statusTitle == "听写 · 可以说话"
    event(phase="finishing", ready=True, raw="", revision=0)
    assert controller.statusTitle == "正在定稿"
    assert not controller._cancel_utterance_event.is_set()


def test_native_interrupt_reports_reason_and_discards_late_asr(inline_ui):
    controller, bridge, _, _, event = inline_ui
    reason = "应用结束了当前输入组合"
    event("interrupted", reason=reason, lifecycle_event="commit_composition")
    assert controller._cancel_utterance_event.is_set()
    assert controller.statusTitle == "听写已停止"
    assert reason in controller.statusDetail
    assert "INPUT_METHOD_CANCEL" in controller.logText
    assert reason in controller.logText
    count = len(bridge.messages)
    controller._apply_runtime_update("迟到的语音不能输入", False, "", 1)
    assert len(bridge.messages) == count
    controller._interrupt_inline_audio()
    assert controller.logText.count("[EVENT INPUT_METHOD_CANCEL]") == 1


def test_context_reply_does_not_cancel_confirmed_listening(inline_ui):
    controller, _, _, _, event = inline_ui
    event(phase="listening", ready=True, raw="", revision=0,
          request_id="asr-context", original="明天三点开会", selection=[6, 0], context_complete=True)
    assert not controller._cancel_utterance_event.is_set()
    assert controller.statusTitle == "听写 · 可以说话"


def test_missing_input_method_reports_blocked_status(inline_ui):
    controller, _, _, _, event = inline_ui
    event(phase="idle", ready=False, original="", context_complete=False)
    controller._apply_runtime_status("[ASR] START gesture t=2.000s")
    assert controller.statusKind == "error"
    assert "文本框" in controller.statusDetail
    assert "INPUT_METHOD_CANCEL" in controller.logText


def test_permission_warning_updates_and_settings_remain_usable(inline_ui, monkeypatch):
    from PySide6.QtCore import QObject, QMetaObject, QPointF
    from PySide6.QtQuick import QQuickItem
    from PySide6.QtTest import QTest
    from proximic_ring.platforms.macos.mac_permissions import MacPermissionError, PermissionState
    import proximic_ring.ui.permissions.mac_permissions_controller as permission_module
    controller, _, _, root, _ = inline_ui
    monitor = controller.inlineInput.permissions
    state = PermissionState(True, False)
    monitor._reader = lambda: state
    monitor.report_error(MacPermissionError(state))
    root.resize(940, 700)
    root.show()
    QTest.qWait(80)
    banner = root.findChild(QQuickItem, 'accessibilityPermissionWarning')
    card = root.findChild(QQuickItem, 'voiceInputCard')
    assert banner.isVisible() and banner.height() >= 36
    assert banner.mapToItem(card, QPointF()).y() + banner.height() < card.height()
    assert root.grabWindow().save('/private/tmp/proximic-permission-warning.png')
    assert root.findChild(QObject, 'inputMethodSetupButton') is None
    assert banner.property('actionText') == ''
    QMetaObject.invokeMethod(root.findChild(QObject, 'runtimeSettingsButton'), 'click')
    QTest.qWait(80)
    dialog = root.findChild(QObject, 'runtimeSettingsDialog')
    assert dialog.property('visible')
    assert dialog.property('currentPage') == 0
    assert '按键控制' in root.findChild(QObject, 'settingsAccessibilityHint').property('text')
    scroll = root.findChild(QQuickItem, 'runtimeSettingsScroll')
    # The Figma preferences shell has a fixed header and close control, with
    # the remaining space available to scroll instead of a completion footer.
    top = scroll.mapToScene(QPointF()).y()
    assert top >= dialog.property('y') + dialog.property('topPadding')
    assert top + scroll.height() <= dialog.property('y') + dialog.property('height') - dialog.property('bottomPadding')
    pos = scroll.mapToScene(QPointF())
    assert pos.y() >= 0 and pos.y() + scroll.height() < root.height()
    calls = []
    monkeypatch.setattr(permission_module, 'request_post_event_access', lambda: calls.append('request'))
    monkeypatch.setattr(permission_module.QDesktopServices, 'openUrl', lambda url: calls.append(url.toString()) or True)
    assert not calls
    QMetaObject.invokeMethod(root.findChild(QObject, 'settingsAccessibilityButton'), 'click')
    QTest.qWait(30)
    assert calls == ['request', 'x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility']
    assert root.grabWindow().save('/private/tmp/proximic-permission-settings.png')
    # The permission reader runs on a worker. Wait for its prior generation
    # before requesting a new value; a fixed sleep races refresh coalescing.
    for _ in range(200):
        if not monitor.checking:
            break
        QTest.qWait(5)
    state = PermissionState(True, True)
    monitor.refresh()
    for _ in range(200):
        if not monitor.checking:
            break
        QTest.qWait(5)
    assert not monitor.checking
    assert not banner.isVisible()
    assert root.findChild(QObject, 'settingsAccessibilityStatus').property('text') == '已开启'
    QMetaObject.invokeMethod(dialog, 'close')


def test_permission_settings_are_compact_and_never_start_preview_capture(inline_ui, monkeypatch, tmp_path):
    from PySide6.QtCore import QObject, QMetaObject, Qt
    from PySide6.QtTest import QTest
    from proximic_ring.desktop import screen_preview_check
    from proximic_ring.ui.permissions import mac_permissions_controller as permissions
    controller, _, _, root, _ = inline_ui
    monitor = controller.inlineInput.permissions
    monkeypatch.setattr(permissions, "read_screen_capture_access", lambda: False)
    monkeypatch.setattr(permissions, "request_screen_capture_access", lambda: pytest.fail("no passive prompt"))
    monkeypatch.setattr(screen_preview_check, "verify_screen_preview", lambda _: pytest.fail("no passive capture"))
    root.resize(940,700); root.show()
    dialog = root.findChild(QObject,"runtimeSettingsDialog")
    QMetaObject.invokeMethod(dialog,"open"); QTest.qWait(100)
    QTest.qWait(50)
    assert dialog.property("currentPage") == 0
    assert "未开启" in root.findChild(QObject, "screenRecordingPermissionStatus").property("text")
    import os
    shots = Path(os.environ.get('MYTHLINK_SCREENSHOT_DIR', str(tmp_path)))
    shots.mkdir(parents=True, exist_ok=True)
    assert root.grabWindow().save(str(shots/'screen-permission-940.png'))
    for name in ("verifyScreenPreviewButton", "refreshScreenRecordingPermissionsButton", "copyPermissionDiagnosticsButton", "permissionApplicationPath"):
        assert root.findChild(QObject, name) is None
    assert not monitor.screenPreviewBusy
    calls = []
    monkeypatch.setattr(permissions, "request_screen_capture_access", lambda: calls.append("request"))
    monkeypatch.setattr(permissions.QDesktopServices, "openUrl", lambda url: calls.append(url.toString()) or True)
    QMetaObject.invokeMethod(root.findChild(QObject, "openScreenRecordingPermissionsButton"), "click")
    for _ in range(100):
        QTest.qWait(10)
        if not monitor.screenRecordingRequesting:
            break
    assert calls == ["request", "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"]
    assert dialog.property("visible") and dialog.property("currentPage") == 0
    assert root.findChild(QObject, "settingsPage6") is None
    monkeypatch.setattr(permissions, "read_screen_capture_access", lambda: True)
    monitor._screen_setup_pending = True
    monitor._on_application_state(Qt.ApplicationActive)
    QTest.qWait(30)
    assert root.findChild(QObject, "screenRecordingPermissionStatus").property("text") == "已开启"
    assert not monitor.screenPreviewBusy
    QMetaObject.invokeMethod(dialog,"close"); QTest.qWait(150)


@pytest.mark.parametrize('nested_ack', [False, True])
def test_gesture_asr_starts_only_after_native_begin_ack(inline_ui, monkeypatch, nested_ack):
    from test_input_source_activation import FakeSource
    from proximic_ring.asr.controller import ProximityASRController
    from test_asr_controller import StreamingRecorder
    import numpy as np
    controller, bridge, _, _, event = inline_ui
    inline = controller._inline_input
    controller._recognition_event.set()
    monkeypatch.setattr(inline, '_foreground_identity', lambda: ('test.editor', 123))
    inline._source_switch_factory = FakeSource
    controller._gesture_input_preparation_enabled = True
    sink = StreamingRecorder()
    gate = ProximityASRController(sink, start_on_gesture=True, on_state=controller._apply_runtime_status)
    prepare = lambda callback: controller._prepare_inline_gesture_start(callback, controller._disconnect_event)
    assert gate.request_gesture_toggle(prepare) == 'start'
    gate.process(np.ones(320, dtype=np.float32), [])
    assert not sink.started and controller.statusTitle == '正在准备'
    inline._source_activation.event.emit({'event': 'selected', 'already_selected': False})
    gate.process(np.ones(320, dtype=np.float32), [])
    assert not sink.started
    event(phase='idle', ready=True, utterance_id='', application='test.editor')
    gate.process(np.ones(320, dtype=np.float32), [])
    assert not sink.started
    if nested_ack:
        def lookup():
            monkeypatch.setattr(inline, '_foreground_identity', lambda: ('test.editor', 123))
            event(phase='listening', ready=True, raw='', revision=0)
            return ('test.editor', 123)
        monkeypatch.setattr(inline, '_foreground_identity', lookup)
        inline._refresh_activation()
    else:
        event(phase='listening', ready=True, raw='', revision=0)
    utterance = inline._utterance_id
    begins = sum(m['type'] == 'begin' for m in bridge.messages)
    gate.process(np.ones(320, dtype=np.float32), [])
    assert len(sink.started) == 1 and inline._utterance_id == utterance
    assert sum(m['type'] == 'begin' for m in bridge.messages) == begins
    assert controller.statusTitle == '听写 · 可以说话'
    assert controller._pending_inline_audio_start is None
    assert not controller._cancel_utterance_event.is_set()


@pytest.mark.parametrize('reason', ['cancel', 'timeout', 'old_connection'])
def test_preparing_gesture_rejects_cancelled_or_stale_start(inline_ui, monkeypatch, reason):
    from test_input_source_activation import FakeSource
    import threading
    controller, _, _, _, _ = inline_ui
    inline = controller._inline_input
    controller._recognition_event.set()
    monkeypatch.setattr(inline, '_foreground_identity', lambda: ('test.editor', 123))
    inline._source_switch_factory = FakeSource
    answers = []
    connection = threading.Event() if reason == 'old_connection' else controller._disconnect_event
    controller._prepare_inline_gesture_start(answers.append, connection)
    if reason == 'cancel':
        controller._prepare_inline_gesture_start(None, connection)
    elif reason == 'timeout':
        inline._reply_timed_out()
    assert answers == [False]
    controller._inline_gesture_start_ready()
    assert answers == [False] and not controller._inline_audio_prepared


def test_gesture_audio_start_cannot_restart_a_retired_native_sentence(inline_ui):
    controller, bridge, _, _, _ = inline_ui
    controller._gesture_input_preparation_enabled = True
    controller._inline_audio_prepared = "obsolete-utterance"
    count = len(bridge.messages)
    controller._apply_runtime_status("[ASR] START gesture t=2.000s")
    assert controller._cancel_utterance_event.is_set()
    assert len(bridge.messages) == count
    assert "输入法连接已变化" in controller.statusDetail


def _recording_test_begin_edit(controller, event, requests):
    from types import SimpleNamespace
    import numpy as np
    controller._connected = True
    controller._apply_runtime_update("扩写", False, "", 1)
    dataset = controller._modification_dataset
    dataset.record_audio(1, np.zeros(1600, dtype=np.float32))
    dataset.record_asr_update(SimpleNamespace(session_id=1, text="扩写", is_final=True, error=None))
    event(phase="finishing", ready=True, edit_requested=True, revision=0)
    event(phase="editing", ready=True, edit_requested=True, revision=1, edit_context_available=True)
    event("edit_requested", instruction="扩写", original="原文", revision=1, edit_context_available=True)
    assert requests
    return requests[-1]


def _recording_test_record(controller, session_id=1):
    import json
    dataset = controller._modification_dataset
    return json.loads(dataset._interaction_path(dataset._session_interactions[session_id]).read_text())


@pytest.mark.parametrize("error", ["模型超时", "编辑原文读取不一致，已保留听写"])
def test_recorded_inline_fallback_is_edit_failure(inline_ui, error):
    from proximic_ring.text_processing import TextProcessingResult
    controller, _, requests, _, event = inline_ui
    request = _recording_test_begin_edit(controller, event, requests)
    model_error = error if error == "模型超时" else None
    controller._apply_text_processed(TextProcessingResult(request.request_id, 1, "edit", "扩写", "模型结果", .1, True, error=model_error))
    event(phase="dictated", ready=True, revision=2, edit_requested=False)
    event("settled", phase="dictated", text="扩写", revision=2, error=error)
    record = _recording_test_record(controller)
    assert record["mode"]["training_target"] == "edit"
    assert record["outcome"]["status"] == "apply_failed"
    assert record["outcome"]["error"] == error
    assert record["llm"]["requests"][0]["status"] == ("failed" if model_error else "completed")


@pytest.mark.parametrize("termination", ["cancel", "undo", "interrupted", "disconnect", "close"])
def test_recorded_inline_cancellation_finishes_model_request(inline_ui, termination):
    from proximic_ring.text_processing import TextProcessingResult
    controller, bridge, requests, _, event = inline_ui
    request = _recording_test_begin_edit(controller, event, requests)
    if termination == "close":
        controller._close_voice_history()
    elif termination == "disconnect":
        event("disconnected")
    elif termination == "interrupted":
        event("interrupted", reason="手动输入")
    else:
        phase = "undone" if termination == "undo" else "dictated"
        event(phase=phase, ready=True, revision=2, edit_requested=False)
        event("settled", phase=phase, text="扩写" if phase == "dictated" else "", revision=2, error="")
    count = len(bridge.messages)
    controller._apply_text_processed(TextProcessingResult(request.request_id, 1, "edit", "扩写", "迟到结果", .1, True))
    assert len(bridge.messages) == count
    record = _recording_test_record(controller)
    assert record["mode"]["selected"] == "edit"
    assert record["mode"]["training_target"] != "dictation"
    assert record["outcome"]["status"] in {"cancelled", "undone", "apply_failed"}
    assert record["llm"]["requests"][0]["status"] == "cancelled"
    assert record["llm"]["requests"][0]["completed_at"]
    assert not controller._inline_requests


def test_conversion_cancel_before_model_starts_is_still_recorded_as_edit(inline_ui):
    controller, _, requests, _, event = inline_ui
    controller._apply_runtime_update("扩写", False, "", 1)
    event(phase="finishing", ready=True, edit_requested=True)
    event(phase="finishing", ready=True, edit_requested=False, revision=1)
    event(phase="dictated", ready=True, edit_requested=False, revision=1)
    event("settled", phase="dictated", text="扩写", error="", revision=1)
    assert not requests
    record = _recording_test_record(controller)
    assert record["mode"]["selected"] == "edit"
    assert record["outcome"]["status"] == "cancelled"


def test_conversion_failure_before_model_starts_keeps_edit_class(inline_ui):
    controller, _, requests, _, event = inline_ui
    controller._apply_runtime_update("扩写", False, "", 1)
    event(phase="finishing", ready=True, edit_requested=True)
    event(phase="dictated", ready=True, edit_requested=False, revision=1)
    event("settled", phase="dictated", text="扩写", error="当前输入框未提供可读的编辑原文，已保留听写", revision=1)
    record = _recording_test_record(controller)
    assert not requests
    assert record["mode"]["selected"] == "edit"
    assert record["mode"]["training_target"] == "edit"
    assert record["outcome"]["status"] == "apply_failed"


def test_undo_applied_edit_restoring_instruction_keeps_edit_mode(inline_ui):
    from proximic_ring.text_processing import TextProcessingResult
    controller, _, requests, _, event = inline_ui
    request = _recording_test_begin_edit(controller, event, requests)
    controller._apply_text_processed(TextProcessingResult(request.request_id, 1, "edit", "扩写", "结果", .1, True))
    event(phase="edited", ready=True, revision=1)
    event("settled", phase="edited", text="结果", revision=1, error="")
    assert _recording_test_record(controller)["outcome"]["status"] == "applied"
    event(phase="dictated", ready=True, revision=2, edit_requested=False)
    event("settled", phase="dictated", text="扩写", revision=2, error="")
    record = _recording_test_record(controller)
    assert record["mode"]["selected"] == "edit"
    assert record["mode"]["training_target"] is None
    assert record["outcome"]["status"] == "undone"
    assert record["llm"]["requests"][0]["status"] == "completed"


def test_removed_floating_ui_has_no_windows_settings_or_timers(inline_ui):
    from PySide6.QtCore import QObject
    from PySide6.QtTest import QTest
    controller, _, _, root, event = inline_ui
    controller._transcript_active = True
    controller._transcript_primary_text = "测试状态更新不会创建旧浮窗" * 100
    controller.transcriptChanged.emit()
    controller.interactionChanged.emit()
    QTest.qWait(20)
    for name in ("legacyTranscriptLoader", "legacyAppliedActionLoader", "transcriptOverlay",
                 "appliedActionOverlay", "asrOverlayText", "cancelUtteranceButton",
                 "undoAppliedButton", "appliedActionDragSpace", "appliedOverlayStyleCombo",
                 "appliedOverlayDurationSlider"):
        assert root.findChild(QObject, name) is None
    for name in ("_hide_overlay_timer", "_processing_mode_correction_timer",
                 "_applied_action_hide_timer", "_applied_target_timer", "appliedOverlayStyle",
                 "appliedOverlayDurationSeconds", "beginAppliedOverlayDrag"):
        assert not hasattr(controller, name)
    controller._reset_transcript_for_device_boundary()
    assert not controller._transcript_active
    assert root.findChild(QObject, "associationRecommendationOverlay") is not None


@pytest.mark.parametrize("end_gesture", ["tap", "snap", "double-index-pinch", "swipe-right"])
def test_configured_end_gesture_finishes_automatic_sentence_and_routes_once(inline_ui, monkeypatch, end_gesture):
    from dataclasses import replace
    from types import SimpleNamespace
    c, bridge, requests, _, event = inline_ui
    routes = []
    monkeypatch.setattr(c._text_processing_worker, "warmup_router", lambda: None)
    monkeypatch.setattr(c._text_processing_worker, "capture_context", lambda target: {})
    monkeypatch.setattr(c._text_processing_worker, "submit_routing", routes.append)
    c.inputRoutingMode = "auto"
    if end_gesture != "swipe-right":
        c._gesture_bindings = replace(c._gesture_bindings, end=(end_gesture, ""))
    saved = c._gesture_bindings
    event(phase="dictated", ready=True, revision=1, raw="", error="")
    event("settled", phase="dictated", revision=1, text="")
    c._apply_runtime_status("[ASR] START t=2.000s")
    event(phase="listening", ready=True, revision=0, automatic_mode=True, automatic_routing_version=3,
          edit_source_text="旧文本")
    # The live mapping, not the physical name 'tap', owns the audio endpoint.
    assert c._ring_gestures.filter(SimpleNamespace(name=end_gesture), True, c._disconnect_event, skip_stroke=True)
    c._apply_runtime_status(f"[ASR] END reason=gesture-{end_gesture}")
    assert bridge.messages[-1]["type"] == "finish"
    assert not requests and not routes
    c._apply_runtime_update("把旧文本改成新文本", True, "", 2)
    c._apply_runtime_update("把旧文本改成新文本", True, "", 2)
    assert len(routes) == 1 and routes[0].router_backend == "clef" and not requests
    assert c._gesture_bindings is saved


def test_automatic_mode_rejects_four_class_native_protocol(inline_ui, monkeypatch):
    c, _, requests, _, event = inline_ui
    monkeypatch.setattr(c._text_processing_worker, "warmup_router", lambda: None)
    c.inputRoutingMode = "auto"
    event(phase="dictated", ready=True, revision=1, raw="", error="")
    event("settled", phase="dictated", revision=1, text="")
    c._apply_runtime_status("[ASR] START t=2.000s")
    event(phase="listening", ready=True, revision=0, automatic_mode=True)
    assert "更新输入法组件" in c._inline_input.error and not requests


def test_automatic_progress_and_finish_preserve_session_guards(inline_ui, monkeypatch):
    c, bridge, requests, root, event = inline_ui
    monkeypatch.setattr(c._text_processing_worker, 'warmup_router', lambda: None)
    monkeypatch.setattr(c._text_processing_worker, 'capture_context', lambda target: {})
    c.inputRoutingMode = 'auto'
    event(phase='dictated', ready=True, revision=1, raw='', error='')
    event('settled', phase='dictated', revision=1, text='')
    c._apply_runtime_status('[ASR] START t=2.000s')
    event(phase='listening', ready=True, revision=0, automatic_mode=True, automatic_routing_version=3,
          edit_source_text='原文', has_composition=True)
    inline = c._inline_input
    assert not inline.canConvert and not inline.canPolish
    c._apply_voice_action('edit')
    assert bridge.messages[-1]['type'] == 'finish'
    assert not requests
    assert inline.automatic_progress('routing')
    event(phase='finishing', ready=True, automatic_stage='routing')
    assert inline.status == '正在判断'
    assert inline.automatic_progress('routed', ('polish', 'translate'))
    event(phase='finishing', ready=True, automatic_stage='routed', automatic_tasks=['polish', 'translate'])
    assert inline.status == '正在润色、翻译'
    event(phase='editing', ready=True, automatic_stage='generating', automatic_tasks=['polish', 'translate'])
    assert inline.status == '正在编辑 · 润色、翻译'
    event(phase='edited', ready=True, awaiting_readback=True)
    assert inline.status == '正在写入'
    event(phase='interrupted', ready=True, awaiting_readback=False)
    before = len(bridge.messages)
    assert not inline.automatic_progress('generating', ('modify',))
    assert len(bridge.messages) == before


def test_clef_settings_surface_is_in_service_settings(inline_ui, monkeypatch):
    from PySide6.QtCore import QObject, QMetaObject, Q_ARG
    from PySide6.QtTest import QTest
    c, _, _, root, event = inline_ui
    for name in ('clefServerHost', 'clefPublicPort', 'clefConnectButton'):
        assert root.findChild(QObject, name) is not None
    for name in ('clefSshHost', 'clefSshPort', 'clefSshUser', 'clefSshKey', 'clefServicePort'):
        assert root.findChild(QObject, name) is None
    assert c.clefConnection.config == dict(host='', port=20031)
    assert root.findChild(QObject, 'clefPublicPort').property('text') == '20031'
    root.show()
    QMetaObject.invokeMethod(root, 'showAdvancedSettings', Q_ARG('QVariant', 4))
    QTest.qWait(200)
    QMetaObject.invokeMethod(root.findChild(QObject, 'modelToolsButton'), 'clicked')
    root.grabWindow()
    QTest.qWait(250)
    assert root.findChild(QObject, 'clefServerHost').property('visible')
    assert root.findChild(QObject, 'clefServerHost').window().grabWindow().save('/private/tmp/mythlink-clef-public-settings.png')
    host = root.findChild(QObject, 'clefServerHost')
    port = root.findChild(QObject, 'clefPublicPort')
    button = root.findChild(QObject, 'clefConnectButton')
    host.setProperty('text', 'public.example')
    port.setProperty('text', '20032')
    QMetaObject.invokeMethod(button, 'clicked')
    assert '先结束当前语音处理' in c.clefConnection.status
    assert c.clefConnection.config['host'] == ''
    event(phase='idle', ready=True)
    # The fixture closes the worker and its router; use a fresh transport for this click.
    from proximic_ring.text_processing.clef_connection import ClefConnection, ConnectedClefRouter
    connection = ClefConnection(c.clefConnection.connection.settings,
                                on_status=c.clefConnection._statusReceived.emit)
    monkeypatch.setattr(c.clefConnection, 'connection', connection)
    monkeypatch.setattr(c.clefConnection, 'router', ConnectedClefRouter(connection))
    checks = []
    monkeypatch.setattr(c.clefConnection.connection, 'check',
                        lambda: checks.append(c.clefConnection.connection.endpoint()))
    monkeypatch.setattr(c.clefConnection.router, 'classify', lambda *a: checks.append(a))
    QMetaObject.invokeMethod(button, 'clicked')
    for _ in range(100):
        if not c.clefConnection.busy:
            break
        QTest.qWait(10)
    assert '连接成功' in c.clefConnection.status
    assert c.clefConnection.config == dict(host='public.example', port=20032)
    assert checks == ['http://public.example:20032/v1/systemone', ('连接测试', '', {})]
    connection.close()


def test_retry_uses_original_request_and_labels_each_history_attempt(inline_ui, monkeypatch):
    from dataclasses import replace
    from proximic_ring.voice.history_details import history_details
    c, bridge, requests, _, event = inline_ui
    original_request = _recording_test_begin_edit(c, event, requests)
    inline = c._inline_input
    source = inline._utterance_id
    c._apply_text_processed(TextProcessingResult(original_request.request_id, 1, "edit", "扩写", "旧结果", .1, True))
    event(phase="edited", ready=True, revision=1)
    event("settled", phase="edited", text="旧结果", revision=1)
    # A different audio session is now current. The old source is explicit in the native receipt.
    inline.begin(); inline.bind_session(2)
    c._latest_asr_session_id = 2
    event(phase="dictated", ready=True, revision=3, has_composition=False, awaiting_readback=False,
          edit_retry_version=1, can_retry_edit=True, retry_source_utterance_id=source, edit_requested=False)
    monkeypatch.setattr(c, "_inline_edit_options", lambda _: pytest.fail("retry gathered new context"))
    monkeypatch.setattr(c, "_voice_llm_settings", lambda _: pytest.fail("retry used new model settings"))
    assert inline.canRetryEdit
    inline.retry_edit()
    assert bridge.messages[-1]["type"] == "retry_edit"
    event(phase="editing", ready=True, revision=4, edit_requested=True, retry_source_utterance_id=source)
    event("edit_requested", revision=4, instruction="扩写", original="原文", source_utterance_id=source, retry_edit=True)
    retried = requests[-1]
    assert len(requests) == 2 and retried.request_id != original_request.request_id
    assert retried == replace(original_request, request_id=retried.request_id, reexecuted=True)
    c._apply_text_processed(TextProcessingResult(retried.request_id, 1, "edit", "扩写", "新结果", .1, True))
    event(phase="edited", ready=True, revision=4, retry_source_utterance_id=source)
    event("settled", phase="edited", text="新结果", revision=4, source_utterance_id=source)
    record = _recording_test_record(c)
    assert [r["reexecuted"] for r in record["llm"]["requests"]] == [False, True]
    assert [r["candidate_text"] for r in record["llm"]["requests"]] == ["旧结果", "新结果"]
    assert c._modification_dataset.load_entries()[0]["reexecuted"] is True
    details = history_details(Path("/private/tmp"), record)
    attempts = next(section["items"] for section in details["sections"] if section["key"] == "edit_result")
    rows = {row["key"]: row for row in attempts}
    assert not rows["llm_0"]["description"]
    assert rows["llm_1"]["description"] == "重新执行的编辑请求"


@pytest.mark.parametrize("routing_mode", ["auto", "manual_routed_edit"])
def test_retry_keeps_original_route_plan_and_prepared_ocr(inline_ui, monkeypatch, routing_mode):
    from dataclasses import replace
    from proximic_ring.text_processing.task_routing import EditPlan
    from proximic_ring.text_processing.context_preparation import PreparedContext
    c, _, requests, _, event = inline_ui
    context = {"status": "ok", "context": "当时的上文"}
    future = PreparedContext()
    plan = EditPlan(("polish", "modify")) if routing_mode == "auto" else None
    monkeypatch.setattr(c, "_inline_edit_options", lambda _: dict(
        task_type="edit" if routing_mode == "auto" else "", edit_plan=plan,
        routing_mode=routing_mode, screen_context=future))
    first = _recording_test_begin_edit(c, event, requests)
    c._apply_text_processed(TextProcessingResult(first.request_id, 1, "edit", "扩写", "结果", .1, True,
                                                 model_input={"screen_context": context}))
    inline = c._inline_input
    source = inline._utterance_id
    context["context"] = "后来上文"
    monkeypatch.setattr(c, "_inline_edit_options", lambda _: pytest.fail("retry classified again or captured new context"))
    event(phase="editing", ready=True, revision=4, edit_requested=True, retry_source_utterance_id=source)
    event("edit_requested", revision=4, instruction="扩写", original="原文", source_utterance_id=source, retry_edit=True)
    retried = requests[-1]
    assert retried.routing_mode == routing_mode and retried.edit_plan == plan
    assert retried.screen_context.done() and retried.screen_context.result()["context"] == "当时的上文"
    assert replace(retried, request_id=first.request_id, screen_context=future, reexecuted=False) == first


def test_retry_interruption_finishes_original_history_attempt(inline_ui):
    c, _, requests, _, event = inline_ui
    first = _recording_test_begin_edit(c, event, requests)
    c._apply_text_processed(TextProcessingResult(first.request_id, 1, "edit", "扩写", "结果", .1, True))
    event(phase="edited", ready=True, revision=1)
    event("settled", phase="edited", text="结果", revision=1)
    assert not c._inline_unsettled_edits
    event(phase="editing", ready=True, revision=3, edit_requested=True)
    event("edit_requested", revision=3, instruction="扩写", original="原文", retry_edit=True)
    assert c._inline_unsettled_edits == {1}
    event("interrupted", reason="输入框已切换")
    record = _recording_test_record(c)
    assert record["llm"]["requests"][-1]["reexecuted"] is True
    assert record["llm"]["requests"][-1]["status"] == "cancelled"
    assert record["outcome"]["status"] == "cancelled"
    assert not c._inline_input._edit_replays


def test_late_edit_result_cannot_restore_a_cleared_replay_snapshot(inline_ui):
    c, _, requests, _, event = inline_ui
    first = _recording_test_begin_edit(c, event, requests)
    # Native already advanced to another revision but its settlement is still in transit.
    event(phase="dictated", ready=True, revision=2, edit_requested=False)
    c._apply_text_processed(TextProcessingResult(first.request_id, 1, "edit", "扩写", "过期", .1, True))
    assert not c._inline_input._edit_replays

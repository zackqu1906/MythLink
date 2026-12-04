"""Settings status reflects grants and on-disk IME versions, without requesting either."""
import json
import os
from pathlib import Path
import plistlib
import shutil
import time

import pytest
from PySide6.QtCore import QCoreApplication, QObject, QMetaObject, QPointF, QUrl, Q_ARG
from PySide6.QtGui import QClipboard, QDesktopServices, QFileOpenEvent
from PySide6.QtTest import QTest

from proximic_ring.platforms.macos.mac_permissions import PermissionState
from proximic_ring.voice.ime import input_method_install as installer_module
from test_inline_ui import inline_ui
from test_input_method_installer import installer, bundle, stamp
from test_ui_figma_redesign import click
from test_ui_shell import visual_child


@pytest.fixture(autouse=True)
def use_test_installer_at_startup(installer, monkeypatch):
    value, _, _ = installer
    monkeypatch.setattr(installer_module, "InputMethodInstaller", lambda: value)


def wait_for_version(component, expected):
    for _ in range(250):
        if component.inputMethodVersion["state"] == expected and not component._checking_input_method:
            return
        QTest.qWait(10)
        time.sleep(.002)  # Give the Python installer/probe thread a turn.
    pytest.fail(f"Expected {expected}, got {component.inputMethodVersion}")


def enable_rime(component, path):
    stamp(path, MythlinkRimeKeyboardSettings=True)
    dictionary = path / "Contents/Resources/Rime/default.yaml"
    dictionary.parent.mkdir(parents=True)
    dictionary.write_text("fixture")
    component.refreshInputMethodVersion()
    wait_for_version(component, "current")


def test_keyboard_settings_share_one_sidebar_category_and_keep_independent_tabs(inline_ui, installer, monkeypatch):
    controller, _, _, root, _ = inline_ui
    value, _, calls = installer
    settings = controller.inlineInput.keyboardPreferences
    preferences = {
        "MythlinkRimeKeyboardMode": "english",
        "MythlinkRimeLastChineseMode": "wubi",
        "MythlinkRimeEnglishToggleEnabled": False,
    }
    monkeypatch.setattr(settings, "_get", preferences.get)
    def write(entries):
        preferences.update(entries)
        return True
    monkeypatch.setattr(settings, "_write", write)
    bundle(value.destination, installer_module.BUNDLE_ID, "voice-only")
    root.resize(940, 700)
    root.show()
    dialog = root.findChild(QObject, "runtimeSettingsDialog")
    QTest.qWait(35)
    assert QMetaObject.invokeMethod(dialog, "open")
    for _ in range(30):
        if dialog.property("opened"):
            break
        QTest.qWait(15)
    assert dialog.property("opened")
    assert dialog.property("selectedCategory") == "general"
    categories = dialog.property("categories")
    if hasattr(categories, "toVariant"):
        categories = categories.toVariant()
    assert [category["key"] for category in categories if category["key"].startswith("keyboard")] == ["keyboard"]
    for name in ("settingsKeyboardInputEntry", "keyboardInputSettingsTab", "keyboardAiSettingsButton"):
        entry = visual_child(root.contentItem(), name)
        assert entry is None or not entry.property("visible")

    enable_rime(controller.inlineInput, value.destination)
    pane = root.findChild(QObject, "keyboardInputSettings")
    ai_pane = root.findChild(QObject, "keyboardAiSettings")
    overview = root.findChild(QObject, "settingsPage0")
    entry = visual_child(root.contentItem(), "settingsKeyboardInputEntry")
    assert entry.property("visible") and not entry.property("checked")
    assert visual_child(root.contentItem(), "keyboardInputSettingsTab") is None
    assert visual_child(root.contentItem(), "keyboardAiSettingsButton") is None
    assert not pane.property("visible") and not ai_pane.property("visible")

    click(root, "settingsKeyboardInputEntry")
    input_tab = visual_child(root.contentItem(), "keyboardInputSettingsTab")
    ai_tab = visual_child(root.contentItem(), "keyboardAiSettingsButton")
    assert dialog.property("selectedCategory") == overview.property("expandedSection") == "keyboard"
    assert entry.property("checked") and input_tab.property("checked") and not ai_tab.property("checked")
    assert input_tab.property("visible") and ai_tab.property("visible")
    assert pane.property("visible") and not ai_pane.property("visible")
    assert input_tab.mapToScene(QPointF()).x() > entry.mapToScene(QPointF(entry.width(), 0)).x()
    click(root, "keyboardAiSettingsButton")
    assert dialog.property("selectedCategory") == "keyboard"
    assert overview.property("expandedSection") == "keyboardAi"
    assert entry.property("checked") and ai_tab.property("checked") and not input_tab.property("checked")
    assert ai_pane.property("visible") and not pane.property("visible")
    click(root, "settingsKeyboardInputEntry")
    assert overview.property("expandedSection") == "keyboardAi" and ai_tab.property("checked")
    polish = ai_pane.findChild(QObject, "keyboardPolishSwitch")
    screen_context = ai_pane.findChild(QObject, "keyboardPolishScreenContextSwitch")
    screen_context_key = "MythlinkRimeKeyboardPolishScreenContextEnabled"
    assert not polish.property("checked") and not settings.polish_enabled()
    assert screen_context.property("visible") and not screen_context.property("checked")
    assert not settings.polish_screen_context_enabled() and screen_context_key not in preferences
    assert QMetaObject.invokeMethod(screen_context, "click")
    assert preferences[screen_context_key] is True
    assert screen_context.property("checked") and settings.polish_screen_context_enabled()
    assert not polish.property("checked") and not settings.polish_enabled()
    assert QMetaObject.invokeMethod(polish, "click")
    assert preferences["MythlinkRimeKeyboardPolishEnabled"] is True
    assert polish.property("checked") and settings.polish_enabled()
    assert QMetaObject.invokeMethod(polish, "click")
    assert preferences["MythlinkRimeKeyboardPolishEnabled"] is False
    assert not polish.property("checked") and not settings.polish_enabled()

    assert entry.property("visible") and ai_tab.property("visible")
    model_button = ai_pane.findChild(QObject, "keyboardModelPickerSetup")
    assert model_button.property("visible") and QMetaObject.invokeMethod(model_button, "clicked")
    assert dialog.property("selectedCategory") == "advanced" and dialog.property("opened")
    catalog = root.findChild(QObject, "modelCatalog")
    assert catalog.property("visible") and catalog.property("focusKind") == "llm"
    for kind, provider_ids in {"asr": ("streaming_sensevoice", "funasr_nano", "volcengine", "bailian"),
                               "llm": ("bailian", "volcengine", "openai", "local")}.items():
        for provider_id in provider_ids:
            logo = visual_child(catalog, f"modelProviderLogo_{kind}_{provider_id}Image")
            assert logo is not None and logo.property("visible")
    assert not ai_pane.property("visible") and visual_child(root.contentItem(), "keyboardAiSettingsButton") is None
    assert entry.property("visible") and not entry.property("checked")
    click(root, "settingsKeyboardInputEntry")
    input_tab = visual_child(root.contentItem(), "keyboardInputSettingsTab")
    ai_tab = visual_child(root.contentItem(), "keyboardAiSettingsButton")
    assert overview.property("expandedSection") == "keyboard" and input_tab.property("checked")
    click(root, "keyboardAiSettingsButton")
    assert screen_context.property("checked") and settings.polish_screen_context_enabled()
    assert QMetaObject.invokeMethod(screen_context, "click")
    assert preferences[screen_context_key] is False
    assert not screen_context.property("checked") and not settings.polish_screen_context_enabled()
    click(root, "keyboardInputSettingsTab")
    assert dialog.property("selectedCategory") == overview.property("expandedSection") == "keyboard"
    assert entry.property("checked") and input_tab.property("checked") and not ai_tab.property("checked")
    assert pane.property("visible") and not ai_pane.property("visible")
    assert pane.findChild(QObject, "keyboardPolishSwitch") is None
    assert pane.findChild(QObject, "keyboardPolishScreenContextSwitch") is None
    scheme = pane.findChild(QObject, "keyboardSchemeSelect")
    language = pane.findChild(QObject, "keyboardEnglishShortcutSelect")
    assert scheme.property("currentValue") == "wubi"
    assert language.property("currentValue") == "disabled"
    preferences["MythlinkRimeEnglishToggleEnabled"] = True
    settings.refresh()
    assert language.property("currentValue") == "controlShiftSpace"
    del preferences["MythlinkRimeEnglishToggleEnabled"]
    settings.refresh()
    assert language.property("currentValue") == "shift"
    codes = pane.findChild(QObject, "wubiShowCodesSwitch")
    assert codes.property("visible") and not codes.property("checked")
    assert QMetaObject.invokeMethod(codes, "click")
    assert codes.property("checked") and preferences["MythlinkRimeWubiShowCodes"] is True
    assert QMetaObject.invokeMethod(codes, "click")
    assert not codes.property("checked") and preferences["MythlinkRimeWubiShowCodes"] is False
    for control, index in ((scheme, 2), (language, 1)):
        assert QMetaObject.invokeMethod(control, "activated", Q_ARG(int, index))
    assert preferences["MythlinkRimeKeyboardMode"] == "english"
    assert preferences["MythlinkRimeLastChineseMode"] == "doublePinyin"
    assert not codes.property("visible")
    assert preferences["MythlinkRimeEnglishShortcut"] == "controlShiftSpace"
    assert language.property("currentValue") == "controlShiftSpace"

    shortcuts = (
        ("keyboardPageMinusPlusCheck", "MythlinkRimePageMinusPlus"),
        ("keyboardPageBracketsCheck", "MythlinkRimePageBrackets"),
        ("keyboardSecondThirdCheck", "MythlinkRimeSelectSecondThird"),
        ("keyboardFourthFifthCheck", "MythlinkRimeSelectFourthFifth"),
    )
    controls = [pane.findChild(QObject, name) for name, _ in shortcuts]
    assert all(control is not None and control.property("visible") for control in controls)

    def checked_shortcuts():
        return [control.property("checked") for control in controls]

    assert checked_shortcuts() == [True, False, False, False]
    for control, (_, key) in zip(controls[1:], shortcuts[1:]):
        assert QMetaObject.invokeMethod(control, "click")
        assert preferences[key] is True
    assert checked_shortcuts() == [True, True, True, True]
    for index, (control, (_, key)) in enumerate(zip(controls, shortcuts)):
        assert QMetaObject.invokeMethod(control, "click")
        assert preferences[key] is False
        assert checked_shortcuts() == [other != index for other in range(len(controls))]
        assert QMetaObject.invokeMethod(control, "click")
        assert preferences[key] is True

    for _, key in shortcuts:
        preferences.pop(key)
    preferences.update(MythlinkRimePageShortcut="brackets", MythlinkRimeCandidateShortcut="punctuation")
    settings.refresh()
    assert checked_shortcuts() == [True, True, True, True]
    for index in (1, 3):
        assert QMetaObject.invokeMethod(controls[index], "click")
        assert preferences[shortcuts[index][1]] is False
    settings.refresh()
    assert checked_shortcuts() == [True, False, True, False]

    assert [str(value.helper), "keyboard-settings"] not in calls
    assert QMetaObject.invokeMethod(pane.findChild(QObject, "keyboardVocabularyButton"), "click")
    QTest.qWait(40)
    library = root.findChild(QObject, "personalHotwordSettings")
    assert library.property("visible") and library.property("keyboardAvailable")
    assert root.property("currentPage") == root.property("hotwordPage")


def test_keyboard_link_handles_cold_launch_and_ignores_unrelated_urls(inline_ui, installer, monkeypatch):
    from proximic_ring.ui.voice.keyboard_input_settings import KeyboardSettingsLink

    controller, _, _, root, _ = inline_ui
    value, _, _ = installer
    bundle(value.destination, installer_module.BUNDLE_ID, "keyboard")
    enable_rime(controller.inlineInput, value.destination)
    monkeypatch.setattr(controller.inlineInput.keyboardPreferences, "_get", lambda key: None)
    app = QCoreApplication.instance()
    root.show()
    link = KeyboardSettingsLink(app)
    try:
        unrelated = QFileOpenEvent(QUrl("mythlink://settings/other"))
        assert not link.eventFilter(app, unrelated)
        QCoreApplication.sendEvent(app, QFileOpenEvent(QUrl("mythlink://settings/keyboard")))
        assert not root.findChild(QObject, "keyboardInputSettings").property("visible")
        link.set_handler(root.showKeyboardSettings)
        QTest.qWait(20)
        dialog = root.findChild(QObject, "runtimeSettingsDialog")
        input_tab = visual_child(root.contentItem(), "keyboardInputSettingsTab")
        ai_tab = visual_child(root.contentItem(), "keyboardAiSettingsButton")
        assert dialog.property("selectedCategory") == "keyboard"
        assert input_tab.property("checked") and not ai_tab.property("checked")
        assert root.findChild(QObject, "keyboardInputSettings").property("visible")
        ai_pane = root.findChild(QObject, "keyboardAiSettings")
        assert not ai_pane.property("visible")
        click(root, "keyboardAiSettingsButton")
        assert ai_tab.property("checked") and ai_pane.property("visible")
        QCoreApplication.sendEvent(app, QFileOpenEvent(QUrl("mythlink://settings/keyboard")))
        assert dialog.property("selectedCategory") == "keyboard"
        assert input_tab.property("checked") and not ai_tab.property("checked")
        assert root.findChild(QObject, "keyboardInputSettings").property("visible")
        assert not ai_pane.property("visible")
    finally:
        app.removeEventFilter(link)


@pytest.mark.parametrize("size", [(1200, 780), (940, 700)])
def test_status_is_left_of_action_and_recovers_from_missing_permissions_and_old_version(
    inline_ui, installer, monkeypatch, tmp_path, size
):
    controller, bridge, _, root, _ = inline_ui
    value, _, calls = installer
    bundle(value.destination, installer_module.BUNDLE_ID, 'old', ('0.9.0', '1'))
    monitor = controller.inlineInput.permissions
    QTest.qWait(30)
    monitor._timer.stop()
    monitor._generation += 1
    monitor._checking = False
    monkeypatch.setattr(monitor, "refresh", lambda: None)
    monkeypatch.setattr(monitor, "refreshScreenRecording", lambda: None)
    monitor._checked = monitor._screen_checked = True
    monitor._state = PermissionState(False, False)
    monitor._screen_access = False
    monitor._device_access = dict(bluetooth=False, microphone=False)
    monitor.changed.emit()
    messages = list(bridge.messages)
    root.resize(*size)
    root.show()
    QMetaObject.invokeMethod(root, "showSettings", Q_ARG("QVariant", 6))
    QTest.qWait(180)
    assert root.findChild(QObject, "runtimeSettingsDialog").property("selectedCategory") == "devices"
    assert root.findChild(QObject, "settingsPage0").property("expandedSection") == "permissions"

    def item(name):
        result = root.findChild(QObject, name)
        assert result is not None, name
        return result

    pairs = [
        ("systemAuthorizationStatus", "permissionSetupButton", "未开启"),
        ("settingsAccessibilityStatus", "settingsAccessibilityButton", "未开启"),
        ("inputMethodVersionStatus", "settingsInputMethodButton", "待更新"),
        ("screenRecordingPermissionStatus", "openScreenRecordingPermissionsButton", "未开启"),
        ("settingsBluetoothStatus", "settingsBluetoothButton", "未开启"),
        ("settingsMicrophoneStatus", "settingsMicrophoneButton", "未开启"),
    ]
    version_detail = item('inputMethodInstallationMessage')
    assert '已安装：0.9.0 (1)' in version_detail.property('text')
    assert '随应用提供：1.0.0 (1)' in version_detail.property('text')
    assert version_detail.property('visible')
    assert item('settingsAppVersion').property('text') == controller.appVersion
    for name, button_name, text in pairs:
        label, button = item(name), item(button_name)
        assert label.property("text") == text
        assert label.property("color").name() == "#76520b"
        point = label.mapToItem(button, QPointF())
        assert point.x() + label.width() < 0
        assert point.y() + label.height() / 2 == pytest.approx(button.height() / 2, abs=1)
        right = button.mapToScene(QPointF(button.width(), 0)).x()
        assert 0 < right <= root.width()
    shots = Path(os.environ.get("MYTHLINK_SCREENSHOT_DIR", str(tmp_path)))
    shots.mkdir(parents=True, exist_ok=True)
    root.grabWindow().save(str(shots / f"status-pending-{size[0]}.png"))
    flick = item('runtimeSettingsScroll').property('contentItem')
    offset = version_detail.mapToItem(flick, QPointF()).y()
    flick.setProperty('contentY', flick.property('contentY') + offset - flick.height() / 2)
    QTest.qWait(40)
    position = version_detail.mapToItem(flick, QPointF()).y()
    assert 0 <= position < position + version_detail.height() <= flick.height()
    root.grabWindow().save(str(shots / f"input-version-{size[0]}.png"))
    assert not calls and bridge.messages == messages
    # A partial grant must stay yellow; only all four grants turn the summary green.
    monitor._device_access["bluetooth"] = True
    monitor.changed.emit()
    assert item("systemAuthorizationStatus").property("text") == "部分开启"
    assert item("systemAuthorizationStatus").property("color").name() == "#76520b"
    monitor._state = PermissionState(True, True)
    monitor._screen_access = True
    monitor._device_access["microphone"] = True
    monitor.changed.emit()
    target = value.destination / 'Contents/Info.plist'
    target.write_bytes((value.source / 'Contents/Info.plist').read_bytes())
    controller.inlineInput.refreshInputMethodVersion()
    wait_for_version(controller.inlineInput, 'current')
    for name, _, _ in pairs:
        assert item(name).property("text") == ("已是最新版" if name == "inputMethodVersionStatus" else "已开启")
        assert item(name).property("color").name() == "#16703f"
    QTest.qWait(40)
    root.grabWindow().save(str(shots / f"status-ready-{size[0]}.png"))
    assert calls and all(call == [str(value.helper), "status"] for call in calls)
    assert bridge.messages == messages
    # A newer installed build opens input-source settings instead of the older installer.
    info = plistlib.loads(target.read_bytes())
    info['CFBundleVersion'] = '2'
    target.write_bytes(plistlib.dumps(info))
    controller.inlineInput.refreshInputMethodVersion()
    wait_for_version(controller.inlineInput, 'newer')
    assert item("inputMethodVersionStatus").property("text") == "已是更高版本"
    assert item("settingsInputMethodButton").property("text") == "输入设置"
    QMetaObject.invokeMethod(item("runtimeSettingsDialog"), "close")


def test_update_completion_rereads_version_even_when_the_installer_reports_success(inline_ui, installer):
    controller, _, _, _, _ = inline_ui
    value, _, calls = installer
    bundle(value.destination, installer_module.BUNDLE_ID, 'old', ('0.9.0', '1'))
    component = controller.inlineInput
    component.refreshInputMethodVersion()
    assert component.inputMethodVersion['state'] == 'outdated'
    # Completion text alone cannot turn a still-old component green.
    component._installation_finished("已安装并启用")
    assert component.inputMethodVersion['state'] == 'outdated'
    (value.destination / 'Contents/Info.plist').write_bytes((value.source / 'Contents/Info.plist').read_bytes())
    component._installation_finished("已安装并启用")
    wait_for_version(component, 'current')
    assert calls and all(call == [str(value.helper), "status"] for call in calls)


@pytest.mark.parametrize("size", [(1200, 780), (940, 700)])
def test_home_reports_old_input_method_and_clears_notice_after_real_update(
    inline_ui, installer, tmp_path, size
):
    controller, _, _, root, event = inline_ui
    value, state, calls = installer
    bundle(value.destination, installer_module.BUNDLE_ID, 'old', ('0.9.0', '1'))
    root.resize(*size)
    root.setProperty('currentPage', 0)
    root.show()
    QTest.qWait(100)
    notice = root.findChild(QObject, 'homeInputMethodNotice')
    button = root.findChild(QObject, 'homeInputMethodNoticeButton')
    assert notice.property('visible') and '待更新' in notice.property('message')
    assert button.property('visible') and button.property('text') == '立即更新'
    position = button.mapToScene(QPointF())
    assert 0 <= position.x() and position.x() + button.width() <= root.width()
    assert 0 <= position.y() and position.y() + button.height() <= root.height()
    shots = Path(os.environ.get('MYTHLINK_SCREENSHOT_DIR', str(tmp_path)))
    shots.mkdir(parents=True, exist_ok=True)
    assert root.grabWindow().save(str(shots / f'home-input-method-update-{size[0]}.png'))
    # Home uses the same installer guard and explains why a live input blocks updating.
    dialog = root.findChild(QObject, 'runtimeSettingsDialog')
    QMetaObject.invokeMethod(button, 'click')
    assert not controller.inlineInput.installing
    assert '先结束当前语音' in notice.property('message')
    assert not calls and not dialog.property('visible')
    QMetaObject.invokeMethod(root.findChild(QObject, 'runtimeSettingsButton'), 'click')
    QTest.qWait(160)
    assert dialog.property('visible')
    click(root, "settingsPermissionsEntry")
    assert dialog.property("selectedCategory") == "devices"
    assert root.findChild(QObject, "settingsPage0").property("expandedSection") == "permissions"
    assert root.findChild(QObject, 'settingsInputMethodButton').property('visible')
    QMetaObject.invokeMethod(dialog, 'close')
    QTest.qWait(160)
    controller.inlineInput._installing = True
    controller.inlineInput._installation_message = '正在更新输入法…'
    controller.inlineInput.changed.emit()
    assert not button.property('enabled')
    assert button.property('text') == '处理中…'
    assert notice.property('message') == '正在更新输入法…'
    controller.inlineInput._installation_finished('安装未完成：测试更新失败')
    assert button.property('enabled') and '测试更新失败' in notice.property('message')
    # A success message alone must not hide a still-outdated installed bundle.
    controller.inlineInput._installation_finished('已安装并启用')
    assert notice.property('visible')
    # Exercise the actual installer worker: rollback on failure, then a successful retry.
    event(phase='idle', ready=False)
    for failure in ('register', ''):
        state['fail'] = failure
        QMetaObject.invokeMethod(button, 'click')
        assert controller.inlineInput.installing
        assert not button.property('enabled')
        assert button.property('text') == '处理中…'
        assert notice.property('message') == controller.inlineInput.installationMessage
        for _ in range(250):
            QTest.qWait(10)
            time.sleep(.002)
            if not controller.inlineInput.installing:
                break
        assert not controller.inlineInput.installing and not dialog.property('visible')
        assert button.property('enabled')
        if failure:
            assert notice.property('visible')
            assert '安装未完成' in notice.property('message')
            assert 'test registration failure' in notice.property('message')
            assert (value.destination / 'marker').read_text() == 'old'
        else:
            wait_for_version(controller.inlineInput, 'current')
            assert not notice.property('visible')
            assert (value.destination / 'marker').read_text() == 'new'
    assert calls
    calls.clear()
    # Returning home also catches an installation changed outside this window.
    root.setProperty('currentPage', 1)
    target = value.destination / 'Contents/Info.plist'
    info = plistlib.loads(target.read_bytes())
    info['CFBundleVersion'] = '2'
    target.write_bytes(plistlib.dumps(info))
    root.setProperty('currentPage', 0)
    wait_for_version(controller.inlineInput, 'newer')
    assert not notice.property('visible')
    root.setProperty('currentPage', 1)
    shutil.rmtree(value.destination)
    root.setProperty('currentPage', 0)
    assert notice.property('visible') and '尚未安装' in notice.property('message')
    assert button.property('visible') and button.property('text') == '立即安装'
    assert notice.property('message') == '语音输入法尚未安装。'
    assert calls and all(call == [str(value.helper), "status"] for call in calls)


def test_manual_activation_opens_settings_and_refreshes_after_user_returns(inline_ui, installer, monkeypatch):
    controller, _, _, root, event = inline_ui
    value, state, calls = installer
    component = controller.inlineInput
    event(phase="idle", ready=False)
    state["enabled"] = False
    root.setProperty("currentPage", 0)
    root.show()
    component.installInputMethod()
    wait_for_version(component, "activation_pending")
    assert "已安装，待启用" == component.inputMethodVersion["text"]
    assert "已安装并启用" not in component.installationMessage
    notice = root.findChild(QObject, "homeInputMethodNotice")
    assert notice.property("visible") and "注销" in notice.property("message")
    assert "IME-MODE-DISABLED" in component.inputMethodVersion["detail"]
    copied = []
    monkeypatch.setattr(QClipboard, "setText", lambda _, text: copied.append(json.loads(text)))
    copy_button = root.findChild(QObject, "copyInputMethodInstallDiagnostics")
    QMetaObject.invokeMethod(copy_button, "click")
    report = copied[-1]["last_install"]
    assert report["code"] == "IME-MODE-DISABLED"
    assert copied[-1]["current_check"]["code"] == report["code"]
    assert json.loads(controller._settings.value("diagnostics/lastIMEInstall")) == report
    click(root, "runtimeSettingsButton")
    click(root, "settingsPermissionsEntry")
    button = root.findChild(QObject, "settingsInputMethodButton")
    assert button.property("visible") and button.property("text") == "打开键盘设置"
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    QMetaObject.invokeMethod(button, "click")
    assert opened == ["x-apple.systempreferences:com.apple.Keyboard-Settings.extension"]
    # Returning from System Settings checks the mode without reinstalling.
    calls.clear()
    state["enabled"] = True
    component.refreshInputMethodVersion()
    wait_for_version(component, "current")
    assert not notice.property("visible")
    assert not component.installationMessage
    assert component.copyInstallDiagnostics()
    assert copied[-1]["last_install"] == report and copied[-1]["current_check"]["current"]
    assert calls and all(call == [str(value.helper), "status"] for call in calls)

"""Local account, three-row history, and the shared Figma preferences shell."""
import os
from pathlib import Path
import sys

import pytest
from PySide6.QtCore import QObject, QMetaObject, QPoint, QPointF, QSettings, Qt, QCoreApplication
from PySide6.QtGui import QGuiApplication, QWheelEvent
from PySide6.QtTest import QTest, QSignalSpy

from test_inline_ui import inline_ui
from test_ui_figma_redesign import click
from test_ui_shell import visual_child
from test_ui_voice_page import seed_history


def screenshot(root, tmp_path, name):
    folder = Path(os.environ.get("MYTHLINK_SCREENSHOT_DIR", str(tmp_path)))
    folder.mkdir(parents=True, exist_ok=True)
    assert root.grabWindow().save(str(folder / name))


def preference_control(root, name, *, required=True):
    item = visual_child(root.contentItem(), name) or root.findChild(QObject, name)
    if required:
        assert item is not None, name
    return item


def preference_visible(root, name):
    item = preference_control(root, name, required=False)
    return item is not None and item.property("visible")


def click_preference(root, name, scroll=None):
    item = preference_control(root, name)
    assert item.property("visible"), name
    if scroll is not None:
        y = item.mapToItem(scroll, QPointF()).y()
        if y < 0 or y + item.height() > scroll.height():
            offset = scroll.property("contentY") + y
            maximum = max(0, scroll.property("contentHeight") - scroll.height())
            scroll.setProperty("contentY", max(0, min(offset, maximum)))
            QTest.qWait(30)
    point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
    assert 0 <= point.x() < root.width() and 0 <= point.y() < root.height(), name
    QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, point)


@pytest.mark.parametrize("size", [(1200, 780), (940, 700)])
def test_local_login_accepts_unvalidated_text_persists_and_signs_out(inline_ui, tmp_path, size):
    from proximic_ring.ui.shared.local_profile import LocalProfile
    controller, bridge, _, root, event = inline_ui
    event(phase="idle", ready=True)
    root.resize(*size); root.show(); click(root, "mainNav0")
    before = list(bridge.messages)
    settings = {k: controller._settings.value(k) for k in controller._settings.allKeys()}
    click(root, "accountEntryButton"); QTest.qWait(160)
    screenshot(root, tmp_path, f"login-{size[0]}.png")
    name = root.findChild(QObject, "accountNameField")
    email = root.findChild(QObject, "accountEmailField")
    name.setProperty("text", "<测试用户> 无需验证")
    email.setProperty("text", "随意填写，不是邮箱")
    click(root, "accountSaveButton"); QTest.qWait(120)
    assert controller.localProfile.signedIn
    assert root.findChild(QObject, "accountHeaderName").property("text") == "<测试用户> 无需验证"
    assert root.findChild(QObject, "accountHeaderEmail").property("text") == "随意填写，不是邮箱"
    restored = LocalProfile(QSettings(controller._settings.fileName(), QSettings.IniFormat))
    assert restored.signedIn and restored.email == controller.localProfile.email
    header = root.findChild(QObject, "accountEntryButton")
    assert header.width() == 212 and header.height() == 48
    for label, height in [("accountHeaderName", 24), ("accountHeaderEmail", 22)]:
        item = root.findChild(QObject, label)
        assert item.width() == 164 and item.height() == height
    screenshot(root, tmp_path, f"signed-in-home-{size[0]}.png")
    click(root, "accountEntryButton"); QTest.qWait(160)
    screenshot(root, tmp_path, f"account-filled-{size[0]}.png")
    click(root, "accountEditButton")
    name.setProperty("text", "未保存的名字")
    QMetaObject.invokeMethod(root.findChild(QObject, "runtimeSettingsDialog"), "close")
    click(root, "accountEntryButton"); QTest.qWait(120)
    assert name.property("text") == controller.localProfile.displayName
    click(root, "accountSignOutButton"); QTest.qWait(120)
    assert not controller.localProfile.signedIn
    assert root.findChild(QObject, "accountHeaderName").property("text") == "登录"
    assert {k: controller._settings.value(k) for k in controller._settings.allKeys()} == settings
    assert bridge.messages == before


@pytest.mark.parametrize("size", [(1200, 780), (940, 700)])
def test_sidebar_mouse_navigation_keeps_one_preferences_window_open(inline_ui, size):
    controller, bridge, _, root, event = inline_ui
    event(phase="idle", ready=True)
    root.resize(*size); root.show(); root.setProperty("currentPage", 1)
    QTest.qWait(100)
    shell = root.findChild(QObject, "runtimeSettingsDialog")
    sidebar = preference_control(root, "preferencesSidebarScroll")
    content = preference_control(root, "runtimeSettingsScroll").property("contentItem")
    settings = preference_control(root, "settingsPage0")
    showing = QSignalSpy(shell.aboutToShow)
    hiding = QSignalSpy(shell.aboutToHide)
    before = list(bridge.messages)

    for entry, category, nav in [("sidebarAccountButton", "account", "preferencesNav0"),
                                 ("runtimeSettingsButton", "general", "preferencesNav1"),
                                 ("helpButton", "help", "preferencesNav2")]:
        click_preference(root, entry)
        QTest.qWait(200)
        assert shell.property("opened") and shell.property("selectedCategory") == category
        assert preference_control(root, nav).property("checked")
        opened, closed = showing.count(), hiding.count()
        # Real pointer events must reach the sidebar even with the modal content
        # mounted. No opacity animation or overlay teardown during page changes.
        for target, target_nav in [("account", "preferencesNav0"), ("help", "preferencesNav2"),
                                   ("help", "preferencesNav2"), ("general", "preferencesNav1")]:
            click_preference(root, target_nav, sidebar)
            for _ in range(8):
                QTest.qWait(20)
                assert shell.property("opened") and shell.property("opacity") == 1
                assert shell.property("selectedCategory") == target
                assert showing.count() == opened and hiding.count() == closed
            assert preference_control(root, target_nav).property("checked")
        click_preference(root, "settingsAudioEntry", sidebar)
        QTest.qWait(50)
        assert shell.property("selectedCategory") == "audio"
        assert preference_control(root, "settingsAudioGroup").property("visible")
        click_preference(root, "settingsVoiceNotesEntry", content)
        assert shell.property("selectedCategory") == "audio"
        assert settings.property("expandedSection") == "notes"
        assert preference_control(root, "settingsAudioEntry").property("checked")
        assert preference_control(root, "settingsVoiceNotesEntry").property("checked")
        assert preference_control(root, "voiceNotesSettings").property("visible")
        click_preference(root, "settingsPermissionsEntry", sidebar)
        assert shell.property("selectedCategory") == "devices"
        assert preference_control(root, "settingsPermissionsEntry").property("checked")
        assert not preference_control(root, "settingsAudioGroup").property("visible")
        assert not preference_control(root, "voiceNotesSettings").property("visible")
        permissions_available = sys.platform == "darwin" or controller.inlineInput.windowsInputMethodSetup
        assert preference_visible(root, "systemPermissionsTab") == permissions_available
        assert preference_control(root, "settingsPermissionsGroup").property("visible") == permissions_available
        assert settings.property("expandedSection") == ("permissions" if permissions_available else "firmware")
        assert showing.count() == opened and hiding.count() == closed
        click_preference(root, "settingsApplyButton")
        QTest.qWait(160)
        assert not shell.property("visible")
    assert bridge.messages == before


@pytest.mark.parametrize("size", [(1200, 780), (940, 700), (940, 560)])
def test_settings_and_help_details_keep_the_same_popup_during_navigation(inline_ui, tmp_path, size):
    controller, bridge, _, root, event = inline_ui
    event(phase="idle", ready=True)
    root.resize(*size); root.show(); QTest.qWait(100)
    click(root, "runtimeSettingsButton"); QTest.qWait(160)
    shell = root.findChild(QObject, "runtimeSettingsDialog")
    showing, hiding = QSignalSpy(shell.aboutToShow), QSignalSpy(shell.aboutToHide)
    geometry = tuple(shell.property(p) for p in ("x", "y", "width", "height"))
    messages = list(bridge.messages)
    settings = {k: controller._settings.value(k) for k in controller._settings.allKeys()}
    scroll = preference_control(root, "runtimeSettingsScroll")
    sidebar = preference_control(root, "preferencesSidebarScroll")
    flick = scroll.property("contentItem")

    def navigate(name, scroll=None):
        click_preference(root, name, scroll)
        # Observe the whole transition, including the first frame. Checking only
        # the settled result missed the old close/reopen flash.
        for _ in range(10):
            assert shell.property("opened") and shell.property("opacity") == 1
            assert showing.count() == hiding.count() == 0
            assert tuple(shell.property(p) for p in ("x", "y", "width", "height")) == geometry
            QTest.qWait(16)

    for tab in ("settingsFirmwareEntry", "settingsBrowserEntry", "systemPermissionsTab",
                "settingsVoiceNotesEntry", "keyboardAiSettingsButton"):
        assert visual_child(sidebar, tab) is None
    navigate("settingsPermissionsEntry", sidebar)
    devices = preference_control(root, "settingsPermissionsEntry")
    overview = preference_control(root, "settingsPage0")
    tabs = [("firmware", "settingsFirmwareEntry", "bundledFirmwareVersion"),
            ("browser", "settingsBrowserEntry", "browserExtensionSettings"),
            ("permissions", "systemPermissionsTab", "settingsPermissionsGroup")]
    assert preference_visible(root, "settingsBrowserEntry") == (sys.platform == "darwin")
    for section, tab, page in tabs:
        if not preference_visible(root, tab):
            continue
        navigate(tab, flick)
        assert shell.property("selectedCategory") == "devices" and devices.property("checked")
        assert overview.property("expandedSection") == section
        assert preference_control(root, tab).property("checked")
        for _, _, page_body in tabs:
            assert preference_control(root, page_body).property("visible") == (page_body == page)
        if section == "browser":
            screenshot(root, tmp_path, f"browserExtensionSettings-in-place-{size[0]}x{size[1]}.png")

    pages = [("agent", "settingsAgentEntry", "settingsAgentGroup"),
             ("records", "settingsRecordsEntry", "recordsAndExportsSection"),
             ("gesture", "settingsGesturesEntry", "settingsPage2"),
             ("advanced", "advancedSettingsButton", "advancedSettingsPage")]
    for category, entry, page in pages:
        navigate(entry, sidebar)
        assert shell.property("selectedCategory") == category
        assert preference_control(root, entry).property("checked")
        for _, _, content in pages:
            assert preference_control(root, content).property("visible") == (content == page)
        assert preference_control(root, "settingsAgentEntry").property("visible")
        assert not preference_visible(root, "settingsBrowserEntry")
        screenshot(root, tmp_path, f"{page}-in-place-{size[0]}x{size[1]}.png")

    sidebar_point = sidebar.mapToScene(QPointF())
    sidebar_y = sidebar.property("contentY")
    navigate("modelProviderCard_llm_volcengine", flick)
    assert flick.property("contentHeight") > flick.height()
    flick.setProperty("contentY", min(140, flick.property("contentHeight") - flick.height()))
    QTest.qWait(50)
    assert flick.property("contentY") > 0
    assert sidebar.property("contentY") == sidebar_y and sidebar.mapToScene(QPointF()) == sidebar_point
    assert sidebar_point.x() + sidebar.width() < scroll.mapToScene(QPointF()).x()
    scrolled = flick.property("contentY")
    navigate("advancedSettingsButton", sidebar)
    assert flick.property("contentY") == pytest.approx(scrolled, abs=1)

    navigate("preferencesNav2", sidebar)
    navigate("helpCenterButton")
    assert preference_control(root, "helpCenterPage").property("visible")
    screenshot(root, tmp_path, f"help-center-in-place-{size[0]}x{size[1]}.png")
    navigate("helpCenterBackButton")
    assert preference_control(root, "helpPreferencesPage").property("visible")
    navigate("preferencesNav1", sidebar)
    assert shell.property("selectedCategory") == "general"
    assert not root.findChild(QObject, "settingsOverviewBackButton")
    assert not preference_control(root, "advancedSettingsPage").property("visible")
    assert bridge.messages == messages
    assert {k: controller._settings.value(k) for k in controller._settings.allKeys()} == settings


@pytest.mark.parametrize("size", [(1200, 780), (940, 700)])
def test_home_history_fits_three_rows_caps_ten_and_shows_footer(inline_ui, tmp_path, size):
    controller, bridge, _, root, event = inline_ui
    event(phase="idle", ready=True)
    rows = seed_history(controller)
    controller._voice_history_entries = rows + [dict(rows[0], interactionId=f"older-{i}", text=f"更早的记录 {i}") for i in range(8)]
    controller.voiceHistoryChanged.emit()
    root.resize(*size); root.show(); click(root, "mainNav0"); QTest.qWait(150)
    before = list(bridge.messages)
    history = root.findChild(QObject, "homeVoiceHistoryList")
    assert history.property("count") == 10
    assert controller.voiceHistoryModel.rowCount() == 11
    first = [visual_child(history, f"homeVoiceHistoryEntry{i}") for i in range(3)]
    assert all(first)
    assert history.height() == pytest.approx(sum(item.height() for item in first) + 2 * history.property("spacing"))
    assert not first[0].property("compact")
    QMetaObject.invokeMethod(visual_child(first[0], "voiceHistoryCopyButton"), "click")
    assert QGuiApplication.clipboard().text() == rows[0]["candidateText"]
    QMetaObject.invokeMethod(visual_child(first[0], "voiceHistoryDeleteButton"), "click"); QTest.qWait(80)
    confirm = root.findChild(QObject, "deleteHistoryDialog")
    assert confirm.property("visible") and confirm.property("interactionId") == rows[0]["interactionId"]
    QMetaObject.invokeMethod(confirm, "reject"); QTest.qWait(120)
    outer = root.findChild(QObject, "homePage").property("contentItem")
    outer.setProperty("contentY", max(0, outer.property("contentHeight") - outer.height()))
    QTest.qWait(100)
    screenshot(root, tmp_path, f"home-three-rows-{size[0]}.png")
    outer_y = outer.property("contentY")
    position = history.mapToScene(QPointF(history.width()/2, 40))
    event = QWheelEvent(position, QPointF(root.mapToGlobal(position.toPoint())), QPoint(0, -300), QPoint(0, -360), Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False)
    QCoreApplication.sendEvent(root, event); QTest.qWait(150)
    assert history.property("contentY") > 0
    assert outer.property("contentY") == outer_y
    assert bridge.messages == before
    # The limit belongs to Home only; the footer follows the tenth record.
    QMetaObject.invokeMethod(history, "positionViewAtEnd"); QTest.qWait(100)
    last = visual_child(history, "homeVoiceHistoryEntry9")
    assert last.property("entry")["interactionId"] == "older-6"
    assert visual_child(history, "homeVoiceHistoryEntry10") is None
    hint = visual_child(history, "homeHistoryLimitHint")
    assert "最新 10 条" in hint.property("text") and "历史记录" in hint.property("text")
    hint_y = hint.mapToItem(history, QPointF()).y()
    assert 0 <= hint_y < hint_y + hint.height() <= history.height()
    screenshot(root, tmp_path, f"home-ten-records-footer-{size[0]}.png")
    click(root, "homeAllHistoryButton"); QTest.qWait(80)
    assert root.property("currentPage") == 4
    assert controller.filteredVoiceHistoryModel.rowCount() == 11
    click(root, "mainNav0"); QTest.qWait(80)
    # New/deleted records and resize must recalculate the first three rows.
    history.setProperty("contentY", 0)
    controller._voice_history_entries = rows[:1]
    controller.voiceHistoryChanged.emit(); QTest.qWait(100)
    assert history.property("count") == 1
    controller._voice_history_entries = []
    controller.voiceHistoryChanged.emit(); QTest.qWait(100)
    assert history.property("count") == 0
    assert not hint.property("visible")


@pytest.mark.parametrize("size", [(1200, 780), (940, 700)])
def test_preferences_navigation_logs_agent_release_notes_and_startup(inline_ui, tmp_path, monkeypatch, size):
    from proximic_ring.ui.shared.startup import LoginRegistration
    controller, bridge, _, root, event = inline_ui
    controller.startup._registration = LoginRegistration(home=tmp_path, platform="darwin", frozen=False)
    controller.startup.refresh()
    event(phase="idle", ready=True)
    root.resize(*size); root.show()
    before = list(bridge.messages)
    click(root, "runtimeSettingsButton"); QTest.qWait(150)
    settings = root.findChild(QObject, "runtimeSettingsDialog")
    assert settings.property("selectedCategory") == "general"
    screenshot(root, tmp_path, f"preferences-settings-{size[0]}.png")
    toggle = root.findChild(QObject, "launchAtLoginSwitch")
    QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, toggle.mapToScene(QPointF(toggle.width()/2, toggle.height()/2)).toPoint())
    assert controller.startup.enabled and toggle.property("checked")
    QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, toggle.mapToScene(QPointF(toggle.width()/2, toggle.height()/2)).toPoint())
    assert not controller.startup.enabled and not toggle.property("checked")
    def reject_startup(_enabled):
        raise PermissionError("test write denied")
    monkeypatch.setattr(controller.startup._registration, "set_enabled", reject_startup)
    QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, toggle.mapToScene(QPointF(toggle.width()/2, toggle.height()/2)).toPoint())
    assert not toggle.property("checked") and not controller.startup.enabled
    assert "无法修改" in controller.startup.error
    click(root, "settingsRecordsEntry")
    assert settings.property("selectedCategory") == "records"
    click(root, "runtimeLogButton"); QTest.qWait(150)
    assert root.findChild(QObject, "runtimeLogDialog").property("visible")
    assert settings.property("visible")
    QMetaObject.invokeMethod(root.findChild(QObject, "runtimeLogDialog"), "close")
    QTest.qWait(100)
    assert settings.property("opened")
    click(root, "settingsAgentEntry"); QTest.qWait(120)
    assert root.findChild(QObject, "settingsAgentGroup").property("visible")
    screenshot(root, tmp_path, f"preferences-agent-{size[0]}.png")
    click(root, "preferencesNav2"); QTest.qWait(150)
    help_dialog = root.findChild(QObject, "helpPreferencesPage")
    assert help_dialog.property("visible") and settings.property("visible")
    assert settings.property("selectedCategory") == "help"
    screenshot(root, tmp_path, f"preferences-help-{size[0]}.png")
    click(root, "releaseNotesButton"); QTest.qWait(150)
    assert root.findChild(QObject, "releaseNotesDialog").property("visible")
    assert controller.appVersion in root.findChild(QObject, "releaseNotesVersion").property("text")
    screenshot(root, tmp_path, f"release-notes-{size[0]}.png")
    QMetaObject.invokeMethod(root.findChild(QObject, "releaseNotesDialog"), "close")
    click(root, "preferencesNav0"); QTest.qWait(150)
    assert root.findChild(QObject, "accountPreferencesPage").property("visible")
    assert not help_dialog.property("visible")
    assert bridge.messages == before

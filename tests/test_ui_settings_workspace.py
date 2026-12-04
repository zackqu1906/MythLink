"""Exercise the source window's shared sidebar and flat settings routes."""
import sys

import pytest
from PySide6.QtCore import QCoreApplication, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest

from test_inline_ui import inline_ui
from test_ui_shell import visual_child


def item(root, name):
    result = visual_child(root.contentItem(), name) or root.findChild(QObject, name)
    assert result is not None, name
    return result


def press(root, name):
    button = item(root, name)
    assert button.isVisible() and button.isEnabled(), name
    center = button.mapToScene(QPointF(button.width() / 2, button.height() / 2)).toPoint()
    QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, center)
    QTest.qWait(60)


@pytest.mark.parametrize("size", [(1024, 720), (940, 630)])
def test_account_menu_and_shared_routes(inline_ui, size):
    controller, bridge, _, root, _ = inline_ui
    root.resize(*size)
    root.show()
    root.openWork(0)
    QTest.qWait(80)
    sidebar = item(root, "mainSidebar")
    width = sidebar.width()
    account = item(root, "sidebarAccountButton")
    center = account.mapToScene(QPointF(10, 10)).toPoint()
    QTest.mouseMove(root, center)
    QTest.qWait(30)
    assert account.property("hovered") and account.height() == 42
    assert not item(root, "settingsBackButton").isVisible()
    before = list(bridge.messages)
    press(root, "sidebarAccountButton")
    press(root, "sidebarAccountProfile")
    assert root.property("settingsCategory") == "account"
    breadcrumb = item(root, "settingsBreadcrumb")
    assert breadcrumb.property("text").split("  ›  ") == ["设置", "账户"]
    item(root, "accountNameField").setProperty("text", "本地用户")
    item(root, "accountEmailField").setProperty("text", "test@example.invalid")
    press(root, "accountSaveButton")
    assert controller.localProfile.signedIn and item(root, "sidebarProfileName").property("text") == "本地用户"
    back = item(root, "settingsBackButton")
    fixed = back.mapToScene(QPointF())
    for category in ("voice", "devices", "autolock", "general", "models", "apps", "records"):
        if category == "autolock" and sys.platform != "darwin":
            continue
        target = item(root, "settingsNav_" + category)
        target.click()
        QTest.qWait(25)
        assert root.property("settingsCategory") == category
        assert breadcrumb.property("text").split("  ›  ") == ["设置", target.property("text")]
        assert sidebar.width() == width and back.mapToScene(QPointF()) == fixed
    press(root, "settingsBackButton")
    assert root.property("settingsCategory") == "apps"
    press(root, "settingsForwardButton")
    assert root.property("settingsCategory") == "records"
    root.startExport("voice")
    assert breadcrumb.property("text").split("  ›  ") == ["设置", "记录与导出", "导出完整记录"]
    press(root, "settingsBackButton")
    press(root, "settingsApplyButton")
    assert root.property("currentPage") == 0 and not back.isVisible()
    assert bridge.messages == before


def test_search_scrolls_to_a_real_setting_and_platform_controls_stay_hidden(inline_ui):
    controller, _, _, root, _ = inline_ui
    root.resize(1024, 690)
    root.show()
    root.openCategory("account", "")
    query = item(root, "settingsSearch")
    query.forceActiveFocus()
    query.setProperty("text", "OCR")
    query.textEdited.emit()
    QTest.keyClick(root, Qt.Key_Return)
    QTest.qWait(140)
    assert root.property("settingsCategory") == "voice"
    target = item(root, "ocrContextSwitch")
    point = target.mapToScene(QPointF())
    assert item(root, "runtimeSettingsScroll").mapToScene(QPointF()).y() <= point.y() < root.height()
    assert not query.property("text")
    if sys.platform == "darwin":
        assert not item(root, "pushToTalkSwitch").isVisible()
        item(root, "settingsNav_models").click()
        assert not item(root, "gpuInstallButton").isVisible()


def test_settings_scrollbars_have_separate_draggable_gutters(inline_ui):
    _, _, _, root, _ = inline_ui
    root.resize(940, 560)
    root.show()
    root.openCategory("voice", "")
    QTest.qWait(160)
    for name in ("settingsNavigationBar", "settingsContentBar"):
        bar = item(root, name)
        viewport = bar.parentItem().property("contentItem")
        if name == "settingsNavigationBar" and viewport.property("contentHeight") <= viewport.height():
            assert not bar.isVisible()
            continue
        assert bar.isVisible() and 0 < bar.property("size") < 1
        assert viewport.mapToScene(QPointF(viewport.width(), 0)).x() <= bar.mapToScene(QPointF()).x()
        thumb = bar.property("contentItem")
        stroke = thumb.childItems()[0]
        assert stroke.width() <= 4 < bar.width()
        start = thumb.mapToScene(QPointF(2, thumb.height() / 2)).toPoint()
        end = start + QPoint(0, 40)
        before = viewport.property("contentY")
        QTest.mousePress(root, Qt.LeftButton, Qt.NoModifier, start)
        QTest.mouseMove(root, end, 20)
        QTest.mouseRelease(root, Qt.LeftButton, Qt.NoModifier, end)
        assert viewport.property("contentY") > before
    root.openCategory("account", "")
    QTest.qWait(100)
    assert not item(root, "settingsContentBar").isVisible()


def test_sensitivity_row_and_search_result_follow_speech_mode(inline_ui):
    controller, _, _, root, _ = inline_ui
    root.show()
    root.openCategory("voice", "capture")
    QTest.qWait(120)
    controller.speechControlMode = "gesture"
    saved = controller.stage1Threshold
    search = item(root, "settingsSearch")
    search.setProperty("text", "灵敏度")
    search.textEdited.emit()
    sidebar = item(root, "mainSidebar")
    row = item(root, "voiceSensitivityRow")
    mode = item(root, "speechControlModeCombo")
    for fraction, expected in ((0.25, "proximity"), (0.75, "gesture")):
        assert row.isVisible() == (controller.speechControlMode == "proximity")
        pos = mode.mapToScene(QPointF(mode.width() * fraction, mode.height() / 2)).toPoint()
        QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, pos)
        QTest.qWait(60)
        assert controller.speechControlMode == expected
        available = expected == "proximity"
        assert row.isVisible() == available
        matches = sidebar.property("filteredCategories").toVariant()
        assert any(hit.get("anchor") == "voiceSensitivityRow" for hit in matches) == available
        assert controller.stage1Threshold == saved


@pytest.mark.parametrize("trackpad", [False, True])
def test_wheel_over_voice_gesture_controls_scrolls_settings(inline_ui, trackpad):
    _, _, _, root, _ = inline_ui
    root.resize(940, 600)
    root.show()
    root.openWork(1)
    QTest.qWait(80)
    press(root, "openVoiceGestureSettingsButton")
    viewport = item(root, "runtimeSettingsScroll").property("contentItem")
    picker = item(root, "voiceFunctionGestures_confirm")
    selected = picker.property("text")
    for _ in range(30):
        if 0 < picker.mapToItem(viewport, QPointF()).y() < viewport.height():
            break
        QTest.qWait(30)
    point = picker.mapToScene(QPointF(picker.width() / 2, picker.height() / 2))
    assert 0 < viewport.mapFromScene(point).y() < viewport.height()
    for direction in (1, -1):
        before = viewport.property("contentY")
        QTest.mouseMove(root, point.toPoint())
        if trackpad:
            for phase, distance in ((Qt.ScrollBegin, 0), (Qt.ScrollUpdate, 30),
                                    (Qt.ScrollUpdate, 30), (Qt.ScrollEnd, 0)):
                delta = QPoint(0, distance * direction)
                event = QWheelEvent(point, QPointF(root.mapToGlobal(point.toPoint())),
                                    delta, delta, Qt.NoButton, Qt.NoModifier, phase, False)
                QCoreApplication.sendEvent(root, event)
                QTest.qWait(20)
        else:
            QTest.wheelEvent(root, point.toPoint(), QPoint(0, 120 * direction))
        QTest.qWait(400)
        assert (before - viewport.property("contentY")) * direction > 0
    assert picker.property("text") == selected


def test_voice_shortcuts_align_and_open_the_hotword_editor(inline_ui):
    _, _, _, root, _ = inline_ui
    root.resize(1024, 760)
    root.show()
    root.openWork(1)
    QTest.qWait(120)
    links = [item(root, name) for name in (
        "voiceSettingsButton", "openVoiceGestureSettingsButton", "voiceHotwordLibraryButton"
    )]
    assert all(link.isVisible() for link in links)
    assert len({link.mapToScene(QPointF(link.width(), 0)).x() for link in links}) == 1
    assert len({(link.property("font").pixelSize(), link.property("symbol"), link.property("iconSize"))
                for link in links}) == 1
    for link in links:
        QTest.mouseMove(root, link.mapToScene(QPointF(6, link.height() / 2)).toPoint())
        assert link.property("hovered")
        assert link.property("background").property("color") != item(root, "voiceInputCard").property("color")
    press(root, "voiceHotwordLibraryButton")
    QTest.qWait(130)
    assert not root.property("settingsCategory")
    assert root.property("currentPage") == root.property("hotwordPage")
    editor = item(root, "hotwordAddField")
    viewport = item(root, "personalHotwordSettings")
    y = editor.mapToItem(viewport, QPointF()).y()
    assert 0 <= y < y + editor.height() <= viewport.height()
    press(root, "mainNav1")
    assert root.property("currentPage") == 1 and not root.property("settingsCategory")


def test_inactive_provider_edits_survive_navigation_and_selection(inline_ui):
    controller, bridge, _, root, _ = inline_ui
    root.resize(1024, 690)
    root.show()
    before = list(bridge.messages)
    controller.llmProvider = "bailian"
    active_key = controller.llmApiKey
    root.openCategory("models", "")
    QTest.qWait(100)
    item(root, "modelProviderCard_llm_openai").click()
    field = item(root, "modelProviderField_apiKey")
    field.forceActiveFocus()
    field.setProperty("text", "test-only-custom")
    item(root, "modelProviderSaveButton").click()
    root.openCategory("general", "")
    assert controller.llmProvider == "bailian" and controller.llmApiKey == active_key
    assert controller.modelSettings.text.details("openai")["apiKey"] == "test-only-custom"
    root.travel(-1)
    item(root, "modelProviderCard_llm_openai").click()
    field = item(root, "modelProviderField_apiKey")
    assert field.property("text") == "test-only-custom"
    assert field.property("displayText") != "test-only-custom"
    model_id = controller.modelSettings.text.details("openai")["models"][0]["id"]
    assert controller.modelSettings.select("speechText", model_id)
    assert controller._llm_settings().api_key == "test-only-custom" and bridge.messages == before

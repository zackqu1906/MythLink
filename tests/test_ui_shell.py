"""UI navigation must not mutate the existing speech or gesture configuration."""
from pathlib import Path
import os

import pytest

from test_inline_ui import inline_ui  # Reuse the isolated controller and fake IME bridge.


def visual_child(item, name):
    if item.objectName() == name:
        return item
    for child in item.childItems():
        found = visual_child(child, name)
        if found is not None:
            return found


@pytest.mark.parametrize("size", [(1200, 780), (940, 700)])
def test_shell_navigation_preserves_live_state_and_configuration(inline_ui, tmp_path, size):
    from PySide6.QtCore import QObject, QMetaObject, QPointF
    from PySide6.QtTest import QTest

    controller, bridge, _, root, _ = inline_ui
    root.resize(*size)
    root.show()
    QTest.qWait(80)
    settings_before = {key: controller._settings.value(key) for key in controller._settings.allKeys()}
    bindings_before = controller.gestureBindings
    profiles_before = controller.appGestures.profiles
    messages_before = list(bridge.messages)
    mode_before = controller.ringGestures.mode
    shots = Path(os.environ.get("MYTHLINK_SCREENSHOT_DIR", str(tmp_path)))
    shots.mkdir(parents=True, exist_ok=True)
    for index, page in enumerate(("homePage", "mainPageScroll", "gesturesPage", "touchpadPage")):
        nav = visual_child(root.contentItem(), f"mainNav{index}")
        QMetaObject.invokeMethod(nav, "click")
        QTest.qWait(100)
        assert root.property("currentPage") == index
        surface = root.findChild(QObject, page)
        assert surface.property("visible")
        origin = surface.mapToScene(QPointF())
        assert origin.x() >= root.property("sidebarWidth")
        assert origin.x() + surface.width() <= root.width()
        assert origin.y() + surface.height() <= root.height()
        if page == "gesturesPage" and size == (1200, 780):
            mapping = root.findChild(QObject, "gestureMappingPanel")
            editor = root.findChild(QObject, "gestureActionEditor")
            position = editor.mapToItem(mapping, QPointF())
            assert position.x() == pytest.approx(0)
            assert position.y() >= mapping.height()
            assert editor.width() >= 340
        assert root.grabWindow().save(str(shots / f"{page}-{size[0]}.png"))
    assert visual_child(root.contentItem(), "mainNav4") is not None
    assert controller.gestureBindings == bindings_before
    assert controller.appGestures.profiles == profiles_before
    assert controller.ringGestures.mode == mode_before
    assert bridge.messages == messages_before
    assert {key: controller._settings.value(key) for key in controller._settings.allKeys()} == settings_before

    # The home history link opens the dedicated history route and its existing model.
    root.setProperty("currentPage", 0)
    QMetaObject.invokeMethod(root.findChild(QObject, "homeAllHistoryButton"), "click")
    QTest.qWait(100)
    assert root.property("currentPage") == 4
    history = root.findChild(QObject, "voiceHistoryCard")
    origin = history.mapToScene(QPointF())
    assert 0 <= origin.y() < root.height()


def test_all_gestures_are_editable_without_navigation_mutating_settings(inline_ui):
    from PySide6.QtCore import QObject, QMetaObject, Q_ARG
    from PySide6.QtTest import QTest

    controller, bridge, _, root, _ = inline_ui
    root.setProperty("currentPage", 2)
    root.show()
    QTest.qWait(100)
    before = controller.gestureBindings
    messages_before = list(bridge.messages)
    page = root.findChild(QObject, "gesturesPage")
    edit = root.findChild(QObject, "gestureActionEditor")
    for key in ("tap", "double-tap", "swipe-left", "swipe-right"):
        card = visual_child(page, "gestureCard_" + key)
        QMetaObject.invokeMethod(card, "click")
        QTest.qWait(20)
        assert page.property("selectedGesture") == key
        assert edit.property("editable")
        assert not root.findChild(QObject, "runtimeSettingsDialog").property("visible")
    assert controller.gestureBindings == before
    assert bridge.messages == messages_before


def test_settings_open_advanced_in_place_with_sidebar_navigation(inline_ui, tmp_path):
    from PySide6.QtCore import QObject, QMetaObject, QPointF, Qt
    from PySide6.QtTest import QTest, QSignalSpy

    _, _, _, root, _ = inline_ui
    root.setProperty("currentPage", 0)
    root.show()
    QMetaObject.invokeMethod(root.findChild(QObject, "runtimeSettingsButton"), "click")
    QTest.qWait(150)
    assert root.findChild(QObject, "settingsCategory2") is None
    assert root.findChild(QObject, "audioEncodingCombo") is None
    assert root.findChild(QObject, "settingsCategory4") is None
    assert root.findChild(QObject, "settingsCategory5") is None
    assert root.findChild(QObject, "moreSettingsButton") is None
    assert root.findChild(QObject, "asrAdvancedButton") is None
    assert root.findChild(QObject, "llmAdvancedButton") is None
    shots = Path(os.environ.get("MYTHLINK_SCREENSHOT_DIR", str(tmp_path)))
    shots.mkdir(parents=True, exist_ok=True)
    assert root.grabWindow().save(str(shots / "settings.png"))
    dialog = root.findChild(QObject, "runtimeSettingsDialog")
    showing, hiding = QSignalSpy(dialog.aboutToShow), QSignalSpy(dialog.aboutToHide)
    QMetaObject.invokeMethod(visual_child(root.contentItem(), "advancedSettingsButton"), "clicked")
    QTest.qWait(160)
    assert root.findChild(QObject, "advancedSettingsPage").property("visible")
    assert dialog.property("opened") and dialog.property("opacity") == 1
    assert showing.count() == hiding.count() == 0
    assert root.findChild(QObject, "modelCatalog").property("visible")
    assert not root.findChild(QObject, "settingsPage4").property("visible")
    assert not root.findChild(QObject, "settingsPage5").property("visible")
    QMetaObject.invokeMethod(root.findChild(QObject, "modelToolsButton"), "click")
    QTest.qWait(35)
    assert root.findChild(QObject, "settingsPage4").property("visible")
    assert root.findChild(QObject, "settingsPage5").property("visible")
    assert not root.findChild(QObject, "modelCatalog").property("visible")
    assert showing.count() == hiding.count() == 0
    general = visual_child(root.contentItem(), "preferencesNav1")
    assert general.property("visible") and general.property("text") == "通用"
    QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier,
                     general.mapToScene(QPointF(general.width() / 2, general.height() / 2)).toPoint())
    QTest.qWait(160)
    assert dialog.property("opened") and dialog.property("opacity") == 1
    assert showing.count() == hiding.count() == 0
    assert not root.findChild(QObject, "advancedSettingsPage").property("visible")
    QMetaObject.invokeMethod(root.findChild(QObject, "runtimeSettingsDialog"), "close")


@pytest.mark.parametrize("size", [(1200, 780), (940, 700)])
def test_automatic_dictation_cleanup_switch_is_visible_and_only_changes_its_preference(inline_ui, monkeypatch, tmp_path, size):
    from PySide6.QtCore import QObject, QMetaObject, QPointF
    from PySide6.QtTest import QTest
    controller, bridge, _, root, _ = inline_ui
    monkeypatch.setattr(controller._text_processing_worker, "warmup_router", lambda: None)
    assert not controller.automaticPolish
    controller.inputRoutingMode = "auto"
    root.resize(*size); root.show()
    dialog = root.findChild(QObject, "runtimeSettingsDialog")
    QMetaObject.invokeMethod(dialog, "open")
    QTest.qWait(150)
    QMetaObject.invokeMethod(visual_child(root.contentItem(), "settingsAudioEntry"), "clicked")
    QTest.qWait(80)
    scroll = root.findChild(QObject, "runtimeSettingsScroll").property("contentItem")
    scroll.setProperty("contentY", max(0, scroll.property("contentHeight") - scroll.height()))
    QTest.qWait(50)
    control = root.findChild(QObject, "automaticDictationCleanupSwitch")
    assert control.property("visible") and control.property("checked")
    point = control.mapToScene(QPointF())
    assert 0 <= point.y() < root.height() - control.height()
    before = {key: controller._settings.value(key) for key in controller._settings.allKeys()}
    messages, phase = list(bridge.messages), controller.inlineInput.status
    QMetaObject.invokeMethod(control, "click")
    assert not controller.automaticDictationCleanupEnabled and not control.property("checked")
    after = {key: controller._settings.value(key) for key in controller._settings.allKeys()}
    assert {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)} == {"input/automaticDictationCleanupEnabled"}
    assert bridge.messages == messages and controller.inlineInput.status == phase
    shots = Path(os.environ.get("MYTHLINK_SCREENSHOT_DIR", str(tmp_path)))
    shots.mkdir(parents=True, exist_ok=True)
    assert root.grabWindow().save(str(shots / f"settings-dictation-cleanup-{size[0]}.png"))
    controller.inputRoutingMode = "manual"
    assert not control.property("visible") and not controller.automaticDictationCleanupEnabled
    controller.inputRoutingMode = "auto"
    assert control.property("visible") and not control.property("checked")
    controller.automaticDictationCleanupEnabled = True
    assert control.property("checked")


@pytest.mark.parametrize("size", [(1200, 780), (940, 700)])
def test_settings_form_navigation_preserves_configuration_and_live_voice(inline_ui, tmp_path, size):
    from PySide6.QtCore import QObject, QMetaObject, QPointF
    from PySide6.QtTest import QTest

    controller, bridge, _, root, _ = inline_ui
    root.resize(*size)
    root.setProperty("currentPage", 0)
    root.show()
    QTest.qWait(80)
    before = {key: controller._settings.value(key) for key in controller._settings.allKeys()}
    bindings = controller.gestureBindings
    messages = list(bridge.messages)
    phase = controller.inlineInput.status
    dialog = root.findChild(QObject, "runtimeSettingsDialog")
    scroll = root.findChild(QObject, "runtimeSettingsScroll")
    QMetaObject.invokeMethod(dialog, "open")
    QTest.qWait(150)
    QMetaObject.invokeMethod(visual_child(root.contentItem(), "settingsAudioEntry"), "clicked")
    QTest.qWait(60)
    assert root.findChild(QObject, "settingsAudioGroup").property("visible")
    assert root.findChild(QObject, "settingsInputGroup").property("visible")
    assert root.findChild(QObject, "settingsCategory3") is None
    assert root.findChild(QObject, "microphoneDeviceRow") is None
    assert not root.findChild(QObject, "voiceSensitivityRow").property("visible")
    shots = Path(os.environ.get("MYTHLINK_SCREENSHOT_DIR", str(tmp_path)))
    shots.mkdir(parents=True, exist_ok=True)
    assert root.grabWindow().save(str(shots / f"settings-top-{size[0]}.png"))
    QMetaObject.invokeMethod(visual_child(root.contentItem(), "preferencesNav1"), "clicked")
    QTest.qWait(60)
    flick = scroll.property("contentItem")
    flick.setProperty("contentY", max(0, flick.property("contentHeight") - flick.height()))
    QTest.qWait(40)
    assert root.grabWindow().save(str(shots / f"settings-bottom-{size[0]}.png"))
    # Bottom controls remain reachable without moving the fixed completion bar.
    for name in ("advancedSettingsButton", "settingsApplyButton"):
        control = visual_child(root.contentItem(), name) or root.findChild(QObject, name)
        point = control.mapToScene(QPointF())
        assert 0 <= point.x() and point.x() + control.width() <= root.width()
        assert 0 <= point.y() and point.y() + control.height() <= root.height()
    QMetaObject.invokeMethod(visual_child(root.contentItem(), "advancedSettingsButton"), "clicked")
    QTest.qWait(160)
    QMetaObject.invokeMethod(visual_child(root.contentItem(), "preferencesNav1"), "clicked")
    QTest.qWait(160)
    assert flick.property("contentY") == 0
    QMetaObject.invokeMethod(root.findChild(QObject, "settingsApplyButton"), "click")
    QTest.qWait(150)
    assert not dialog.property("visible")
    assert controller.gestureBindings == bindings
    assert controller.inlineInput.status == phase
    assert bridge.messages == messages
    assert {key: controller._settings.value(key) for key in controller._settings.allKeys()} == before


def test_grouped_setting_changes_only_the_selected_preference(inline_ui):
    from PySide6.QtCore import QObject, QMetaObject, Q_ARG
    from PySide6.QtTest import QTest

    controller, bridge, _, root, _ = inline_ui
    root.show()
    QMetaObject.invokeMethod(root.findChild(QObject, "runtimeSettingsDialog"), "open")
    QTest.qWait(150)
    before = {key: controller._settings.value(key) for key in controller._settings.allKeys()}
    bindings = controller.gestureBindings
    phase = controller.inlineInput.status
    control = root.findChild(QObject, "historyActionModeCombo")
    control.setProperty("currentIndex", 1)
    QMetaObject.invokeMethod(control, "activated", Q_ARG(int, 1))
    assert controller.historyActionMode == "next"
    assert bridge.messages[-1]["history_action_mode"] == "next"
    assert bridge.messages[-1]["multi_undo_enabled"] is True
    after = {key: controller._settings.value(key) for key in controller._settings.allKeys()}
    assert {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)} == {"input/historyActionMode"}
    assert controller.gestureBindings == bindings
    assert controller.inlineInput.status == phase
    QMetaObject.invokeMethod(root.findChild(QObject, "runtimeSettingsDialog"), "close")

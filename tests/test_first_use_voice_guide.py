import pytest
from PySide6.QtCore import QCoreApplication, Qt

from proximic_ring.ui.voice.first_use_guide import FirstUseVoiceGuide
from proximic_ring.ui.voice.first_use_overlay import FirstUseVoiceOverlay
from test_inline_ui import inline_ui


def begin(owner, event, **fields):
    assert owner.inlineInput.begin()
    event(phase="listening", ready=True, revision=0, raw="", error="",
          has_composition=True, edit_requested=False, polished=False, **fields)


def open_guide(owner, event):
    event(phase="idle", ready=True)
    guide = FirstUseVoiceGuide(owner)
    begin(owner, event)
    return guide


def dictated(event, text="周五三点见"):
    event(phase="finishing", ready=True)
    event("settled", phase="dictated", text=text)
    event(phase="dictated", ready=True, raw=text, has_composition=False)


def edited(event, text="周五四点见"):
    event(phase="finishing", ready=True, edit_requested=True)
    event(phase="editing", ready=True, revision=1)
    event("settled", phase="edited", text=text, revision=2)
    event(phase="edited", ready=True, revision=2, has_composition=False)


@pytest.mark.parametrize("opening_mode", ["dictation", "edit"])
def test_desktop_adapter_uses_actual_session_and_application_receipt(tmp_path, monkeypatch, opening_mode):
    from types import SimpleNamespace
    from proximic_ring.desktop.desktop_target import DesktopTargetRef
    from proximic_ring.ui.controller import _AppliedInteraction
    from test_interaction_controls import _controller, _close

    controller = _controller(tmp_path, monkeypatch)
    target = DesktopTargetRef(101, 102, "外部输入框", process_id=103)
    controller._desktop_target = SimpleNamespace(capture_reference=lambda: target, is_foreground=lambda _: True)
    controller._input_routing_mode = "auto"
    controller._desktop_output = True
    guide = FirstUseVoiceGuide(controller)
    try:
        controller._apply_runtime_status("[ASR] START t=1")
        controller._apply_runtime_session_started(41)
        assert guide.step == "speak"
        assert controller._session_routing_modes[41] == "manual_routed_edit"
        assert not controller._automatic_session_enabled() and controller.inputRoutingMode == "auto"
        controller._apply_runtime_update("第一句", False, "", 41)
        assert guide.step == "dictate"
        controller.cancelCurrentUtterance()
        assert not guide.hint() and guide.progress == "input"
        controller._apply_runtime_status("[ASR] START t=2")
        controller._apply_runtime_session_started(42)
        controller.desktopVoiceWritten.emit(41, "edit", True)
        assert guide.progress == "input"
        controller._register_applied_interaction(
            _AppliedInteraction(opening_mode, target, 42, 1, "明天三点", "明天三点"), message="已写入")
        assert guide.progress == "need_polish" and guide.step == "polish_begin"
        controller._apply_runtime_status("[ASR] START t=3")
        controller._apply_runtime_session_started(43)
        controller._apply_runtime_update("润色上一句", False, "", 43)
        controller._register_applied_interaction(
            _AppliedInteraction("edit", target, 43, 2, "润色上一句", "明天下午三点"), message="已润色")
        assert guide.progress == "need_edit" and guide.step == "edit_begin"
        controller._apply_runtime_status("[ASR] START t=4")
        controller._apply_runtime_session_started(44)
        controller._register_applied_interaction(
            _AppliedInteraction("edit", target, 44, 2, "改成四点", "明天四点"), message="已修改")
        assert guide.progress == "complete" and not guide.hint()
        controller.voiceGuideResetRequested.emit()
        controller.desktopVoiceWritten.emit(44, "edit", True)
        assert guide.progress == "input" and not guide.hint()
        controller._apply_runtime_status("[ASR] START t=5")
        controller._apply_runtime_session_started(45)
        assert guide.step == "speak"
    finally:
        _close(controller)




def polish(event, *, state_first=False, revision=2):
    event(phase="polishing", ready=True, revision=revision-1)
    if state_first:
        event(phase="dictated", ready=True, polished=True, revision=revision)
    event("settled", phase="dictated", text="周五三点见。", revision=revision)
    if not state_first:
        event(phase="dictated", ready=True, polished=True, revision=revision)


def test_whole_lesson_requires_ordered_writes_in_one_field(inline_ui):
    controller, bridge, _, _, event = inline_ui
    guide = open_guide(controller, event)
    assert guide.step == "speak" and guide.hint()["title"] == "直接说或者帮我说"
    event(phase="listening", ready=True, raw="周五三点见")
    assert guide.step == "dictate" and guide.hint()["gesture"] == "tap"
    assert not guide.blocks_gesture("swipe-right") and guide.blocks_gesture("swipe-down")
    assert not guide.blocks_gesture("tap") and not guide.blocks_gesture("swipe-left")
    assert guide.hint()["alternative"] == "右滑 · 帮我说"
    dictated(event)
    assert guide.progress == "need_polish" and guide.hint()["gesture"] == "swipe-down"
    assert not controller.inlineInput.begin()
    assert guide.step == "polish" and guide.blocks_gesture("tap")
    polish(event)
    assert guide.step == "edit_begin"
    assert "换主意了？" in guide.hint()["detail"] and not guide.blocks_gesture("tap")
    begin(controller, event)
    assert guide.step == "edit_speak" and "翻译" in guide.hint()["detail"]
    event(phase="listening", ready=True, raw="改成四点，再补一句到时见")
    assert guide.hint()["gesture"] == "swipe-right"
    assert guide.blocks_gesture("tap") and guide.blocks_gesture("swipe-up")
    assert not guide.blocks_gesture("swipe-right")
    event(phase="editing", ready=True, edit_requested=True)
    assert guide.step == "applying" and guide.progress == "need_edit"
    edited(event)
    assert guide.progress == "complete" and not guide.hint()
    assert not controller.inlineInput._guided_manual and not guide.blocks_gesture("tap")
    restored = FirstUseVoiceGuide(controller)
    begin(controller, event)
    assert not restored.hint()


def test_failed_and_stale_polish_cannot_unlock_editing(inline_ui):
    controller, _, _, _, event = inline_ui
    guide = open_guide(controller, event)
    dictated(event)
    event(phase="polishing", ready=True, revision=1)
    event("settled", phase="dictated", text="原话", error="模型超时", revision=2)
    event(phase="dictated", ready=True, polished=False, error="模型超时", revision=2)
    assert guide.progress == "need_polish" and guide.step == "polish"
    controller.inlineInput.transactionSettled.emit((*guide.key, 4), "dictated", "旧结果", "", True)
    event(phase="dictated", ready=True, polished=True, error="", revision=4)
    assert guide.progress == "need_polish"
    polish(event, state_first=True, revision=6)
    assert guide.progress == "need_edit"
    begin(controller, event)
    dictated(event)
    assert guide.step == "edit_begin" and guide.progress == "need_edit"


def test_empty_written_results_do_not_advance(inline_ui):
    controller, _, _, _, event = inline_ui
    guide = open_guide(controller, event)
    event("settled", phase="dictated", text="")
    assert guide.step == "retry_input"
    begin(controller, event)
    edited(event, text="")
    assert guide.progress == "input" and guide.step == "retry_input"
    assert not controller._settings.contains(guide.setting)
    event(phase="idle", ready=True, has_composition=False)
    assert controller.voiceTutorial.start()
    begin(controller, event)
    dictated(event)
    assert not guide.hint() and not controller.inlineInput._guided_manual
    controller.voiceTutorial.stop()
    begin(controller, event)
    assert guide.step == "speak"


def test_retired_editor_restarts_input_without_polishing_unrelated_text(inline_ui):
    controller, _, _, _, event = inline_ui
    guide = open_guide(controller, event)
    dictated(event)
    first_key = guide.key
    event(ready=False, phase="interrupted")
    assert not guide.hint() and not guide.blocks_gesture("tap")
    event(client_id="other-field", utterance_id="", phase="idle", ready=True, application="test.browser")
    begin(controller, event)
    assert guide.step == "speak"
    controller.inlineInput.transactionSettled.emit((*first_key, 2), "dictated", "旧结果", "", False)
    assert guide.progress == "need_polish"
    dictated(event)
    polish(event)
    assert guide.progress == "need_edit"


def test_automatic_preferences_apply_again_after_lesson(inline_ui):
    controller, _, _, _, event = inline_ui
    controller.inlineInput.automatic_mode = True
    controller.inlineInput.set_automatic_polish(True)
    guide = open_guide(controller, event)
    assert controller.automaticPolish and not controller.inlineInput.automatic_polish
    assert not controller.inlineInput.session_automatic
    dictated(event)
    polish(event)
    begin(controller, event)
    edited(event)
    assert guide.progress == "complete" and controller.inlineInput.automatic_polish
    begin(controller, event, automatic_mode=True, automatic_routing_version=3)
    assert controller.inlineInput.session_automatic


def test_migration_and_restart_preserve_only_proven_milestones(inline_ui):
    controller, _, _, _, event = inline_ui
    for stored, expected in [("edit", "input"), ("need_polish", "need_polish"),
                             ("need_edit", "need_edit"), ("complete", "complete")]:
        controller._settings.setValue(FirstUseVoiceGuide.setting, stored)
        guide = FirstUseVoiceGuide(controller)
        assert guide.progress == expected
        guide.deleteLater()


@pytest.mark.parametrize("inline_ui", [{FirstUseVoiceGuide.setting: "complete"}], indirect=True)
def test_settings_reset_replays_completed_lesson_on_next_voice_input(inline_ui):
    from PySide6.QtTest import QTest
    from test_ui_settings_workspace import item, press

    controller, _, _, root, event = inline_ui
    guide = FirstUseVoiceGuide(controller)
    overlay = FirstUseVoiceOverlay(guide, QCoreApplication.instance())
    try:
        begin(controller, event)
        assert guide.progress == "complete" and overlay.window is None
        root.show()
        root.openCategory("account", "")
        search = item(root, "settingsSearch")
        search.forceActiveFocus()
        search.setProperty("text", "重置语音听写教学")
        search.textEdited.emit()
        QTest.keyClick(root, Qt.Key_Return)
        QTest.qWait(140)
        assert root.property("settingsCategory") == "voice"
        press(root, "resetVoiceGuideButton")
        assert item(root, "resetVoiceGuideButton").property("text") == "已重置"
        assert controller._settings.value(guide.setting) == "input"
        event("settled", phase="dictated", text="上一次的语音")
        assert guide.step == "" and overlay.window is None

        begin(controller, event)
        assert guide.step == "speak" and overlay.window is not None
        dictated(event)
        polish(event)
        begin(controller, event)
        edited(event)
        begin(controller, event)
        assert controller._settings.value(guide.setting) == "complete" and not guide.hint()
    finally:
        overlay.close()


def test_reset_during_lesson_ignores_pending_polish(inline_ui):
    controller, _, _, _, event = inline_ui
    guide = open_guide(controller, event)
    dictated(event)
    assert guide.step == "polish"
    controller.voiceGuideResetRequested.emit()
    controller.voiceGuideResetRequested.emit()
    polish(event)
    assert not guide.hint() and not controller.inlineInput._guided_manual
    assert controller._settings.value(guide.setting) == "input"
    begin(controller, event)
    assert guide.step == "speak"


def test_guide_keeps_one_position_through_the_whole_lesson(inline_ui):
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtQuick import QQuickItem
    controller, _, _, _, event = inline_ui
    guide = FirstUseVoiceGuide(controller)
    overlay = FirstUseVoiceOverlay(guide, QCoreApplication.instance())
    try:
        begin(controller, event)
        window = overlay.window
        root = window.rootObject()
        title = root.findChild(QQuickItem, "currentInstruction")
        # Every instruction is rendered by text, including double gestures.
        assert not any("Image" in item.metaObject().className() or "Canvas" in item.metaObject().className()
                       for item in root.findChildren(QQuickItem))
        def check_action(name, instruction):
            assert guide.hint()["gesture"] == name and title.property("text") == instruction
        field = QRect(100, 260, 410, 62)
        host = QRect(60, 100, 540, 440)
        def report(field, caret, host):
            overlay._set_field(guide.key, dict(field=field.getRect(), caret=caret.getRect(), window=host.getRect()))
        report(field, QRect(150, 280, 2, 17), host)
        assert window.isVisible() and window.flags() & Qt.WindowDoesNotAcceptFocus
        assert window.flags() & Qt.WindowTransparentForInput
        assert title.property("text") == "直接说或者帮我说" and not guide.hint()["gesture"]
        initial = window.geometry()
        assert not initial.intersects(field) and initial.width() <= 280 and initial.height() <= 80
        event(phase="listening", ready=True, raw="周五下午三点")
        check_action("tap", "轻点 · 原话定稿\n右滑 · 帮我说")
        for dx in (5, 80, 180, 250):
            report(field.adjusted(0, -dx//10, 0, 0), QRect(150+dx, 280+dx//9, 2, 17), host)
            event("voice_panel_frame", frame=(150+dx, 300, 290-dx//2, 32))
            assert window.geometry() == initial
        dictated(event)
        check_action("swipe-down", "下滑 · 润色")
        assert window.geometry() == initial
        polish(event)
        check_action("tap", "轻点 · 随心改")
        assert window.geometry() == initial
        old_key = guide.key
        begin(controller, event)
        assert title.property("text") == "想怎么改，直接说" and not guide.hint()["gesture"]
        assert window.geometry() == initial
        overlay._set_field(old_key, dict(field=(0, 445, 180, 40)))
        event(phase="listening", ready=True, raw="加一句明天见")
        check_action("swipe-right", "右滑 · 帮我改")
        assert window.geometry() == initial
        offset = QPoint(40, 25)
        report(field.translated(offset), QRect(300, 318, 2, 17), host.translated(offset))
        assert window.geometry() == initial.translated(offset)
        event(phase="editing", ready=True, revision=1, edit_requested=True)
        assert title.property("text") == "正在帮你改"
        assert not guide.hint()["gesture"] and window.geometry() == initial.translated(offset)
        edited(event)
        assert not window.isVisible()
    finally:
        overlay.close()


def test_native_panel_fallback_stays_put_when_editor_reports_late(inline_ui):
    controller, _, _, _, event = inline_ui
    guide = FirstUseVoiceGuide(controller)
    overlay = FirstUseVoiceOverlay(guide, QCoreApplication.instance())
    try:
        begin(controller, event)
        event("voice_panel_frame", frame=(140, 240, 290, 32))
        assert overlay.window.isVisible()
        initial = overlay.window.geometry()
        overlay._set_field(guide.key, dict(field=(66, 196, 540, 66), caret=(230, 208, 2, 17)))
        event("voice_panel_frame", frame=(268, 274, 370, 32))
        assert overlay.window.geometry() == initial
        event(phase="interrupted", ready=False)
        assert not overlay.window.isVisible()
        event(phase="idle", ready=True)
        begin(controller, event)
        overlay._set_field(guide.key, dict(field=(166, 450, 380, 62), caret=(230, 475, 2, 17)))
        assert overlay.window.isVisible() and overlay.window.geometry() != initial
    finally:
        overlay.close()


def test_nearby_placement_keeps_text_clear_on_negative_monitor():
    from PySide6.QtCore import QRect, QSize
    from proximic_ring.ui.voice.first_use_overlay import guide_placement
    area = QRect(-1280, 22, 1280, 780)
    for x in (-1280, -800, -2):
        for y in (25, 350, 778):
            caret = QRect(x, y, 2, 17)
            body = guide_placement(area, QSize(280, 78), caret)
            assert area.contains(body) and not body.intersects(caret)
            assert min(abs(body.top()-caret.bottom()), abs(caret.top()-body.bottom())) <= 55


def test_prompt_names_the_configured_physical_gesture(inline_ui):
    from dataclasses import replace
    controller, _, _, _, event = inline_ui
    guide = open_guide(controller, event)
    controller._gesture_bindings = replace(controller._gesture_bindings, end=("double-index-pinch",),
                                           switch_mode=("swipe-up",), send=())
    event(phase="listening", ready=True, raw="我们三点见")
    assert guide.hint()["gesture"] == "double-index-pinch" and guide.hint()["title"] == "食指捏合两次 · 原话定稿"
    dictated(event)
    polish(event)
    controller._speech_control_mode = "proximity"
    assert not guide.hint()["gesture"] and guide.hint()["title"] == "靠近嘴边 · 随心改"
    begin(controller, event)
    event(phase="listening", ready=True, raw="改成四点")
    assert guide.hint()["title"] == "上滑 · 帮我改"


@pytest.mark.parametrize("original, result_first", [("", False), ("明天下午开会", True)])
def test_opening_help_writes_then_continues_through_polish_and_edit(inline_ui, original, result_first):
    from proximic_ring.text_processing import TextProcessingResult
    controller, bridge, requests, _, event = inline_ui
    guide = open_guide(controller, event)
    assert guide.hint()["title"] == "直接说或者帮我说"
    instruction = "把下午改成三点" if original else "帮我约大家三点见"
    first_text = "明天三点开会" if original else "大家三点见！"
    event(phase="listening", ready=True, raw=instruction, original=original, can_convert=True)
    assert not guide.blocks_gesture("swipe-right")
    controller.switchCurrentInputMode()
    assert bridge.messages[-1]["type"] == "convert"
    event(phase="editing", ready=True, revision=1, edit_requested=True, context_complete=True)
    event("edit_requested", instruction=instruction, original=original, revision=1)
    assert len(requests) == 1 and requests[0].target_text == original
    request = requests[0]
    controller._apply_text_processed(TextProcessingResult(request.request_id, request.session_id, "edit",
                                                          instruction, first_text, .1, True))
    assert bridge.messages[-1]["type"] == "edit_result" and bridge.messages[-1]["text"] == first_text
    assert guide.progress == "input"
    if not result_first:
        event(phase="edited", ready=True, revision=2, has_composition=False)
        assert guide.progress == "input"
    event("settled", phase="edited", text=first_text, revision=2)
    if result_first:
        controller.inlineInput.changed.emit()  # The last native state is still editing.
        assert guide.step == "polish_begin"
        event(phase="edited", ready=True, revision=2, has_composition=False)
    assert guide.progress == "need_polish" and guide.step == "polish_begin"
    assert not guide.allows_conversion()
    begin(controller, event, original=first_text)
    event(phase="listening", ready=True, raw="润色上一句")
    edited(event, "我们三点见吧。")
    assert guide.progress == "need_edit" and guide.step == "edit_begin"
    begin(controller, event)
    event(phase="listening", ready=True, raw="改成四点")
    assert guide.blocks_gesture("tap")
    edited(event, "我们四点见吧。")
    assert guide.progress == "complete" and not guide.hint()


def test_basic_editor_only_offers_the_available_start(inline_ui):
    controller, _, _, _, event = inline_ui
    guide = open_guide(controller, event)
    controller.inlineInput.session_basic_dictation = True
    assert guide.hint()["title"] == "直接说"
    event(phase="listening", ready=True, raw="周五见")
    assert not guide.hint()["alternative"] and guide.blocks_gesture("swipe-right")


def test_missing_manual_polish_can_be_done_as_a_spoken_edit(inline_ui):
    controller, _, _, _, event = inline_ui
    guide = open_guide(controller, event)
    event(phase="listening", ready=True, raw="周五见", can_polish=False)
    dictated(event)
    assert guide.step == "polish_begin"
    begin(controller, event, original="周五见")
    event(phase="listening", ready=True, raw="润色上一句")
    assert guide.step == "apply_polish"
    edited(event, "周五见面吧。")
    assert guide.progress == "need_edit" and guide.step == "edit_begin"


@pytest.mark.mac_only
def test_mac_guide_reads_caret_only_for_initial_placement(monkeypatch):
    import ApplicationServices as ax
    from types import SimpleNamespace
    from proximic_ring.desktop import text_focus
    from proximic_ring.platforms.macos.native_access_worker import _voice_guide_geometry

    selected = ax.AXValueCreate(ax.kAXValueCFRangeType, (2, 8))
    attrs = {(41, "AXFocusedUIElement"): "field", (41, "AXFocusedWindow"): "window", ("field", "AXSelectedTextRange"): selected}
    rects = {"field": (90, 110, 500, 80), "window": (60, 80, 650, 380)}
    reader = SimpleNamespace(ax=ax, front=lambda: {"pid": 41, "window": 111}, application=lambda pid: pid,
                             attr=lambda node, key: attrs.get((node, key)), rect=rects.get)
    def bounds_at_caret(field, attribute, span, output):
        assert field == "field" and attribute == "AXBoundsForRange"
        assert ax.AXValueGetValue(span, ax.kAXValueCFRangeType, None)[1] == (10, 0)
        return 0, ax.AXValueCreate(ax.kAXValueCGRectType, ((150, 138), (0, 18)))
    monkeypatch.setattr(text_focus, "MacAX", lambda: reader)
    monkeypatch.setattr(ax, "AXIsProcessTrusted", lambda: True)
    monkeypatch.setattr(ax, "AXUIElementCopyParameterizedAttributeValue", bounds_at_caret)
    assert _voice_guide_geometry(dict(pid=41, need_caret=True)) == dict(rects, window_id=111, caret=(150, 138, 1, 18))
    assert _voice_guide_geometry(dict(pid=41, need_caret=False)) == dict(rects, window_id=111)
    assert _voice_guide_geometry(dict(pid=13)) == {"focused": False}

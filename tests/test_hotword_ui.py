import pytest
from test_inline_ui import inline_ui
from test_ui_service_settings import item, click, screenshot


def test_independent_hotword_notice_tracks_panel_and_expires(inline_ui):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtTest import QTest
    from proximic_ring.ui.voice.hotword_notice import HotwordNotice

    controller, bridge, _, _, event = inline_ui
    notice = HotwordNotice(controller.hotwords, controller.inlineInput, QGuiApplication.instance())
    window = notice.window
    area = QGuiApplication.primaryScreen().availableGeometry()
    x, y = area.left() + 40, area.center().y()
    try:
        event("voice_panel_frame", frame=[x, y, 230, 32])
        commands = list(bridge.messages)
        key = ("previous", "client", "completed-edit", 1)
        controller.hotwords.learned.emit(key, ["张玮"])
        short = window.geometry()
        assert window.isVisible() and short.left() == x and short.bottom() + 7 == y
        assert window.flags() & Qt.WindowDoesNotAcceptFocus and window.flags() & Qt.WindowTransparentForInput
        assert notice._dismiss.interval() == 5000
        controller.hotwords.learned.emit(key, ["张玮", "Kubernetes"])
        assert window.width() > short.width()
        words = ["很长的项目专有名词" * 4, "MythlinkProximicVoice" * 2]
        controller.hotwords.learned.emit(key, words)
        assert window.width() <= 480 and window.height() > short.height()
        assert all(word in window.rootObject().property("message") for word in words)
        QTest.qWait(200)
        remaining = notice._dismiss.remainingTime()
        event("voice_panel_frame", frame=[x + 24, area.top() + 6, 230, 32])
        assert window.x() == x + 24 and window.y() == area.top() + 6 + 32 + 6
        assert 0 < notice._dismiss.remainingTime() <= remaining
        assert bridge.messages == commands
        QTest.qWait(remaining + 100)
        assert not window.isVisible()
    finally:
        notice.close()


def open_library(root, size, *, entry="hotwordNavigationEntry"):
    from PySide6.QtTest import QTest
    root.resize(*size)
    root.show()
    QTest.qWait(60)
    click(root, entry)
    QTest.qWait(80)
    library = item(root, "personalHotwordSettings")
    assert library.property("visible")
    assert root.property("currentPage") == root.property("hotwordPage")
    return library


def row_control(root, entry, name="hotwordTag"):
    from test_ui_shell import visual_child
    control_name = f"{name}_{entry['id']}"
    control = visual_child(item(root, "hotwordList"), control_name)
    assert control is not None, control_name
    return control


def point(target, y_fraction=0.5):
    from PySide6.QtCore import QPointF
    return target.mapToScene(QPointF(target.width() / 2, target.height() * y_fraction)).toPoint()


def mouse_click(root, target):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    center = point(target)
    assert 0 <= center.x() < root.width() and 0 <= center.y() < root.height()
    QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, center)
    QTest.qWait(50)


def drag(root, start, end):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    QTest.mousePress(root, Qt.LeftButton, Qt.NoModifier, start)
    for step in range(1, 9):
        QTest.mouseMove(root, QPoint(round(start.x() + (end.x() - start.x()) * step / 8),
                                    round(start.y() + (end.y() - start.y()) * step / 8)), 12)


@pytest.mark.parametrize("size", [(1440, 940), (940, 700)])
def test_shared_library_table_add_search_rename_disable_and_delete(inline_ui, tmp_path, size):
    from PySide6.QtTest import QTest
    c, bridge, _, root, _ = inline_ui
    c.asrBackend = "volcengine"
    before = list(bridge.messages), c.inlineInput._utterance_id, c.inlineInput._view.copy()
    for word in ["Kubernetes", "Mythlink", "张玮", "OpenTelemetry", "ProxiMic", "林梓涵",
                 "云原生", "PostgreSQL", "星河计划", "TensorFlow", "字节跳动", "北京大学"]:
        c.hotwords.add(word)
    open_library(root, size)
    field = item(root, "hotwordAddField")
    search = item(root, "hotwordSearchField")
    words = item(root, "hotwordList")
    assert words.width() > 0 and words.height() > 150
    field.setProperty("text", "语音交互")
    mouse_click(root, item(root, "hotwordAddButton"))
    assert field.property("text") == "" and c.hotwords.store.snapshot()[0] == "语音交互"
    first = c.hotwords.entries[0]
    search.setProperty("text", "kube")
    QTest.qWait(40)
    assert words.property("count") == 1
    search.setProperty("text", "")
    QTest.qWait(40)
    assert words.property("count") == len(c.hotwords.entries)
    mouse_click(root, row_control(root, first, "hotwordEditButton"))
    dialog = item(root, "hotwordRenameDialog")
    assert dialog.property("visible") and dialog.property("entryId") == first["id"]
    item(root, "hotwordRenameField").setProperty("text", "语音交互设计")
    item(root, "hotwordEnabledToggle").setProperty("checked", False)
    click(root, "hotwordRenameSaveButton")
    for _ in range(20):
        if not dialog.property("visible"):
            break
        QTest.qWait(15)
    assert not dialog.property("visible")
    edited = c.hotwords.entries[0]
    assert edited["id"] == first["id"] and edited["word"] == "语音交互设计" and not edited["enabled"]
    for use in ("Voice", "Keyboard"):
        assert row_control(root, first, f"hotword{use}Status").property("text") == "已停用"
    mouse_click(root, row_control(root, first, "hotwordDeleteButton"))
    assert first["id"] not in [entry["id"] for entry in c.hotwords.entries]
    screenshot(root, tmp_path, f"hotword-library-{size[0]}.png")
    assert before == (list(bridge.messages), c.inlineInput._utterance_id, c.inlineInput._view.copy())


def test_voice_shortcut_and_live_library_controls(inline_ui):
    from PySide6.QtTest import QTest
    c, _, _, root, _ = inline_ui
    c.asrBackend = "streaming_sensevoice"
    c.hotwords.add("共享词")
    library = open_library(root, (1200, 780), entry="voiceHotwordLibraryButton")
    assert not library.property("voiceBiasAvailable")
    first = c.hotwords.entries[0]
    assert row_control(root, first, "hotwordVoiceStatus").property("text") == "用于编辑"
    c.inlineInput._keyboard_settings_available = False
    c.inlineInput.changed.emit()
    assert row_control(root, first, "hotwordKeyboardStatus").property("text") == "不可用"
    c.inlineInput._keyboard_settings_available = True
    c.inlineInput.changed.emit()
    assert row_control(root, first, "hotwordKeyboardStatus").property("text") == "已启用"
    toggle = item(root, "hotwordAutoLearnToggle")
    assert toggle.property("checked")
    mouse_click(root, toggle)
    assert not c.hotwords.autoLearn
    c.hotwords.autoLearn = True
    c.hotwords.store.learn("correction", ["实时更新"])
    c.hotwords.changed.emit()
    QTest.qWait(80)
    assert toggle.property("checked")
    assert item(root, "hotwordList").property("count") == 2
    assert row_control(root, c.hotwords.entries[0]).property("visible")
    c.asrBackend = "volcengine"
    QTest.qWait(60)
    assert library.property("voiceBiasAvailable")
    assert row_control(root, first, "hotwordVoiceStatus").property("text") == "优先识别"
    c.hotwords.add("长" * 28)
    QTest.qWait(60)
    assert row_control(root, first, "hotwordVoiceStatus").property("text") == "候补"


@pytest.mark.parametrize("size", [(1440, 940), (940, 700)])
def test_drag_to_middle_persists_and_escape_cancels(inline_ui, size):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from proximic_ring.voice.hotwords import HotwordStore
    c, _, _, root, _ = inline_ui
    for i in range(10):
        c.hotwords.add(f"测试词语{i:02}")
    library = open_library(root, size)
    original = c.hotwords.entries
    start = point(row_control(root, original[0], "hotwordDragHandle"))
    end = point(row_control(root, original[3], "hotwordDragHandle"), .8)
    drag(root, start, end)
    assert library.property("dragging")
    QTest.mouseRelease(root, Qt.LeftButton, Qt.NoModifier, end)
    QTest.qWait(80)
    expected = [row["id"] for row in original[1:4] + [original[0]] + original[4:]]
    assert [row["id"] for row in c.hotwords.entries] == expected
    assert [row["id"] for row in HotwordStore(c.hotwords.store.path).entries()] == expected

    start = point(row_control(root, c.hotwords.entries[0], "hotwordDragHandle"))
    end = point(row_control(root, c.hotwords.entries[4], "hotwordDragHandle"), .8)
    drag(root, start, end)
    assert library.property("dragging")
    QTest.keyClick(root, Qt.Key_Escape)
    QTest.mouseRelease(root, Qt.LeftButton, Qt.NoModifier, end)
    QTest.qWait(60)
    assert not library.property("dragging")
    assert [row["id"] for row in c.hotwords.entries] == expected


def test_drag_to_end_keeps_concurrent_learning_and_scrolls(inline_ui):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtTest import QTest
    c, _, _, root, _ = inline_ui
    for i in range(20):
        c.hotwords.add(f"测试词语{i:02}")
    library = open_library(root, (940, 700))
    words = item(root, "hotwordList")
    origin = words.mapToScene(QPointF())
    original = c.hotwords.entries[0]
    start = point(row_control(root, original, "hotwordDragHandle"))
    end = QPoint(start.x(), round(origin.y() + words.height() - 6))
    drag(root, start, end)
    assert library.property("dragging")
    c.hotwords.store.learn("concurrent", ["新学到的词"])
    c.hotwords.changed.emit()
    for _ in range(100):
        QTest.qWait(30)
        scrolled = words.property("contentY") - words.property("originY")
        if scrolled >= words.property("contentHeight") - words.height() - 1:
            break
    assert words.property("contentY") > 0
    QTest.mouseRelease(root, Qt.LeftButton, Qt.NoModifier, end)
    QTest.qWait(100)
    assert c.hotwords.entries[0]["word"] == "新学到的词"
    assert c.hotwords.entries[-1]["id"] == original["id"]
    assert not library.property("dragging")


def test_keyboard_reorder_and_search_gate(inline_ui):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    c, _, _, root, _ = inline_ui
    for word in ("张玮", "Kubernetes", "OpenTelemetry"):
        c.hotwords.add(word)
    library = open_library(root, (940, 700))
    first = c.hotwords.entries[0]
    mouse_click(root, row_control(root, first, "hotwordDragHandle"))
    QTest.keyClick(root, Qt.Key_Down, Qt.AltModifier)
    QTest.qWait(60)
    assert c.hotwords.entries[1]["id"] == first["id"]

    item(root, "hotwordSearchField").setProperty("text", "Telemetry")
    QTest.qWait(40)
    expected = c.hotwords.entries
    start = point(row_control(root, first, "hotwordDragHandle"))
    end = start + QPoint(0, 80)
    drag(root, start, end)
    assert not library.property("dragging")
    QTest.mouseRelease(root, Qt.LeftButton, Qt.NoModifier, end)
    QTest.keyClick(root, Qt.Key_Down, Qt.AltModifier)
    assert c.hotwords.entries == expected


@pytest.mark.parametrize("action", ["edit", "delete"])
def test_action_press_does_not_act_on_the_wrong_row_during_update(inline_ui, action):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    c, _, _, root, _ = inline_ui
    c.hotwords.add("Kubernetes")
    c.hotwords.add("张玮")
    open_library(root, (940, 700))
    entry = c.hotwords.entries[0]
    action_name = "hotwordEditButton" if action == "edit" else "hotwordDeleteButton"
    button = row_control(root, entry, action_name)
    end = point(button)
    QTest.mousePress(root, Qt.LeftButton, Qt.NoModifier, end)
    assert button.property("pressed")
    c.hotwords.add("新学到的词")
    QTest.qWait(100)
    QTest.mouseRelease(root, Qt.LeftButton, Qt.NoModifier, end)
    QTest.qWait(60)
    assert c.hotwords.entries[0]["word"] == "新学到的词"
    if action == "edit":
        dialog = item(root, "hotwordRenameDialog")
        assert not dialog.property("visible") or dialog.property("entryId") == entry["id"]
    else:
        assert "Kubernetes" in [row["word"] for row in c.hotwords.entries]

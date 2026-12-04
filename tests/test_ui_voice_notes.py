from datetime import datetime, timedelta

from test_inline_ui import inline_ui
from test_ui_shell import visual_child


def test_voice_notes_sidebar_opens_todos_memos_and_original_recordings(inline_ui):
    from PySide6.QtCore import Property, QObject, QMetaObject, QPointF, Qt, Signal, Slot
    from PySide6.QtTest import QTest

    class Notes(QObject):
        changed = Signal()
        playbackChanged = Signal()
        syncStatusChanged = Signal()

        def __init__(self):
            super().__init__()
            self.records = []
            self.retry_count = 0
            self.playing_id = ""
            self.playback_error = ""
            self.playback_error_id = ""
            self.sync_warning = ""
            self.is_syncing = False
            self.fail_completion = False
            self.play_requests = []
            self.memo_requests = []
            self.retry_requests = []

        entries = Property("QVariantList", lambda self: self.records, notify=changed)
        statusMessage = Property(str, lambda self: self.sync_warning, notify=changed)
        statusWarning = Property(bool, lambda self: bool(self.sync_warning), notify=changed)
        syncing = Property(bool, lambda self: self.is_syncing, notify=syncStatusChanged)
        canRetry = Property(bool, lambda self: any(row["error"] for row in self.records), notify=changed)
        playingId = Property(str, lambda self: self.playing_id, notify=playbackChanged)
        playbackError = Property(str, lambda self: self.playback_error, notify=playbackChanged)
        playbackErrorId = Property(str, lambda self: self.playback_error_id, notify=playbackChanged)

        @Slot(str)
        def playRecording(self, note_id):
            self.play_requests.append(note_id)
            self.playing_id = "" if self.playing_id == note_id else note_id
            self.playbackChanged.emit()

        @Slot()
        def retry(self):
            self.retry_count += 1

        @Slot(str)
        def retryRecording(self, note_id):
            self.retry_requests.append(note_id)
            for note in self.records:
                if note["id"] == note_id:
                    note.update(error="", status="正在转写…")
            self.changed.emit()

        @Slot(str, str, bool)
        def setMemoCompleted(self, note_id, item_id, completed):
            self.memo_requests.append((note_id, item_id, completed))
            self.sync_warning = "待办状态保存失败，请重试" if self.fail_completion else ""
            if not self.fail_completion:
                source = next(note for note in self.records if note["id"] == note_id)
                next(item for item in source["memoItems"] if item["id"] == item_id)["completed"] = completed
            self.changed.emit()

    controller, _, _, root, _ = inline_ui
    root.resize(940, 560)
    root.setProperty("topPadding", 28)
    root.show()
    QTest.qWait(40)
    group = visual_child(root.contentItem(), "voiceNavigationGroup")
    nav = visual_child(root.contentItem(), "mainNav6")
    todo_nav = visual_child(root.contentItem(), "voiceNotesNavTodo")
    memo_nav = visual_child(root.contentItem(), "voiceNotesNavMemo")
    recordings_nav = visual_child(root.contentItem(), "voiceNotesNavRecordings")
    notes_page = root.findChild(QObject, "voiceNotesPage")
    memo_page = root.findChild(QObject, "voiceMemosPage")
    notes = Notes()
    notes_page.setProperty("notes", notes)
    today = datetime.now().astimezone().date()
    first = today.replace(day=1).isoformat()
    fifth = today.replace(day=5).isoformat()

    def click(item):
        assert item.property("visible") and item.property("enabled")
        point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
        QTest.mouseClick(root, Qt.MouseButton.LeftButton, pos=point)
        QTest.qWait(40)

    def select_calendar(picker, action):
        click(picker)
        popup = picker.findChild(QObject, picker.objectName() + "Calendar")
        assert popup.property("visible")
        click(visual_child(root.contentItem(), picker.objectName() + action))
        assert not popup.property("visible")

    assert nav.property("text") == "语音随记"
    assert not nav.property("childRoute")
    assert group.property("expanded") and not todo_nav.property("visible")
    sync_indicator = nav.findChild(QObject, "mainNav6BusyIndicator")
    assert not sync_indicator.property("visible")
    notes.is_syncing = True
    notes.syncStatusChanged.emit()
    QTest.qWait(40)
    assert not nav.property("expanded")
    assert sync_indicator.property("visible") and sync_indicator.property("running")
    nav_label = next(child for child in nav.findChildren(QObject) if child.property("text") == "语音随记")
    assert not nav_label.property("truncated")
    QMetaObject.invokeMethod(nav, "click")
    QTest.qWait(40)
    assert nav.property("expanded") and group.property("expanded")
    assert sync_indicator.property("visible")
    notes.is_syncing = False
    notes.syncStatusChanged.emit()
    assert not sync_indicator.property("visible") and not sync_indicator.property("running")
    assert memo_page.property("visible") and memo_page.property("showTodos")
    assert todo_nav.property("checked")
    assert memo_page.findChild(QObject, "voiceMemosEmpty").property("text") == "暂无待办。"
    assert [child.property("text") for child in (todo_nav, memo_nav, recordings_nav)] == ["待办", "备忘", "录音"]
    assert all(child.property("childRoute") and child.property("visible")
               for child in (todo_nav, memo_nav, recordings_nav))
    utility = visual_child(root.contentItem(), "sidebarAccountButton")
    assert todo_nav.mapToScene(QPointF()).y() < memo_nav.mapToScene(QPointF()).y()
    assert memo_nav.mapToScene(QPointF()).y() < recordings_nav.mapToScene(QPointF()).y()
    assert recordings_nav.mapToScene(QPointF(0, recordings_nav.height())).y() <= utility.mapToScene(QPointF()).y()
    assert utility.mapToScene(QPointF(0, utility.height())).y() <= root.height()

    QMetaObject.invokeMethod(group, "click")
    assert not group.property("expanded") and nav.property("expanded")
    QMetaObject.invokeMethod(nav, "click")
    assert not group.property("expanded") and not nav.property("expanded")
    assert not todo_nav.property("visible")
    assert not controller._settings.value("ui/voiceInputNavExpanded", True, type=bool)
    assert not controller._settings.value("ui/voiceNotesNavExpanded", True, type=bool)
    QMetaObject.invokeMethod(group, "click")
    assert group.property("expanded") and not nav.property("expanded")
    QMetaObject.invokeMethod(nav, "click")
    assert group.property("expanded") and nav.property("expanded")
    assert controller._settings.value("ui/voiceInputNavExpanded", False, type=bool)
    assert controller._settings.value("ui/voiceNotesNavExpanded", False, type=bool)

    QMetaObject.invokeMethod(recordings_nav, "click")
    QTest.qWait(40)
    assert notes_page.property("visible")
    assert notes_page.findChild(QObject, "voiceNotesEmpty").property("visible")
    click(notes_page.findChild(QObject, "voiceNotesModelsButton"))
    preferences = root.findChild(QObject, "runtimeSettingsDialog")
    QTest.qWait(140)
    assert preferences.isVisible() and root.property("settingsCategory") == "voice"
    assert root.property("settingsSubsection") == "notes"
    assert visual_child(root.contentItem(), "settingsVoiceNotesEntry").property("checked")
    assert root.findChild(QObject, "voiceNotesSettings").property("visible")
    root.openWork(6)
    QTest.qWait(140)
    todo_nav = visual_child(root.contentItem(), "voiceNotesNavTodo")
    memo_nav = visual_child(root.contentItem(), "voiceNotesNavMemo")
    recordings_nav = visual_child(root.contentItem(), "voiceNotesNavRecordings")

    notes.records = [{
        "id": "ringo:1", "recordedAt": f"{first} 15:00:44", "duration": "0:12",
        "transcript": "",
        "status": "", "error": "", "audioAvailable": False,
    }]
    notes.changed.emit()
    QTest.qWait(40)
    assert not notes_page.findChild(QObject, "voiceNotesEmpty").property("visible")
    assert not visual_child(notes_page, "voiceNotesPlayButton").property("visible")
    assert not visual_child(notes_page, "voiceNotesTranscript").property("visible")
    notes.records[0].update(audioAvailable=True, transcript="记一下，本周五下班前提交文档。")
    notes.changed.emit()
    QTest.qWait(40)
    transcript = visual_child(notes_page, "voiceNotesTranscript")
    assert transcript.property("visible") and transcript.property("selectByMouse")
    assert transcript.property("text") == "记一下，本周五下班前提交文档。"
    assert visual_child(notes_page, "voiceNotesTranscriptButton") is None
    metadata = visual_child(notes_page, "voiceNotesMetadata")
    assert metadata.property("text") == f"{first} 15:00:44 · 0:12"
    assert not metadata.property("truncated")
    play = visual_child(notes_page, "voiceNotesPlayButton")
    assert play.property("visible")
    assert play.property("text") == "播放"
    QMetaObject.invokeMethod(play, "click")
    assert play.property("text") == "停止"
    QMetaObject.invokeMethod(play, "click")
    assert play.property("text") == "播放"
    assert notes.play_requests == ["ringo:1", "ringo:1"]
    notes.playback_error_id = "ringo:1"
    notes.playback_error = "无法播放录音"
    notes.playbackChanged.emit()
    assert visual_child(notes_page, "voiceNotesEntryStatus").property("text") == "无法播放录音"
    notes.records[0]["error"] = "转写暂不可用"
    notes.changed.emit()
    QTest.qWait(40)
    retry = notes_page.findChild(QObject, "voiceNotesRetry")
    assert retry.property("visible")
    QMetaObject.invokeMethod(retry, "click")
    assert notes.retry_count == 1
    retry_recording = visual_child(notes_page, "voiceNotesRetryRecording")
    assert retry_recording.property("visible")
    QMetaObject.invokeMethod(retry_recording, "click")
    QTest.qWait(40)
    assert notes.retry_requests == ["ringo:1"]
    assert not visual_child(notes_page, "voiceNotesRetryRecording").property("visible")

    notes.records[0]["processing"] = True
    notes.changed.emit()
    QMetaObject.invokeMethod(todo_nav, "click")
    assert memo_page.findChild(QObject, "voiceMemosEmpty").property("text") == "正在整理备忘录…"
    notes.records[0].update(status="", processing=False)

    due_at = "2026-12-12T10:30:00+08:00"
    notes.records[0].update(recordedDate=first, memoItems=[
        {"id": "upload", "kind": "todo", "text": "提交文档", "dueAt": due_at, "completed": False},
        {"id": "location", "kind": "memo", "text": "文档保存在项目目录", "dueAt": "", "completed": False},
    ])
    notes.records.insert(0, {
        **notes.records[0], "id": "ringo:2", "recordedAt": f"{fifth} 15:00:44", "recordedDate": fifth,
        "transcript": "还要核对项目数据。",
        "memoItems": [{"id": "check", "kind": "todo", "text": "核对数据", "dueAt": "", "completed": False}],
    })
    notes.records[1:1] = [
        {**notes.records[1], "id": f"other:{index}", "memoItems": []} for index in range(6)
    ]
    notes.changed.emit()
    QTest.qWait(40)
    assert memo_page.property("visible")
    assert not notes_page.property("visible")
    assert todo_nav.property("checked")
    memo_list = memo_page.findChild(QObject, "voiceNotesMemoList")
    assert memo_list.property("count") == 2

    to_date = memo_page.findChild(QObject, "voiceNotesMemoToDate")
    select_calendar(to_date, "Day" + first)
    assert memo_list.property("count") == 1
    assert visual_child(memo_page, "voiceNotesMemoRecordedAt").property("text").endswith(f"{first} 15:00:44")
    assert visual_child(memo_page, "voiceNotesMemoText").property("text") == "提交文档"
    expected_due = datetime.fromisoformat(due_at).astimezone().strftime("%Y-%m-%d %H:%M")
    assert visual_child(memo_page, "voiceNotesMemoDueAt").property("text") == expected_due
    checkbox = visual_child(memo_page, "voiceNotesMemoCheckbox")
    assert not checkbox.property("checked")

    notes.fail_completion = True
    QTest.mouseClick(root, Qt.MouseButton.LeftButton, pos=checkbox.mapToScene(QPointF(12, 12)).toPoint())
    QTest.qWait(40)
    warning = memo_page.findChild(QObject, "voiceMemosStatus")
    assert warning.property("visible") and "保存失败" in warning.property("text")
    checkbox = visual_child(memo_page, "voiceNotesMemoCheckbox")
    assert not checkbox.property("checked")
    notes.fail_completion = False

    QTest.mouseClick(root, Qt.MouseButton.LeftButton, pos=checkbox.mapToScene(QPointF(12, 12)).toPoint())
    QTest.qWait(40)
    checkbox = visual_child(memo_page, "voiceNotesMemoCheckbox")
    assert checkbox.property("checked")
    QTest.mouseClick(root, Qt.MouseButton.LeftButton, pos=checkbox.mapToScene(QPointF(12, 12)).toPoint())
    QTest.qWait(40)
    assert not visual_child(memo_page, "voiceNotesMemoCheckbox").property("checked")
    assert not warning.property("visible")
    assert notes.memo_requests == [("ringo:1", "upload", True), ("ringo:1", "upload", True), ("ringo:1", "upload", False)]

    QMetaObject.invokeMethod(memo_nav, "click")
    QTest.qWait(40)
    assert memo_nav.property("checked") and not todo_nav.property("checked")
    assert memo_list.property("count") == 1
    assert visual_child(memo_page, "voiceNotesMemoText").property("text") == "文档保存在项目目录"
    disclosure = visual_child(memo_page, "voiceMemoDisclosure")
    source_action = visual_child(memo_page, "voiceNotesMemoSource")
    play_action = visual_child(memo_page, "voiceMemoPlayButton")
    assert not source_action.property("visible") and not play_action.property("visible")
    click(disclosure)
    click(play_action)
    assert play_action.property("text") == "停止播放"
    click(play_action)
    assert play_action.property("text") == "播放录音"
    assert notes.play_requests[-2:] == ["ringo:1", "ringo:1"]
    click(source_action)
    QTest.qWait(40)
    assert notes_page.property("visible")
    assert recordings_nav.property("checked")
    assert notes_page.property("sourceId") == "ringo:1"
    assert not memo_page.property("visible")
    recording_list = notes_page.findChild(QObject, "voiceNotesList")
    source = next(row for row in recording_list.property("contentItem").childItems()
                  if row.objectName() == "voiceNotesEntry" and row.property("sourceSelected"))
    source_text = visual_child(source, "voiceNotesTranscript")
    assert source_text.property("text") == "记一下，本周五下班前提交文档。"
    assert 0 < source_text.mapToScene(QPointF()).y() < root.height()

    QMetaObject.invokeMethod(memo_nav, "click")
    assert not memo_page.property("showTodos")
    assert to_date.property("selectedDate") == first
    QMetaObject.invokeMethod(todo_nav, "click")
    select_calendar(to_date, "Clear")
    from_date = memo_page.findChild(QObject, "voiceNotesMemoFromDate")
    select_calendar(from_date, "Day" + fifth)
    assert memo_list.property("count") == 1
    assert visual_child(memo_page, "voiceNotesMemoText").property("text") == "核对数据"
    assert not visual_child(memo_page, "voiceNotesMemoDueAt").property("visible")
    checkbox = visual_child(memo_page, "voiceNotesMemoCheckbox")
    assert checkbox.property("visible")
    QTest.mouseClick(root, Qt.MouseButton.LeftButton, pos=checkbox.mapToScene(QPointF(12, 12)).toPoint())
    assert notes.memo_requests[-1] == ("ringo:2", "check", True)

    select_calendar(from_date, "Clear")
    empty_day = today.replace(day=6).isoformat()
    select_calendar(from_date, "Day" + empty_day)
    assert memo_list.property("count") == 0
    assert from_date.property("selectedDate") == empty_day

    monday = today - timedelta(days=today.weekday())
    sunday = monday + timedelta(days=6)
    base = notes.records[0]
    notes.records = [
        {**base, "id": label, "recordedDate": day, "recordedAt": day,
         "memoItems": [{"id": label, "kind": kind, "text": label, "dueAt": "", "completed": done}]}
        for label, day, kind, done in (
            ("待办甲", today.isoformat(), "todo", False),
            ("待办乙", today.isoformat(), "todo", True),
            ("本周日", sunday.isoformat(), "todo", False),
            ("上周日", (monday - timedelta(days=1)).isoformat(), "todo", True),
            ("下周一", (monday + timedelta(days=7)).isoformat(), "todo", False),
            ("无录音日期", "", "todo", False),
            ("今日备忘", today.isoformat(), "memo", False),
        )
    ]
    notes.changed.emit()
    assert from_date.property("selectedDate") == empty_day
    today_filter = visual_child(memo_page, "voiceMemosDate_today")
    week_filter = visual_child(memo_page, "voiceMemosDate_week")
    completed_filter = visual_child(memo_page, "voiceMemosCompletion_completed")
    incomplete_filter = visual_child(memo_page, "voiceMemosCompletion_incomplete")
    click(today_filter)
    assert memo_list.property("count") == (3 if today == sunday else 2)
    assert from_date.property("selectedDate") == to_date.property("selectedDate") == today.isoformat()
    click(completed_filter)
    assert memo_list.property("count") == 1
    assert visual_child(memo_page, "voiceNotesMemoText").property("text") == "待办乙"
    click(memo_nav)
    assert not completed_filter.property("visible")
    assert memo_list.property("count") == 1
    assert visual_child(memo_page, "voiceNotesMemoText").property("text") == "今日备忘"
    click(todo_nav)
    assert completed_filter.property("primary")
    click(week_filter)
    assert from_date.property("selectedDate") == monday.isoformat()
    assert to_date.property("selectedDate") == sunday.isoformat()
    assert memo_list.property("count") == 1
    click(incomplete_filter)
    assert memo_list.property("count") == 2
    click(week_filter)
    assert memo_list.property("count") == 4
    assert from_date.property("selectedDate") == to_date.property("selectedDate") == ""

    yesterday = (today - timedelta(days=1)).isoformat()
    notes.records.extend([
        {**base, "id": label, "recordedDate": day, "recordedAt": day, "audioAvailable": bool(day),
         "memoItems": [{"id": label, "kind": "memo", "text": label, "dueAt": "", "completed": False}]}
        for label, day in (
            ("昨日备忘", yesterday),
            ("无日期备忘", ""),
            ("另一条今日备忘", today.isoformat()),
        )
    ])
    notes.changed.emit()
    click(memo_nav)
    assert memo_list.property("count") == 4
    content = memo_list.property("contentItem")
    headings = sorted((child for child in content.childItems()
                       if child.objectName() == "voiceMemoDateHeading" and child.property("visible")),
                      key=lambda child: child.y())
    assert [heading.property("text") for heading in headings] == [today.isoformat(), yesterday, "日期未知"]
    rows = {visual_child(row, "voiceNotesMemoText").property("text"): row
            for row in content.childItems() if row.objectName() == "voiceMemoRow"}
    assert headings[0].y() < rows["今日备忘"].y() < rows["另一条今日备忘"].y() < headings[1].y()
    click(visual_child(rows["昨日备忘"], "voiceMemoDisclosure"))
    assert rows["昨日备忘"].property("expanded")
    unknown = rows["无日期备忘"]
    unknown_disclosure = visual_child(unknown, "voiceMemoDisclosure")
    unknown_disclosure.forceActiveFocus(Qt.FocusReason.TabFocusReason)
    QTest.keyClick(root, Qt.Key.Key_Space)
    QTest.qWait(40)
    assert unknown.property("expanded") and not rows["昨日备忘"].property("expanded")
    assert visual_child(unknown, "voiceNotesMemoSource").property("visible")
    assert not visual_child(unknown, "voiceMemoPlayButton").property("visible")

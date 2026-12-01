from test_inline_ui import inline_ui
from test_ui_shell import visual_child


def test_voice_notes_is_a_first_level_route_and_expands_transcript(inline_ui):
    from PySide6.QtCore import Property, QObject, QMetaObject, QPointF, Signal, Slot
    from PySide6.QtTest import QTest

    class Notes(QObject):
        changed = Signal()

        def __init__(self):
            super().__init__()
            self.records = []
            self.retry_count = 0

        entries = Property("QVariantList", lambda self: self.records, notify=changed)
        statusMessage = Property(str, lambda self: "摘要暂不可用" if self.records else "", notify=changed)
        statusWarning = Property(bool, lambda self: bool(self.records), notify=changed)
        canRetry = Property(bool, lambda self: bool(self.records), notify=changed)

        @Slot()
        def retry(self):
            self.retry_count += 1

    _, _, _, root, _ = inline_ui
    root.resize(940, 560)
    root.setProperty("topPadding", 28)
    root.show()
    QTest.qWait(40)
    group = visual_child(root.contentItem(), "voiceNavigationGroup")
    nav = visual_child(root.contentItem(), "mainNav6")
    notes_page = root.findChild(QObject, "voiceNotesPage")
    notes = Notes()
    notes_page.setProperty("notes", notes)

    assert nav.property("text") == "语音随记"
    assert not nav.property("childRoute")
    QMetaObject.invokeMethod(group, "click")
    assert nav.property("visible")
    QMetaObject.invokeMethod(group, "click")
    QMetaObject.invokeMethod(nav, "click")
    QTest.qWait(40)
    assert notes_page.property("visible")
    assert notes_page.findChild(QObject, "voiceNotesEmpty").property("visible")
    utility = visual_child(root.contentItem(), "sidebarUtilityBar")
    assert utility.mapToScene(QPointF(0, utility.height())).y() <= root.height()

    notes.records = [{
        "id": "ringo:1", "recordedAt": "12 月 1 日 15:00", "duration": "0:12",
        "summary": "周五提交文档。", "transcript": "记一下，本周五下班前提交文档。",
        "status": "", "error": "",
    }]
    notes.changed.emit()
    QTest.qWait(40)
    assert not notes_page.findChild(QObject, "voiceNotesEmpty").property("visible")
    summary = visual_child(notes_page, "voiceNotesSummary")
    transcript = visual_child(notes_page, "voiceNotesTranscript")
    expand = visual_child(notes_page, "voiceNotesTranscriptButton")
    assert summary.property("text") == "周五提交文档。"
    assert not transcript.property("visible")
    QMetaObject.invokeMethod(expand, "click")
    assert transcript.property("visible")
    assert transcript.property("text") == "记一下，本周五下班前提交文档。"
    QMetaObject.invokeMethod(expand, "click")
    assert not transcript.property("visible")
    retry = notes_page.findChild(QObject, "voiceNotesRetry")
    assert retry.property("visible")
    QMetaObject.invokeMethod(retry, "click")
    assert notes.retry_count == 1

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: page
    objectName: "voiceMemosPage"
    required property var notes
    required property bool showTodos
    property string datePreset: ""
    property string customFromDate: ""
    property string customToDate: ""
    property string completionFilter: "all"
    property string expandedMemoKey: ""
    property date currentDay: new Date()
    readonly property string fromDate: datePreset ? presetBoundary(false) : customFromDate
    readonly property string toDate: datePreset ? presetBoundary(true) : customToDate
    readonly property var entries: notes ? notes.entries : []
    readonly property bool hasPending: entries.some(row => row.processing)
    readonly property var items: {
        const rows = []
        for (const entry of entries) {
            for (const item of (entry.memoItems || [])) {
                rows.push({recordingId: entry.id, recordedAt: entry.recordedAt,
                           recordedDate: entry.recordedDate || "", audioAvailable: !!entry.audioAvailable,
                           item: item, originalIndex: rows.length})
            }
        }
        return rows
    }
    readonly property var filteredItems: items.filter(row => row.item.kind === (showTodos ? "todo" : "memo")
        && (!showTodos || completionFilter === "all" || !!row.item.completed === (completionFilter === "completed"))
        && ((!fromDate && !toDate) || (row.recordedDate && (!fromDate || row.recordedDate >= fromDate)
            && (!toDate || row.recordedDate <= toDate))))
    readonly property var sortedMemos: showTodos ? [] : filteredItems.slice().sort(
        (first, second) => second.recordedDate.localeCompare(first.recordedDate)
            || first.originalIndex - second.originalIndex)
    signal sourceRequested(string noteId)
    spacing: 12

    FigmaTheme { id: theme }

    onVisibleChanged: if (visible && datePreset) currentDay = new Date()
    Timer {
        interval: 60000; repeat: true
        running: page.visible && !!page.datePreset
        onTriggered: page.currentDay = new Date()
    }

    function presetBoundary(endOfWeek) {
        if (datePreset === "today") return Qt.formatDate(currentDay, "yyyy-MM-dd")
        const daysSinceMonday = (currentDay.getDay() + 6) % 7
        const day = currentDay.getDate() - daysSinceMonday + (endOfWeek ? 6 : 0)
        return Qt.formatDate(new Date(currentDay.getFullYear(), currentDay.getMonth(), day, 12), "yyyy-MM-dd")
    }

    function toggleDatePreset(preset) {
        currentDay = new Date()
        customFromDate = ""
        customToDate = ""
        datePreset = datePreset === preset ? "" : preset
    }

    function setDateBound(from, date) {
        customFromDate = from ? date : fromDate
        customToDate = from ? toDate : date
        datePreset = ""
    }

    function setCompleted(recordingId, itemId, completed) {
        const position = list.contentY
        notes.setMemoCompleted(recordingId, itemId, completed)
        Qt.callLater(() => { list.contentY = position; list.returnToBounds() })
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 8
        RowLayout {
            visible: page.showTodos
            spacing: 4
            Repeater {
                model: [
                    { value: "all", label: "全部" },
                    { value: "incomplete", label: "未完成" },
                    { value: "completed", label: "已完成" }
                ]
                FigmaAction {
                    required property var modelData
                    objectName: "voiceMemosCompletion_" + modelData.value
                    text: modelData.label
                    primary: page.completionFilter === modelData.value; quiet: !primary
                    leftPadding: 10; rightPadding: 10
                    Accessible.checkable: true; Accessible.checked: primary
                    onClicked: page.completionFilter = modelData.value
                }
            }
        }
        Item { Layout.fillWidth: true }
        RowLayout {
            spacing: 4
            Repeater {
                model: [{ value: "today", label: "今天" }, { value: "week", label: "本周" }]
                FigmaAction {
                    required property var modelData
                    objectName: "voiceMemosDate_" + modelData.value
                    text: modelData.label
                    primary: page.datePreset === modelData.value; quiet: !primary
                    leftPadding: 10; rightPadding: 10
                    Accessible.checkable: true; Accessible.checked: primary
                    onClicked: page.toggleDatePreset(modelData.value)
                }
            }
        }
        VoiceMemoDatePicker {
            objectName: "voiceNotesMemoFromDate"
            Accessible.name: "记录起始日期"
            placeholderText: "起始日期"
            selectedDate: page.fromDate
            maximumDate: page.toDate
            onDateSelected: value => page.setDateBound(true, value)
        }
        Label { text: "至"; color: theme.muted; font.family: theme.family; font.pixelSize: 14 }
        VoiceMemoDatePicker {
            objectName: "voiceNotesMemoToDate"
            Accessible.name: "记录结束日期"
            placeholderText: "结束日期"
            selectedDate: page.toDate
            minimumDate: page.fromDate
            onDateSelected: value => page.setDateBound(false, value)
        }
    }

    RowLayout {
        id: feedback
        readonly property bool canRetry: page.notes ? page.notes.canRetry : false
        readonly property string warningMessage: {
            if (page.notes && page.notes.statusWarning) return page.notes.statusMessage
            const failed = page.entries.find(row => row.error)
            return failed ? failed.error : ""
        }
        Layout.fillWidth: true
        visible: !!warningMessage
        spacing: 12
        UiNotice {
            objectName: "voiceMemosStatus"
            Layout.fillWidth: true
            text: feedback.warningMessage
        }
        FigmaAction {
            visible: feedback.canRetry
            text: "重试"
            onClicked: page.notes.retry()
        }
    }

    ListView {
        id: list
        objectName: "voiceNotesMemoList"
        Layout.fillWidth: true; Layout.fillHeight: true
        model: page.showTodos ? page.filteredItems : page.sortedMemos
        spacing: page.showTodos ? 12 : 2; clip: true
        section.property: page.showTodos ? "" : "recordedDate"
        section.delegate: Label {
            required property string section
            objectName: "voiceMemoDateHeading"
            width: list.width
            leftPadding: 12; topPadding: 12; bottomPadding: 4
            text: section || "日期未知"
            color: theme.muted; font.family: theme.family; font.weight: Font.Medium; font.pixelSize: 13
            Accessible.role: Accessible.Heading
        }
        ScrollBar.vertical: PreferenceScrollBar { }

        Label {
            objectName: "voiceMemosEmpty"
            visible: list.count === 0
            anchors.centerIn: parent
            text: page.hasPending ? "正在整理备忘录…"
                : page.fromDate || page.toDate || (page.showTodos && page.completionFilter !== "all")
                    ? "没有符合筛选条件的条目。" : page.showTodos ? "暂无待办。" : "暂无备忘。"
            color: theme.muted; font.family: theme.family; font.pixelSize: 14
        }

        delegate: page.showTodos ? todoDelegate : memoDelegate
    }

    Component {
        id: memoDelegate

        ColumnLayout {
            id: memoRow
            objectName: "voiceMemoRow"
            required property var modelData
            readonly property string key: modelData.recordingId + ":" + modelData.item.id
            readonly property bool expanded: page.expandedMemoKey === key
            readonly property bool playing: page.notes && page.notes.playingId === modelData.recordingId
            readonly property string playbackError: page.notes && page.notes.playbackErrorId === modelData.recordingId
                ? page.notes.playbackError : ""
            width: list.width
            spacing: 0

            FigmaAction {
                id: disclosure
                objectName: "voiceMemoDisclosure"
                Layout.fillWidth: true
                quiet: true
                text: memoRow.modelData.item.text
                leftPadding: 12; rightPadding: 12; topPadding: 8; bottomPadding: 8
                implicitHeight: Math.max(36, contentItem.implicitHeight + topPadding + bottomPadding)
                Accessible.description: memoRow.expanded ? "已展开" : "已折叠"
                onClicked: page.expandedMemoKey = memoRow.expanded ? "" : memoRow.key

                contentItem: RowLayout {
                    spacing: 8
                    Label {
                        objectName: "voiceNotesMemoText"
                        Layout.fillWidth: true
                        text: disclosure.text
                        textFormat: Text.PlainText; wrapMode: Text.Wrap
                        color: theme.text; font.family: theme.family; font.pixelSize: 16
                        Accessible.ignored: true
                    }
                    FigmaIcon {
                        symbol: "chevron-down"
                        rotation: memoRow.expanded ? 0 : -90
                        Layout.preferredWidth: 16; Layout.preferredHeight: 16
                        Accessible.ignored: true
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Layout.leftMargin: 12; Layout.rightMargin: 12; Layout.bottomMargin: 4
                visible: memoRow.expanded
                spacing: 4
                FigmaAction {
                    objectName: "voiceNotesMemoSource"
                    text: "查看原文"; quiet: true
                    implicitHeight: 28; leftPadding: 8; rightPadding: 8
                    onClicked: page.sourceRequested(memoRow.modelData.recordingId)
                }
                FigmaAction {
                    objectName: "voiceMemoPlayButton"
                    visible: memoRow.modelData.audioAvailable
                    text: memoRow.playing ? "停止播放" : "播放录音"
                    quiet: true
                    implicitHeight: 28; leftPadding: 8; rightPadding: 8
                    onClicked: page.notes.playRecording(memoRow.modelData.recordingId)
                }
                Item { Layout.fillWidth: true }
            }
            Label {
                objectName: "voiceMemoPlaybackError"
                Layout.fillWidth: true
                Layout.leftMargin: 12; Layout.rightMargin: 12; Layout.bottomMargin: 4
                visible: memoRow.expanded && !!text
                text: memoRow.playbackError
                textFormat: Text.PlainText; wrapMode: Text.Wrap
                color: theme.warning; font.family: theme.family; font.pixelSize: 13
            }
            Rectangle {
                Layout.fillWidth: true
                Layout.leftMargin: 12; Layout.rightMargin: 12
                implicitHeight: 1; color: theme.line
            }
        }
    }

    Component {
        id: todoDelegate

        Rectangle {
            id: memo
            required property var modelData
            readonly property var item: modelData.item
            readonly property string dueLabel: {
                if (!item.dueAt) return ""
                const date = new Date(item.dueAt)
                return Qt.formatDateTime(date, date.getSeconds() ? "yyyy-MM-dd HH:mm:ss" : "yyyy-MM-dd HH:mm")
            }
            width: list.width
            height: content.implicitHeight + 28
            radius: 12; color: theme.surface; border.color: theme.line

            RowLayout {
                id: content
                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                anchors.margins: 14
                spacing: 8

                CheckBox {
                    id: completion
                    objectName: "voiceNotesMemoCheckbox"
                    Layout.alignment: Qt.AlignTop
                    Layout.preferredWidth: 28; Layout.preferredHeight: 28
                    checked: !!memo.item.completed
                    Accessible.name: [memo.item.text, memo.dueLabel].filter(Boolean).join("，")
                    nextCheckState: () => completion.checkState
                    onClicked: page.setCompleted(memo.modelData.recordingId, memo.item.id, !checked)
                }
                ColumnLayout {
                    Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 4
                    Label {
                        objectName: "voiceNotesMemoText"
                        Layout.fillWidth: true
                        text: memo.item.text
                        color: memo.item.completed ? theme.muted : theme.text
                        font.family: theme.family; font.pixelSize: 16
                        font.strikeout: !!memo.item.completed
                        textFormat: Text.PlainText; wrapMode: Text.Wrap
                    }
                    RowLayout {
                        Layout.fillWidth: true; spacing: 6
                        FigmaIcon {
                            visible: !!memo.dueLabel; symbol: "clock"
                            Layout.preferredWidth: 16; Layout.preferredHeight: 16
                            intrinsicSize: Qt.size(16, 16)
                        }
                        Label {
                            objectName: "voiceNotesMemoDueAt"
                            visible: !!memo.dueLabel; text: memo.dueLabel
                            color: theme.muted; font.family: theme.family; font.pixelSize: 13
                        }
                        Label {
                            objectName: "voiceNotesMemoRecordedAt"
                            Layout.fillWidth: true
                            text: (memo.dueLabel ? "·  " : "") + (memo.modelData.recordedDate
                                ? "录于 " + memo.modelData.recordedAt : memo.modelData.recordedAt)
                            color: theme.muted; font.family: theme.family; font.pixelSize: 13
                            textFormat: Text.PlainText; elide: Text.ElideRight
                        }
                    }
                }
                FigmaAction {
                    objectName: "voiceNotesMemoSource"
                    Layout.alignment: Qt.AlignTop
                    text: "查看原文"; quiet: true
                    implicitHeight: 28; leftPadding: 8; rightPadding: 8
                    onClicked: page.sourceRequested(memo.modelData.recordingId)
                }
            }
        }
    }
}

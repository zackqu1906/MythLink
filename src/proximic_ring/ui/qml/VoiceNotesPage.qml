import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: page
    objectName: "voiceNotesPage"
    property var notes
    property string expandedId: ""
    spacing: 12

    FigmaTheme { id: theme }

    RowLayout {
        id: syncActions
        readonly property string message: page.notes ? page.notes.statusMessage : ""
        readonly property bool canRetry: page.notes ? page.notes.canRetry : false
        Layout.fillWidth: true
        visible: !!message || canRetry
        spacing: 12
        UiNotice {
            objectName: "voiceNotesStatus"
            Layout.fillWidth: true
            text: syncActions.message
            warning: page.notes ? page.notes.statusWarning : false
        }
        Item { Layout.fillWidth: true; visible: !syncActions.message }
        FigmaAction {
            objectName: "voiceNotesRetry"
            visible: syncActions.canRetry
            text: "重试"
            onClicked: page.notes.retry()
        }
    }

    ListView {
        id: list
        objectName: "voiceNotesList"
        Layout.fillWidth: true
        Layout.fillHeight: true
        spacing: 12
        clip: true
        model: page.notes ? page.notes.entries : []
        ScrollBar.vertical: PreferenceScrollBar { }

        Label {
            objectName: "voiceNotesEmpty"
            visible: list.count === 0
            anchors.centerIn: parent
            width: parent.width - 40
            text: "双击 Ringo 开始或结束录音，连接后自动同步。"
            color: theme.muted
            font.family: theme.family; font.pixelSize: 14
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap
        }

        delegate: Rectangle {
            id: entry
            objectName: "voiceNotesEntry"
            required property var modelData
            readonly property bool expanded: page.expandedId === modelData.id
            readonly property bool playing: page.notes && page.notes.playingId === modelData.id
            readonly property string playbackError: page.notes && page.notes.playbackErrorId === modelData.id
                ? page.notes.playbackError : ""
            width: list.width
            height: content.implicitHeight + 40
            radius: 12; color: theme.surface; border.color: theme.line

            ColumnLayout {
                id: content
                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                anchors.margins: 20
                spacing: 8

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    Label {
                        id: metadata
                        objectName: "voiceNotesMetadata"
                        Layout.fillWidth: true
                        text: [entry.modelData.recordedAt, entry.modelData.duration].filter(Boolean).join(" · ")
                        color: theme.muted; font.family: theme.family; font.pixelSize: 14
                        textFormat: Text.PlainText; elide: Text.ElideRight
                        HoverHandler { id: metadataHover }
                        ToolTip.visible: metadataHover.hovered && metadata.truncated
                        ToolTip.text: metadata.text
                    }
                    FigmaAction {
                        objectName: "voiceNotesPlayButton"
                        visible: !!entry.modelData.audioAvailable
                        text: entry.playing ? "停止" : "播放"
                        quiet: true
                        implicitHeight: 28; leftPadding: 8; rightPadding: 8
                        Accessible.name: entry.playing ? "停止播放" : "播放录音"
                        ToolTip.visible: hovered && !pressed
                        ToolTip.delay: 500
                        ToolTip.text: Accessible.name
                        onClicked: page.notes.playRecording(entry.modelData.id)
                    }
                    FigmaAction {
                        objectName: "voiceNotesTranscriptButton"
                        visible: !!entry.modelData.transcript
                        text: entry.expanded ? "收起转写" : "查看转写"
                        quiet: true
                        implicitHeight: 28; leftPadding: 8; rightPadding: 8
                        onClicked: page.expandedId = entry.expanded ? "" : entry.modelData.id
                    }
                }

                Label {
                    objectName: "voiceNotesSummary"
                    Layout.fillWidth: true
                    visible: !!entry.modelData.summary || (!entry.expanded && !!entry.modelData.transcript)
                    text: entry.modelData.summary || entry.modelData.transcript || ""
                    color: theme.text; font.family: theme.family; font.pixelSize: 16
                    textFormat: Text.PlainText; wrapMode: Text.Wrap
                    maximumLineCount: entry.modelData.summary ? 2147483647 : 3
                    elide: entry.modelData.summary ? Text.ElideNone : Text.ElideRight
                }

                Rectangle {
                    Layout.fillWidth: true; Layout.preferredHeight: 1
                    visible: entry.expanded && !!entry.modelData.summary && !!entry.modelData.transcript
                    color: theme.line
                }
                TextEdit {
                    objectName: "voiceNotesTranscript"
                    Layout.fillWidth: true
                    visible: entry.expanded && !!entry.modelData.transcript
                    text: entry.modelData.transcript || ""
                    readOnly: true; selectByMouse: true
                    color: theme.text; font.family: theme.family; font.pixelSize: 14
                    selectionColor: theme.selection; selectedTextColor: theme.text
                    textFormat: TextEdit.PlainText; wrapMode: TextEdit.Wrap
                    Accessible.name: "录音转写"
                }

                Label {
                    objectName: "voiceNotesEntryStatus"
                    Layout.fillWidth: true
                    visible: !!text
                    text: [entry.playbackError, entry.modelData.error || entry.modelData.status].filter(Boolean).join("\n")
                    color: entry.playbackError || entry.modelData.error ? theme.warning : theme.muted
                    font.family: theme.family; font.pixelSize: 13
                    textFormat: Text.PlainText; wrapMode: Text.Wrap
                }
            }
        }
    }
}

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Control {
    id: group
    property string title: ""
    property string description: ""
    property string symbol: ""
    property bool flat: false
    property color surfaceColor: "#FBFCFE"
    default property alias rows: body.data
    Layout.fillWidth: true
    font.pixelSize: theme.bodySize
    padding: 0
    bottomPadding: 0
    implicitWidth: implicitContentWidth + leftPadding + rightPadding
    implicitHeight: implicitContentHeight + topPadding + bottomPadding
    FigmaTheme { id: theme }
    background: null
    contentItem: ColumnLayout {
        spacing: 7
        Label { Layout.fillWidth: true; text: group.title; color: theme.text; font.pixelSize: theme.sectionTitleSize; font.weight: Font.DemiBold; wrapMode: Text.Wrap }
        Label { visible: text.length > 0; Layout.fillWidth: true; text: group.description; color: theme.muted; font.pixelSize: theme.captionSize; wrapMode: Text.Wrap }
        Rectangle {
            Layout.fillWidth: true; implicitHeight: body.implicitHeight + 24
            radius: 11; color: group.surfaceColor; border.color: theme.line
            ColumnLayout { id: body; anchors { top: parent.top; left: parent.left; right: parent.right; margins: 12 } spacing: 12 }
        }
    }
}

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
        Label {
            visible: text.length > 0
            Layout.fillWidth: true
            text: group.title
            color: theme.text
            font.pixelSize: theme.sectionTitleSize
            font.weight: Font.DemiBold
            wrapMode: Text.Wrap
        }
        Label {
            visible: text.length > 0
            Layout.fillWidth: true
            text: group.description
            color: theme.muted
            font.pixelSize: theme.captionSize
            wrapMode: Text.Wrap
        }
        Control {
            Layout.fillWidth: true
            padding: group.flat ? 0 : 12
            background: Rectangle {
                visible: !group.flat
                radius: 11
                color: group.surfaceColor
                border.color: theme.line
            }
            contentItem: ColumnLayout {
                id: body
                spacing: 12
            }
        }
    }
}

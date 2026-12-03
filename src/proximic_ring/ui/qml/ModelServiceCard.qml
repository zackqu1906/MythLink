import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Control {
    id: card
    required property string title
    required property string subtitle
    required property string symbol
    required property string status
    default property alias fields: body.data
    FigmaTheme { id: theme }
    Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumWidth: 0; Layout.preferredWidth: 1
    padding: 15
    implicitHeight: contentItem.implicitHeight + topPadding + bottomPadding
    background: Rectangle { color: "white"; radius: 12; border.color: theme.line }
    contentItem: ColumnLayout {
        spacing: 13
        RowLayout {
            Layout.fillWidth: true; spacing: 9
            Rectangle {
                Layout.preferredWidth: 29; Layout.preferredHeight: 29; radius: 8
                color: theme.settingsSurface
                FigmaIcon { anchors.centerIn: parent; width: 16; height: 16; symbol: card.symbol; tint: theme.settingsInk }
            }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 2
                Label { Layout.fillWidth: true; text: card.title; wrapMode: Text.Wrap; font.weight: Font.DemiBold; color: theme.text; font.pixelSize: 14 }
                Label { Layout.fillWidth: true; text: card.subtitle; wrapMode: Text.Wrap; color: theme.muted; font.pixelSize: 12 }
            }
            Label { text: card.status; font.pixelSize: 11; color: theme.settingsInk }
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: theme.line }
        ColumnLayout { id: body; Layout.fillWidth: true; spacing: 7 }
        Item { Layout.fillHeight: true }
    }
}

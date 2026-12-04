import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

AbstractButton {
    id: control
    property string symbol: ""
    property url iconAsset
    property bool neutral: false
    property bool compact: false
    property bool childRoute: false
    property bool disclosure: false
    property bool expanded: true
    property bool busy: false
    implicitWidth: 180; implicitHeight: 38
    hoverEnabled: enabled
    opacity: enabled ? 1 : 0.4
    Accessible.name: text
    FigmaTheme { id: theme }
    background: Rectangle {
        radius: 8
        color: control.checked || control.down ? (control.neutral ? "#DEDFE1" : theme.selection) : (control.enabled && control.hovered) ? theme.subtle : "transparent"
        border.width: control.visualFocus ? 2 : 0; border.color: control.neutral ? theme.settingsInk : theme.primary
    }
    contentItem: RowLayout {
        spacing: 9
        Item { visible: control.childRoute && !control.compact; Layout.preferredWidth: 17 }
        FigmaIcon { visible: !control.childRoute || control.compact; symbol: control.symbol; asset: control.iconAsset; tint: control.neutral ? theme.settingsInk : "transparent"; selected: control.checked; Layout.preferredWidth: 17; Layout.preferredHeight: 17 }
        Label {
            Layout.fillWidth: true
            visible: !control.compact
            text: control.text; font.family: theme.family; font.pixelSize: 14
            font.weight: control.childRoute ? Font.Normal : Font.Medium
            color: control.checked && !control.neutral ? theme.primary : theme.text
            elide: Text.ElideRight
        }
        Row {
            visible: !control.compact && (control.disclosure || control.busy)
            Layout.alignment: Qt.AlignVCenter
            spacing: 4
            BusyIndicator {
                objectName: control.objectName + "BusyIndicator"
                visible: control.busy
                running: visible
                width: 14; height: 14; padding: 0
                anchors.verticalCenter: parent.verticalCenter
                Accessible.ignored: true
            }
            FigmaIcon {
                visible: control.disclosure
                symbol: "chevron-down"; rotation: control.expanded ? 0 : -90
                width: 16; height: 16
            }
        }
    }
    leftPadding: compact ? 10 : 9; rightPadding: compact ? 8 : 9

}

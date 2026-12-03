import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

AbstractButton {
    id: control
    property string symbol: ""
    property url iconAsset
    property bool childRoute: false
    property bool disclosure: false
    property bool expanded: true
    property bool busy: false
    implicitWidth: 180; implicitHeight: 44
    hoverEnabled: enabled
    opacity: enabled ? 1 : 0.4
    Accessible.name: text
    FigmaTheme { id: theme }
    background: Rectangle {
        radius: 8
        color: control.checked || control.down ? theme.selection : (control.enabled && control.hovered) ? theme.subtle : "transparent"
        border.width: control.visualFocus ? 2 : 0; border.color: theme.primary
    }
    contentItem: RowLayout {
        spacing: 12
        Item { Layout.preferredWidth: control.childRoute ? 32 : 0 }
        FigmaIcon { visible: !control.childRoute; symbol: control.symbol; asset: control.iconAsset; selected: control.checked; Layout.preferredWidth: 20; Layout.preferredHeight: 20 }
        Label {
            Layout.fillWidth: true
            text: control.text; font.family: theme.family; font.pixelSize: 16
            font.weight: control.childRoute ? Font.Normal : Font.Medium
            color: control.checked ? theme.primary : theme.text
            elide: Text.ElideRight
        }
        Row {
            visible: control.disclosure || control.busy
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
    leftPadding: 12; rightPadding: 12
}

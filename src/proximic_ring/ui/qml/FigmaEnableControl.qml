import QtQuick
import QtQuick.Controls

AbstractButton {
    id: control
    property string offLabel: "禁用"
    property string onLabel: "开启"
    implicitWidth: 100; implicitHeight: 30
    hoverEnabled: enabled
    opacity: enabled ? 1 : 0.5
    FigmaTheme { id: theme }
    background: Rectangle {
        radius: 7; color: "#EAECF3"
        border.width: control.visualFocus ? 1 : 0; border.color: theme.primary
    }
    contentItem: Row {
        padding: 3; spacing: 0
        Repeater {
            model: [control.offLabel, control.onLabel]
            AbstractButton {
                id: option
                required property int index
                required property string modelData
                readonly property bool selected: (control.checked ? 1 : 0) === index
                width: (control.availableWidth - 6) / 2; height: control.availableHeight - 6
                hoverEnabled: true; text: modelData
                Accessible.name: control.Accessible.name + " " + modelData
                Accessible.role: Accessible.RadioButton; Accessible.checked: selected
                onClicked: if (!selected) control.clicked()
                background: Rectangle {
                    radius: 5; color: option.selected ? "white" : option.hovered ? "#E1E5F0" : "transparent"
                    border.width: option.visualFocus ? 1 : 0; border.color: theme.primary
                }
                contentItem: Text {
                    text: option.text; font.family: theme.family; font.pixelSize: 12; font.weight: Font.Medium
                    horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                    color: option.selected ? theme.primary : theme.muted
                }
            }
        }
    }
}

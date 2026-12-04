import QtQuick
import QtQuick.Controls.Basic as Basic

Basic.Slider {
    id: control
    implicitHeight: 26; implicitWidth: 120
    leftPadding: 7; rightPadding: 7
    opacity: enabled ? 1 : 0.45
    FigmaTheme { id: theme }
    background: Rectangle {
        x: control.leftPadding; width: control.availableWidth
        y: (control.height - height) / 2; height: 4
        radius: 2; color: theme.line
        Rectangle { width: parent.width * control.visualPosition; height: parent.height; radius: 2; color: theme.primary }
    }
    handle: Rectangle {
        x: control.leftPadding + control.visualPosition * control.availableWidth - width / 2
        y: (control.height - height) / 2; width: 13; height: 13; radius: 7
        color: control.pressed ? theme.primaryPressed : theme.primary
        border.color: control.visualFocus ? theme.text : theme.primary; border.width: 1
    }
}

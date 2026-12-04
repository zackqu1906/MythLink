import QtQuick
import QtQuick.Controls.Basic as Basic

Basic.ScrollBar {
    id: bar
    orientation: Qt.Vertical
    implicitWidth: 14
    padding: 0
    hoverEnabled: true
    policy: Basic.ScrollBar.AsNeeded
    visible: policy !== Basic.ScrollBar.AlwaysOff && size < 1
    minimumSize: height > 0 ? Math.min(1, 24 / height) : 0
    background: null
    contentItem: Item {
        Rectangle {
            anchors.centerIn: parent
            height: parent.height
            width: bar.hovered || bar.pressed ? 4 : 3
            radius: width / 2
            color: bar.pressed ? "#666666" : bar.hovered ? "#848484" : "#A9A9A9"
        }
    }
}

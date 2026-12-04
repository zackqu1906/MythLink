import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

RowLayout {
    id: control
    property string statusText: ""
    property bool statusReady: false
    property string statusObjectName: ""
    property string statusHint: ""
    property alias buttonObjectName: action.objectName
    property alias text: action.text
    property alias buttonEnabled: action.enabled
    signal clicked()
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    Layout.alignment: Qt.AlignRight | Qt.AlignVCenter
    spacing: 12
    FigmaTheme { id: theme }

    Label {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        objectName: control.statusObjectName
        text: control.statusText
        color: control.statusReady ? theme.success : theme.warning
        font.pixelSize: theme.captionSize
        wrapMode: Text.Wrap
        horizontalAlignment: Text.AlignRight
        Accessible.description: control.statusHint
    }
    FigmaAction {
        id: action
        Layout.minimumWidth: implicitWidth
        Layout.maximumWidth: implicitWidth
        onClicked: control.clicked()
    }
}

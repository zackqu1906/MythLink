import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

GridLayout {
    id: row
    required property string label
    required property string value
    property string fieldName: ""
    property string placeholder: ""
    property bool secret: false
    function focusEditor() { field.forceActiveFocus() }
    signal saved(string value)
    columns: width >= 253 ? 2 : 1
    Layout.fillWidth: true; columnSpacing: 7; rowSpacing: 3
    FigmaTheme { id: theme }
    Label { Layout.preferredWidth: row.columns === 2 ? 66 : implicitWidth; text: row.label; color: theme.muted; font.pixelSize: 12 }
    RowLayout {
        Layout.fillWidth: true; spacing: 4
        FigmaTextField {
            id: field; objectName: row.fieldName; Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.preferredHeight: 32
            Accessible.name: row.label; hintText: row.placeholder; font.pixelSize: 13
            echoMode: row.secret && !reveal.checked ? TextInput.Password : TextInput.Normal
            text: row.value
            function save() { if (text !== row.value) row.saved(text) }
            onEditingFinished: save()
            onActiveFocusChanged: if (!activeFocus) save()
        }
        FigmaAction {
            id: reveal; objectName: row.fieldName + "Reveal"; visible: row.secret; text: checked ? "隐藏" : "显示"; checkable: true; quiet: true
            font.pixelSize: 12; implicitHeight: 28; leftPadding: 5; rightPadding: 5
            onVisibleChanged: if (!visible) checked = false
        }
    }
}

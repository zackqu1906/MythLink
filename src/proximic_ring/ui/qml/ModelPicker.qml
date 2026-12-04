import QtQuick
import QtQuick.Layouts

FigmaFormRow {
    id: picker
    required property var settings
    required property string usage
    property string controlName: usage + "ModelPicker"
    readonly property var selection: settings ? settings.selections[usage] : null
    readonly property var choices: selection ? selection.rows : []
    readonly property string kind: selection ? selection.kind : "llm"
    signal configureRequested(string kind)

    preferenceStyle: true
    description: selection && selection.locked ? "断开当前语音连接后可切换模型。" : ""

    FigmaSelect {
        objectName: picker.controlName
        Layout.fillWidth: true
        visible: picker.choices.length > 0
        enabled: picker.selection && !picker.selection.locked
        Accessible.name: picker.title
        textRole: "label"
        valueRole: "id"
        model: picker.choices.concat([{ id: "manage", label: "配置模型…" }])
        currentIndex: picker.choices.findIndex(row => row.id === picker.selection.selected)
        displayText: currentIndex < 0 ? "选择模型" : currentText
        onActivated: index => {
            if (index === picker.choices.length) {
                currentIndex = Qt.binding(() => picker.choices.findIndex(row => row.id === picker.selection.selected))
                picker.configureRequested(picker.kind)
            } else {
                picker.settings.select(picker.usage, picker.choices[index].id)
            }
        }
    }
    FigmaAction {
        objectName: picker.controlName + "Setup"
        Layout.alignment: Qt.AlignRight
        visible: picker.choices.length === 0
        text: "配置模型"
        navigation: true
        Accessible.name: "配置" + picker.title
        onClicked: picker.configureRequested(picker.kind)
    }
}

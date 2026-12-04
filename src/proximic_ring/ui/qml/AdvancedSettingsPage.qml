import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: pane
    objectName: "advancedSettingsPage"
    required property var controller
    property string kind: "all"
    readonly property real speechServicesPosition: speechServices.y
    readonly property real textServicesPosition: textServices.y
    readonly property alias textSection: textServices
    signal gpuSetupRequested()
    spacing: 24

    SpeechServiceSettings {
        id: speechServices
        objectName: "settingsPage4"
        Layout.fillWidth: true
        visible: pane.kind !== "llm"
        controller: pane.controller
        deviceSettingsLocked: controller.connected || controller.busy
        onGpuSetupRequested: pane.gpuSetupRequested()
    }
    TextServiceSettings {
        id: textServices
        objectName: "settingsPage5"
        Layout.fillWidth: true
        visible: pane.kind !== "asr"
        controller: pane.controller
    }
    ClefConnectionSettings {
        Layout.fillWidth: true
        visible: pane.kind === "all"
        connection: pane.controller.clefConnection
    }
}

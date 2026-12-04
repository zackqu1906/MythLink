import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: pane
    objectName: "advancedSettingsPage"
    required property var controller
    property string kind: "all"
    signal gpuSetupRequested()
    spacing: 24

    ClefConnectionSettings {
        Layout.fillWidth: true
        visible: pane.kind === "all"
        connection: pane.controller.clefConnection
    }

    SpeechServiceSettings {
        objectName: "settingsPage4"
        Layout.fillWidth: true
        visible: pane.kind !== "llm"
        controller: pane.controller
        deviceSettingsLocked: controller.connected || controller.busy
        onGpuSetupRequested: pane.gpuSetupRequested()
    }
    TextServiceSettings {
        objectName: "settingsPage5"
        Layout.fillWidth: true
        visible: pane.kind !== "asr"
        controller: pane.controller
    }
}

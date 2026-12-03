import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: pane
    objectName: "advancedSettingsPage"
    required property var controller
    readonly property real speechServicesPosition: speechServices.y
    readonly property real textServicesPosition: textServices.y
    readonly property alias textSection: textServices
    signal gpuSetupRequested()
    spacing: 24

    FigmaFormGroup {
        title: "默认模型"; surfaceColor: "#EFF2FD"
        GridLayout {
            Layout.fillWidth: true; columns: pane.width >= 540 ? 2 : 1; columnSpacing: 16; rowSpacing: 8
            ColumnLayout {
                Layout.fillWidth: true; Layout.preferredWidth: 1
                Label { text: "语音识别模型"; font.pixelSize: 13 }
                FigmaSelect {
                    objectName: "asrBackendCombo"; Layout.fillWidth: true
                    model: ["SenseVoice Small · 本地实时","FunASR Nano · 本地高精度","火山引擎 · 豆包流式识别","百炼 · Qwen-Audio 3.1"]
                    readonly property var ids: ["streaming_sensevoice","funasr_nano","volcengine","bailian"]
                    enabled: !speechServices.voiceSettingsLocked
                    currentIndex: ids.indexOf(pane.controller.asrBackend)
                    displayText: currentIndex < 0 ? pane.controller.asrBackend : currentText
                    onActivated: index => pane.controller.asrBackend = ids[index]
                }
            }
            ColumnLayout {
                Layout.fillWidth: true; Layout.preferredWidth: 1
                Label { text: "文本处理模型"; font.pixelSize: 13 }
                FigmaSelect {
                    objectName: "llmProviderCombo"; Layout.fillWidth: true
                    readonly property var ids: ["bailian","volcengine","local","openai"]
                    model: ids.map((id,i) => (pane.controller.textServiceProfiles[id]?.model || "尚未填写模型") + " · " + ["百炼","火山方舟","本地","自定义"][i])
                    currentIndex: ids.indexOf(pane.controller.llmProvider)
                    onActivated: index => pane.controller.llmProvider = ids[index]
                }
            }
        }
    }
    SpeechServiceSettings {
        id: speechServices
        objectName: "settingsPage4"
        Layout.fillWidth: true
        controller: pane.controller
        deviceSettingsLocked: controller.connected || controller.busy
        onGpuSetupRequested: pane.gpuSetupRequested()
    }
    TextServiceSettings {
        id: textServices
        objectName: "settingsPage5"
        Layout.fillWidth: true
        controller: pane.controller
    }
    ClefConnectionSettings {
        Layout.fillWidth: true
        connection: pane.controller.clefConnection
    }

}

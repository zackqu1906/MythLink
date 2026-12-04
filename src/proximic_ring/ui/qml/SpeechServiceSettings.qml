pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: pane
    required property var controller
    property bool deviceSettingsLocked: false
    readonly property bool voiceSettingsLocked: deviceSettingsLocked
        && (controller.voiceRuntimeReady || controller.voiceRetryPending || controller.busy)
    readonly property bool local: ["streaming_sensevoice", "funasr_nano"].indexOf(controller.asrBackend) >= 0
    signal gpuSetupRequested()
    spacing: 18
    FigmaTheme { id: theme }

    FigmaFormGroup {
        flat: true
        title: "语音识别"; symbol: "microphone"
        description: pane.controller.voiceRuntimeReady ? "断开戒指后可更改识别服务与语言。" : ""
        FigmaFormRow {
            preferenceStyle: true
            title: "识别语言"
            description: "不确定时可选择自动识别。"
            FigmaSelect {
                objectName: "asrLanguageCombo"
                Layout.fillWidth: true
                Accessible.name: "识别语言"
                enabled: !pane.voiceSettingsLocked
                model: ["中文", "自动", "英语", "粤语", "日语", "韩语"]
                currentIndex: ["zh", "auto", "en", "yue", "ja", "ko"].indexOf(pane.controller.asrLanguage)
                displayText: currentIndex < 0 ? pane.controller.asrLanguage : currentText
                onActivated: pane.controller.asrLanguage = ["zh", "auto", "en", "yue", "ja", "ko"][currentIndex]
            }
        }
    }

    ColumnLayout {
        id: download
        readonly property var progress: pane.controller.asrDownload
        readonly property real received: progress.received || 0
        readonly property real total: progress.total || 0
        Layout.fillWidth: true
        visible: pane.controller.asrBackend === "streaming_sensevoice" && progress.received !== undefined
        spacing: 6
        Label {
            id: downloadLabel
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            color: theme.text
            text: download.total > 0 && download.received >= download.total ? "正在校验 SenseVoice 模型…"
                : download.total > 0 ? "正在下载 SenseVoice 模型　%1%（%2 / %3 MB）"
                    .arg(Math.floor(download.received * 100 / download.total))
                    .arg((download.received / 1000000).toFixed(1)).arg((download.total / 1000000).toFixed(1))
                : download.received > 0 ? "正在下载 SenseVoice 模型　已下载 %1 MB".arg((download.received / 1000000).toFixed(1))
                : "正在获取 SenseVoice 模型文件信息…"
        }
        ProgressBar {
            objectName: "senseVoiceDownloadProgress"
            Layout.fillWidth: true
            Accessible.name: downloadLabel.text
            indeterminate: download.visible && download.total === 0
            value: download.total > 0 ? download.received / download.total : 0
        }
    }
    UiNotice {
        Layout.fillWidth: true
        visible: !download.visible && pane.controller.connected && (pane.controller.voiceRetryPending || pane.controller.voiceRuntimeError.length > 0)
        text: pane.controller.voiceRetryPending ? pane.controller.statusDetail : pane.controller.voiceRuntimeError
        warning: !pane.controller.voiceRetryPending
    }
    FigmaAction {
        objectName: "enableConfiguredVoiceButton"
        Layout.alignment: Qt.AlignRight
        visible: pane.controller.connected && !pane.controller.voiceRuntimeReady
        enabled: !pane.voiceSettingsLocked && !pane.controller.touchpad.blocksVoice
        text: pane.controller.voiceRetryPending ? "正在准备语音…" : "启用语音识别"
        primary: true
        onClicked: {
            pane.forceActiveFocus()
            pane.controller.enableConfiguredVoice()
        }
    }

    FigmaFormGroup {
        flat: true
        objectName: "asrAdvancedGroup"
        title: "本地识别性能"
        visible: pane.local
        FigmaFormRow {
            preferenceStyle: true
            objectName: "asrPerformanceRow"
            visible: pane.local
            title: "本地识别性能"
            description: pane.controller.gpuStatusText
            FigmaSelect {
                objectName: "asrDeviceCombo"
                Layout.fillWidth: true
                Accessible.name: "本地识别性能"
                visible: pane.controller.computeDevices.length > 1
                enabled: !pane.voiceSettingsLocked
                model: pane.controller.computeDevices
                textRole: "label"; valueRole: "value"
                currentIndex: indexOfValue(pane.controller.asrDevice)
                onActivated: pane.controller.asrDevice = currentValue
            }
            Label {
                Layout.fillWidth: true
                visible: pane.controller.computeDevices.length <= 1
                text: pane.controller.computeDevices.length ? pane.controller.computeDevices[0].label : "无可用运行设备"
                color: theme.muted; font.pixelSize: 13; wrapMode: Text.Wrap
                horizontalAlignment: Text.AlignRight
            }
            FigmaAction {
                objectName: "gpuInstallButton"
                Layout.alignment: Qt.AlignRight
                text: "安装 NVIDIA 加速"
                visible: pane.controller.gpuInstallerAvailable
                enabled: !pane.voiceSettingsLocked
                onClicked: pane.gpuSetupRequested()
            }
        }
    }
}

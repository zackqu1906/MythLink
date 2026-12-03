import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: pane
    required property var controller
    property bool deviceSettingsLocked: false
    readonly property bool voiceSettingsLocked: deviceSettingsLocked && (controller.voiceRuntimeReady || controller.voiceRetryPending || controller.busy)
    signal gpuSetupRequested()
    FigmaTheme { id: theme }
    spacing: 10
    RowLayout {
        Layout.fillWidth: true
        Label { Layout.fillWidth: true; text: "语音识别服务"; font.pixelSize: theme.sectionTitleSize; font.weight: Font.DemiBold; color: theme.text }
        Label { text: "识别语言"; font.pixelSize: theme.captionSize; color: theme.muted }
        FigmaSelect { objectName: "asrLanguageCombo"; model: ["中文","自动","英语","粤语","日语","韩语"]
            readonly property var codes: ["zh","auto","en","yue","ja","ko"]
            enabled: !pane.voiceSettingsLocked; currentIndex: codes.indexOf(pane.controller.asrLanguage)
            onActivated: pane.controller.asrLanguage = codes[currentIndex] }
    }
    GridLayout {
        Layout.fillWidth: true; columns: pane.width >= 570 ? 2 : 1; columnSpacing: 12; rowSpacing: 12
        ModelServiceCard {
            title: "SenseVoice Small"; subtitle: "本地 · 实时识别"; symbol: "mic"
            status: pane.controller.asrBackend === "streaming_sensevoice" ? "使用中" : "本地"
            Label { Layout.fillWidth: true; text: "启用时自动准备并校验模型文件。"; wrapMode: Text.Wrap; color: theme.muted; font.pixelSize: theme.captionSize }
        }
        ModelServiceCard {
            objectName: "asrHotwordsGroup"; title: "FunASR Nano"; subtitle: "本地 · 高精度识别"; symbol: "tool"
            status: pane.controller.asrBackend === "funasr_nano" ? "使用中" : "本地"
            Label { text: "识别热词"; font.pixelSize: theme.captionSize }
            UiTextArea { objectName: "asrHotwordsField"; Layout.fillWidth: true; Layout.preferredHeight: 62
                enabled: !pane.voiceSettingsLocked; placeholderText: "每行一个热词"; text: pane.controller.asrHotwords
                onActiveFocusChanged: if (!activeFocus && text !== pane.controller.asrHotwords) pane.controller.asrHotwords = text }
        }
        ModelServiceCard {
            objectName: "volcengineSpeechService"; title: "火山引擎"; subtitle: "云端 · 豆包流式语音识别"; symbol: "operation"
            status: pane.controller.asrBackend === "volcengine" ? "使用中" : pane.controller.asrApiKey ? "已配置" : "未配置"
            ModelField { label: "App Key"; placeholder: "填写豆包语音 App Key"; fieldName: "volcengineApiKeyField"; secret: true; enabled: !pane.voiceSettingsLocked
                value: pane.controller.asrApiKey; onSaved: value => pane.controller.asrApiKey = value }
        }
        ModelServiceCard {
            title: "阿里云百炼"; subtitle: "云端 · Qwen-Audio 3.1"; symbol: "mic"
            status: pane.controller.asrBackend === "bailian" ? "使用中" : pane.controller.bailianApiKey ? "已配置" : "未配置"
            Label { text: "识别模型"; font.pixelSize: theme.captionSize; color: theme.muted }
            FigmaSelect { objectName: "bailianAsrModelCombo"; Layout.fillWidth: true; enabled: !pane.voiceSettingsLocked; model: ["连续转写","短句输入"]
                readonly property var ids: ["qwen-audio-3.1-asr-flash-streaming","qwen-audio-3.1-asr-flash-message"]
                currentIndex: ids.indexOf(pane.controller.bailianSpeechModel)
                displayText: currentIndex < 0 ? pane.controller.bailianSpeechModel : currentText
                onActivated: pane.controller.bailianSpeechModel = ids[currentIndex] }
            ModelField { label: "API Key"; fieldName: "bailianApiKeyField"; secret: true; enabled: !pane.voiceSettingsLocked
                value: pane.controller.bailianApiKey; onSaved: value => pane.controller.bailianApiKey = value }
            ModelField { label: "API Host"; fieldName: "bailianApiHostField"; enabled: !pane.voiceSettingsLocked
                value: pane.controller.bailianApiHost; onSaved: value => pane.controller.bailianApiHost = value }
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
        visible: Qt.platform.os === "windows" || pane.controller.computeDevices.length > 1
        FigmaFormRow {
            preferenceStyle: true
            objectName: "asrPerformanceRow"
            visible: true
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

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: pane
    required property var controller
    readonly property var profiles: controller.textServiceProfiles
    readonly property var presets: ["deepseek-v4-pro-ga-260813", "deepseek-v4-1-flash-260910", "doubao-seed-2-0-lite-260215"]
    readonly property var services: [
        {key:"bailian",name:"阿里云百炼",sub:"云端 · Qwen",icon:"tool"},
        {key:"volcengine",name:"火山方舟",sub:"云端 · DeepSeek / 豆包",icon:"operation"},
        {key:"local",name:"本地文本模型",sub:"本地 · Qwen3 4B Instruct",icon:"tool"},
        {key:"openai",name:"OpenAI 兼容服务",sub:"云端或自托管 · 自定义接口",icon:"settings"}
    ]
    FigmaTheme { id: theme }
    spacing: 10
    Label { text: "文本处理服务"; font.pixelSize: theme.sectionTitleSize; font.weight: Font.DemiBold; color: theme.text }
    GridLayout {
        Layout.fillWidth: true; columns: pane.width >= 570 ? 2 : 1; rowSpacing: 12; columnSpacing: 12
        Repeater {
            model: pane.services
            ModelServiceCard {
                id: card
                required property var modelData
                readonly property bool local: modelData.key === "local"
                readonly property var profile: pane.profiles[modelData.key] || ({})
                objectName: "textService_" + modelData.key
                title: modelData.name; subtitle: modelData.sub; symbol: modelData.icon
                status: pane.controller.llmProvider === modelData.key ? "使用中" : local ? (pane.controller.localModelInstalled ? "已安装" : "待下载") : profile.apiKey ? "已配置" : "未配置"
                FigmaSelect {
                    objectName: card.modelData.key === "volcengine" ? "llmModelCombo" : ""; visible: card.modelData.key === "volcengine"; Layout.fillWidth: true
                    Accessible.name: "在线模型"; model: ["DeepSeek V4 Pro","DeepSeek V4.1 Flash","豆包 Seed 2.0","自定义模型标识"]
                    currentIndex: pane.presets.includes(card.profile.model) ? pane.presets.indexOf(card.profile.model) : 3
                    displayText: currentIndex === 3 ? card.profile.model || currentText : currentText
                    onActivated: index => { if (index < 3) pane.controller.saveTextServiceField("volcengine","model",pane.presets[index]); else customModel.focusEditor() }
                }
                ModelField { visible: !card.local; label: "API Key"; fieldName: "modelKey_" + card.modelData.key; secret: true
                    value: card.profile.apiKey || ""; onSaved: value => pane.controller.saveTextServiceField(card.modelData.key,"apiKey",value) }
                ModelField { visible: !card.local; label: "服务地址"; fieldName: "modelUrl_" + card.modelData.key
                    value: card.profile.baseUrl || ""; onSaved: value => pane.controller.saveTextServiceField(card.modelData.key,"baseUrl",value) }
                ModelField { id: customModel; visible: !card.local; label: "模型标识"; fieldName: "modelId_" + card.modelData.key
                    value: card.profile.model || ""; onSaved: value => pane.controller.saveTextServiceField(card.modelData.key,"model",value) }
                RowLayout {
                    visible: card.modelData.key === "bailian"; Layout.fillWidth: true
                    Label { Layout.fillWidth: true; text: "思考模式"; font.pixelSize: theme.captionSize; color: theme.muted }
                    PreferenceSwitch { objectName: card.modelData.key === "bailian" ? "qwenThinkingSwitch" : ""; Accessible.name: "思考模式"; checked: pane.controller.qwenThinkingEnabled; onClicked: pane.controller.qwenThinkingEnabled = checked }
                }
                FigmaAction { objectName: card.local ? "installLocalModelButton" : ""; visible: card.local
                    text: pane.controller.localModelInstalled ? "已安装" : pane.controller.localModelInstalling ? "下载中…" : "下载本地模型"
                    enabled: !pane.controller.localModelInstalled && !pane.controller.localModelInstalling
                    onClicked: pane.controller.installLocalModel() }
                Label { visible: card.local; Layout.fillWidth: true; text: pane.controller.localModelInstallStatus || "下载后在本机运行。"; wrapMode: Text.Wrap; color: theme.muted; font.pixelSize: theme.captionSize }
            }
        }
    }
}

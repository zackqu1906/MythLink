import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

FigmaFormGroup {
    flat: true
    id: group
    required property var bridge
    signal setupRequested(string browser)
    objectName: "browserExtensionSettings"
    title: "浏览器"; symbol: "operation"
    visible: Qt.platform.os === "osx"
    description: "安装 MythLink 浏览器助手，连接网页媒体控制。"
    FigmaFormRow {
        preferenceStyle: true
        title: "Google Chrome"
        controlWidth: 268
        description: group.bridge.chromeDevelopment ? "打开扩展页 → 加载扩展文件夹 → 允许网站访问。" : "从 Chrome 应用商店添加，再允许网站访问。"
        SettingsStatusAction {
            statusObjectName: "chromeExtensionStatus"
            statusText: group.bridge.chromeSummary
            statusReady: group.bridge.chromeConnected
            statusHint: group.bridge.chromeStatus
            buttonObjectName: "connectChromeExtension"
            text: group.bridge.chromeConnected ? "管理扩展" : "安装指引"
            onClicked: group.setupRequested("chrome")
        }
    }
    FigmaFormRow {
        preferenceStyle: true
        title: "Safari"
        controlWidth: 268
        description: "打开扩展页 → 勾选 Mythlink → 允许网站访问。"
        SettingsStatusAction {
            statusObjectName: "safariExtensionStatus"
            statusText: group.bridge.safariSummary
            statusReady: group.bridge.safariConnected
            statusHint: group.bridge.safariStatus
            buttonObjectName: "connectSafariExtension"
            text: group.bridge.safariConnected ? "管理扩展" : "启用指引"
            onClicked: group.setupRequested("safari")
        }
    }
    UiNotice { Layout.fillWidth: true; visible: text.length > 0; text: group.bridge.message; wrapMode: Text.Wrap }
    Label {
        Layout.fillWidth: true
        text: "连接后自动识别网页媒体，进入场景时会显示提示。播放器状态只在本机传递。"
        wrapMode: Text.Wrap; font.pixelSize: 12; color: "#667085"
    }
}

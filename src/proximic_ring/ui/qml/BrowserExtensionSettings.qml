import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

FigmaFormGroup {
    flat: true
    id: group
    required property var bridge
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
            text: group.bridge.chromeConnected ? "管理扩展" : group.bridge.chromeDevelopment ? "打开扩展页" : "打开应用商店"
            onClicked: group.bridge.connectChrome()
        }
    }
    FigmaFormRow {
        visible: group.bridge.chromeDevelopment
        title: "Chrome 扩展文件夹"
        description: "在扩展页开启开发者模式，选择「加载已解压的扩展程序」，然后选取此文件夹。"
        Flow {
            Layout.fillWidth: true; spacing: 5
            FigmaAction { text: "复制路径"; onClicked: group.bridge.copyChromePath() }
            FigmaAction { text: "显示文件夹"; onClicked: group.bridge.revealChrome() }
            FigmaAction { text: "复制扩展页地址"; quiet: true; onClicked: group.bridge.copyChromeExtensionsAddress() }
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
            text: group.bridge.safariConnected ? "管理扩展" : "打开 Safari 设置"
            onClicked: group.bridge.connectSafari()
        }
    }
    UiNotice { Layout.fillWidth: true; visible: text.length > 0; text: group.bridge.message; wrapMode: Text.Wrap }
    Label {
        Layout.fillWidth: true
        text: "连接后自动识别网页媒体，进入场景时会显示提示。播放器状态只在本机传递。"
        wrapMode: Text.Wrap; font.pixelSize: 12; color: "#667085"
    }
}

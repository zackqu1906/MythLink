import QtQuick
import QtQuick.Controls
import QtQuick.Controls.impl
import QtQuick.Layouts

UiScrollView {
    id: page
    required property var controller
    signal voiceRequested(bool history)
    signal gesturesRequested()
    signal touchpadRequested()
    signal helpRequested()
    signal tutorialRequested()
    signal connectionRequested()
    signal deleteHistoryRequested(var record)
    signal devicePickerRequested()
    FigmaTheme { id: theme }
    objectName: "homePage"
    readonly property var connection: page.controller.connectionInfo
    clip: true
    contentWidth: availableWidth
    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
    ScrollBar.vertical.policy: ScrollBar.AlwaysOff
    Component.onCompleted: page.controller.inlineInput.refreshInputMethodVersion()
    onVisibleChanged: {
        if (visible && controller) controller.inlineInput.refreshInputMethodVersion()
    }

    ColumnLayout {
        width: page.availableWidth
        spacing: 24
        PermissionNotice {
            objectName: "homeInputMethodNotice"
            Layout.fillWidth: true
            readonly property string versionState: page.controller.inlineInput.inputMethodVersion.state
            readonly property bool needsInputSettings: versionState === "activation_pending" || versionState === "activation_unknown"
            property bool installationRequested: false
            onVersionStateChanged: installationRequested = false
            visible: page.controller.inlineInput.enabled
                     && (needsInputSettings || versionState === "outdated" || versionState === "not_installed" || versionState === "needs_build")
            message: page.controller.inlineInput.installing ? page.controller.inlineInput.installationMessage
                     : needsInputSettings ? page.controller.inlineInput.inputMethodVersion.detail
                     : (versionState === "not_installed" ? "语音输入法尚未安装。" : "语音输入法待更新。")
                       + (installationRequested ? "\n" + page.controller.inlineInput.installationMessage : "")
            actionText: page.controller.inlineInput.installing ? "处理中…"
                        : needsInputSettings ? "打开键盘设置"
                        : versionState === "not_installed" ? "立即安装" : "立即更新"
            enabled: !page.controller.inlineInput.installing
            onVisibleChanged: if (!visible) installationRequested = false
            onActivated: {
                if (needsInputSettings) {
                    page.controller.inlineInput.openInputSettings()
                    return
                }
                installationRequested = true
                page.controller.inlineInput.installInputMethod()
            }
        }
        ColumnLayout {
            objectName: "homePermissionNotices"
            Layout.fillWidth: true; spacing: 8
            readonly property var notices: page.controller.inlineInput.permissions.essentialWarnings.filter(
                function(item) { return item.kind !== "microphone" || page.controller.audioSource === "microphone" })
            visible: notices.length > 0
            Repeater {
                model: parent.notices
                PermissionNotice {
                    required property var modelData
                    objectName: "homePermission_" + modelData.kind
                    Layout.fillWidth: true
                    message: modelData.text + " 请在「设置 → 设备与权限 → 系统权限」中管理。"
                    actionText: ""
                }
            }
        }
        GridLayout {
            Layout.fillWidth: true
            columns: width >= 850 ? 2 : 1
            columnSpacing: 16; rowSpacing: 16
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredWidth: 418
                Layout.preferredHeight: page.connection.state === "failed" ? 274 : 234
                radius: 16; color: theme.surface; border.color: theme.line
                ColumnLayout {
                    anchors.fill: parent; anchors.margins: 20; spacing: 6
                    RowLayout {
                        Layout.fillWidth: true
                        FigmaIcon { symbol: "ring"; Layout.preferredWidth: 20; Layout.preferredHeight: 20 }
                        Label {
                            Layout.fillWidth: true
                            text: page.controller.deviceName || "我的 Ring"
                            color: theme.text; font.pixelSize: 22; font.weight: Font.Bold; elide: Text.ElideRight
                        }
                        RowLayout {
                            spacing: 0
                            FigmaAction {
                                id: connectionAction
                                objectName: "homeConnectionButton"
                                joinedRight: connectionMenuButton.visible
                                text: page.connection.actionText
                                primary: page.connection.primary
                                primaryColor: page.connection.destructive ? "#B44852" : theme.primary
                                primaryHoverColor: page.connection.destructive ? "#C35A64" : theme.primaryHover
                                primaryPressedColor: page.connection.destructive ? "#933843" : theme.primaryPressed
                                enabled: page.connection.enabled
                                onClicked: page.connectionRequested()
                            }
                            FigmaAction {
                                id: connectionMenuButton
                                objectName: "homeR1ConnectionMenuButton"
                                joinedLeft: true
                                primary: connectionAction.primary
                                primaryColor: connectionAction.primaryColor
                                primaryHoverColor: connectionAction.primaryHoverColor
                                primaryPressedColor: connectionAction.primaryPressedColor
                                contentItem: Item {
                                    IconImage {
                                        anchors.centerIn: parent
                                        source: "../assets/figma/redesign-383-9247-frame1.svg"
                                        sourceSize: Qt.size(16, 16)
                                        color: connectionMenuButton.contentColor
                                    }
                                    Rectangle {
                                        anchors.left: parent.left; anchors.verticalCenter: parent.verticalCenter
                                        width: 1; height: 20; color: connectionMenuButton.contentColor; opacity: 0.4
                                    }
                                }
                                Layout.preferredWidth: 30
                                visible: page.controller.canUnbindR1
                                Accessible.name: "戒指连接选项"
                                onClicked: r1ConnectionMenu.open()
                                FigmaMenu {
                                    id: r1ConnectionMenu
                                    FigmaMenuItem {
                                        objectName: "unbindR1MenuItem"
                                        text: "解绑并断开"
                                        enabled: page.controller.canUnbindR1
                                        onTriggered: page.controller.unbindDevice()
                                    }
                                }
                            }
                        }
                        FigmaAction {
                            objectName: "homeDevicePickerButton"
                            text: "切换设备"
                            quiet: true
                            visible: page.controller.canReconnect || page.controller.connected
                            enabled: !page.controller.connected && !page.controller.busy && !page.controller.scanBusy
                            ToolTip.visible: (enabled && hovered)
                            ToolTip.text: page.controller.connected ? "请先断开当前设备，再选择其他戒指" : "搜索并选择其他戒指"
                            onClicked: page.devicePickerRequested()
                        }
                    }
                    Image { Layout.alignment: Qt.AlignHCenter; Layout.fillHeight: true; Layout.preferredWidth: 128; Layout.preferredHeight: 143; source: "../assets/figma/redesign-383-9247-ring-product-artwork.png"; fillMode: Image.PreserveAspectFit }
                    RowLayout {
                        id: connectionStatusRow
                        Layout.alignment: Qt.AlignHCenter; Layout.fillWidth: false
                        Layout.maximumWidth: parent.width; spacing: 7
                        BusyIndicator {
                            objectName: "homeConnectionSpinner"
                            Layout.preferredWidth: 16; Layout.preferredHeight: 16
                            padding: 0
                            visible: page.connection.pending
                            running: visible
                        }
                        Rectangle {
                            visible: !page.connection.pending
                            width: 6; height: 6; radius: 3
                            color: page.connection.state === "failed" ? "#B44852"
                                   : page.controller.connected ? theme.success : "#A0A8BA"
                        }
                        Label {
                            objectName: "homeConnectionStatus"
                            Layout.maximumWidth: connectionStatusRow.parent.width - 30
                            text: page.connection.state === "failed" ? page.connection.label
                                : page.connection.detail + (page.controller.connected && page.controller.batteryAvailable
                                  ? " · 电量 " + page.controller.batteryPercentage + "%" : "")
                            color: theme.muted; font.pixelSize: 12
                            horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                        }
                    }
                    Rectangle {
                        objectName: "homeConnectionError"
                        Layout.fillWidth: true
                        visible: page.connection.state === "failed"
                        implicitHeight: connectionError.implicitHeight + 20
                        radius: 8; color: "#FFF3F1"; border.color: "#F0D9D5"
                        Label {
                            id: connectionError
                            anchors.left: parent.left; anchors.right: parent.right
                            anchors.top: parent.top; anchors.margins: 10
                            text: page.connection.detail
                            color: "#AF4650"; font.pixelSize: 12; wrapMode: Text.Wrap
                        }
                    }
                }
            }
            HomeStatistics {
                objectName: "homeStatisticsPanel"
                Layout.fillWidth: true; Layout.preferredWidth: 498
                statistics: page.controller.homeStatistics
            }
        }
        ColumnLayout {
            Layout.fillWidth: true; spacing: 12
            RowLayout {
                Layout.fillWidth: true
                Label { text: "快速开始"; color: theme.text; font.pixelSize: 22; font.weight: Font.Medium }
                Item { Layout.fillWidth: true }

            }
            GridLayout {
                Layout.fillWidth: true; columns: width >= 760 ? 3 : 1; columnSpacing: 16; rowSpacing: 12
                Repeater {
                    model: [{title: "语音输入", detail: "学会听写、润色和修改", icon: "mic", link: "新手教学", target: "voice"},
                            {title: "手势控制", detail: "调整不同场景的手势映射", icon: "gesture", link: "配置手势", target: "gestures"},
                            {title: "触摸板与笔画输入", detail: "控制鼠标，使用笔画输入", icon: "pointer", link: "新手教学", target: "touchpad"}]
                    delegate: AbstractButton {
                        required property var modelData
                        Layout.fillWidth: true; Layout.preferredWidth: 280; implicitHeight: 144
                        hoverEnabled: enabled
                        Accessible.name: modelData.title
                        onClicked: { if (modelData.target === "gestures") page.gesturesRequested(); else if (modelData.target === "voice") page.tutorialRequested() }
                        background: Rectangle { radius: 12; color: theme.surface; border.color: theme.line }
                        contentItem: ColumnLayout {
                            anchors.fill: parent; anchors.margins: 16; spacing: 6
                            RowLayout {
                                Layout.fillWidth: true
                                Label { text: modelData.title; color: theme.text; font.pixelSize: 18; font.weight: Font.Medium; Layout.fillWidth: true; elide: Text.ElideRight }
                                Rectangle { Layout.preferredWidth: 40; Layout.preferredHeight: 40; color: theme.subtle; radius: 10; FigmaIcon { anchors.centerIn: parent; symbol: modelData.icon } }
                            }
                            Label { Layout.fillWidth: true; text: modelData.detail; color: theme.muted; font.pixelSize: 16; wrapMode: Text.Wrap }
                            Item { Layout.fillHeight: true }
                            FigmaAction { Layout.fillWidth: true; implicitHeight: 32; navigation: true; text: modelData.link; enabled: modelData.target !== "touchpad"; onClicked: { if (modelData.target === "voice") page.tutorialRequested(); else page.gesturesRequested() } }
                        }
                    }
                }
            }
        }
        ColumnLayout {
            Layout.fillWidth: true; spacing: 12
            RowLayout {
                Layout.fillWidth: true
                Label { text: "最近语音记录"; color: theme.text; font.pixelSize: 22; font.weight: Font.Medium }
                Item { Layout.fillWidth: true }
                FigmaAction { objectName: "homeAllHistoryButton"; text: "查看全部记录"; navigation: true; implicitHeight: 32; onClicked: page.voiceRequested(true) }
            }
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: recentHistory.count > 0 ? recentHistory.implicitHeight : 158
                color: recentHistory.count > 0 ? "transparent" : theme.surface
                radius: 12; border.color: theme.line; border.width: recentHistory.count > 0 ? 0 : 1
                ListView {
                    id: recentHistory
                    objectName: "homeVoiceHistoryList"
                    anchors.fill: parent
                    spacing: 12
                    model: page.controller.recentVoiceHistoryEntries
                    clip: true; boundsBehavior: Flickable.StopAtBounds
                    flickableDirection: Flickable.VerticalFlick
                    // Fit three complete rows, including variable-length text, while
                    // keeping the ten most recent records scrollable.
                    property var previewHeights: ({})
                    implicitHeight: {
                        let total = 0
                        for (let i = 0; i < Math.min(3, count); ++i)
                            total += previewHeights[i] || 144
                        return total + Math.max(0, Math.min(3, count) - 1) * spacing
                    }
                    function rememberHeight(index, rowHeight) {
                        if (index < 0 || index >= 3 || rowHeight <= 0 || previewHeights[index] === rowHeight) return
                        let updated = Object.assign({}, previewHeights)
                        updated[index] = rowHeight
                        previewHeights = updated
                    }
                    ScrollBar.vertical: PreferenceScrollBar { }
                    footer: Item {
                        width: recentHistory.width
                        height: recentHistory.count > 0 ? historyLimitHint.implicitHeight + 32 : 0
                        visible: recentHistory.count > 0
                        Label {
                            id: historyLimitHint
                            objectName: "homeHistoryLimitHint"
                            anchors.centerIn: parent
                            width: parent.width - 24
                            text: "仅显示最新 10 条记录，完整记录请在“历史记录”中查看。"
                            color: theme.muted; font.pixelSize: 14
                            wrapMode: Text.Wrap; horizontalAlignment: Text.AlignHCenter
                        }
                    }
                    delegate: VoiceHistoryEntry {
                        required property int index
                        required property var modelData
                        entry: modelData
                        objectName: "homeVoiceHistoryEntry" + index
                        width: recentHistory.width
                        controller: page.controller
                        compact: false
                        Component.onCompleted: recentHistory.rememberHeight(index, implicitHeight)
                        onImplicitHeightChanged: recentHistory.rememberHeight(index, implicitHeight)
                        onIndexChanged: recentHistory.rememberHeight(index, implicitHeight)
                        onDeleteRequested: function(record) { page.deleteHistoryRequested(record) }
                    }
                }
                Item {
                    visible: recentHistory.count === 0
                    anchors.fill: parent
                    ColumnLayout {
                        anchors.centerIn: parent; spacing: 8
                        UiIcon { Layout.alignment: Qt.AlignHCenter; symbol: "history"; ink: "#9AA5BD"; width: 28; height: 28 }
                        Label { Layout.alignment: Qt.AlignHCenter; text: "还没有语音记录"; color: theme.text; font.pixelSize: 14 }
                        Label { Layout.alignment: Qt.AlignHCenter; text: "完成一次语音输入后，记录会出现在这里"; color: theme.muted; font.pixelSize: 12 }
                    }
                }
            }
        }
        Item { Layout.preferredHeight: 6 }
    }
}

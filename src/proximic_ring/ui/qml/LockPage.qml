import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

UiScrollView {
    id: page
    required property var controller
    readonly property var proximity: controller.proximity
    readonly property bool hasCalibration: proximity.savedCalibration.baseline !== undefined
    readonly property bool canCalibrate: controller.connected && !controller.busy
                                        && !controller.scanBusy && !proximity.busy
    signal settingsRequested()
    signal advancedRequested(string anchor)
    objectName: "lockPage"
    FigmaTheme { id: theme }
    clip: true; contentWidth: availableWidth; contentHeight: content.height
    rightPadding: scrollBar.implicitWidth
    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
    ScrollBar.vertical: SettingsScrollBar {
        id: scrollBar
        parent: page
        anchors { top: page.top; right: page.right; bottom: page.bottom }
    }
    onVisibleChanged: if (visible) proximity.refresh()
    Column {
        id: content
        width: page.availableWidth; spacing: 20
        Rectangle {
            width: parent.width; height: enabledContent.implicitHeight + 28
            color: theme.subtle; border.color: theme.line; radius: 12
            ColumnLayout {
                id: enabledContent
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                spacing: 8
                RowLayout {
                    Layout.fillWidth: true; spacing: 16
                    Label { text: "离开锁屏与手势解锁"; color: theme.text; font.pixelSize: 16; font.weight: Font.Medium }
                    FigmaEnableControl {
                        objectName: "lockPageEnabled"
                        checked: page.proximity.enabled
                        enabled: page.controller.connected && !page.controller.busy
                                 && !page.controller.scanBusy && !page.proximity.busy
                        Accessible.name: "离开锁屏与手势解锁"
                        onClicked: page.proximity.enabled = !page.proximity.enabled
                    }
                    Item { Layout.fillWidth: true }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    Label { text: "解锁手势"; Layout.fillWidth: true; font.pixelSize: 13; color: theme.muted }
                    VoiceGesturePreview { gestures: [page.proximity.unlockGesture]; Layout.preferredWidth: 24; Layout.preferredHeight: 24 }
                    FigmaSelect {
                        id: unlockGestureChoice
                        objectName: "lockUnlockGestureSelect"
                        Layout.preferredWidth: Math.min(150, page.width * .36)
                        Accessible.name: "解锁手势"; displayText: page.proximity.unlockGestureLabel
                        model: page.proximity.unlockGestureOptions
                        textRole: "label"; valueRole: "value"
                        currentIndex: page.proximity.unlockGestureOptions.map(function(item) { return item.value }).indexOf(page.proximity.unlockGesture)
                        onActivated: page.proximity.unlockGesture = currentValue
                    }
                }
            }
        }
        Rectangle {
            width: parent.width; height: signalLayout.implicitHeight + 28
            radius: 12; color: theme.surface; border.color: theme.line
            ColumnLayout {
                id: signalLayout
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                ProximitySignalStatus {
                    Layout.fillWidth: true
                    controller: page.proximity
                    namePrefix: "lockLive"
                    showChart: true; showDetails: false
                }
                Label { Layout.fillWidth: true; visible: text.length > 0; text: page.proximity.error; color: theme.warning; font.pixelSize: 14; wrapMode: Text.Wrap }
            }
        }
        Rectangle {
            objectName: "lockPreparationCard"
            width: parent.width; height: preparation.implicitHeight + 40
            color: theme.surface; border.color: theme.line; radius: 12
            ColumnLayout {
                id: preparation
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 20 }
                spacing: 16
                Label { text: "使用准备"; font.pixelSize: 17; font.weight: Font.Medium; color: theme.text }
                Label { text: "查看准备状态，校准当前 Ring，并选择解锁手势。"; color: theme.muted; font.pixelSize: 14; wrapMode: Text.Wrap; Layout.fillWidth: true }
                RowLayout {
                    Layout.fillWidth: true; spacing: 12
                    Label { Layout.fillWidth: true; text: "1. 桌前校准"; color: theme.text; font.pixelSize: 16 }
                    Label { objectName: "lockCalibrationStatus"; text: page.hasCalibration ? "已完成" : "未完成"; color: page.hasCalibration ? theme.success : theme.warning; font.pixelSize: 14 }
                    FigmaAction { objectName: "lockCalibrateButton"; text: page.hasCalibration ? "重新校准" : "开始校准"; navigation: true; enabled: page.canCalibrate; onClicked: calibrationDialog.open() }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 12
                    Label { Layout.fillWidth: true; text: "2. 解锁密码"; color: theme.text; font.pixelSize: 16 }
                    Label { objectName: "lockPasswordStatus"; text: page.proximity.passwordConfigured ? "已设置" : page.proximity.passwordStatusChecked ? "未设置" : "待确认"; color: page.proximity.passwordConfigured ? theme.success : theme.warning; font.pixelSize: 14 }
                    FigmaAction { objectName: "lockPasswordButton"; text: page.proximity.passwordConfigured ? "修改密码" : "设置密码"; navigation: true; enabled: !page.proximity.busy; onClicked: page.proximity.configurePassword() }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 12
                    Label { Layout.fillWidth: true; text: "3. 权限检查"; color: theme.text; font.pixelSize: 16 }
                    Label { objectName: "lockPermissionStatus"; text: page.proximity.permissionReady ? "已开启" : page.proximity.passwordStatusChecked ? "未开启" : "待确认"; color: page.proximity.permissionReady ? theme.success : theme.warning; font.pixelSize: 14 }
                    FigmaAction { objectName: "lockPermissionButton"; text: "前往设置"; navigation: true; onClicked: page.settingsRequested() }
                }
            }
        }
        Rectangle {
            width: parent.width; height: preferences.implicitHeight + 40
            color: theme.surface; border.color: theme.line; radius: 12
            ColumnLayout {
                id: preferences
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 20 }
                spacing: 12
                RowLayout {
                    Layout.fillWidth: true
                    Label { Layout.fillWidth: true; text: "偏好调节"; color: theme.text; font.pixelSize: 17; font.weight: Font.Medium }
                    FigmaAction { objectName: "lockAdvancedButton"; text: "高级设置"; navigation: true; onClicked: page.advancedRequested("sampling") }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 16
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 4
                        Label { text: "自动适应距离"; color: theme.text; font.pixelSize: 16 }
                        Label { Layout.fillWidth: true; text: "根据所选的键鼠、手势或语音操作更新基线，适应信号变化。"; color: theme.muted; font.pixelSize: 14; wrapMode: Text.Wrap }
                    }
                    FigmaSwitch {
                        objectName: "lockAdaptiveSwitch"
                        checked: page.proximity.baselineOptions.enabled; enabled: !page.proximity.busy
                        onClicked: { page.proximity.setBaselineOption("enabled", checked); checked = Qt.binding(function() { return page.proximity.baselineOptions.enabled }) }
                    }
                }
                Rectangle { Layout.fillWidth: true; height: 1; color: theme.line }
                RowLayout {
                    Layout.fillWidth: true
                    Label { Layout.fillWidth: true; text: "锁屏提示"; color: theme.text; font.pixelSize: 16 }
                    FigmaAction { objectName: "lockMessageButton"; text: "设置提示"; navigation: true; onClicked: page.advancedRequested("message") }
                }
                Rectangle {
                    Layout.fillWidth: true; implicitHeight: messagePreview.implicitHeight + 24; radius: 8; color: theme.subtle
                    Label {
                        id: messagePreview
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                        text: page.proximity.lockScreenMessage; color: theme.text; font.pixelSize: 16; wrapMode: Text.Wrap
                    }
                }
            }
        }
    }
    FigmaDialog {
        id: calibrationDialog
        objectName: "lockCalibrationDialog"
        parent: Overlay.overlay; anchors.centerIn: parent; popupType: Popup.Item
        width: Math.min(480, parent.width - 48); padding: 24; title: "桌前校准"; modal: true
        background: Rectangle { color: theme.surface; radius: 12; border.color: theme.line }
        contentItem: ColumnLayout {
            spacing: 20
            Label { Layout.fillWidth: true; text: "戴好戒指，坐在电脑前保持正常使用姿势，采集 10 秒。"; color: theme.muted; font.pixelSize: 16; wrapMode: Text.Wrap }
            ProgressBar { Layout.fillWidth: true; visible: page.proximity.calibrating; from: 0; to: 10; value: page.proximity.calibrationElapsed }
            Label { Layout.fillWidth: true; text: page.proximity.calibrationStatus; color: theme.muted; font.pixelSize: 14; wrapMode: Text.Wrap }
            RowLayout {
                FigmaAction { text: page.proximity.calibrating ? "取消校准" : "关闭"; onClicked: { if (page.proximity.calibrating) page.proximity.cancelCalibration(); calibrationDialog.close() } }
                FigmaAction { objectName: "lockStartCalibrationButton"; text: "开始 10 秒校准"; primary: true; enabled: page.canCalibrate; onClicked: page.proximity.startCalibration() }
            }
        }
    }
}

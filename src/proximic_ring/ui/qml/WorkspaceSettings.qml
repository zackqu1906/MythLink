import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "SettingsNavigation.js" as Navigation

FocusScope {
    id: panel
    required property var controller
    required property string category
    required property string subsection
    required property bool canGoBack
    required property bool canGoForward
    Keys.onEscapePressed: event => {
        if (panel.category === "export") panel.backRequested()
        else panel.leaveRequested()
        event.accepted = true
    }
    signal backRequested()
    signal forwardRequested()
    signal leaveRequested()
    signal browserSetupRequested(string browser)
    signal gpuSetupRequested()
    signal logRequested()
    signal voiceHistoryRequested()
    signal subsectionRequested(string key)
    signal modelSetupRequested(string kind)
    signal hotwordLibraryRequested()
    signal exportRequested(string kind)
    readonly property var info: Navigation.entry(category === "export" ? "records" : category)
    FigmaTheme { id: theme }
    Item { id: focusSink; width: 0; height: 0 }
    function saveCurrentEditor() { focusSink.forceActiveFocus(Qt.OtherFocusReason) }
    property string requestedAnchor: ""
    property int pendingLayoutFrames: 0
    function showRoute(anchor) {
        preferences.prepareSection(anchor)
        scrollToSection(anchor)
    }
    function scrollToSection(anchor) {
        requestedAnchor = anchor || ""
        pendingLayoutFrames = 2
    }
    FrameAnimation {
        running: panel.visible && panel.pendingLayoutFrames > 0
        onTriggered: {
            // Changing the category invalidates nested layouts. Position after
            // their first polish, using the final content and viewport sizes.
            if (--panel.pendingLayoutFrames > 0 || panel.category === "export") return
            const item = preferences.sectionItem(panel.requestedAnchor)
            const flick = scroll.contentItem
            const top = item && item.visible ? item.mapToItem(content, 0, 0).y - 5 : 0
            flick.contentY = Math.max(0, Math.min(top, flick.contentHeight - flick.height))
        }
    }
    function refreshStatus() {
        controller.agent.refreshInstallation()
        controller.startup.refresh()
        controller.refreshMicrophones()
        controller.inlineInput.refreshInputMethodVersion()
        controller.inlineInput.permissions.refresh()
        controller.inlineInput.permissions.refreshScreenRecording()
    }
    onVisibleChanged: {
        if (visible && controller) refreshStatus()
        else if (controller) {
            controller.appGestures.recording = false
            controller.inlineInput.permissions.cancelScreenPreview()
        }
    }
    ColumnLayout {
        anchors.fill: parent
        anchors.leftMargin: panel.width < 400 ? 12 : 38; anchors.rightMargin: anchors.leftMargin
        anchors.topMargin: 12; anchors.bottomMargin: 14
        spacing: 7
        RowLayout {
            Layout.fillWidth: true; spacing: 4
            FigmaAction { objectName: "settingsBackButton"; symbol: "chevron-left"; quiet: true; Accessible.name: "上一步"; implicitWidth: 30; implicitHeight: 28; leftPadding: 4; rightPadding: 4; enabled: panel.canGoBack; onClicked: panel.backRequested() }
            FigmaAction { objectName: "settingsForwardButton"; symbol: "chevron-right"; quiet: true; Accessible.name: "下一步"; implicitWidth: 30; implicitHeight: 28; leftPadding: 4; rightPadding: 4; enabled: panel.canGoForward; onClicked: panel.forwardRequested() }
            Label {
                objectName: "settingsBreadcrumb"
                Layout.fillWidth: true; elide: Text.ElideRight
                text: ["设置", panel.info?.title, panel.category === "export" ? "导出完整记录" : ""].filter(Boolean).join("  ›  ")
                color: theme.muted; font.pixelSize: theme.captionSize
            }
            FigmaAction { objectName: "settingsApplyButton"; text: "退出设置"; quiet: true; font.pixelSize: 12; implicitHeight: 28; onClicked: panel.leaveRequested() }
        }
        ColumnLayout {
            Layout.fillWidth: true; Layout.bottomMargin: 6; spacing: 4
            Label { Layout.fillWidth: true; text: panel.category === "export" ? "导出完整记录" : panel.info?.title || ""; color: theme.text; font.pixelSize: 30; font.bold: true }
            Label { Layout.fillWidth: true; visible: text.length > 0; text: panel.category === "export" ? "" : panel.info?.summary || ""; color: theme.muted; font.pixelSize: 13; wrapMode: Text.Wrap }
        }
        UiScrollView {
            id: scroll
            objectName: "runtimeSettingsScroll"
            visible: panel.category !== "export"
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
            Layout.rightMargin: -Math.min(settingsBar.implicitWidth, parent.anchors.rightMargin)
            rightPadding: settingsBar.implicitWidth
            contentWidth: availableWidth; clip: true
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ScrollBar.vertical: SettingsScrollBar {
                id: settingsBar
                objectName: "settingsContentBar"
                parent: scroll
                anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: parent.bottom
            }
            ColumnLayout {
                id: content
                width: scroll.availableWidth
                AccountPreferencesPage { visible: panel.category === "account"; Layout.fillWidth: true; profile: panel.controller.localProfile }
                SettingsOverview {
                    id: preferences
                    objectName: "settingsPage0"
                    visible: panel.category !== "account"; Layout.fillWidth: true
                    controller: panel.controller; category: panel.category; subsection: panel.subsection
                    onSubsectionRequested: key => panel.subsectionRequested(key)
                    onResetScrollRequested: panel.scrollToSection("")
                    onModelSetupRequested: kind => panel.modelSetupRequested(kind)
                    onHotwordLibraryRequested: panel.hotwordLibraryRequested()
                    onBrowserSetupRequested: browser => panel.browserSetupRequested(browser)
                    onGpuSetupRequested: panel.gpuSetupRequested()
                    onLogRequested: panel.logRequested()
                    onVoiceHistoryRequested: panel.voiceHistoryRequested()
                    onExportRequested: kind => panel.exportRequested(kind)
                }
            }
        }
        Loader {
            active: panel.category === "export"; visible: active
            Layout.fillWidth: true; Layout.fillHeight: true
            sourceComponent: ExportForm {
                selection: panel.controller.exportSelection
                onKindRequested: kind => panel.exportRequested(kind)
            }
        }
    }
}

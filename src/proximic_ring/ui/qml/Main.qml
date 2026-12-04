import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts
import QtQuick.Window

ApplicationWindow {
    id: root
    width: 1200
    height: 780
    minimumWidth: 940
    minimumHeight: 560
    readonly property bool unifiedTitlebar: Qt.platform.os === "osx"
    flags: unifiedTitlebar
           ? Qt.Window | Qt.ExpandedClientAreaHint | Qt.NoTitleBarBackgroundHint
           : Qt.Window
    visible: true
    title: "Mythlink"
    color: uiTheme.background
    Material.theme: Material.Light
    Material.accent: uiTheme.primary
    Material.primary: uiTheme.primary
    Material.background: uiTheme.surface
    Material.foreground: uiTheme.text
    readonly property string uiFontFamily: uiTheme.family
    font.family: uiFontFamily


    FigmaTheme { id: uiTheme }
    GestureHistoryDialog { controller: appController }
    ExportDialog { selection: appController.exportSelection }
    Loader {
        active: appController.touchpad.windowsInputPrototype
        sourceComponent: Component {
            Window {
                id: strokePopup
                objectName: "strokeExternalPopup"
                readonly property var touchpad: appController.touchpad
                readonly property var caret: touchpad.externalStrokeSession.caret
                readonly property rect placement: touchpad.externalStrokeSession.popupGeometry(
                    caret, strokeGrid.correctionPullGutter)
                flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus
                       | Qt.WindowTransparentForInput | Qt.WindowStaysOnTopHint
                transientParent: null
                color: "transparent"
                visible: placement.width > 0
                width: placement.width
                height: placement.height
                x: placement.x
                y: placement.y
                StrokeSequencePopup { touchpad: strokePopup.touchpad }
                StrokeCorrectionScope {
                    id: externalCorrectionScope
                    objectName: "externalStrokeCorrectionScope"
                    touchpad: strokePopup.touchpad
                    x: strokeGrid.x; y: 8
                    width: strokeGrid.width
                    height: Math.max(0, Math.min(implicitHeight, strokeGrid.y - y - 4))
                    highlighted: strokeGrid.correcting && touchpad.handwritingCorrectionText.length > 0
                    message: strokeGrid.selecting ? "" : touchpad.handwritingCorrectionMessage
                    placeholder: "请先手写并确认要修正的词"
                    visible: touchpad.handwritingCorrectionActive && !strokeGrid.punctuationPull &&
                        ((strokeGrid.selecting && strokeGrid.activeDirection === "right")
                         || touchpad.handwritingCorrectionCanUndo
                         || (!touchpad.strokeCode.length && touchpad.handwritingCorrectionMessage.length > 0))
                }
                StrokeSelectionMenu {
                    id: strokeGrid
                    objectName: "strokeExternalGrid"
                    // Native windows clip anything outside their surface, even
                    // when the QML item itself has clip: false.
                    x: 68
                    y: Math.ceil(width * .4) + 16
                    width: Math.max(0, strokePopup.width - 76 - correctionPullGutter)
                    height: width
                    viewport: strokePopup.contentItem
                    touchpad: strokePopup.touchpad
                }
                Connections {
                    target: strokePopup.touchpad
                    function onStrokeTraceChanged(points, finished) {
                        strokeGrid.updateTrace(points, finished)
                    }
                }
            }
        }
    }
    property int currentPage: 0
    // Keep association features implemented, but hide their UI surfaces.
    readonly property bool associationUiVisible: false
    readonly property int hotwordPage: 9
    readonly property var pageTitles: ["我的 Ring", "听写与编辑", "手势控制", "平面触控", "历史记录", "自动锁屏", "录音", "待办", "备忘", "热词库"]
    readonly property bool voiceNotesPageActive: currentPage >= 6 && currentPage <= 8
    readonly property int sidebarWidth: 220
    // ApplicationWindow keeps content below the native traffic lights via its
    // safe-area padding; the two background surfaces extend behind them.
    background: Rectangle {
        color: uiTheme.background
        Rectangle {
            width: root.sidebarWidth
            anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom
            color: uiTheme.sidebar
        }
    }
    function showVoice(history) {
        currentPage = history ? 4 : 1
        Qt.callLater(function() { mainPageScroll.contentItem.contentY = 0 })
    }
    function showHotwordLibrary() {
        currentPage = hotwordPage
    }
    function showPreferences(section) {
        showSettingsCategory(section === 0 ? "account" : section === 2 ? "help" : "general")
    }
    function showSettingsCategory(category) {
        runtimeSettingsDialog.showCategory(category)
        runtimeSettingsDialog.open()
    }
    function showBrowserSetup(browser) {
        browserExtensionSetup.browser = browser
        browserExtensionSetup.open()
    }
    function showSettings(page) {
        if (page === 9) { currentPage = 5; return }
        if (page === 7) {
            runtimeSettingsDialog.close()
            currentPage = 2
            return
        }
        // Legacy service routes use the same mounted preferences page.
        if (page === 4 || page === 5) {
            showAdvancedSettings(page)
            return
        }
        if (page === 1 || page === 3) { showSettingsCategory("audio"); return }
        if (page === 2) { showSettingsCategory("gesture"); return }
        if (page === 6) { showSettingsCategory("permissions"); return }
        showPreferences(1)
        runtimeSettingsDialog.navigate(page)
    }
    function showAdvancedSettings(section) {
        showModelSetup(section === 4 ? "asr" : "llm")
    }
    function showModelSetup(kind) {
        showSettingsCategory("advanced")
        settingsOverview.showModelCatalog(kind)
    }
    function showKeyboardSettings() {
        showSettingsCategory("keyboard")
    }
    property color panel: uiTheme.surface
    property color panelAlt: uiTheme.subtle
    property color border: uiTheme.line
    property color primary: uiTheme.primary
    property color textMain: uiTheme.text
    property color textMuted: uiTheme.muted

    component SegmentedChoice: Rectangle {
        id: segmentedChoice
        property var options: []
        property int currentIndex: 0
        signal activated(int index)

        implicitHeight: 44
        radius: 12
        color: "#F3F5FB"
        border.width: 1
        border.color: "#DFE4F0"

        Row {
            anchors.fill: parent
            anchors.margins: 4
            spacing: 4

            Repeater {
                model: segmentedChoice.options

                Rectangle {
                    required property int index
                    required property string modelData
                    width: (parent.width - Math.max(0, segmentedChoice.options.length - 1) * parent.spacing)
                           / Math.max(1, segmentedChoice.options.length)
                    height: parent.height
                    radius: 9
                    color: index === segmentedChoice.currentIndex
                           ? "#E5EBFF" : "transparent"
                    border.width: index === segmentedChoice.currentIndex ? 1 : 0
                    border.color: "#C0CFFA"
                    opacity: segmentedChoice.enabled ? 1.0 : 0.45

                    Behavior on color { ColorAnimation { duration: 120 } }

                    Text {
                        anchors.fill: parent
                        anchors.leftMargin: 8
                        anchors.rightMargin: 8
                        text: modelData
                        color: index === segmentedChoice.currentIndex
                               ? "#153FC4" : "#69748B"
                        font.family: root.uiFontFamily
                        font.pixelSize: 12
                        font.weight: index === segmentedChoice.currentIndex
                                     ? Font.DemiBold : Font.Normal
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        elide: Text.ElideRight
                    }

                    MouseArea {
                        anchors.fill: parent
                        enabled: segmentedChoice.enabled
                        hoverEnabled: enabled
                        cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                        onClicked: segmentedChoice.activated(index)
                    }
                }
            }
        }
    }

    component SettingsSectionHeader: RowLayout {
        id: sectionHeader
        property string title: ""
        property string badge: ""
        property color accent: root.primary

        spacing: 9

        Rectangle {
            Layout.preferredWidth: 4
            Layout.preferredHeight: 20
            radius: 2
            color: sectionHeader.accent
        }
        Label {
            text: sectionHeader.title
            color: root.textMain
            font.pixelSize: 15
            font.bold: true
        }
        Item { Layout.fillWidth: true }
        Rectangle {
            visible: sectionHeader.badge.length > 0
            Layout.preferredWidth: sectionBadge.implicitWidth + 16
            Layout.preferredHeight: 24
            radius: 12
            color: Qt.rgba(
                sectionHeader.accent.r,
                sectionHeader.accent.g,
                sectionHeader.accent.b,
                0.12
            )
            border.width: 1
            border.color: Qt.rgba(
                sectionHeader.accent.r,
                sectionHeader.accent.g,
                sectionHeader.accent.b,
                0.35
            )
            Label {
                id: sectionBadge
                anchors.centerIn: parent
                text: sectionHeader.badge
                color: sectionHeader.accent
                font.pixelSize: 10
                font.bold: true
            }
        }
    }


    onClosing: function(close) {
        close.accepted = false
        appController.exportSelection.cancel()
        if (!appController.firmwareUpdate.busy) root.hide()
        appController.requestQuit()
    }

    onVisibleChanged: if (!visible) appController.voicePractice.cancel()

    onActiveChanged: {
        if (!active) appController.voicePractice.cancel()
        if (active) {
            appController.inlineInput.refreshInputMethodVersion()
            if (runtimeSettingsDialog.visible) appController.agent.refreshInstallation()
            if (runtimeSettingsDialog.visible && ["keyboard", "keyboardAi"].includes(settingsOverview.expandedSection))
                appController.inlineInput.keyboardPreferences.refresh()
        }
    }

    Connections {
        target: appController.inlineInput
        function onKeyboardSettingsRequested() { root.showKeyboardSettings() }
    }

    Connections {
        target: appController
        function onDevicePickerRequested() {
            root.currentPage = 0
            devicePicker.open()
        }
        function onVoiceSetupRequested() {
            root.show()
            root.raise()
            root.requestActivate()
            root.showSettingsCategory("audio")
        }
    }

    FigmaDialog {
        id: devicePicker
        objectName: "devicePicker"
        parent: Overlay.overlay
        x: Math.round((parent.width - width) / 2)
        y: Math.round((parent.height - height) / 2)
        width: Math.min(620, parent.width - 48)
        height: Math.min(520, parent.height - 48)
        modal: true
        popupType: Popup.Item
        title: "选择蓝牙设备"
        closePolicy: Popup.CloseOnEscape
        onAboutToHide: appController.stopDeviceDiscovery()

        contentItem: ColumnLayout {
            spacing: 12

            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                FigmaAction {
                    objectName: "deviceFilterR1"
                    text: "R1"
                    primary: appController.deviceSearch.trim().toLowerCase() === "r1"
                    onClicked: appController.deviceSearch = text
                }

                FigmaAction {
                    objectName: "deviceFilterRingo"
                    text: "Ringo"
                    primary: appController.deviceSearch.trim().toLowerCase() === "ringo"
                    onClicked: appController.deviceSearch = text
                }

                FigmaTextField {
                    id: deviceSearchField
                    objectName: "deviceSearchField"
                    Layout.fillWidth: true
                    text: appController.deviceSearch
                    hintText: "搜索设备名称或标识"
                    selectByMouse: true
                    onTextEdited: appController.deviceSearch = text
                }

                FigmaAction {
                    text: "清除"
                    enabled: deviceSearchField.text.length > 0
                    onClicked: {
                        deviceSearchField.clear()
                        appController.deviceSearch = ""
                        deviceSearchField.forceActiveFocus()
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                Label {
                    Layout.fillWidth: true
                    text: appController.scanMessage
                    color: root.textMuted
                    font.pixelSize: 13
                    wrapMode: Text.Wrap
                }
                BusyIndicator {
                    running: appController.scanBusy
                    visible: running
                    implicitWidth: 30
                    implicitHeight: 30
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: 12
                color: root.panelAlt
                border.color: root.border
                clip: true

                ListView {
                    id: deviceList
                    objectName: "deviceList"
                    anchors.fill: parent
                    anchors.margins: 6
                    spacing: 6
                    clip: true
                    model: appController.availableDevices
                    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AlwaysOff }

                    delegate: Rectangle {
                        required property var modelData
                        width: deviceList.width
                        height: 70
                        radius: 9
                        color: (connectButton.enabled && connectButton.hovered) ? "#EBEFFB" : "transparent"
                        border.color: (connectButton.enabled && connectButton.hovered) ? root.primary : "transparent"

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 14
                            anchors.rightMargin: 10
                            spacing: 12

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 3
                                Label {
                                    Layout.fillWidth: true
                                    text: modelData.name
                                    color: root.textMain
                                    font.pixelSize: 14
                                    font.bold: true
                                    elide: Text.ElideRight
                                }
                                Label {
                                    Layout.fillWidth: true
                                    text: modelData.identifier
                                          + (modelData.pairedOnly ? "  ·  已配对，本次未收到广播" : "")
                                          + (modelData.rssi === "" ? "" : "  ·  " + modelData.rssi + " dBm")
                                    color: root.textMuted
                                    font.pixelSize: 11
                                    elide: Text.ElideMiddle
                                }
                            }

                            FigmaAction {
                                id: connectButton
                                text: "连接"
                                enabled: !appController.busy
                                onClicked: {
                                    devicePicker.close()
                                    appController.connectToDevice(modelData.identifier, modelData.name)
                                }
                            }
                        }
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                FigmaAction {
                    objectName: "devicePickerRescanButton"
                    text: appController.scanBusy ? "扫描中…" : "重新扫描"
                    enabled: !appController.scanBusy && !appController.busy
                    onClicked: appController.scanDevices()
                }
                FigmaAction {
                    objectName: "devicePickerCancelButton"
                    text: "取消"
                    onClicked: devicePicker.close()
                }
            }
        }
    }

    SettingsDialog {
        id: gpuInstallDialog
        objectName: "gpuInstallDialog"
        width: Math.min(560, parent.width - 48)
        height: Math.min(340, parent.height - 48)
        title: "安装 NVIDIA GPU 加速"
        subtitle: "为本地语音识别安装 GPU 运行环境。"
        symbol: "tool"
        onAccepted: appController.installGpuSupport()
        contentItem: Label {
            leftPadding: 28; rightPadding: 28; topPadding: 24; bottomPadding: 24
            text: "安装需要下载数 GB 文件。应用将退出并打开独立安装窗口；安装验证成功后会自动重新启动。是否继续？"
            color: root.textMain; font.pixelSize: 13; lineHeight: 1.4
            wrapMode: Text.Wrap
        }
        footer: DialogButtonBox {
            leftPadding: 28; rightPadding: 28; topPadding: 16; bottomPadding: 20; spacing: 12
            background: Rectangle {
                radius: 20; color: uiTheme.surface
                Rectangle { anchors.top: parent.top; width: parent.width; height: 20; color: parent.color }
                Rectangle { anchors.top: parent.top; width: parent.width; height: 1; color: uiTheme.line }
            }
            FigmaAction { text: "取消"; DialogButtonBox.buttonRole: DialogButtonBox.RejectRole }
            FigmaAction { text: "安装"; primary: true; DialogButtonBox.buttonRole: DialogButtonBox.AcceptRole }
        }
    }

    FigmaDialog {
        id: runtimeLogDialog
        objectName: "runtimeLogDialog"
        parent: Overlay.overlay
        x: Math.round((parent.width - width) / 2)
        y: Math.round((parent.height - height) / 2)
        width: Math.min(820, parent.width - 48)
        height: Math.min(620, parent.height - 48)
        modal: true
        popupType: Popup.Item
        title: "运行诊断日志"
        focus: true
        z: 20
        background: Rectangle { color: root.panel; radius: 18; border.color: root.border }
        closePolicy: Popup.CloseOnEscape
        onOpened: { logArea.refreshLog(); logArea.jumpToLatest() }
        onClosed: logRefreshTimer.stop()

        // Rebuilding a hidden TextArea still performs text layout on the UI
        // thread. Keep telemetry off the voice path, and coalesce visible
        // bursts so each ASR partial does not lay out the whole history.
        Timer {
            id: logRefreshTimer
            interval: 150
            onTriggered: {
                if (runtimeLogDialog.visible)
                    logArea.refreshLog()
            }
        }

        Timer {
            interval: 500
            running: runtimeLogDialog.visible
            repeat: true
            onTriggered: logArea.refreshLog()
        }

        contentItem: ColumnLayout {
            spacing: 12

            UiScrollView {
                ScrollBar.vertical.policy: ScrollBar.AlwaysOff
                id: logScroll
                objectName: "logScroll"
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                background: Rectangle { color: root.panelAlt; radius: 10 }

                TextArea {
                    id: logArea
                    objectName: "logArea"
                    width: logScroll.availableWidth
                    readOnly: true
                    textFormat: TextEdit.PlainText
                    text: "暂无日志"
                    color: root.textMuted
                    font.family: Qt.platform.os === "osx" ? "Menlo" : "Cascadia Mono"
                    font.pixelSize: 14
                    wrapMode: TextEdit.Wrap
                    selectByMouse: true
                    padding: 12
                    background: null

                    function refreshLog() {
                        var viewport = logScroll.contentItem
                        var previousY = viewport ? viewport.contentY : 0
                        var previousCursor = cursorPosition
                        var previousSelectionStart = selectionStart
                        var previousSelectionEnd = selectionEnd
                        var nextText = appController.readDiagnosticLog()
                        if (text === (nextText.length > 0 ? nextText : "暂无日志"))
                            return
                        text = nextText.length > 0 ? nextText : "暂无日志"
                        cursorPosition = Math.min(previousCursor, length)
                        if (previousSelectionStart !== previousSelectionEnd) {
                            select(
                                Math.min(previousSelectionStart, length),
                                Math.min(previousSelectionEnd, length)
                            )
                        }
                        Qt.callLater(function() {
                            if (!viewport)
                                return
                            var maximumY = Math.max(0, viewport.contentHeight - viewport.height)
                            viewport.contentY = Math.max(0, Math.min(previousY, maximumY))
                        })
                    }

                    function jumpToLatest() {
                        cursorPosition = length
                        Qt.callLater(function() {
                            var viewport = logScroll.contentItem
                            if (viewport)
                                viewport.contentY = Math.max(
                                    0, viewport.contentHeight - viewport.height
                                )
                        })
                    }

                    Connections {
                        target: appController
                        function onLogChanged() {
                            if (runtimeLogDialog.visible && !logRefreshTimer.running)
                                logRefreshTimer.start()
                        }
                    }
                }
            }

            Label {
                Layout.fillWidth: true
                text: "窗口显示最近 1000 行；导出时可选择今天、近一周或全部日志。"
                color: root.textMuted
                font.pixelSize: 11
                wrapMode: Text.Wrap
            }

            RowLayout {
                Layout.fillWidth: true
                FigmaAction {
                    objectName: "exportDiagnosticLogButton"
                    text: appController.diagnosticExport.busy ? "正在导出…" : "导出诊断包"
                    enabled: !appController.diagnosticExport.busy
                    onClicked: appController.exportDiagnosticLog("today")
                }
                FigmaAction {
                    objectName: "openDiagnosticLogDirectoryButton"
                    text: "打开日志目录"
                    onClicked: appController.openDiagnosticLogDirectory()
                }
                Item { Layout.fillWidth: true }
                FigmaAction {
                    objectName: "jumpToLatestLogButton"
                    text: "跳到最新"
                    onClicked: logArea.jumpToLatest()
                }
                FigmaAction { text: "清空窗口"; onClicked: appController.clearLog() }
                FigmaAction { objectName: "runtimeLogFooterCloseButton"; text: "关闭"; onClicked: runtimeLogDialog.close() }
            }
            UiNotice {
                Layout.fillWidth: true
                visible: text.length > 0
                text: appController.diagnosticExport.message
                warning: appController.diagnosticExport.error
                wrapMode: Text.Wrap
            }
        }
    }

    UiWindowDragArea {
        objectName: "mainWindowDragArea"
        parent: root.background
        anchors.fill: parent
        z: -1
    }

    Rectangle {
        id: sidebar
        objectName: "mainSidebar"
        width: root.sidebarWidth
        anchors.top: parent.top; anchors.bottom: parent.bottom; anchors.left: parent.left
        readonly property bool compact: height < 575
        readonly property bool compactNotes: compact && appController.voiceNotesNavExpanded
        color: uiTheme.sidebar
        ColumnLayout {
            anchors.fill: parent; anchors.leftMargin: 20; anchors.rightMargin: 20
            anchors.topMargin: sidebar.compact ? 16 : 24
            anchors.bottomMargin: sidebar.compact ? 12 : 16
            spacing: sidebar.compact ? 4 : 8
            Image {
                objectName: "mythlinkLogo"
                Layout.topMargin: sidebar.compactNotes ? 2 : 8
                Layout.bottomMargin: sidebar.compactNotes ? 8 : 16
                Layout.preferredWidth: 168; Layout.preferredHeight: 32.6123
                source: "../assets/figma/redesign-383-9247-brand.svg"
                Accessible.name: "Mythlink"
            }
            Flickable {
                id: navigationScroll
                Layout.fillWidth: true; Layout.fillHeight: true
                contentWidth: width; contentHeight: routes.implicitHeight
                clip: true; boundsBehavior: Flickable.StopAtBounds
                flickableDirection: Flickable.VerticalFlick
                interactive: contentHeight > height
                ScrollBar.vertical: PreferenceScrollBar { }
                Column {
                    id: routes
                    width: navigationScroll.width
                    spacing: sidebar.compact ? 4 : 8
                    FigmaNavItem { objectName: "mainNav0"; width: routes.width; text: "首页"; symbol: "home"; checked: root.currentPage === 0; onClicked: root.currentPage = 0 }
                    FigmaNavItem { objectName: "mainNav2"; width: routes.width; text: "手势控制"; symbol: "gesture"; checked: root.currentPage === 2; onClicked: root.currentPage = 2 }
                    FigmaNavItem {
                        objectName: "voiceNavigationGroup"
                        width: routes.width; text: "语音输入"; symbol: "mic"
                        disclosure: true; expanded: appController.voiceInputNavExpanded
                        checked: !expanded && (root.currentPage === 1 || root.currentPage === 4)
                        onClicked: appController.voiceInputNavExpanded = !expanded
                    }
                    Item {
                        visible: appController.voiceInputNavExpanded
                        width: routes.width; height: 92
                        Column {
                            anchors.fill: parent; spacing: 4
                            FigmaNavItem { objectName: "mainNav1"; width: parent.width; text: "听写与编辑"; childRoute: true; checked: root.currentPage === 1; onClicked: root.showVoice(false) }
                            FigmaNavItem { objectName: "mainNav4"; width: parent.width; text: "历史记录"; childRoute: true; checked: root.currentPage === 4; onClicked: root.showVoice(true) }
                        }
                        Image { source: "../assets/figma/redesign-383-9247-tree-ends-at-last-voice-child.svg" }
                    }
                    FigmaNavItem {
                        objectName: "mainNav6"
                        width: routes.width; text: "语音随记"
                        iconAsset: "../assets/figma/icon-book.svg"
                        disclosure: true; expanded: appController.voiceNotesNavExpanded
                        busy: !!(voiceNotesPage.notes && voiceNotesPage.notes.syncing)
                        Accessible.description: busy ? "正在同步戒指录音" : ""
                        checked: root.voiceNotesPageActive && !expanded
                        onClicked: {
                            appController.voiceNotesNavExpanded = !expanded
                            if (appController.voiceNotesNavExpanded && !root.voiceNotesPageActive) {
                                root.currentPage = 7
                            }
                        }
                    }
                    Item {
                        id: noteRoutes
                        readonly property int rowHeight: sidebar.compact ? 36 : 44
                        visible: appController.voiceNotesNavExpanded
                        width: routes.width; height: noteLinks.implicitHeight
                        Column {
                            id: noteLinks
                            width: parent.width; spacing: 4
                            Repeater {
                                model: [
                                    { name: "voiceNotesNavTodo", page: 7 },
                                    { name: "voiceNotesNavMemo", page: 8 },
                                    { name: "voiceNotesNavRecordings", page: 6 }
                                ]
                                FigmaNavItem {
                                    required property var modelData
                                    objectName: modelData.name
                                    width: parent.width; height: noteRoutes.rowHeight
                                    text: root.pageTitles[modelData.page]; childRoute: true
                                    checked: root.currentPage === modelData.page
                                    onClicked: root.currentPage = modelData.page
                                    Rectangle { x: 22; anchors.verticalCenter: parent.verticalCenter; width: 12; height: 1; color: "#A7AFBF" }
                                }
                            }
                        }
                        Rectangle { x: 22; y: 4; width: 1; height: parent.height - noteRoutes.rowHeight / 2 - y; color: "#A7AFBF" }
                    }
                    FigmaNavItem {
                        objectName: "hotwordNavigationEntry"
                        width: routes.width; text: "热词库"
                        iconAsset: "../assets/figma/icon-vocabulary.svg"
                        checked: root.currentPage === root.hotwordPage
                        onClicked: root.showHotwordLibrary()
                    }
                    FigmaNavItem { objectName: "mainNav3"; width: routes.width; text: "平面触控"; symbol: "pointer"; checked: root.currentPage === 3; onClicked: root.currentPage = 3 }
                    FigmaNavItem { objectName: "mainNav5"; width: routes.width; text: "自动锁屏"; symbol: "lock"; checked: root.currentPage === 5; onClicked: root.currentPage = 5 }
                }
            }
            Item {
                objectName: "sidebarUtilityBar"
                Layout.fillWidth: true; Layout.preferredHeight: 44
                Rectangle { anchors.top: parent.top; width: parent.width; height: 1; color: uiTheme.line }
                FigmaAction {
                    objectName: "sidebarAccountButton"; symbol: "account"; quiet: true
                    anchors.left: parent.left; anchors.leftMargin: 6
                    width: 32; height: 44
                    topInset: 6; bottomInset: 6
                    Accessible.name: "账户"; onClicked: root.showPreferences(0)
                }
                Row {
                    anchors.right: parent.right; anchors.rightMargin: 6; height: 44; spacing: 0
                    FigmaAction { objectName: "runtimeSettingsButton"; symbol: "settings"; quiet: true; width: 32; height: 44; topInset: 6; bottomInset: 6; Accessible.name: "设置"; onClicked: root.showPreferences(1) }
                    FigmaAction { objectName: "helpButton"; symbol: "help"; quiet: true; width: 32; height: 44; topInset: 6; bottomInset: 6; Accessible.name: "帮助"; onClicked: root.showPreferences(2) }
                }
            }
        }
    }

    Item {
        id: workspace
        anchors.left: sidebar.right; anchors.right: parent.right
        anchors.top: parent.top; anchors.bottom: parent.bottom
        anchors.leftMargin: 24
        anchors.rightMargin: 24
        Item {
            id: pageHeader
            objectName: "mainPageHeader"
            anchors.top: parent.top; anchors.left: parent.left; anchors.right: parent.right
            height: (root.currentPage === 1 || root.currentPage === 2) ? 104 - root.topPadding : 76
            Column {
                anchors.left: parent.left; anchors.verticalCenter: parent.verticalCenter
                anchors.verticalCenterOffset: (root.currentPage === 1 || root.currentPage === 2) ? 2 - root.topPadding / 2 : 0
                width: Math.max(200, parent.width - 220); spacing: 0
                Label { height: (root.currentPage === 1 || root.currentPage === 2) ? 36 : implicitHeight; verticalAlignment: Text.AlignVCenter; text: root.pageTitles[root.currentPage]; color: uiTheme.text; font.pixelSize: 28; font.weight: Font.Bold }
                Label {
                    visible: root.currentPage > 0 && root.currentPage < 6
                    height: (root.currentPage === 1 || root.currentPage === 2) ? 24 : implicitHeight
                    verticalAlignment: Text.AlignVCenter
                    width: parent.width; elide: Text.ElideRight
                    text: root.currentPage === 2 ? "为不同场景配置戒指手势" : root.currentPage === 1 ? "语音手势与输入测试" : root.currentPage === 3 ? "光标偏好调节，笔画输入测试" : root.currentPage === 4 ? "查找听写与修改的结果" : root.currentPage === 5 ? "离开后锁屏，使用所选手势解锁" : "查看手势与应用操作的对应关系"
                    color: uiTheme.muted; font.pixelSize: (root.currentPage === 1 || root.currentPage === 2) ? 16 : 14
                }
            }
            FigmaAction {
                objectName: "accountEntryButton"
                visible: root.currentPage === 0
                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                width: 212; height: 48; quiet: true; leftPadding: 0; rightPadding: 0
                Accessible.name: appController.localProfile.signedIn ? "查看账户" : "登录"
                onClicked: root.showPreferences(0)
                contentItem: RowLayout {
                    spacing: 8
                    Column {
                        Layout.preferredWidth: 164; Layout.alignment: Qt.AlignVCenter; spacing: 0
                        Label {
                            objectName: "accountHeaderName"
                            width: parent.width; height: 24
                            text: appController.localProfile.signedIn ? (appController.localProfile.displayName || "我的账户") : "登录"
                            font.family: uiTheme.family; font.pixelSize: 16; font.weight: Font.Medium
                            color: uiTheme.text; horizontalAlignment: Text.AlignRight; verticalAlignment: Text.AlignVCenter
                            elide: Text.ElideRight; textFormat: Text.PlainText
                        }
                        Label {
                            objectName: "accountHeaderEmail"
                            width: parent.width; height: 22
                            text: appController.localProfile.signedIn ? (appController.localProfile.email || "未填写邮箱") : "填写用户名和邮箱"
                            font.family: uiTheme.family; font.pixelSize: 14; font.weight: Font.Normal
                            color: uiTheme.muted; horizontalAlignment: Text.AlignRight; verticalAlignment: Text.AlignVCenter
                            elide: Text.ElideRight; textFormat: Text.PlainText
                        }
                    }
                    Image { Layout.preferredWidth: 40; Layout.preferredHeight: 40; source: "../assets/figma/redesign-383-9247-generic-avatar.svg" }
                }
            }
            FigmaAction {
                id: deviceEntry
                objectName: "headerDeviceEntry"
                visible: root.currentPage !== 0 && root.currentPage !== root.hotwordPage
                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                anchors.verticalCenterOffset: (root.currentPage === 1 || root.currentPage === 2) ? 2 - root.topPadding / 2 : 0
                implicitWidth: (root.currentPage === 1 || root.currentPage === 2) ? 208 : Math.max(129, implicitContentWidth + leftPadding + rightPadding)
                implicitHeight: (root.currentPage === 1 || root.currentPage === 2) ? 48 : 36
                font.pixelSize: (root.currentPage === 1 || root.currentPage === 2) ? 14 : 16
                font.weight: (root.currentPage === 1 || root.currentPage === 2) ? Font.Normal : Font.Medium
                leftPadding: (root.currentPage === 1 || root.currentPage === 2) ? 12 : 20
                symbol: "ring"; navigation: true; quiet: true
                text: (appController.deviceName || "Ring") + "  " + appController.connectionInfo.shortLabel
                ToolTip.visible: hovered
                ToolTip.text: appController.connectionInfo.detail
                onClicked: root.currentPage = 0
                contentItem: RowLayout {
                    spacing: (root.currentPage === 1 || root.currentPage === 2) ? 12 : 4
                    FigmaIcon { symbol: "ring"; Layout.preferredWidth: 20; Layout.preferredHeight: 20 }
                    RowLayout {
                        Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 6
                        Label {
                            Layout.fillWidth: root.currentPage !== 1 && root.currentPage !== 2; Layout.minimumWidth: 0
                            text: (root.currentPage === 1 || root.currentPage === 2) ? (appController.deviceName || "Ring") : deviceEntry.text
                            font.family: deviceEntry.font.family; font.pixelSize: deviceEntry.font.pixelSize; font.weight: Font.Medium
                            color: (root.currentPage === 1 || root.currentPage === 2) ? uiTheme.text : uiTheme.muted
                            horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                        }
                        Label {
                            visible: (root.currentPage === 1 || root.currentPage === 2); Layout.fillWidth: true
                            objectName: "headerConnectionStatus"
                            text: appController.connectionInfo.shortLabel
                            Layout.minimumWidth: implicitWidth
                            elide: Text.ElideRight
                            font.family: uiTheme.family; font.pixelSize: 14; color: uiTheme.muted
                        }
                    }
                    FigmaIcon { symbol: "chevron-right"; Layout.preferredWidth: 16; Layout.preferredHeight: 16 }
                }
            }
        }

        Item {
            id: pageBody
            anchors.top: pageHeader.bottom; anchors.bottom: parent.bottom
            anchors.left: parent.left; anchors.right: parent.right; anchors.bottomMargin: 24
            HomePage {
                anchors.fill: parent
                visible: root.currentPage === 0
                controller: appController
                onVoiceRequested: function(history) { root.showVoice(history) }
                onDeleteHistoryRequested: function(record) { mainPageScroll.requestHistoryDelete(record) }
                onGesturesRequested: root.currentPage = 2
                onTouchpadRequested: root.currentPage = 3
                onHelpRequested: root.showPreferences(2)
                onTutorialRequested: tutorialPreview.open()
                onDevicePickerRequested: appController.requestDevicePicker()
                onConnectionRequested: appController.activateConnectionAction()
            }
            GesturesPage {
                id: gesturesPage
                anchors.fill: parent
                visible: root.currentPage === 2
                controller: appController
                onBrowserSetupRequested: function(browser) { root.showBrowserSetup(browser) }
            }
        }
    }
    ReleaseNotesDialog { id: releaseNotesDialog; objectName: "releaseNotesDialog"; appVersion: appController.appVersion }
    BrowserExtensionSetup { id: browserExtensionSetup; bridge: appController.browserExtensions }
    TutorialPreviewDialog {
        id: tutorialPreview
        controller: appController
        onHomeRequested: { root.currentPage = 0; close() }
        onSettingsRequested: { close(); root.showSettings(6) }
        onVoiceRequested: { root.showVoice(false); close() }
        onGesturesRequested: { root.currentPage = 2; close() }
    }

    TouchpadPage {
        parent: pageBody
        anchors.fill: parent
        visible: root.currentPage === 3
        controller: appController
        onHomeRequested: root.currentPage = 0
    }

    VoicePage {
        id: mainPageScroll
        associationUiVisible: root.associationUiVisible
        parent: pageBody
        visible: root.currentPage === 1 || root.currentPage === 4
        historyOnly: root.currentPage === 4
        anchors.fill: parent
        controller: appController
        onHomeRequested: root.currentPage = 0
        onHistoryRequested: root.showVoice(true)
        onHotwordLibraryRequested: root.showHotwordLibrary()
        onTutorialRequested: tutorialPreview.open()
    }

    HotwordSettings {
        objectName: "personalHotwordSettings"
        parent: pageBody; anchors.fill: parent
        visible: root.currentPage === root.hotwordPage
        service: appController.hotwords
        keyboardAvailable: appController.inlineInput.keyboardSettingsAvailable
        voiceBiasAvailable: appController.voiceHotwordBiasAvailable
    }

    LockPage {
        parent: pageBody; anchors.fill: parent
        visible: root.currentPage === 5
        controller: appController
        onSettingsRequested: root.showSettings(6)
    }

    VoiceNotesPage {
        id: voiceNotesPage
        parent: pageBody; anchors.fill: parent
        visible: root.currentPage === 6
        notes: appController.voiceNotes || null
        onModelSettingsRequested: root.showSettingsCategory("notes")
    }

    VoiceMemosPage {
        parent: pageBody; anchors.fill: parent
        visible: root.currentPage === 7 || root.currentPage === 8
        showTodos: root.currentPage === 7
        notes: voiceNotesPage.notes
        onSourceRequested: noteId => {
            root.currentPage = 6
            voiceNotesPage.openSource(noteId)
        }
    }

        PreferencesDialog {
            id: runtimeSettingsDialog
            objectName: "runtimeSettingsDialog"
            property int currentPage: 0
            property bool helpCenterOpen: false
            categories: [
                { key: "account", text: "账户", icon: "account", objectName: "preferencesNav0" },
                { key: "general", text: "通用", icon: "preference-settings", objectName: "preferencesNav1" },
                { key: "audio", text: "语音", icon: "mic", objectName: "settingsAudioEntry" },
                { key: "keyboard", text: "键盘输入", icon: "keyboard", objectName: "settingsKeyboardInputEntry",
                    available: appController.inlineInput.keyboardSettingsAvailable },
                { key: "gesture", text: "手势", icon: "gesture", objectName: "settingsGesturesEntry" },
                { key: "advanced", text: "模型", icon: "models", objectName: "advancedSettingsButton" },
                { key: "agent", text: "Agent", icon: "operation", objectName: "settingsAgentEntry" },
                { key: "devices", text: "设备与权限", icon: "lock", objectName: "settingsPermissionsEntry" },
                { key: "records", text: "记录与导出", icon: "history", objectName: "settingsRecordsEntry" },
                { key: "help", text: "帮助", icon: "preference-help", objectName: "preferencesNav2" }
            ]
            selectedCategory: section === 0 ? "account" : section === 2 ? "help"
                : settingsOverview.sidebarCategory
            title: {
                if (section === 0) return accountPage.title
                if (section === 1 && currentPage === 7) return "应用快捷键"
                if (section === 1 && currentPage === 8) return "微信快捷键设置"
                return categories.find(category => category.key === selectedCategory)?.text || "设置"
            }
            section: 1
            showBack: section === 1 && (currentPage === 7 || currentPage === 8)
            backObjectName: "settingsBackButton"
            closeObjectName: "settingsApplyButton"
            onBackRequested: goBack()
            onCloseRequested: applyAndClose()
            onCategoryRequested: category => {
                if (section === 1 && currentPage === 0 && selectedCategory === category) return
                showCategory(category)
            }
            onClosed: {
                appController.appGestures.recording = false
                appController.inlineInput.permissions.cancelScreenPreview()
            }
            onAboutToHide: saveCurrentEditor()

            onOpened: {
                if (section === 0) accountPage.focusEditor()
                refreshStatus()
            }
            function refreshStatus() {
                appController.agent.refreshInstallation()
                appController.startup.refresh()
                appController.refreshMicrophones()
                appController.inlineInput.refreshInputMethodVersion()
                appController.inlineInput.permissions.refresh()
                appController.inlineInput.permissions.refreshScreenRecording()
            }
            function showSection(nextSection) {
                if (opened && section === nextSection) return
                saveCurrentEditor()
                appController.appGestures.recording = false
                appController.inlineInput.permissions.cancelScreenPreview()
                helpCenterOpen = false
                section = nextSection
                if (section === 0) {
                    accountPage.resetDraft()
                    if (visible) accountPage.focusEditor()
                } else if (section === 1 && visible) refreshStatus()
            }
            function showCategory(category) {
                if (category === "account" || category === "help") {
                    showSection(category === "account" ? 0 : 2)
                    helpCenterOpen = false
                    return
                }
                const subsection = settingsOverview.defaultSubsectionFor(category)
                const page = subsection === "gesture" ? 2 : 0
                if (section === 1 && settingsOverview.expandedSection === subsection && currentPage === page) return
                showSection(1)
                navigate(page)
                settingsOverview.expandedSection = subsection
                if (subsection === "permissions" && Qt.platform.os === "osx")
                    appController.inlineInput.permissions.refreshScreenRecording()
            }
            closePolicy: Popup.CloseOnEscape
            function navigate(page) {
                // A ScrollView is a focus scope and can retain its editor's
                // focus. Focus the plain container so pending edits are saved.
                saveCurrentEditor()
                appController.appGestures.recording = false
                appController.inlineInput.permissions.cancelScreenPreview()
                currentPage = page
                Qt.callLater(function() { runtimeSettingsScroll.contentItem.contentY = 0 })
            }
            function goBack() {
                if (currentPage === 0) close()
                else if (currentPage === 7) close()
                else navigate(currentPage === 8 ? 7 : 0)
            }

            function applyAndClose() {
                // Move focus away from the active editor first so its
                // onEditingFinished/onActiveFocusChanged handler persists the value.
                saveCurrentEditor()
                Qt.callLater(function() { runtimeSettingsDialog.close() })
            }
            function saveCurrentEditor() {
                settingsContent.forceActiveFocus(Qt.OtherFocusReason)
            }

            contentItem: Item {
                id: settingsContent
                AccountPreferencesPage {
                    id: accountPage
                    anchors.fill: parent
                    visible: runtimeSettingsDialog.section === 0
                    profile: appController.localProfile
                    onCloseRequested: runtimeSettingsDialog.close()
                }
                HelpPreferencesPage {
                    anchors.fill: parent
                    visible: runtimeSettingsDialog.section === 2 && !runtimeSettingsDialog.helpCenterOpen
                    appVersion: appController.appVersion
                    onTutorialRequested: { runtimeSettingsDialog.close(); tutorialPreview.open() }
                    onHelpCenterRequested: runtimeSettingsDialog.helpCenterOpen = true
                    onReleaseNotesRequested: releaseNotesDialog.open()
                }
                HelpCenterPage {
                    anchors.fill: parent
                    visible: runtimeSettingsDialog.section === 2 && runtimeSettingsDialog.helpCenterOpen
                    onBackRequested: runtimeSettingsDialog.helpCenterOpen = false
                }
                UiScrollView {
                    id: runtimeSettingsScroll
                    objectName: "runtimeSettingsScroll"
                    anchors.fill: parent
                    visible: runtimeSettingsDialog.section === 1
                    clip: true
                    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                    ScrollBar.vertical: PreferenceScrollBar {
                        parent: runtimeSettingsDialog.background
                        visible: runtimeSettingsDialog.section === 1 && size < 1
                        x: runtimeSettingsDialog.width - 13; y: runtimeSettingsDialog.topPadding
                        height: runtimeSettingsScroll.height
                    }
                    ColumnLayout {
                        width: runtimeSettingsScroll.availableWidth
                        spacing: 14
                        SettingsOverview {
                            id: settingsOverview
                            onResetScrollRequested: Qt.callLater(function() { runtimeSettingsScroll.contentItem.contentY = 0 })
                            objectName: "settingsPage0"
                            Layout.fillWidth: true
                            Layout.rightMargin: 12
                            visible: runtimeSettingsDialog.currentPage === 0
                            controller: appController
                            onSubsectionRequested: subsection => runtimeSettingsDialog.showCategory(subsection)
                            onBrowserSetupRequested: function(browser) { root.showBrowserSetup(browser) }
                            onDetailRequested: function(page) {
                                if (page === 12) { runtimeSettingsDialog.close(); root.currentPage = 2 }
                                else if (page === 9) { runtimeSettingsDialog.close(); root.currentPage = 5 }
                                else if (page === 10) {
                                    runtimeSettingsDialog.close()
                                    root.showVoice(true)
                                }
                                else runtimeSettingsDialog.navigate(page)
                            }
                            onModelSetupRequested: kind => root.showModelSetup(kind)
                            onHotwordLibraryRequested: {
                                runtimeSettingsDialog.close()
                                root.showHotwordLibrary()
                            }
                            onGpuSetupRequested: gpuInstallDialog.open()
                            onLogRequested: { runtimeSettingsDialog.saveCurrentEditor(); runtimeLogDialog.open() }
                            onVoiceHistoryRequested: { runtimeSettingsDialog.applyAndClose(); root.currentPage = 4 }
                        }
                        ProximitySettings {
                            objectName: "settingsPage9"
                            Layout.fillWidth: true; Layout.leftMargin: 28; Layout.rightMargin: 28
                            Layout.topMargin: 24; Layout.bottomMargin: 28
                            visible: runtimeSettingsDialog.currentPage === 9
                            controller: appController.proximity
                            host: appController
                        }
                        ColumnLayout {
                            objectName: "settingsPage2"
                            Layout.fillWidth: true
                            Layout.topMargin: 24; Layout.bottomMargin: 28
                            visible: runtimeSettingsDialog.currentPage === 2
                            spacing: 18
                            Label {
                                objectName: "ringGestureModeLabel"
                                Layout.fillWidth: true; Layout.leftMargin: 28; Layout.rightMargin: 28
                                text: "按输入焦点自动分配手势"
                                      + "\n提示、窗口选择与页面滚动的手势在“手势控制 → 全局默认”中配置。"
                                      + "\n输入焦点仅影响与输入功能冲突的手势；其余手势按应用优先、全局兜底执行。"
                                      + "\n配置的开始手势沿用现有输入法启动入口；润色操作仅写回本句，不发送。"
                                      + "\n录音中润色：定稿后润色，撤销时撤回整句；听写后润色：撤销时先还原听写。"
                                color: root.textMuted; font.pixelSize: 12; wrapMode: Text.Wrap
                            }
                            SettingsFormRow {
                                Layout.fillWidth: true; Layout.leftMargin: 28; Layout.rightMargin: 28
                                visible: appController.appGestures.supported
                                title: "应用手势"
                                description: "添加应用后配置专属手势；未配置的应用使用全局配置"
                                FigmaAction {
                                    objectName: "openAppGestureSettingsButton"
                                    Layout.alignment: Qt.AlignRight
                                    text: "设置快捷键"
                                    onClicked: {
                                        if (Qt.platform.os === "windows") {
                                            runtimeSettingsDialog.close()
                                            root.currentPage = 2
                                        } else root.showSettings(7)
                                    }
                                }
                            }

                            SettingsSectionHeader {
                                Layout.fillWidth: true; Layout.leftMargin: 28; Layout.rightMargin: 28
                                objectName: "gestureSettingsSection"
                                title: "听写手势"
                                badge: "即时生效"
                                accent: "#16875C"
                            }
                            Label {
                                Layout.fillWidth: true; Layout.leftMargin: 28; Layout.rightMargin: 28
                                text: "每个手势可选择任意语音操作，同一功能可绑定多个手势。语音绑定在语音页的「配置手势」中统一配置，手势页只读显示，修改后自动保存。"
                                color: root.textMuted; font.pixelSize: 11; wrapMode: Text.Wrap
                            }
                            FigmaAction {
                                objectName: "configureGlobalVoiceGesturesButton"
                                Layout.leftMargin: 28; text: "配置语音手势"
                                onClicked: { runtimeSettingsDialog.close(); root.showVoice(false); mainPageScroll.configureGestures() }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true; Layout.leftMargin: 28; Layout.rightMargin: 28
                                visible: appController.appGestures.supported
                                Label { text: "切入 Mythlink"; color: root.textMain }
                                SettingsSelect {
                                    id: inputSourceGestureSelector
                                    objectName: "inputSourceGestureSelector"
                                    Layout.fillWidth: true
                                    model: appController.appGestures.inputSourceOptions
                                    textRole: "label"; valueRole: "value"
                                    readonly property int selectedIndex: {
                                        var options = appController.appGestures.inputSourceOptions
                                        for (var i = 0; i < options.length; ++i)
                                            if (options[i].value === appController.appGestures.inputSourceGesture) return i
                                        return 0
                                    }
                                    currentIndex: selectedIndex
                                    onActivated: {
                                        appController.appGestures.setInputSourceGesture(currentValue)
                                        currentIndex = Qt.binding(function() { return inputSourceGestureSelector.selectedIndex })
                                    }
                                }
                                Label {
                                    Layout.fillWidth: true
                                    text: "默认未绑定，可自行选择空闲手势。此操作只切换输入法，不开始听写；暂停语音识别时也可用。语音开始手势自动切换并开始听写不受此设置影响。"
                                    color: root.textMuted; font.pixelSize: 11; wrapMode: Text.Wrap
                                }
                            }
                            UiNotice {
                                objectName: "gestureSettingsErrorLabel"
                                Layout.fillWidth: true; Layout.leftMargin: 28; Layout.rightMargin: 28
                                visible: appController.gestureSettingsError.length > 0
                                text: appController.gestureSettingsError
                                font.pixelSize: 12; wrapMode: Text.Wrap
                            }



                        }
                        ColumnLayout {
                            objectName: "settingsPage7"
                            Layout.fillWidth: true
                            Layout.topMargin: 24; Layout.bottomMargin: 28
                            visible: runtimeSettingsDialog.currentPage === 7
                            spacing: 18
                            AppGestureSettings {
                                id: appGestureSettings
                                Layout.fillWidth: true; Layout.leftMargin: 28; Layout.rightMargin: 28
                                service: appController.appGestures
                                onWechatSetupRequested: runtimeSettingsDialog.navigate(8)
                            }
                        }
                        ColumnLayout {
                            objectName: "settingsPage8"
                            Layout.fillWidth: true
                            Layout.topMargin: 24; Layout.bottomMargin: 28
                            visible: runtimeSettingsDialog.currentPage === 8
                            spacing: 18
                            WeChatShortcutGuide {
                                Layout.fillWidth: true; Layout.leftMargin: 28; Layout.rightMargin: 28
                                service: appController.appGestures
                            }
                        }
                    }
                }
            }

        }

    Window {
        objectName: "appGestureNotice"
        transientParent: null
        flags: Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
               | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput
        width: Math.min(380, Math.ceil(gestureNoticeMetrics.advanceWidth) + 28)
        height: appGestureNoticeText.implicitHeight + 28
        color: "transparent"
        visible: false
        TextMetrics {
            id: gestureNoticeMetrics
            text: appGestureNoticeText.text
            font: appGestureNoticeText.font
        }
        Rectangle {
            anchors.fill: parent; radius: 12; color: "#FFFFFF"; border.color: "#E1E5F0"
            Label {
                id: appGestureNoticeText
                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                anchors.margins: 14; wrapMode: Text.Wrap
                text: appController.appGestures.notice; color: "#171C28"; font.pixelSize: 13
            }
        }
    }

    Window {
        id: ringDisconnectNotice
        objectName: "ringDisconnectNotice"
        transientParent: null
        width: 420
        height: 216
        x: Screen.virtualX + Math.round((Screen.width - width) / 2)
        y: Screen.virtualY + Math.round((Screen.height - height) / 3)
        visible: appController.ringDisconnectNoticeVisible
        title: appController.ringDisconnectNoticeTitle
        color: "transparent"
        Material.theme: Material.Light
        Material.accent: root.primary
        flags: Qt.Window | Qt.FramelessWindowHint
               | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        onClosing: function(close) {
            close.accepted = false
            appController.dismissRingDisconnectNotice()
        }

        Rectangle {
            anchors.fill: parent
            radius: 16
            color: "#FFFFFF"
            border.color: "#96505D"
            border.width: 1

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 22
                spacing: 8
                Label {
                    Layout.fillWidth: true
                    text: appController.ringDisconnectNoticeTitle
                    color: "#A9384B"
                    font.pixelSize: 21
                    font.bold: true
                }
                Label {
                    Layout.fillWidth: true
                    text: appController.ringDisconnectNoticeDevice
                    color: root.textMuted
                    font.pixelSize: 12
                    elide: Text.ElideRight
                }
                Label {
                    Layout.fillWidth: true
                    text: appController.ringDisconnectNoticeMessage || "语音和手势交互已停止。\n请重新连接 Ring 后再继续。"
                    color: root.textMain
                    font.pixelSize: 14
                    wrapMode: Text.Wrap
                }
                Item { Layout.fillHeight: true }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Label {
                        Layout.fillWidth: true
                        text: appController.busy ? "正在释放设备资源…" : ""
                        color: root.textMuted
                        font.pixelSize: 11
                    }
                    Button {
                        objectName: "dismissRingDisconnectNoticeButton"
                        text: "知道了"
                        onClicked: appController.dismissRingDisconnectNotice()
                    }
                    Button {
                        objectName: "reconnectRingFromNoticeButton"
                        text: "重新连接"
                        highlighted: true
                        visible: appController.canReconnect
                        enabled: appController.canReconnect && !appController.busy
                                 && !appController.scanBusy
                        onClicked: {
                            root.currentPage = 0
                            root.showNormal()
                            root.raise()
                            root.requestActivate()
                            appController.reconnectDevice()
                        }
                    }
                }
            }
        }
    }

    Window {
        id: associationRecommendationOverlay
        objectName: "associationRecommendationOverlay"
        readonly property bool hasTargetBounds:
            appController.associationPopupTargetWidth > 0
            && appController.associationPopupTargetHeight > 0
        width: 430
        height: 194
        x: {
            var preferred = Screen.width - width - 32
            if (hasTargetBounds) {
                var right = appController.associationPopupTargetX
                          + appController.associationPopupTargetWidth + 12
                var left = appController.associationPopupTargetX - width - 12
                var rightFits = right + width <= Screen.width - 12
                var leftFits = left >= 12
                if (rightFits)
                    preferred = right
                else if (leftFits)
                    preferred = left
                else
                    preferred = appController.associationPopupTargetX
            }
            return Math.round(Math.max(12, Math.min(Screen.width - width - 12,
                                                     preferred)))
        }
        y: {
            var preferred = 72
            if (hasTargetBounds) {
                var right = appController.associationPopupTargetX
                          + appController.associationPopupTargetWidth + 12
                var left = appController.associationPopupTargetX - width - 12
                var sideFits = right + width <= Screen.width - 12 || left >= 12
                if (sideFits) {
                    preferred = appController.associationPopupTargetY
                } else {
                    var above = appController.associationPopupTargetY - height - 12
                    var appliedBelowFits = appController.associationPopupTargetY
                                           + appController.associationPopupTargetHeight
                                           + 12
                                           <= Screen.height - 20
                    preferred = appliedBelowFits
                                ? above
                                : appController.associationPopupTargetY
                                  + appController.associationPopupTargetHeight + 12
                }
            }
            var maximum = Screen.height - height - 20
            return Math.round(Math.max(20, Math.min(maximum, preferred)))
        }
        visible: root.associationUiVisible && appController.associationRecommendationVisible
                 && !appController.associationDetailVisible
                 && !appController.associationCenterVisible
        color: "transparent"
        flags: (Qt.platform.os === "osx" ? Qt.Window : Qt.Tool)
               | Qt.FramelessWindowHint
        onClosing: function(close) {
            close.accepted = false
            appController.performAssociationAction("recommendation.reject", "")
        }

        Rectangle {
            anchors.fill: parent
            radius: 16
            color: "#F2FFFFFF"
            border.color: "#8A4DD4AC"
            border.width: 1

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 16
                spacing: 9

                Label {
                    Layout.fillWidth: true
                    text: appController.associationRecommendationTitle
                    color: root.textMain
                    font.pixelSize: 15
                    font.bold: true
                }
                Label {
                    Layout.fillWidth: true
                    text: appController.associationRecommendationPositiveLabel
                          + "："
                          + appController.associationRecommendationPositiveText
                    color: "#16875C"
                    font.pixelSize: 13
                    wrapMode: Text.Wrap
                    maximumLineCount: 2
                    elide: Text.ElideRight
                }
                Item { Layout.fillHeight: true }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Button {
                        objectName: "acceptAssociationRecommendationButton"
                        Layout.minimumWidth: 92
                        text: "关联"
                        onClicked: appController.performAssociationAction(
                            "recommendation.accept", ""
                        )
                    }
                    Button {
                        objectName: "showAssociationDetailsButton"
                        Layout.minimumWidth: 108
                        text: "查看详情"
                        onClicked: appController.performAssociationAction(
                            "recommendation.details.open", ""
                        )
                    }
                    Item { Layout.fillWidth: true }
                    Button {
                        objectName: "rejectAssociationRecommendationButton"
                        Layout.minimumWidth: 92
                        text: "不关联"
                        onClicked: appController.performAssociationAction(
                            "recommendation.reject", ""
                        )
                    }
                }
            }
        }
    }

    Window {
        id: associationDetailsWindow
        objectName: "associationDetailsWindow"
        width: 620
        height: 560
        minimumWidth: 540
        minimumHeight: 420
        x: Math.round((Screen.width - width) / 2)
        y: Math.round((Screen.height - height) / 2)
        visible: root.associationUiVisible && appController.associationDetailVisible
        title: "推荐关联详情"
        color: root.color
        flags: Qt.Window | Qt.WindowStaysOnTopHint
        onClosing: function(close) {
            close.accepted = false
            appController.performAssociationAction(
                "recommendation.details.close", ""
            )
        }

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 18
            spacing: 12

            Label {
                text: "推荐关联详情"
                color: root.textMain
                font.pixelSize: 19
                font.bold: true
            }
            Label {
                text: appController.associationRecommendationTitle
                color: root.textMuted
                font.pixelSize: 12
            }
            ListView {
                id: associationDetailsList
                objectName: "associationDetailsList"
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 10
                clip: true
                model: appController.associationDetailEntries
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AlwaysOff }
                delegate: Rectangle {
                    required property var modelData
                    width: associationDetailsList.width
                    height: detailColumn.implicitHeight + 24
                    radius: 12
                    color: modelData.role === "chosen" ? "#253E3540" : "#3A282D40"
                    border.width: 2
                    border.color: modelData.role === "chosen" ? "#16875C" : "#FF646F"
                    ColumnLayout {
                        id: detailColumn
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.top: parent.top
                        anchors.margins: 12
                        spacing: 6
                        Label {
                            text: modelData.role === "chosen" ? "✓ 正例" : "× 反例"
                            color: modelData.role === "chosen" ? "#16875C" : "#BE4155"
                            font.bold: true
                        }
                        Label {
                            Layout.fillWidth: true
                            text: "ASR：" + modelData.asrText
                            color: root.textMain
                            wrapMode: Text.Wrap
                        }
                        Label {
                            Layout.fillWidth: true
                            visible: Boolean(modelData.resultText)
                            text: "结果：" + modelData.resultText
                            color: root.textMain
                            wrapMode: Text.Wrap
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            Label {
                                Layout.fillWidth: true
                                text: modelData.status
                                color: root.textMuted
                                font.pixelSize: 11
                            }
                            Button {
                                Layout.minimumWidth: 92
                                visible: Boolean(modelData.audioPath)
                                text: "播放录音"
                                onClicked: appController.playVoiceHistory(
                                    modelData.audioPath
                                )
                            }
                        }
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Button {
                    Layout.minimumWidth: 112
                    text: "关联"
                    onClicked: appController.performAssociationAction(
                        "recommendation.accept", ""
                    )
                }
                Item { Layout.fillWidth: true }
                Button {
                    Layout.minimumWidth: 112
                    text: "不关联"
                    onClicked: appController.performAssociationAction(
                        "recommendation.reject", ""
                    )
                }
            }
        }
    }

    Window {
        id: associationCenterWindow
        objectName: "associationCenterWindow"
        width: 760
        height: 680
        minimumWidth: 640
        minimumHeight: 520
        x: Math.round((Screen.width - width) / 2)
        y: Math.round((Screen.height - height) / 2)
        visible: root.associationUiVisible && appController.associationCenterVisible
        title: "数据关联中心"
        color: root.color
        onClosing: function(close) {
            close.accepted = false
            appController.performAssociationAction("center.close", "")
        }

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 20
            spacing: 12

            RowLayout {
                Layout.fillWidth: true
                Label {
                    text: "数据关联中心"
                    color: root.textMain
                    font.pixelSize: 20
                    font.bold: true
                }
                Item { Layout.fillWidth: true }
                Button {
                    visible: appController.associationCenterStage !== "home"
                    Layout.minimumWidth: 104
                    text: "上一步"
                    onClicked: appController.performAssociationAction(
                        "center.back", ""
                    )
                }
            }

            Label {
                Layout.fillWidth: true
                visible: appController.associationCenterStage !== "home"
                text: appController.associationCenterStage === "type"
                      ? "步骤 1/3 · 选择关联类型"
                      : appController.associationCenterStage === "select"
                        ? "步骤 2/3 · 选择一个正例和一个或多个反例"
                        : "步骤 3/3 · 确认并创建关联"
                color: root.textMuted
                font.pixelSize: 12
            }

            ColumnLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: appController.associationCenterStage === "home"
                spacing: 16

                Item { Layout.fillHeight: true }
                Label {
                    Layout.alignment: Qt.AlignHCenter
                    text: appController.associationCenterLastCreatedId === ""
                          ? "每次操作只创建一个独立的 Association"
                          : "已创建关联："
                            + appController.associationCenterLastCreatedId
                    color: appController.associationCenterLastCreatedId === ""
                           ? root.textMuted : "#16875C"
                    font.pixelSize: 14
                }
                Label {
                    Layout.alignment: Qt.AlignHCenter
                    Layout.maximumWidth: 480
                    text: "选择类型、正例和反例后，最后确认才会写入关联。"
                    color: root.textMuted
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.Wrap
                }
                Button {
                    objectName: "createAssociationButton"
                    Layout.alignment: Qt.AlignHCenter
                    Layout.minimumWidth: 180
                    Layout.preferredHeight: 48
                    text: "创建一次关联"
                    onClicked: appController.performAssociationAction(
                        "center.create", ""
                    )
                }
                Item { Layout.fillHeight: true }
            }

            RowLayout {
                Layout.fillWidth: true
                visible: appController.associationCenterStage === "type"
                spacing: 14
                Button {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 74
                    text: "ASR关联\n听写与编辑指令"
                    onClicked: appController.performAssociationAction(
                        "center.kind", "asr"
                    )
                }
                Button {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 74
                    text: "LLM关联\n正确结果与失败编辑"
                    onClicked: appController.performAssociationAction(
                        "center.kind", "llm"
                    )
                }
            }

            RowLayout {
                Layout.fillWidth: true
                visible: appController.associationCenterStage === "select"
                         && appController.associationCenterKind === "asr"
                Button {
                    Layout.minimumWidth: 120
                    text: "听写记录"
                    highlighted: appController.associationCenterAsrSubtype
                                 === "dictation_retry"
                    onClicked: appController.performAssociationAction(
                        "center.asrSubtype", "dictation_retry"
                    )
                }
                Button {
                    Layout.minimumWidth: 120
                    text: "编辑指令记录"
                    highlighted: appController.associationCenterAsrSubtype
                                 === "instruction_retry"
                    onClicked: appController.performAssociationAction(
                        "center.asrSubtype", "instruction_retry"
                    )
                }
                Item { Layout.fillWidth: true }
            }

            ListView {
                id: associationCenterList
                objectName: "associationCenterList"
                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: appController.associationCenterStage === "select"
                spacing: 9
                clip: true
                model: appController.associationCenterEntries
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AlwaysOff }
                delegate: Rectangle {
                    required property var modelData
                    readonly property string selectedRole: {
                        appController.associationCenterSelectionSummary
                        return appController.associationCenterRole(
                            modelData.interactionId || ""
                        )
                    }
                    width: associationCenterList.width
                    height: centerCardColumn.implicitHeight + 22
                    radius: 11
                    color: selectedRole === "chosen"
                           ? "#253E3540"
                           : selectedRole === "rejected"
                             ? "#3A282D40" : root.panelAlt
                    border.width: selectedRole === "" ? 1 : 2
                    border.color: selectedRole === "chosen"
                                  ? "#16875C"
                                  : selectedRole === "rejected"
                                    ? "#FF646F" : root.border
                    ColumnLayout {
                        id: centerCardColumn
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.top: parent.top
                        anchors.margins: 11
                        spacing: 5
                        Label {
                            text: (selectedRole === "chosen" ? "✓ 正例 · "
                                  : selectedRole === "rejected" ? "× 反例 · " : "")
                                  + modelData.displayTime
                            color: selectedRole === "chosen"
                                   ? "#16875C"
                                   : selectedRole === "rejected"
                                     ? "#BE4155" : root.textMuted
                            font.bold: selectedRole !== ""
                        }
                        Label {
                            Layout.fillWidth: true
                            text: "ASR：" + (modelData.asrText || "（未识别出文本）")
                            color: root.textMain
                            wrapMode: Text.Wrap
                        }
                        Label {
                            Layout.fillWidth: true
                            visible: Boolean(modelData.resultText)
                            text: "结果：" + modelData.resultText
                            color: root.textMain
                            wrapMode: Text.Wrap
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            Label {
                                Layout.fillWidth: true
                                text: modelData.statusLabel
                                color: root.textMuted
                                font.pixelSize: 11
                            }
                            Button {
                                Layout.minimumWidth: 74
                                enabled: Boolean(modelData.audioPath)
                                text: "播放"
                                onClicked: appController.playVoiceHistory(
                                    modelData.audioPath
                                )
                            }
                            Button {
                                Layout.minimumWidth: 108
                                text: selectedRole === "chosen"
                                      ? "✓ 已设为正例" : "设为正例"
                                onClicked: appController.performAssociationAction(
                                    "center.chosen", modelData.interactionId || ""
                                )
                            }
                            Button {
                                Layout.minimumWidth: 108
                                text: selectedRole === "rejected"
                                      ? "× 已设为反例" : "设为反例"
                                onClicked: appController.performAssociationAction(
                                    "center.rejected", modelData.interactionId || ""
                                )
                            }
                        }
                    }
                }
            }

            Label {
                Layout.alignment: Qt.AlignHCenter
                visible: appController.associationCenterStage === "select"
                         && associationCenterList.count === 0
                text: "没有尚未关联的可用记录"
                color: root.textMuted
            }

            RowLayout {
                Layout.fillWidth: true
                visible: appController.associationCenterStage === "select"
                Label {
                    Layout.fillWidth: true
                    text: appController.associationCenterSelectionSummary
                    color: appController.associationCenterCanSave
                           ? "#16875C" : root.textMuted
                }
                Button {
                    Layout.minimumWidth: 108
                    text: "加载更早记录"
                    onClicked: appController.performAssociationAction(
                        "center.loadMore", ""
                    )
                }
                Button {
                    Layout.minimumWidth: 96
                    text: "清空选择"
                    onClicked: appController.performAssociationAction(
                        "center.clear", ""
                    )
                }
                Button {
                    Layout.minimumWidth: 128
                    enabled: appController.associationCenterCanSave
                    text: "下一步：确认"
                    onClicked: appController.performAssociationAction(
                        "center.confirm", ""
                    )
                }
            }

            ListView {
                id: associationConfirmationList
                objectName: "associationConfirmationList"
                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: appController.associationCenterStage === "confirm"
                spacing: 10
                clip: true
                model: appController.associationCenterConfirmationEntries
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AlwaysOff }
                delegate: Rectangle {
                    required property var modelData
                    width: associationConfirmationList.width
                    height: confirmationColumn.implicitHeight + 22
                    radius: 11
                    color: modelData.role === "chosen" ? "#253E3540" : "#3A282D40"
                    border.width: 2
                    border.color: modelData.role === "chosen" ? "#16875C" : "#FF646F"

                    ColumnLayout {
                        id: confirmationColumn
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.top: parent.top
                        anchors.margins: 11
                        spacing: 6
                        Label {
                            text: modelData.role === "chosen" ? "✓ 正例" : "× 反例"
                            color: modelData.role === "chosen" ? "#16875C" : "#BE4155"
                            font.bold: true
                        }
                        Label {
                            Layout.fillWidth: true
                            text: "ASR：" + (modelData.asrText || "（未识别出文本）")
                            color: root.textMain
                            wrapMode: Text.Wrap
                        }
                        Label {
                            Layout.fillWidth: true
                            visible: Boolean(modelData.resultText)
                            text: "结果：" + modelData.resultText
                            color: root.textMain
                            wrapMode: Text.Wrap
                        }
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                visible: appController.associationCenterStage === "confirm"
                Label {
                    Layout.fillWidth: true
                    text: (appController.associationCenterKind === "llm"
                           ? "LLM / DPO 关联 · " : "ASR 关联 · ")
                          + appController.associationCenterSelectionSummary
                    color: root.textMuted
                }
                Button {
                    Layout.minimumWidth: 112
                    text: "返回修改"
                    onClicked: appController.performAssociationAction(
                        "center.back", ""
                    )
                }
                Button {
                    objectName: "commitAssociationButton"
                    Layout.minimumWidth: 136
                    text: "确定创建"
                    onClicked: appController.performAssociationAction(
                        "center.commit", ""
                    )
                }
            }
        }
    }
}

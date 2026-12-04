pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: panel
    objectName: "personalHotwordSettings"
    required property var service
    property bool keyboardAvailable: false
    property bool voiceBiasAvailable: false

    readonly property bool compact: width < 590
    readonly property int rowHeight: compact ? 72 : 52
    readonly property int sourceWidth: 78
    readonly property int usageWidth: 90
    readonly property int actionWidth: compact ? 86 : 122
    readonly property bool searching: search.text.trim().length > 0
    property int dragIndex: -1
    property int dragStartIndex: -1
    readonly property bool dragging: dragIndex >= 0

    FigmaTheme { id: theme }
    ListModel { id: vocabulary }

    function indexOf(id, start = 0) {
        for (let i = start; i < vocabulary.count; ++i)
            if (vocabulary.get(i).wordId === id) return i
        return -1
    }

    function sync() {
        if (dragging) return
        const focusedId = words.currentItem ? words.currentItem.wordId : ""
        const query = search.text.trim().toLowerCase()
        let target = 0
        for (const entry of service.entries) {
            if (query && !entry.word.toLowerCase().includes(query)) continue
            const data = {wordId: entry.id, word: entry.word, wordSource: entry.source,
                wordEnabled: entry.enabled, voiceSelected: entry.selected}
            const found = indexOf(entry.id, target)
            if (found < 0) vocabulary.insert(target, data)
            else {
                if (found !== target) vocabulary.move(found, target, 1)
                vocabulary.set(target, data)
            }
            ++target
        }
        if (vocabulary.count > target) vocabulary.remove(target, vocabulary.count - target)
        const focused = indexOf(focusedId)
        if (focused >= 0) words.currentIndex = focused
    }

    function addWord() {
        if (service.add(newWord.text)) newWord.clear()
    }

    function editWord(index) {
        if (index < 0 || index >= vocabulary.count) return
        const entry = vocabulary.get(index)
        renameDialog.entryId = entry.wordId
        renameField.text = entry.word
        renameEnabled.checked = entry.wordEnabled
        renameDialog.open()
    }

    function previewRecognition() {
        if (!voiceBiasAvailable) return
        const orderedIds = []
        for (let i = 0; i < vocabulary.count; ++i) orderedIds.push(vocabulary.get(i).wordId)
        const active = service.previewSelection(orderedIds)
        for (let i = 0; i < vocabulary.count; ++i)
            vocabulary.setProperty(i, "voiceSelected", active.includes(vocabulary.get(i).word))
    }

    function moveDrag() {
        if (!dragging) return
        const position = words.contentY - words.originY + dragSurface.mouseY
        const index = Math.max(0, Math.min(vocabulary.count - 1, Math.floor(position / rowHeight)))
        if (index === dragIndex) return
        vocabulary.move(dragIndex, index, 1)
        dragIndex = index
        words.currentIndex = index
        previewRecognition()
    }

    function saveOrder(index) {
        const id = vocabulary.get(index).wordId
        const nextId = index + 1 < vocabulary.count ? vocabulary.get(index + 1).wordId : ""
        service.move(id, nextId)
        sync()
        const savedIndex = indexOf(id)
        if (savedIndex < 0) return
        words.currentIndex = savedIndex
        words.positionViewAtIndex(savedIndex, ListView.Contain)
    }

    function finishDrag(save) {
        if (!dragging) return
        const index = dragIndex
        const changed = dragStartIndex !== index
        dragIndex = -1
        dragStartIndex = -1
        if (save && changed) saveOrder(index)
        else sync()
    }

    Component.onCompleted: sync()
    onSearchingChanged: finishDrag(false)
    onVisibleChanged: if (!visible) {
        finishDrag(false)
        renameDialog.close()
    }
    Connections {
        target: panel.service
        function onChanged() { panel.sync() }
    }

    component TableLabel: Label {
        font.pixelSize: 13
        color: theme.muted
        elide: Text.ElideRight
        textFormat: Text.PlainText
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.bottomMargin: 20
        spacing: 12

        GridLayout {
            Layout.fillWidth: true
            columns: panel.compact ? 2 : 5
            columnSpacing: 10
            rowSpacing: 7
            FigmaTextField {
                id: search
                objectName: "hotwordSearchField"
                Layout.fillWidth: true
                Layout.columnSpan: panel.compact ? 2 : 1
                Layout.minimumWidth: panel.compact ? 0 : 120
                Layout.maximumWidth: panel.compact ? Infinity : 280
                hintText: "搜索热词"
                Accessible.name: hintText
                enabled: !panel.dragging
                onTextChanged: {
                    panel.sync()
                    words.positionViewAtBeginning()
                }
            }
            FigmaTextField {
                id: newWord
                objectName: "hotwordAddField"
                Layout.fillWidth: true
                Layout.minimumWidth: panel.compact ? 0 : 140
                Layout.maximumWidth: 340
                hintText: "添加人名或术语"
                Accessible.name: "添加热词"
                maximumLength: 40
                enabled: !panel.dragging
                onAccepted: panel.addWord()
            }
            FigmaAction {
                objectName: "hotwordAddButton"
                text: "添加"
                Accessible.name: "添加热词"
                primary: true
                enabled: newWord.text.trim().length > 0 && !panel.dragging
                onClicked: panel.addWord()
            }
            Item { Layout.fillWidth: true; visible: !panel.compact }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                Layout.columnSpan: panel.compact ? 2 : 1
                spacing: 8
                Label { text: "从语音纠正学习"; color: theme.text; font.pixelSize: 14 }
                PreferenceSwitch {
                    objectName: "hotwordAutoLearnToggle"
                    checked: panel.service.autoLearn
                    Accessible.name: "从语音纠正学习热词"
                    onClicked: panel.service.autoLearn = checked
                }
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 120
            radius: 10
            clip: true
            color: theme.background
            border.color: theme.line

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 1
                spacing: 0
                Rectangle {
                    Layout.fillWidth: true
                    visible: !panel.compact
                    Layout.preferredHeight: 38
                    color: theme.subtle
                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 12
                        anchors.rightMargin: 12
                        spacing: 12
                        Item { Layout.preferredWidth: 20 }
                        TableLabel { text: "词条"; Layout.fillWidth: true; Layout.minimumWidth: 0 }
                        TableLabel { text: "来源"; Layout.preferredWidth: panel.sourceWidth }
                        TableLabel {
                            text: "语音使用"
                            Layout.preferredWidth: panel.usageWidth
                            HoverHandler { id: voiceHeadingHover }
                            ToolTip.visible: voiceHeadingHover.hovered
                            ToolTip.text: panel.voiceBiasAvailable
                                ? "按词条顺序为当前语音识别模型选择优先词。"
                                : "当前模型下，启用的词用于语音编辑。"
                        }
                        TableLabel { text: "键盘词库"; Layout.preferredWidth: panel.usageWidth }
                        TableLabel { text: "操作"; Layout.preferredWidth: panel.actionWidth }
                    }
                    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: theme.line }
                }

                Item {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    ListView {
                        id: words
                        objectName: "hotwordList"
                        Accessible.name: "热词列表"
                        anchors.fill: parent
                        clip: true
                        model: vocabulary
                        interactive: !panel.dragging
                        activeFocusOnTab: true
                        boundsBehavior: Flickable.StopAtBounds
                        keyNavigationEnabled: true
                        ScrollBar.vertical: SettingsScrollBar { }

                        Keys.onEscapePressed: event => {
                            if (!panel.dragging) return
                            dragSurface.cancelled = true
                            panel.finishDrag(false)
                            event.accepted = true
                        }
                        Keys.onPressed: event => {
                            if (currentIndex < 0 || panel.dragging) return
                            if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                                panel.editWord(currentIndex)
                                event.accepted = true
                                return
                            }
                            if (panel.searching || !(event.modifiers & Qt.AltModifier)) return
                            const step = event.key === Qt.Key_Up || event.key === Qt.Key_Left ? -1
                                : event.key === Qt.Key_Down || event.key === Qt.Key_Right ? 1 : 0
                            if (!step) return
                            const target = currentIndex + step
                            if (target >= 0 && target < count) {
                                vocabulary.move(currentIndex, target, 1)
                                panel.saveOrder(target)
                            }
                            event.accepted = true
                        }

                        delegate: Rectangle {
                            id: entry
                            required property int index
                            required property string wordId
                            required property string word
                            required property string wordSource
                            required property bool wordEnabled
                            required property bool voiceSelected
                            readonly property bool moving: panel.dragIndex === index
                            readonly property string voiceStatus: !wordEnabled ? "已停用"
                                : !panel.voiceBiasAvailable ? "用于编辑" : voiceSelected ? "优先识别" : "候补"
                            readonly property string keyboardStatus: !wordEnabled ? "已停用"
                                : panel.keyboardAvailable ? "已启用" : "不可用"
                            objectName: "hotwordTag_" + wordId
                            width: words.width
                            height: panel.rowHeight
                            color: moving ? theme.selection
                                : ((words.activeFocus && words.currentIndex === index) || rowHover.hovered) ? theme.subtle
                                : theme.background

                            HoverHandler { id: rowHover }
                            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: theme.line }
                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 12
                                anchors.rightMargin: 12
                                spacing: panel.compact ? 7 : 12
                                Item {
                                    Layout.preferredWidth: 20
                                    Layout.preferredHeight: 24
                                    objectName: "hotwordDragHandle_" + entry.wordId
                                    opacity: panel.searching ? 0.35 : 1
                                    Accessible.ignored: true
                                    Grid {
                                        anchors.centerIn: parent
                                        columns: 2
                                        spacing: 3
                                        Repeater {
                                            model: 6
                                            Rectangle { width: 2; height: 2; radius: 1; color: theme.muted }
                                        }
                                    }
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    Layout.minimumWidth: 0
                                    spacing: 1
                                    Label {
                                        objectName: "hotwordLabel_" + entry.wordId
                                        Layout.fillWidth: true
                                        text: entry.word
                                        textFormat: Text.PlainText
                                        elide: Text.ElideRight
                                        font.pixelSize: 15
                                        font.weight: Font.Medium
                                        color: entry.wordEnabled ? theme.text : theme.muted
                                    }
                                    TableLabel {
                                        visible: panel.compact
                                        Layout.fillWidth: true
                                        text: "语音 · " + entry.voiceStatus
                                        font.pixelSize: 11
                                    }
                                    TableLabel {
                                        visible: panel.compact
                                        Layout.fillWidth: true
                                        text: "键盘 · " + entry.keyboardStatus
                                        font.pixelSize: 11
                                    }
                                }
                                TableLabel {
                                    visible: !panel.compact
                                    Layout.preferredWidth: panel.sourceWidth
                                    text: entry.wordSource
                                }
                                TableLabel {
                                    objectName: "hotwordVoiceStatus_" + entry.wordId
                                    visible: !panel.compact
                                    Layout.preferredWidth: panel.usageWidth
                                    text: entry.voiceStatus
                                    color: entry.wordEnabled && panel.voiceBiasAvailable && entry.voiceSelected ? theme.success : theme.muted
                                }
                                TableLabel {
                                    objectName: "hotwordKeyboardStatus_" + entry.wordId
                                    visible: !panel.compact
                                    Layout.preferredWidth: panel.usageWidth
                                    text: entry.keyboardStatus
                                    color: entry.wordEnabled && panel.keyboardAvailable ? theme.success : theme.muted
                                }
                                RowLayout {
                                    Layout.preferredWidth: panel.actionWidth
                                    spacing: 2
                                    FigmaAction {
                                        objectName: "hotwordEditButton_" + entry.wordId
                                        text: "编辑"
                                        Accessible.name: "编辑热词 " + entry.word
                                        quiet: true
                                        implicitHeight: 34
                                        leftPadding: panel.compact ? 6 : 10; rightPadding: leftPadding
                                        enabled: !panel.dragging
                                        onClicked: panel.editWord(entry.index)
                                    }
                                    FigmaAction {
                                        objectName: "hotwordDeleteButton_" + entry.wordId
                                        text: "删除"
                                        Accessible.name: "删除热词 " + entry.word
                                        quiet: true
                                        implicitHeight: 34
                                        leftPadding: panel.compact ? 6 : 10; rightPadding: leftPadding
                                        enabled: !panel.dragging
                                        onClicked: panel.service.remove(entry.wordId)
                                    }
                                }
                            }
                        }
                    }

                    Label {
                        anchors.centerIn: parent
                        visible: words.count === 0
                        text: panel.searching ? "没有匹配的热词" : "还没有热词"
                        color: theme.muted
                        font.pixelSize: 14
                    }

                    MouseArea {
                        id: dragSurface
                        objectName: "hotwordDragSurface"
                        property bool cancelled: false
                        property string pressId: ""
                        property real pressY: 0
                        anchors.top: words.top
                        anchors.bottom: words.bottom
                        anchors.left: words.left
                        width: Math.max(44, words.width - 24 - panel.actionWidth
                            - (panel.compact ? 7 : 4 * 12 + panel.sourceWidth + 2 * panel.usageWidth))
                        acceptedButtons: Qt.LeftButton
                        hoverEnabled: true
                        preventStealing: true
                        cursorShape: panel.dragging ? Qt.ClosedHandCursor
                            : !panel.searching && words.indexAt(1, mouseY + words.contentY) >= 0 ? Qt.OpenHandCursor
                            : Qt.ArrowCursor
                        ToolTip.visible: containsMouse && !pressed && cursorShape === Qt.OpenHandCursor
                        ToolTip.delay: 850
                        ToolTip.text: "拖动或按 " + (Qt.platform.os === "osx" ? "Option" : "Alt") + " + ↑ / ↓ 调整顺序"
                        onPressed: mouse => {
                            cancelled = false
                            pressY = mouse.y
                            const index = words.indexAt(1, mouse.y + words.contentY)
                            pressId = index >= 0 ? vocabulary.get(index).wordId : ""
                            if (index >= 0) {
                                words.currentIndex = index
                                words.forceActiveFocus()
                            }
                        }
                        onPositionChanged: mouse => {
                            if (!pressed || cancelled || panel.searching || !pressId) return
                            if (!panel.dragging && Math.abs(mouse.y - pressY) >= 6) {
                                const index = panel.indexOf(pressId)
                                panel.dragStartIndex = index
                                panel.dragIndex = index
                            }
                            panel.moveDrag()
                        }
                        onReleased: mouse => panel.finishDrag(!cancelled && mouse.x >= 0 && mouse.x <= words.width
                            && mouse.y >= 0 && mouse.y <= height)
                        onCanceled: panel.finishDrag(false)
                    }

                    Timer {
                        interval: 30
                        repeat: true
                        running: panel.dragging && (dragSurface.mouseY < 21 || dragSurface.mouseY > words.height - 21)
                        onTriggered: {
                            const step = dragSurface.mouseY < 21 ? -10 : 10
                            const minimum = words.originY
                            const maximum = minimum + Math.max(0, words.contentHeight - words.height)
                            words.contentY = Math.max(minimum, Math.min(maximum, words.contentY + step))
                            panel.moveDrag()
                        }
                    }
                }
            }
        }

        Label {
            objectName: "hotwordMessage"
            Layout.fillWidth: true
            visible: text.length > 0
            text: panel.service.message
            textFormat: Text.PlainText
            color: theme.muted
            font.pixelSize: 13
            wrapMode: Text.Wrap
        }
    }

    FigmaDialog {
        id: renameDialog
        objectName: "hotwordRenameDialog"
        property string entryId: ""
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(420, parent ? parent.width - 40 : 420)
        title: "编辑热词"
        modal: true

        function save() {
            if (panel.service.edit(entryId, renameField.text, renameEnabled.checked)) close()
        }

        onAboutToShow: panel.service.clearMessage()
        onOpened: { renameField.forceActiveFocus(); renameField.selectAll() }
        contentItem: ColumnLayout {
            spacing: 14
            FigmaTextField {
                id: renameField
                objectName: "hotwordRenameField"
                Layout.fillWidth: true
                maximumLength: 40
                Accessible.name: "修改后的热词"
                onAccepted: renameDialog.save()
            }
            RowLayout {
                Layout.fillWidth: true
                Label { Layout.fillWidth: true; text: "启用热词"; color: theme.text; font.pixelSize: 14 }
                PreferenceSwitch { id: renameEnabled; objectName: "hotwordEnabledToggle"; Accessible.name: "启用热词" }
            }
            TableLabel {
                Layout.fillWidth: true
                text: panel.service.message
                visible: text.length > 0
                wrapMode: Text.Wrap
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                FigmaAction { text: "取消"; quiet: true; onClicked: renameDialog.close() }
                FigmaAction {
                    objectName: "hotwordRenameSaveButton"
                    text: "保存"
                    primary: true
                    enabled: renameField.text.trim().length > 0
                    onClicked: renameDialog.save()
                }
            }
        }
    }
}

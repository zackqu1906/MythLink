import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "SettingsNavigation.js" as Navigation

Rectangle {
    id: side
    required property var profile
    required property int page
    required property string category
    required property string speechControlMode
    required property bool keyboardAvailable
    required property bool windowsInputMethodSetup
    property bool expanded: true
    property bool notesExpanded: false
    property bool notesSyncing: false
    property string searchText: ""
    readonly property bool compact: width < 100
    readonly property bool settingsOpen: category.length > 0
    signal navigate(int page)
    signal preferences(string category, string anchor)
    signal helpRequested()
    signal voiceExpansionRequested(bool expanded)
    signal notesExpansionRequested(bool expanded)
    objectName: "mainSidebar"
    color: "#EEF1F8"
    FigmaTheme { id: theme }
    readonly property var routes: [
        {title:"首页", icon:"home", page:0}, {title:"手势控制", icon:"gesture", page:2},
        {title:"语音输入", icon:"mic", page:-1}, {title:"听写与编辑", icon:"mic", page:1, child:true},
        {title:"历史记录", icon:"history", page:4, child:true},
        {title:"语音随记", icon:"book", page:-2, objectName:"mainNav6", asset:"../assets/figma/icon-book.svg"},
        {title:"待办", page:7, child:true, notes:true, objectName:"voiceNotesNavTodo"},
        {title:"备忘", page:8, child:true, notes:true, objectName:"voiceNotesNavMemo"},
        {title:"录音", page:6, child:true, notes:true, objectName:"voiceNotesNavRecordings"},
        {title:"热词库", page:9, objectName:"hotwordNavigationEntry", asset:"../assets/figma/icon-vocabulary.svg"},
        {title:"平面触控", icon:"pointer", page:3}, {title:"自动锁屏", icon:"lock", page:5}
    ]
    readonly property var filteredCategories: Navigation.search(searchText, Qt.platform.os, speechControlMode,
        keyboardAvailable, windowsInputMethodSetup)
    function choose(item) {
        if (!side.searchText.trim() && !item.anchor && !item.subsection && item.key === side.category) return
        side.searchText = ""
        preferences(item.subsection || item.key, item.anchor || "")
    }
    Rectangle { anchors.right: parent.right; height: parent.height; width: 1; color: "#DCE2EC" }
    ColumnLayout {
        anchors.fill: parent
        anchors.leftMargin: side.compact ? 6 : 12; anchors.rightMargin: anchors.leftMargin
        anchors.topMargin: 15; anchors.bottomMargin: 8
        spacing: 4
        Item {
            Layout.fillWidth: true; Layout.preferredHeight: 33; Layout.bottomMargin: side.compact ? 4 : 9
            clip: true
            Image {
                objectName: "mythlinkLogo"
                anchors.left: parent.left; anchors.leftMargin: side.compact ? 8 : 7; anchors.verticalCenter: parent.verticalCenter
                width: 116; height: 26; fillMode: Image.PreserveAspectFit
                source: "../assets/figma/redesign-383-9247-brand.svg"; Accessible.name: "MythLink"
                layer.enabled: false
            }
            Rectangle { visible: side.compact; x: 32; width: 20; height: parent.height; color: side.color }
        }
        Label { visible: side.settingsOpen && !side.compact; text: "设置"; color: theme.text; font.pixelSize: 19; font.weight: Font.DemiBold; Layout.leftMargin: 6 }
        FigmaTextField {
            objectName: "settingsSearch"; visible: side.settingsOpen && !side.compact
            Layout.fillWidth: true; Layout.preferredHeight: 32; Layout.topMargin: 4; Layout.bottomMargin: 6
            hintText: "搜索设置"; Accessible.name: hintText; font.pixelSize: 13
            text: side.searchText; onTextEdited: side.searchText = text
            onAccepted: if (side.searchText.trim() && side.filteredCategories.length) side.choose(side.filteredCategories[0])
            Keys.onEscapePressed: event => { side.searchText = ""; event.accepted = true }
        }
        UiScrollView {
            id: navScroll
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
            Layout.rightMargin: side.settingsOpen ? -Math.min(10, parent.anchors.rightMargin) : 0
            rightPadding: side.settingsOpen ? navBar.implicitWidth : 0
            clip: true; contentWidth: availableWidth; ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ScrollBar.vertical: SettingsScrollBar {
                id: navBar
                objectName: "settingsNavigationBar"
                parent: navScroll
                anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: parent.bottom
            }
            Column {
                width: navScroll.availableWidth; spacing: 4
                Repeater {
                    model: side.settingsOpen ? [] : side.routes
                    FigmaNavItem {
                        required property var modelData
                        visible: !modelData.child || (modelData.notes ? side.notesExpanded : side.expanded) || side.compact
                        objectName: modelData.objectName || (modelData.page === -1 ? "voiceNavigationGroup" : "mainNav" + modelData.page)
                        width: parent.width; compact: side.compact
                        text: modelData.title; symbol: modelData.icon || ""
                        iconAsset: modelData.asset || ""
                        childRoute: !!modelData.child; disclosure: modelData.page < 0
                        expanded: modelData.page === -2 ? side.notesExpanded : side.expanded
                        busy: modelData.page === -2 && side.notesSyncing
                        Accessible.description: busy ? "正在同步戒指录音" : ""
                        checked: side.page === modelData.page || (modelData.page === -2 && !expanded && side.page >= 6 && side.page <= 8)
                            || (modelData.page === -1 && !expanded && (side.page === 1 || side.page === 4))
                        onClicked: {
                            if (modelData.page === -1) side.voiceExpansionRequested(!side.expanded)
                            else if (modelData.page === -2) {
                                const expanded = !side.notesExpanded
                                side.notesExpansionRequested(expanded)
                                if (expanded && (side.page < 6 || side.page > 8)) side.navigate(7)
                            } else side.navigate(modelData.page)
                        }
                    }
                }
                Repeater {
                    model: side.settingsOpen ? side.filteredCategories : []
                    Column {
                        required property int index
                        required property var modelData
                        width: parent.width
                        Label {
                            visible: !side.compact && (!index || side.filteredCategories[index-1].group !== modelData.group)
                            width: parent.width; height: visible ? 28 : 0; leftPadding: 8
                            verticalAlignment: Text.AlignVCenter; text: modelData.group; font.pixelSize: 12; color: theme.muted
                        }
                        FigmaNavItem {
                            neutral: true
                            width: parent.width; objectName: "settingsNav_" + modelData.key; compact: side.compact
                            text: modelData.title; symbol: modelData.icon; checked: !side.searchText.trim() && (side.category === modelData.key || side.category === "export" && modelData.key === "records")
                            onClicked: side.choose(modelData)
                        }
                    }
                }
                Label { visible: side.settingsOpen && side.filteredCategories.length === 0; text: "没有匹配的设置"; color: theme.muted; font.pixelSize: 12 }
            }
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: "#DCE2EC" }
        AbstractButton {
            id: person
            objectName: "sidebarAccountButton"; Layout.fillWidth: true; Layout.preferredHeight: 42
            Accessible.name: "账户与设置"; hoverEnabled: true
            onClicked: menu.visible ? menu.close() : menu.popup(person, 0, -menu.implicitHeight - 4)
            background: Rectangle { radius: 7; color: person.down || menu.visible ? "#DCE2F3" : person.hovered || person.visualFocus ? "#E1E6F2" : "transparent" }
            contentItem: RowLayout {
                spacing: 8
                Item { Layout.preferredWidth: 1 }
                Rectangle {
                    Layout.preferredWidth: 28; Layout.preferredHeight: 28; radius: 14; color: "#DCE4FF"
                    Label { anchors.centerIn: parent; font.pixelSize: 14; font.bold: true; color: theme.primary
                        text: side.profile.signedIn && side.profile.displayName ? Array.from(side.profile.displayName)[0] : "我" }
                }
                ColumnLayout {
                    visible: !side.compact; Layout.fillWidth: true; spacing: 0
                    Label { objectName: "sidebarProfileName"; Layout.fillWidth: true; elide: Text.ElideRight; textFormat: Text.PlainText; text: side.profile.signedIn ? side.profile.displayName || "我的账户" : "未登录"; font.pixelSize: 13; font.weight: Font.DemiBold; color: theme.text }
                    Label { text: "个人账户"; font.pixelSize: 11; color: theme.muted }
                }
            }
            FigmaMenu {
                id: menu
                width: 182
                FigmaMenuItem { objectName: "sidebarAccountProfile"; text: "账户资料"; onTriggered: side.preferences("account", "") }
                FigmaMenuItem { objectName: "runtimeSettingsButton"; text: "设置"; onTriggered: side.preferences("voice", "") }
                FigmaMenuItem { objectName: "helpButton"; text: "帮助与关于"; onTriggered: side.helpRequested() }
            }
        }
    }
}

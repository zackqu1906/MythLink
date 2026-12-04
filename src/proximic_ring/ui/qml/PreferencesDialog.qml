import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

FigmaDialog {
    id: dialog
    property int section: 0
    property var categories: []
    property string selectedCategory: ""
    property bool showBack: false
    property string backObjectName: ""
    property string closeObjectName: "preferencesCloseButton"
    readonly property real sidebarWidth: 224
    signal categoryRequested(string key)
    signal backRequested()
    signal closeRequested()
    onCloseRequested: close()
    onSelectedCategoryChanged: Qt.callLater(revealSelectedCategory)

    function revealCategory(key) {
        const index = categories.findIndex(category => category.key === key)
        const row = index >= 0 ? categoryRows.itemAt(index) : null
        if (!row || !row.visible || sidebar.height <= 0)
            return
        if (row.y < sidebar.contentY)
            sidebar.contentY = row.y
        else if (row.y + row.height > sidebar.contentY + sidebar.height)
            sidebar.contentY = row.y + row.height - sidebar.height
    }

    function revealSelectedCategory() {
        revealCategory(selectedCategory)
    }

    Connections {
        target: dialog
        function onOpened() { dialog.revealSelectedCategory() }
    }

    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(1080, parent.width - 48)
    height: Math.min(720, parent.height - 48)
    modal: true; popupType: Popup.Item
    closePolicy: Popup.CloseOnEscape
    leftPadding: sidebarWidth + 32; rightPadding: 32; topPadding: 88; bottomPadding: 36
    header: null; footer: null
    FigmaTheme { id: theme }
    background: Rectangle {
        radius: 25; color: theme.background; border.color: theme.line
        UiWindowDragArea { anchors.fill: parent }
        Rectangle {
            width: dialog.sidebarWidth; height: parent.height; radius: 25; color: theme.subtle
            Rectangle { anchors.right: parent.right; width: 25; height: parent.height; color: theme.subtle }
            ColumnLayout {
                anchors.fill: parent; anchors.margins: 20; anchors.topMargin: 32; spacing: 14
                Label {
                    text: "偏好设置"
                    Layout.leftMargin: 8; Layout.preferredHeight: 32
                    color: theme.text; font.pixelSize: 20; font.weight: Font.Medium
                    verticalAlignment: Text.AlignVCenter
                }
                Flickable {
                    id: sidebar
                    objectName: "preferencesSidebarScroll"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    contentWidth: width
                    contentHeight: sidebarRows.implicitHeight
                    flickableDirection: Flickable.VerticalFlick
                    boundsBehavior: Flickable.StopAtBounds
                    clip: true
                    onHeightChanged: Qt.callLater(dialog.revealSelectedCategory)
                    ScrollBar.vertical: PreferenceScrollBar { }

                    Column {
                        id: sidebarRows
                        width: sidebar.width - 8
                        spacing: 4
                        Repeater {
                            id: categoryRows
                            model: dialog.categories
                            onItemAdded: Qt.callLater(dialog.revealSelectedCategory)
                            AbstractButton {
                                id: categoryButton
                                required property var modelData
                                objectName: modelData.objectName
                                text: modelData.text
                                visible: modelData.available !== false
                                width: sidebarRows.width; height: 38
                                leftPadding: 10; rightPadding: 10
                                hoverEnabled: enabled
                                activeFocusOnTab: true
                                checked: dialog.selectedCategory === modelData.key
                                Accessible.name: text
                                onClicked: dialog.categoryRequested(modelData.key)
                                onActiveFocusChanged: if (activeFocus) dialog.revealCategory(modelData.key)
                                background: Rectangle {
                                    radius: 8
                                    color: categoryButton.checked || categoryButton.down
                                        ? theme.selection : categoryButton.hovered ? theme.background : "transparent"
                                    border.width: categoryButton.visualFocus ? 2 : 0; border.color: theme.primary
                                }
                                contentItem: RowLayout {
                                    spacing: 10
                                    Loader {
                                        Layout.preferredWidth: 18; Layout.preferredHeight: 18
                                        sourceComponent: categoryButton.modelData.icon === "keyboard" ? keyboardSymbol : navigationSymbol
                                        Component {
                                            id: keyboardSymbol
                                            GestureHudIcon { symbol: "keyboard"; ink: theme.text }
                                        }
                                        Component {
                                            id: navigationSymbol
                                            FigmaIcon { symbol: categoryButton.modelData.icon }
                                        }
                                    }
                                    Label {
                                        Layout.fillWidth: true
                                        text: categoryButton.text
                                        color: theme.text; font.pixelSize: 15; font.weight: Font.Medium
                                        elide: Text.ElideRight
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        RowLayout {
            x: dialog.leftPadding; y: 32
            width: parent.width - x - dialog.rightPadding; height: 36; spacing: 8
            FigmaBackAction {
                visible: dialog.showBack; objectName: dialog.backObjectName
                Layout.preferredWidth: implicitWidth; Layout.preferredHeight: implicitHeight
                onClicked: dialog.backRequested()
            }
            Label { Layout.fillWidth: true; text: dialog.title; color: theme.text; font.pixelSize: 28; font.weight: Font.Bold; elide: Text.ElideRight }
            FigmaAction {
                objectName: dialog.closeObjectName
                Layout.alignment: Qt.AlignTop; Layout.preferredWidth: 20; Layout.preferredHeight: 20
                quiet: true; symbol: "preference-close"; Accessible.name: "关闭"
                onClicked: dialog.closeRequested()
            }
        }
    }
}

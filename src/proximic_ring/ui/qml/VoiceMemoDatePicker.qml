import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Basic as Basic
import QtQuick.Layouts

FigmaAction {
    id: picker
    property string selectedDate: ""
    property string minimumDate: ""
    property string maximumDate: ""
    property string placeholderText: ""
    signal dateSelected(string value)

    implicitWidth: 150
    leftPadding: 12; rightPadding: 12
    text: selectedDate || placeholderText
    onClicked: calendar.visible ? calendar.close() : calendar.open()

    FigmaTheme { id: theme }

    contentItem: RowLayout {
        spacing: 8
        Rectangle {
            Layout.preferredWidth: 14; Layout.preferredHeight: 14
            radius: 2; color: "transparent"; border.color: theme.muted
            Rectangle { x: 1; y: 4; width: parent.width - 2; height: 1; color: theme.muted }
            Rectangle { x: 3; y: -1; width: 1; height: 4; color: theme.muted }
            Rectangle { x: 10; y: -1; width: 1; height: 4; color: theme.muted }
        }
        Label {
            Layout.fillWidth: true
            color: picker.contentColor; font: picker.font; text: picker.text
            elide: Text.ElideRight
        }
    }

    Basic.Popup {
        id: calendar
        objectName: picker.objectName + "Calendar"
        parent: picker
        popupType: Popup.Item
        width: 300; height: body.implicitHeight + padding * 2
        x: picker.width - width; y: picker.height + 4
        padding: 12; margins: 8
        focus: true
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
        background: Rectangle { color: theme.background; radius: 8; border.color: theme.line }

        property string today: ""

        function moveMonth(offset) {
            const month = grid.month + offset
            grid.year += Math.floor(month / 12)
            grid.month = (month + 12) % 12
        }

        function choose(day) {
            close()
            picker.dateSelected(day)
        }

        onAboutToShow: {
            today = Qt.formatDate(new Date(), "yyyy-MM-dd")
            let date = picker.selectedDate || today
            if (picker.minimumDate && date < picker.minimumDate) date = picker.minimumDate
            if (picker.maximumDate && date > picker.maximumDate) date = picker.maximumDate
            grid.year = Number(date.slice(0, 4))
            grid.month = Number(date.slice(5, 7)) - 1
        }

        contentItem: ColumnLayout {
            id: body
            readonly property real cellWidth: (calendar.availableWidth - 12) / 7
            spacing: 6

            RowLayout {
                Layout.fillWidth: true
                FigmaAction {
                    objectName: picker.objectName + "PreviousMonth"
                    symbol: "chevron-left"; quiet: true
                    implicitWidth: 32; implicitHeight: 32
                    autoRepeat: true
                    Accessible.name: "上个月"
                    onClicked: calendar.moveMonth(-1)
                }
                Label {
                    Layout.fillWidth: true
                    text: grid.year + "年" + (grid.month + 1) + "月"
                    horizontalAlignment: Text.AlignHCenter
                    color: theme.text; font.family: theme.family; font.pixelSize: 15; font.weight: Font.Medium
                }
                FigmaAction {
                    objectName: picker.objectName + "NextMonth"
                    symbol: "chevron-right"; quiet: true
                    implicitWidth: 32; implicitHeight: 32
                    autoRepeat: true
                    Accessible.name: "下个月"
                    onClicked: calendar.moveMonth(1)
                }
            }

            Basic.DayOfWeekRow {
                Layout.fillWidth: true
                locale: grid.locale
                spacing: 2; topPadding: 0; bottomPadding: 0
                delegate: Label {
                    required property string shortName
                    width: body.cellWidth; height: 24
                    text: shortName
                    horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                    color: theme.muted; font.family: theme.family; font.pixelSize: 12
                }
            }

            Basic.MonthGrid {
                id: grid
                Layout.fillWidth: true
                locale: Qt.locale("zh_CN")
                spacing: 2
                delegate: FigmaAction {
                    required property var model
                    readonly property string day: String(model.year).padStart(4, "0") + "-"
                        + String(model.month + 1).padStart(2, "0") + "-" + String(model.day).padStart(2, "0")
                    objectName: picker.objectName + "Day" + day
                    width: body.cellWidth; height: 32
                    leftPadding: 0; rightPadding: 0
                    text: model.day
                    quiet: day !== calendar.today
                    primary: day === picker.selectedDate
                    contentColor: primary ? "white" : model.month === grid.month ? theme.text : theme.muted
                    enabled: (!picker.minimumDate || day >= picker.minimumDate)
                        && (!picker.maximumDate || day <= picker.maximumDate)
                    Accessible.name: day
                    Accessible.selected: primary
                    onClicked: calendar.choose(day)
                }
            }

            FigmaAction {
                objectName: picker.objectName + "Clear"
                Layout.alignment: Qt.AlignRight
                implicitHeight: 32
                quiet: true
                text: "清除"
                enabled: !!picker.selectedDate
                onClicked: calendar.choose("")
            }
        }
    }
}

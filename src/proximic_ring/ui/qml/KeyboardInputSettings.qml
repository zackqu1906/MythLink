import QtQuick
import QtQuick.Controls.Basic as Basic
import QtQuick.Layouts

ColumnLayout {
    id: pane
    objectName: "keyboardInputSettings"
    required property var settings
    property bool showHeading: true
    signal vocabularyRequested()
    spacing: 16
    FigmaTheme { id: theme }

    component KeyboardOption: FigmaFormRow {
        id: row
        required property string setting
        required property var options
        property string controlName
        preferenceStyle: true
        FigmaSelect {
            objectName: row.controlName
            Layout.fillWidth: true
            Accessible.name: row.title
            model: row.options
            textRole: "label"
            valueRole: "value"
            currentIndex: row.options.findIndex(option => option.value === pane.settings.values[row.setting])
            onActivated: index => pane.settings.setValue(row.setting, row.options[index].value)
        }
    }

    component KeyboardShortcutCheck: Basic.CheckBox {
        id: control
        required property string setting
        Layout.preferredWidth: 152
        implicitHeight: 36
        padding: 0
        spacing: 8
        hoverEnabled: true
        font.family: theme.family
        font.pixelSize: 14
        palette.windowText: theme.text
        checked: pane.settings.values[setting] === true
        onToggled: pane.settings.setValue(setting, checked)
        indicator: Rectangle {
            x: control.mirrored ? control.width - width : 0
            y: (control.height - height) / 2
            implicitWidth: 18
            implicitHeight: 18
            radius: 4
            color: control.checked ? (control.hovered ? theme.primaryHover : theme.primary)
                : (control.hovered ? theme.subtle : theme.background)
            border.color: control.checked || control.visualFocus ? theme.primary : theme.placeholder
            border.width: control.visualFocus ? 2 : 1
            Text {
                anchors.centerIn: parent
                visible: control.checked
                text: "✓"
                color: theme.background
                font.pixelSize: 14
            }
        }
    }

    FigmaFormGroup {
        flat: true
        Layout.fillWidth: true
        title: pane.showHeading ? "键盘输入" : ""
        KeyboardOption {
            controlName: "keyboardSchemeSelect"
            title: "中文方案"
            setting: "scheme"
            options: [
                { label: "拼音", value: "pinyin" },
                { label: "五笔 86", value: "wubi" },
                { label: "小鹤双拼", value: "doublePinyin" }
            ]
        }
        FigmaFormRow {
            visible: pane.settings.values.scheme === "wubi"
            preferenceStyle: true
            title: "显示五笔编码"
            PreferenceSwitch {
                objectName: "wubiShowCodesSwitch"
                Layout.alignment: Qt.AlignRight
                Accessible.name: "显示五笔编码"
                checked: pane.settings.values.wubiShowCodes
                onClicked: pane.settings.setValue("wubiShowCodes", checked)
            }
        }
        KeyboardOption {
            controlName: "keyboardCandidateLayoutSelect"
            title: "候选排列"
            setting: "layout"
            options: [{ label: "竖排", value: "vertical" }, { label: "横排", value: "horizontal" }]
        }
        KeyboardOption {
            controlName: "keyboardCandidateFontSizeSelect"
            title: "候选字号"
            setting: "fontSize"
            options: [{ label: "13 pt", value: 13 }, { label: "15 pt", value: 15 }, { label: "18 pt", value: 18 }]
        }
        KeyboardOption {
            controlName: "keyboardPunctuationSelect"
            title: "标点样式"
            setting: "asciiPunctuation"
            options: [{ label: "中文", value: false }, { label: "英文", value: true }]
        }
    }

    FigmaFormGroup {
        flat: true
        Layout.fillWidth: true
        title: "快捷键"
        FigmaFormRow {
            preferenceStyle: true
            controlWidth: 318
            title: "候选翻页"
            RowLayout {
                Layout.alignment: Qt.AlignRight
                spacing: 14
                KeyboardShortcutCheck {
                    objectName: "keyboardPageMinusPlusCheck"
                    text: "- / +"
                    setting: "pageMinusPlus"
                }
                KeyboardShortcutCheck {
                    objectName: "keyboardPageBracketsCheck"
                    text: "[ / ]"
                    setting: "pageBrackets"
                }
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            controlWidth: 318
            title: "选择候选"
            RowLayout {
                Layout.alignment: Qt.AlignRight
                spacing: 14
                KeyboardShortcutCheck {
                    objectName: "keyboardSecondThirdCheck"
                    text: "第 2、3 候选 ；‘"
                    setting: "selectSecondThird"
                }
                KeyboardShortcutCheck {
                    objectName: "keyboardFourthFifthCheck"
                    text: "第 4、5 候选 ，。"
                    setting: "selectFourthFifth"
                }
            }
        }
        KeyboardOption {
            controlName: "keyboardEnglishShortcutSelect"
            title: "中英文切换"
            setting: "englishShortcut"
            options: [
                { label: "Control + Shift + 空格", value: "controlShiftSpace" },
                { label: "轻按 Shift", value: "shift" },
                { label: "关闭快捷键", value: "disabled" }
            ]
        }
    }

    FigmaFormGroup {
        flat: true
        Layout.fillWidth: true
        title: "词库"
        FigmaFormRow {
            preferenceStyle: true
            title: "自定义词库"
            FigmaAction {
                objectName: "keyboardVocabularyButton"
                Layout.alignment: Qt.AlignRight
                text: "管理热词"
                navigation: true
                onClicked: pane.vocabularyRequested()
            }
        }
    }
    UiNotice {
        Layout.fillWidth: true
        visible: text.length > 0
        text: pane.settings.error
        warning: true
    }
    onVisibleChanged: if (visible) settings.refresh()
}

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

VoiceHistorySelect {
    id: control
    FigmaTheme { id: theme }
    FontMetrics { id: metrics; font: control.font }

    readonly property real optionWidth: {
        let widest = 0
        for (const app of model || [])
            widest = Math.max(widest, metrics.advanceWidth(app.label))
        // Include the icon, row and popup padding, and the vertical scroll bar.
        return Math.min(420, Math.ceil(widest) + 68)
    }
    popup.margins: 8
    popup.width: Math.min(Math.max(control.width, control.optionWidth), Math.max(0, control.Window.width - 16))

    component AppLabel: RowLayout {
        id: appLabel
        required property var option
        property bool wrapName: false
        readonly property alias nameTruncated: appName.truncated
        spacing: 8
        ApplicationIcon {
            visible: Boolean(appLabel.option && appLabel.option.value !== "all")
            Layout.minimumWidth: 22; Layout.preferredWidth: 22
            Layout.preferredHeight: 22
            bundle: appLabel.option?.bundle || ""
            applicationPath: appLabel.option?.path || ""
            label: appLabel.option?.label || ""
        }
        Text {
            id: appName
            Layout.fillWidth: true; Layout.minimumWidth: 0
            text: appLabel.option?.label || ""
            color: theme.text; font: control.font; textFormat: Text.PlainText
            verticalAlignment: Text.AlignVCenter
            wrapMode: appLabel.wrapName ? Text.Wrap : Text.NoWrap
            elide: appLabel.wrapName ? Text.ElideNone : Text.ElideRight
        }
    }

    contentItem: AppLabel { id: selectedApp; option: control.model?.[control.currentIndex] }
    ToolTip.visible: hovered && !popup.visible && selectedApp.nameTruncated
    ToolTip.text: currentText
    ToolTip.delay: 500
    delegate: ItemDelegate {
        id: choice
        required property int index
        readonly property var option: control.model[index]
        width: ListView.view.width
        height: Math.max(40, implicitContentHeight + topPadding + bottomPadding)
        leftPadding: 8; rightPadding: 8; topPadding: 6; bottomPadding: 6
        text: choice.option?.label || ""
        highlighted: control.highlightedIndex === index
        contentItem: AppLabel { option: choice.option; wrapName: true }
        background: Rectangle {
            radius: 6
            color: choice.highlighted ? theme.selection : choice.hovered ? theme.subtle : theme.background
        }
    }
}

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

FigmaDialog {
    id: dialog
    required property var selection
    objectName: "exportApplicationDialog"
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(selection.kind === "diagnostic" ? 640 : 1040, parent.width - 48)
    height: Math.min(selection.kind === "diagnostic" ? 520 : 820, parent.height - 48)
    modal: true
    focus: true
    z: 40
    popupType: Popup.Item
    closePolicy: Popup.CloseOnEscape
    title: selection.title
    readonly property bool compact: height < 600
    topPadding: compact ? 12 : 24
    bottomPadding: compact ? 16 : 24
    onAboutToHide: selection.cancel()
    FigmaTheme { id: theme }
    Connections {
        target: dialog.selection
        function onChanged() {
            if (dialog.selection.active && dialog.selection.kind === "diagnostic") dialog.open()
            else if (!dialog.selection.active && dialog.visible) dialog.close()
        }
    }
    contentItem: Loader {
        active: dialog.visible && dialog.selection.kind === "diagnostic"
        sourceComponent: ExportForm { selection: dialog.selection }
    }
}

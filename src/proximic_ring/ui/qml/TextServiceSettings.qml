import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: pane
    required property var controller
    FigmaTheme { id: theme }

    FigmaFormGroup {
        flat: true
        objectName: "localTextModelGroup"
        title: "本地模型"
        FigmaFormRow {
            preferenceStyle: true
            title: pane.controller.localModelInstalled ? "模型已就绪" : "准备本地模型"
            description: pane.controller.localModelInstallStatus
            FigmaAction {
                objectName: "installLocalModelButton"
                Layout.alignment: Qt.AlignRight
                text: pane.controller.localModelInstalled ? "已安装"
                    : pane.controller.localModelInstalling ? "下载中…" : "下载本地模型"
                primary: !pane.controller.localModelInstalled
                enabled: !pane.controller.localModelInstalled && !pane.controller.localModelInstalling
                onClicked: pane.controller.installLocalModel()
            }
        }
        Label {
            Layout.fillWidth: true
            text: "安装后会在需要处理文本时加载。下载期间可以继续使用应用其他功能。"
            color: theme.muted; font.pixelSize: theme.captionSize; wrapMode: Text.Wrap
        }
    }

}

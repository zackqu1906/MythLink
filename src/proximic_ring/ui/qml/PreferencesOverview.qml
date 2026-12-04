import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: pane
    required property var controller
    required property string section
    signal logRequested()
    signal voiceHistoryRequested()

    ColumnLayout {
        objectName: "recordsAndExportsSection"
        Layout.fillWidth: true
        visible: pane.section === "records"
        spacing: 16
        RecordExportRow {
            Layout.fillWidth: true
            title: "语音记录"; description: "按应用导出完整语音记录、上下文及已有录音和截图。"
            exporter: pane.controller.voiceHistoryExport
            rowName: "voiceHistoryExportRow"; viewName: "viewVoiceHistoryButton"
            exportName: "exportVoiceHistoryButton"; statusName: "voiceHistoryExportStatus"
            folderName: "openVoiceHistoryExportFolderButton"
            onViewRequested: pane.voiceHistoryRequested()
            onExportRequested: pane.controller.voiceHistoryExport.export()
        }
        RecordExportRow {
            Layout.fillWidth: true
            title: "手势记录"; description: "查看手势的应用、场景、动作与标注，按应用导出。"
            exporter: pane.controller.gestureHistory
            rowName: "gestureHistoryRow"; viewName: "viewGestureHistoryButton"
            exportName: "exportGestureHistoryButton"; statusName: "gestureHistoryExportStatus"
            folderName: "openGestureHistoryExportFolderButton"
            onViewRequested: pane.controller.gestureHistory.show()
            onExportRequested: pane.controller.gestureHistory.export()
        }
        RecordExportRow {
            Layout.fillWidth: true
            title: "诊断日志"; description: "按时间导出完整运行日志、错误堆栈与设备状态。"
            exporter: pane.controller.diagnosticExport
            rowName: "diagnosticLogExportRow"; viewName: "runtimeLogButton"
            exportName: "settingsExportDiagnosticLogButton"; statusName: "diagnosticLogExportStatus"
            folderName: "openDiagnosticExportFolderButton"
            onViewRequested: pane.logRequested()
            onExportRequested: pane.controller.exportDiagnosticLog("today")
        }
    }
    SettingsPermissions {
        Layout.fillWidth: true
        visible: pane.section === "permissions"
            && (Qt.platform.os === "osx" || pane.controller.inlineInput.windowsInputMethodSetup)
        controller: pane.controller
        title: ""
    }
}

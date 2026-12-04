import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: panel
    required property var controller
    property string namePrefix: "proximityLive"
    property bool showDetails: true
    property bool showChart: false
    readonly property var calibrationBaseline: controller.savedCalibration.baseline
    readonly property var nearThreshold: typeof controller.learnedThresholds.unlock === "number"
        ? controller.learnedThresholds.unlock : typeof calibrationBaseline === "number" ? calibrationBaseline - 6 : undefined
    // Older monitors use these fixed thresholds and omit them from telemetry.
    readonly property var walkThresholds: controller.learnedThresholds.walk_thresholds ?? ({
        score: 0.83, lock_drop_db: 2, wake_step_db: 1, wake_median_rise_db: 1.5, wake_separation_db: 1
    })
    spacing: 10
    FigmaTheme { id: theme }

    function dbm(value) {
        return typeof value === "number" && isFinite(value) ? value.toFixed(1) + " dBm" : "—"
    }

    Label {
        visible: panel.showChart
        text: "实时距离信号"; color: theme.text; font.pixelSize: 16; font.weight: Font.Medium
    }
    GridLayout {
        visible: panel.showDetails
        Layout.fillWidth: true
        columns: panel.width >= 600 ? 4 : 2
        columnSpacing: 16; rowSpacing: 12
        Repeater {
            model: [
                { key: "Raw", title: "当前 RSSI · 原始", value: panel.controller.rawRssi === "—" ? "—" : panel.controller.rawRssi + " dBm" },
                { key: "WalkScore", title: "走路分数 · 5 秒", value: panel.controller.signalTimeline.scoreLabel },
                { key: "Baseline", title: "校准基线 · 桌前", value: panel.dbm(panel.calibrationBaseline) },
                { key: "Threshold", title: "靠近门槛 · 基线 − 6", value: panel.dbm(panel.nearThreshold) }
            ]
            ColumnLayout {
                required property var modelData
                Layout.fillWidth: true; Layout.preferredWidth: 1; spacing: 4
                Label { Layout.fillWidth: true; text: modelData.title; color: theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap }
                Label {
                    objectName: panel.namePrefix + modelData.key
                    Layout.fillWidth: true
                    text: modelData.value; color: theme.text; font.pixelSize: 20; font.weight: Font.Medium
                    Accessible.name: modelData.title + "：" + modelData.value
                }
            }
        }
    }
    ProximitySignalChart {
        objectName: panel.namePrefix + "Chart"
        Layout.fillWidth: true
        visible: panel.showChart
        controller: panel.controller
        calibrationBaseline: panel.calibrationBaseline
        nearThreshold: panel.nearThreshold
        walkThresholds: panel.walkThresholds
    }
    Label {
        visible: panel.showDetails
        objectName: panel.namePrefix + "Decision"
        Layout.fillWidth: true; Layout.preferredWidth: 1
        text: "走路分数 ≥ " + panel.walkThresholds.score + " 时标黄。锁屏取该 5 秒窗口内最后 4 个 RSSI 读数。后两个的中位数比前两个低至少 " + panel.walkThresholds.lock_drop_db + " dB，且后两个的最强值比前两个的最弱值低至少 " + panel.walkThresholds.lock_drop_db + " dB 时锁屏。亮屏检查窗口最后 4 秒的 RSSI，信号回升并达到靠近门槛时亮屏。"
        color: theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
    }
    Label {
        visible: panel.showDetails
        objectName: panel.namePrefix + "Learning"
        Layout.fillWidth: true; Layout.preferredWidth: 1
        text: panel.controller.baselineLearningStatus
        color: theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
    }
}

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: chart
    required property var controller
    required property var calibrationBaseline
    required property var nearThreshold
    required property var walkThresholds
    readonly property real walkingThreshold: walkThresholds.score
    readonly property var timeline: controller.signalTimeline
    property var points: []
    property bool following: true
    property real liveTime: timeline.clockNow()
    property real viewNow: timeline.clockNow()
    property real lower: -90
    property real upper: -40
    readonly property real windowMs: spanSelect.currentIndex === 0 ? 15000 : spanSelect.currentIndex === 1 ? 30000 : 60000
    readonly property bool animating: motion.running
    readonly property string rawColor: "#268367"
    readonly property string baselineColor: "#299173"
    readonly property string thresholdColor: "#D99723"
    readonly property string scoreColor: "#7553A4"
    readonly property var series: [
        {key:"score", label:"走路分数", color:scoreColor},
        {key:"raw", label:"原始 RSSI", color:rawColor},
        {key:"baseline", label:"校准基线", color:baselineColor},
        {key:"threshold", label:"靠近门槛", color:thresholdColor}
    ]
    // Rebuild only when telemetry changes; pointer motion searches this cache.
    readonly property var samples: points.filter(function(point) { return point.sample })
    readonly property var predictions: points.filter(function(point) { return point.prediction })
    readonly property var inspected: inspection.hovered ? nearestSample(inspection.point.position.x) : null
    readonly property bool liveReadout: following && !inspection.hovered
    readonly property var readings: {
        if (inspection.hovered && !inspected) return {}
        const snapshot = readingsAt(inspected ? inspected.time : viewNow)
        if (liveReadout) {
            snapshot.raw = controller.rawRssi === "—" ? undefined : Number(controller.rawRssi)
            snapshot.baseline = calibrationBaseline
            snapshot.threshold = nearThreshold
            if (!controller.enabled || controller.calibrating) snapshot.score = undefined
        }
        return snapshot
    }
    objectName: "proximitySignalChart"
    spacing: 8
    FigmaTheme { id: theme }

    function stateColor(state) {
        if (state === "locking") return "#D95536"
        if (state === "locked") return "#BC354C"
        if (state === "calibrating") return "#8663BC"
        if (state === "normal") return "#315BDC"
        return "#8A96A8"
    }
    function refresh() {
        liveTime = timeline.clockNow()
        if (following) viewNow = liveTime
        points = timeline.window(viewNow - windowMs, viewNow)
        var low = Infinity, high = -Infinity
        for (var i = 0; i < points.length; ++i) {
            var point = points[i]
            if (point.time < viewNow - windowMs) continue
            var values = [point.raw, point.baseline, point.threshold]
            for (var j = 0; j < values.length; ++j) {
                if (typeof values[j] !== "number") continue
                low = Math.min(low, values[j]); high = Math.max(high, values[j])
            }
        }
        if (isFinite(low)) {
            upper = Math.ceil((high + 4) / 10) * 10
            lower = Math.min(Math.floor((low - 4) / 10) * 10, upper - 30)
        }
        plot.requestPaint()
    }
    function nearestSample(position) {
        if (inspectionArea.width <= 0) return null
        var start = viewNow - windowMs
        var target = start + Math.max(0, Math.min(1, position / inspectionArea.width)) * windowMs
        const rssi = nearestIn(samples, start, target, 1500)
        if (rssi) return rssi
        const prediction = nearestIn(predictions, start, target, 450)
        return prediction && typeof prediction.score === "number" ? prediction : null
    }
    function nearestIn(rows, start, target, tolerance) {
        // Same time-based binary lookup as the IMU dashboard cursor.
        var lo = 0, hi = rows.length
        while (lo < hi) {
            var mid = (lo + hi) >> 1
            if (rows[mid].time < target) lo = mid + 1
            else hi = mid
        }
        var before = lo > 0 ? rows[lo - 1] : null
        var after = lo < rows.length ? rows[lo] : null
        if (before && before.time < start) before = null
        var closest = !before ? after : !after ? before
            : target - before.time <= after.time - target ? before : after
        // Do not snap across a missing-data interval or into expired history.
        return closest && closest.time >= start && closest.time <= viewNow
            && Math.abs(closest.time - target) <= tolerance ? closest : null
    }
    // RSSI and gait arrive independently. A readout uses only measurements
    // already available at that instant, within their respective lifetimes.
    function readingsAt(time) {
        const result = {}
        let haveContext = false, haveScore = false
        for (let i = points.length - 1; i >= 0; --i) {
            const p = points[i], age = time - p.time
            if (age < 0) continue
            if (!haveContext) {
                result.baseline = p.baseline
                result.threshold = p.threshold
                haveContext = true
            }
            if (age > 3000) break
            if (p.sample && result.raw === undefined) result.raw = p.raw
            if (p.prediction && !haveScore) {
                if (age <= 1500) result.score = p.score
                haveScore = true
            }
            if ((haveScore && result.raw !== undefined) || isSignalGap(p)) break
        }
        return result
    }
    function isSignalGap(p) {
        return p.state === "paused" || p.state === "stale" || p.state === "disconnected"
    }
    function reading(key) {
        const value = readings[key]
        return typeof value === "number" ? value.toFixed(key === "score" ? 2 : 1) : "—"
    }
    function describe(point) {
        return ({normal:"未达到远离条件", calibrating:"手动校准中",
                 locking:"正在锁屏", disconnected:"已断连", stale:"等待新读数", paused:"监测已暂停", unknown:"等待判定"})[point.state] || ""
    }

    RowLayout {
        Layout.fillWidth: true; spacing: 8
        Rectangle {
            Layout.preferredWidth: stateText.implicitWidth + 18
            implicitHeight: 24; radius: 6
            color: Qt.rgba(stateDot.r, stateDot.g, stateDot.b, 0.10)
            readonly property color stateDot: chart.stateColor(chart.timeline.state)
            Label {
                id: stateText
                objectName: "proximityChartState"
                anchors.centerIn: parent
                text: chart.controller.enabled && chart.controller.status.indexOf("IMU") >= 0 ? chart.controller.status : chart.timeline.stateLabel; color: parent.stateDot; font.pixelSize: 12
            }
        }
        Item { Layout.fillWidth: true }
        FigmaSelect {
            id: spanSelect
            objectName: "proximityChartTimeRange"
            Accessible.name: "图表时间范围"
            Layout.preferredWidth: 96
            model: ["15 秒", "30 秒", "60 秒"]
            currentIndex: 2
            onActivated: chart.refresh()
        }
        FigmaAction {
            objectName: "proximityChartPause"
            text: chart.following ? "暂停图表" : "回到实时"
            onClicked: { chart.following = !chart.following; chart.refresh() }
        }
    }
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: readout.height + (chart.width < 680 ? 136 : 180) + 10
        color: "#F7F9FD"; radius: 8
        ColumnLayout {
            id: readout
            objectName: "proximityChartReadout"
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
            spacing: 4
            RowLayout {
                Layout.fillWidth: true
                Label {
                    objectName: "proximityChartInspectionTime"
                    text: chart.inspected ? (Math.max(0, chart.liveTime - chart.inspected.time) / 1000).toFixed(1) + " 秒前"
                        : inspection.hovered ? "此处无有效采样" : chart.following ? "实时读数" : "历史读数"
                    color: theme.muted; font.pixelSize: 11
                }
                Label {
                    objectName: "proximityChartInspectionState"
                    Layout.fillWidth: true; horizontalAlignment: Text.AlignRight; elide: Text.ElideRight
                    text: chart.inspected ? chart.describe(chart.inspected) : ""
                    color: chart.inspected ? chart.stateColor(chart.inspected.state) : theme.muted
                    font.pixelSize: 11
                }
            }
            GridLayout {
                Layout.fillWidth: true; columns: chart.width < 460 ? 2 : 4
                columnSpacing: 8; rowSpacing: 4
                Repeater {
                    model: chart.series
                    ColumnLayout {
                        required property var modelData
                        Layout.fillWidth: true; Layout.preferredWidth: 1; spacing: 0
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 4
                            Rectangle { implicitWidth: 10; implicitHeight: 2; color: modelData.color }
                            Label {
                                Layout.fillWidth: true; wrapMode: Text.Wrap
                                text: modelData.key === "score" ? "走路分数 · 门槛 " + chart.walkingThreshold : modelData.label + " · dBm"
                                font.pixelSize: 11; color: theme.muted
                            }
                        }
                        Label {
                            objectName: "proximityChartInspection_" + modelData.key
                            text: chart.reading(modelData.key)
                            font.pixelSize: 16; font.weight: Font.Medium
                            color: modelData.key === "score" ? chart.scoreColor : theme.text
                            Accessible.name: modelData.label + " " + text
                        }
                    }
                }
            }
        }
        Canvas {
            id: plot
            objectName: "proximitySignalCanvas"
            anchors { left: parent.left; right: parent.right; top: readout.bottom; bottom: parent.bottom }
            antialiasing: true
            onWidthChanged: requestPaint()
            onHeightChanged: requestPaint()
            onPaint: {
                var ctx = getContext("2d")
                ctx.reset()
                var left = 38, right = width - 38, top = 12, bottom = height - 25
                var start = chart.viewNow - chart.windowMs
                function x(t) { return left + (t - start) / chart.windowMs * (right - left) }
                function y(v) { return bottom - (v - chart.lower) / (chart.upper - chart.lower) * (bottom - top) }
                ctx.font = "10px sans-serif"
                ctx.lineWidth = 1
                for (var row = 0; row <= 4; ++row) {
                    var value = chart.lower + (chart.upper - chart.lower) * row / 4
                    var yy = y(value)
                    ctx.strokeStyle = "#E4E9F1"; ctx.beginPath(); ctx.moveTo(left, yy); ctx.lineTo(right, yy); ctx.stroke()
                    ctx.fillStyle = "#8792A2"; ctx.textAlign = "right"; ctx.fillText(value.toFixed(0), left - 7, yy + 3)
                }
                for (var column = 0; column <= 4; ++column) {
                    ctx.textAlign = column === 0 ? "left" : column === 4 ? "right" : "center"
                    ctx.fillText(chart.following && column === 4 ? "现在" : "−" + Math.round((chart.liveTime - start - chart.windowMs * column / 4) / 1000) + "s", left + (right - left) * column / 4, height - 7)
                }
                function scoreY(v) { return bottom - v * (bottom - top) }
                ctx.fillStyle = chart.scoreColor; ctx.textAlign = "left"
                for (const v of [0, chart.walkingThreshold, 1])
                    ctx.fillText(v.toFixed(2), right + 5, scoreY(v) + 3)
                var rows = chart.points
                ctx.save(); ctx.beginPath(); ctx.rect(left, top, right - left, bottom - top); ctx.clip()
                // A positive score colors its decision interval, never the preceding 5 s input.
                var previousPrediction = null
                function band(p, end) {
                    if (!p.walking) return
                    ctx.fillStyle = p.away ? "#F5A64D" : "#F4D75E"
                    ctx.globalAlpha = 0.45
                    ctx.fillRect(x(p.time), top, x(Math.min(end, p.time + 450)) - x(p.time), bottom - top)
                    ctx.globalAlpha = 1
                }
                for (var k = 0; k < rows.length; ++k) {
                    var point = rows[k]
                    if (!point.prediction) continue
                    if (previousPrediction) band(previousPrediction, point.time)
                    previousPrediction = point
                }
                if (previousPrediction) band(previousPrediction, chart.viewNow)
                // Draw the RSSI references and the unitless gait cutoff on their own axes.
                function stepLine(key, color, dash) {
                    ctx.strokeStyle = color; ctx.lineWidth = 1.4; ctx.setLineDash(dash)
                    ctx.beginPath()
                    for (var i = 0; i < rows.length; ++i) {
                        var p = rows[i], next = i + 1 < rows.length ? rows[i + 1] : null
                        if (typeof p[key] !== "number") continue
                        ctx.moveTo(x(p.time), y(p[key])); ctx.lineTo(x(next ? next.time : chart.viewNow), y(p[key]))
                        if (next && typeof next[key] === "number") ctx.lineTo(x(next.time), y(next[key]))
                    }
                    ctx.stroke(); ctx.setLineDash([])
                }
                stepLine("baseline", chart.baselineColor, [3, 4])
                stepLine("threshold", chart.thresholdColor, [6, 4])
                ctx.strokeStyle = chart.scoreColor; ctx.setLineDash([2, 4]); ctx.lineWidth = 1
                ctx.beginPath(); ctx.moveTo(left, scoreY(chart.walkingThreshold))
                ctx.lineTo(right, scoreY(chart.walkingThreshold)); ctx.stroke(); ctx.setLineDash([])
                function signalLine(key, color, eventType, maxGap, yPosition) {
                    var previous = null
                    ctx.strokeStyle = color; ctx.fillStyle = color
                    ctx.lineWidth = key === "raw" ? 2.2 : 1.5
                    for (var i = 0; i < rows.length; ++i) {
                        var p = rows[i]
                        if (chart.isSignalGap(p)) previous = null
                        if (!p[eventType]) continue
                        if (typeof p[key] !== "number") { previous = null; continue }
                        if (previous && p.time - previous.time <= maxGap) {
                            ctx.beginPath(); ctx.moveTo(x(previous.time), yPosition(previous[key])); ctx.lineTo(x(p.time), yPosition(p[key])); ctx.stroke()
                        } else {
                            ctx.fillRect(x(p.time) - 1, yPosition(p[key]) - 1, 2, 2)
                        }
                        previous = p
                    }
                    if (previous && chart.viewNow - previous.time <= maxGap) {
                        ctx.fillStyle = color
                        ctx.beginPath(); ctx.arc(x(previous.time), yPosition(previous[key]), 3, 0, 2 * Math.PI); ctx.fill()
                    }
                }
                signalLine("raw", chart.rawColor, "sample", 3000, y)
                signalLine("score", chart.scoreColor, "prediction", 450, scoreY)
                for (var m = 0; m < rows.length; ++m) {
                    var event = rows[m]
                    if (event.marker === "lock" || event.marker === "wake") {
                        var at = x(event.time)
                        if (at >= left && at <= right) {
                            ctx.strokeStyle = (event.marker === "lock" ? "#B13B40" : "#27766A"); ctx.globalAlpha = 0.5
                            ctx.beginPath(); ctx.moveTo(at, top); ctx.lineTo(at, bottom); ctx.stroke(); ctx.globalAlpha = 1
                            ctx.fillStyle = (event.marker === "lock" ? "#B13B40" : "#27766A"); ctx.textAlign = at > right - 65 ? "right" : "left"
                            ctx.fillText(event.marker === "lock" ? "触发锁屏" : "靠近亮屏", at, top + (event.state === "locked" ? 23 : 10))
                        }
                    }
                }
                ctx.restore()
            }
        }
        // Scene-graph markers follow pointer events directly, independently of
        // the scrolling canvas paint. This item never grabs clicks or focus.
        Item {
            id: inspectionArea
            objectName: "proximityChartInspectionArea"
            x: 38; y: plot.y + 12; width: plot.width - 76; height: plot.height - 37
            clip: true
            WheelHandler {
                acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
                onWheel: function(event) {
                    const delta = event.angleDelta.x || event.angleDelta.y
                    if (!delta) return
                    chart.following = false
                    chart.liveTime = chart.timeline.clockNow()
                    const earliest = Math.min(chart.liveTime, chart.timeline.oldest + chart.windowMs)
                    chart.viewNow = Math.min(chart.liveTime, Math.max(earliest, chart.viewNow - delta * chart.windowMs / 1200))
                    chart.refresh()
                    event.accepted = true
                }
            }
            HoverHandler { id: inspection; cursorShape: Qt.CrossCursor }
            Item {
                visible: chart.inspected !== null
                x: chart.inspected ? (chart.inspected.time - chart.viewNow + chart.windowMs) / chart.windowMs * parent.width : 0
                height: parent.height
                Rectangle { width: 1; height: parent.height; color: "#8392AA"; opacity: 0.55 }
                Repeater {
                    model: chart.series
                    Rectangle {
                        required property var modelData
                        readonly property var value: chart.inspected ? chart.readings[modelData.key] : null
                        visible: typeof value === "number"
                        x: -4
                        y: inspectionArea.height * (modelData.key === "score" ? 1 - (value || 0)
                            : (chart.upper - (value || 0)) / (chart.upper - chart.lower)) - 4
                        width: 8; height: 8; radius: 4
                        color: "white"; border.color: modelData.color; border.width: 2
                    }
                }
            }
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Label { text: "历史"; color: theme.muted; font.pixelSize: 12 }
        Slider {
            id: history
            objectName: "proximityChartHistory"
            Accessible.name: "浏览历史折线图"
            Layout.fillWidth: true
            from: Math.min(chart.timeline.oldest + chart.windowMs, chart.liveTime)
            to: Math.max(from + 1, chart.liveTime)
            value: chart.viewNow
            onMoved: {
                chart.following = false
                chart.viewNow = value
                chart.refresh()
            }
        }
        Label { text: "黄色 走路   橙色 走路且远离"; color: theme.muted; font.pixelSize: 12 }
    }
    Label {
        objectName: "proximityChartLockThreshold"
        Layout.fillWidth: true; wrapMode: Text.Wrap
        text: "远离锁屏 · 前后两组 RSSI 的中位数降幅和组间间隔均须 ≥ " + chart.walkThresholds.lock_drop_db + " dB"
        color: theme.muted; font.pixelSize: 12
    }
    Label {
        objectName: "proximityChartWakeThreshold"
        Layout.fillWidth: true; wrapMode: Text.Wrap
        text: "靠近亮屏 · 最近 3 组至少 2 组达到靠近门槛。3 组时每步升幅 > " + chart.walkThresholds.wake_step_db
            + " dB。4 组及以上时中位数升幅 ≥ " + chart.walkThresholds.wake_median_rise_db
            + " dB，组间间隔 ≥ " + chart.walkThresholds.wake_separation_db + " dB。"
        color: theme.muted; font.pixelSize: 12
    }
    Timer {
        id: motion
        interval: 125; repeat: true
        running: chart.visible && chart.following && (chart.controller.enabled || chart.controller.calibrating)
        onTriggered: chart.refresh()
    }
    Connections {
        target: chart.timeline
        function onChanged() { if (chart.visible && chart.following && !motion.running) chart.refresh() }
    }
    onVisibleChanged: if (visible) refresh()
    Component.onCompleted: refresh()
}

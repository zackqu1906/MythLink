import Foundation

/// All times are milliseconds on the host monotonic clock. RSSI times are BLE callback times.
struct WalkSignal {
    struct Reading: Equatable {
        let time: Int
        let dbm: Double
    }
    struct Trend: Equatable {
        var reason = "too_few_rssi_samples"
        var away: Bool { reason == "falling" }
        var riseReason = "too_few_rssi_samples"
        var rising: Bool { riseReason == "rising" }
        var near = false
        var lockReadings: [Reading] = []
        var wakeLevels: [Double] = []
        var wakeTimes: [Double] = []
        var medianDrop: Double?
        var endSeparation: Double?
        var lastStep: Double?

        func report(endingAt end: Int, nearThreshold: Double) -> [String: Any] {
            var fields: [String: Any] = ["reason": reason, "away": away,
                "window_start_ms": end - WalkSignal.lockWindowMs, "window_end_ms": end,
                "rssi_dbm": lockReadings.map(\.dbm), "rssi_sample_ms": lockReadings.map(\.time),
                "wake_window_start_ms": end - WalkSignal.wakeWindowMs,
                "wake_rssi_dbm": wakeLevels, "wake_rssi_group_ms": wakeTimes,
                "rising": rising, "near": near, "near_threshold_dbm": nearThreshold,
                "approach": rising && near, "wake_reason": rising && !near ? "below_near_threshold" : riseReason]
            fields["median_drop_db"] = medianDrop
            fields["end_separation_db"] = endSeparation
            fields["last_step_db"] = lastStep
            return fields
        }
    }
    struct Decision {
        var walking = false
        var away = false
        var approach = false
    }
    private static let lockWindowMs = 5000
    private static let wakeWindowMs = 4000
    static let maxWindowAgeMs = 1500
    private static let lockDropDB = 2.0
    private static let wakeStepDB = 1.0
    private static let wakeMedianRiseDB = 1.5
    private static let wakeSeparationDB = 1.0
    private var readings: [Reading] = []
    private(set) var firstDecision: Int?
    private var previous: Int?
    private var loggedTrend: Trend?
    private var loggedNearThreshold: Double?
    static let walkingThreshold = 0.83
    static let thresholds = ["score": walkingThreshold, "lock_drop_db": lockDropDB,
                             "wake_step_db": wakeStepDB, "wake_median_rise_db": wakeMedianRiseDB,
                             "wake_separation_db": wakeSeparationDB]

    // The last positive sample can precede a gap, a disconnect or a below-threshold score.
    func bandEnd(at time: Int, reason: String) -> [String: Any]? {
        guard let firstDecision, let previous else { return nil }
        return ["phase": "band_end", "decision_ms": time, "band_start_ms": firstDecision,
                "last_positive_ms": previous, "reason": reason]
    }

    mutating func reset() { self = WalkSignal() }
    mutating func invalidateRSSI() { readings.removeAll() }
    mutating func sample(_ dbm: Double, at time: Int) {
        guard dbm.isFinite, (-110..<0).contains(dbm) else { return }
        readings.removeAll { $0.time < time - Self.lockWindowMs - Self.maxWindowAgeMs }
        readings.append(Reading(time: time, dbm: dbm))
    }

    private func median(_ values: [Double]) -> Double {
        let sorted = values.sorted(), middle = sorted.count / 2
        return (sorted[middle] + sorted[(sorted.count - 1) / 2]) / 2
    }
    private func departure(endingAt end: Int) -> Trend {
        let window = (end - Self.lockWindowMs)...end
        let lastFour = readings.filter { window.contains($0.time) }.suffix(4)
        var result = Trend(lockReadings: Array(lastFour))
        guard lastFour.count == 4 else { return result }
        let early = lastFour.prefix(2).map(\.dbm)
        let late = lastFour.suffix(2).map(\.dbm)
        let drop = median(early) - median(late)
        let separation = min(early[0], early[1]) - max(late[0], late[1])
        result.medianDrop = drop
        result.endSeparation = separation
        result.lastStep = late[1] - late[0]
        if drop < Self.lockDropDB { result.reason = "median_drop_too_small" }
        else if separation < Self.lockDropDB { result.reason = "end_separation_too_small" }
        else { result.reason = "falling" }
        return result
    }
    func trend(endingAt end: Int, threshold: Double) -> Trend {
        var result = departure(endingAt: end)
        let start = end - Self.wakeWindowMs
        var groups: [[Reading]] = []
        for point in readings where (start...end).contains(point.time) {
            if let first = groups.last?.first, point.time - first.time < 650 {
                groups[groups.count - 1].append(point)
            } else { groups.append([point]) }
        }
        let levels = groups.map { median($0.map { $0.dbm }) }
        let times = groups.map { median($0.map { Double($0.time) }) }
        result.wakeLevels = levels
        result.wakeTimes = times
        guard groups.count >= 3 else { return result }
        guard times[0] - Double(start) <= 1500, Double(end) - times.last! <= 1500 else {
            result.riseReason = "rssi_window_edge_gap"; return result
        }
        guard zip(times, times.dropFirst()).allSatisfy({ $1 - $0 <= 2200 }) else {
            result.riseReason = "rssi_sample_gap"; return result
        }
        result.near = levels.suffix(3).filter { $0 >= threshold }.count >= 2
        if levels.count == 3 {
            let firstStep = levels[1] - levels[0]
            result.riseReason = firstStep > Self.wakeStepDB && levels[2] - levels[1] > Self.wakeStepDB ? "rising" : "two_rises_required"
            return result
        }
        let half = levels.count / 2
        let delta = median(Array(levels.suffix(half))) - median(Array(levels.prefix(half)))
        let early = levels.prefix(2), late = levels.suffix(2)
        if delta < Self.wakeMedianRiseDB { result.riseReason = "median_rise_too_small" }
        else if late.min()! - early.max()! < Self.wakeSeparationDB { result.riseReason = "end_separation_too_small" }
        else { result.riseReason = "rising" }
        return result
    }
    mutating func decide(at time: Int, end: Int, score: Double, now: Int, near: Double,
                         diagnostic: ([String: Any]) -> Void = { _ in }) -> Decision {
        guard score >= Self.walkingThreshold, score <= 1, end <= time, time <= now + 5, now - end <= Self.maxWindowAgeMs else {
            let belowThreshold = (0..<Self.walkingThreshold).contains(score)
            if let fields = bandEnd(at: time, reason: belowThreshold ? "score_below_threshold" : "invalid_imu_window") {
                diagnostic(fields)
            }
            previous = nil; firstDecision = nil; return Decision()
        }
        if previous == nil || time - previous! > 450 || time <= previous! {
            if let fields = bandEnd(at: time, reason: "score_gap") { diagnostic(fields) }
            firstDecision = time
            loggedTrend = nil
            diagnostic(["phase": "band_start", "band_start_ms": time, "decision_ms": time,
                        "score_threshold": Self.walkingThreshold])
        }
        previous = time
        let signal = trend(endingAt: end, threshold: near)
        // Every positive score is actionable. Only duplicate log entries are suppressed.
        if signal != loggedTrend || near != loggedNearThreshold {
            var fields = signal.report(endingAt: end, nearThreshold: near)
            fields["phase"] = "walk_window"
            fields["decision_ms"] = time
            fields["band_start_ms"] = firstDecision
            diagnostic(fields)
            loggedTrend = signal
            loggedNearThreshold = near
        }
        return Decision(walking: true, away: signal.away, approach: signal.rising && signal.near)
    }
}

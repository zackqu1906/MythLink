import Foundation

var count = 0
func check(_ condition: @autoclosure () -> Bool, _ label: String) {
    count += 1
    if !condition() { fatalError(label) }
}
var c = ActivityCalibration()
c.activity(.keyboardMouse, at: 0, now: 0)
check(c.observe(-60, now: 0, eligible: true) == nil && c.samples == 0, "disabled by default")
for source in ActivityCalibration.Source.allCases {
    c.configure(mask: source.bit, revision: c.revision + 1, now: 0)
    for other in ActivityCalibration.Source.allCases where other != source {
        c.activity(other, at: 0, now: 0)
    }
    check(c.observe(-70, now: 0, eligible: true) == nil && c.samples == 0, "other sources cannot authorize near samples")
    var capture: ActivityCalibration.Capture?
    c.activity(source, at: 1, now: 1)
    for i in 1...5 {
        let now = 1 + Double(i - 1) * 0.5
        capture = c.observe(i == 1 ? -66 : -70, now: now, eligible: true)
        if i < 5 { check(capture == nil, "five distinct readings still required") }
    }
    check(capture?.baseline == -70 && capture?.sources == [source.rawValue], "each enabled source can recalibrate independently")
    let thresholds = ProximityCalibration(baseline: capture?.baseline).nearThreshold
    check(thresholds == -76, "both thresholds move together")
    check(c.samples == 0, "completed samples cannot be reused")
    c.configure(mask: source.bit, revision: c.revision, now: 3)
    check(c.activeSources(now: 3.5) == [source], "baseline save acknowledgement preserves fresh sampling evidence")
}
c.configure(mask: 7, revision: c.revision + 1, now: 0)
c.activity(.gestures, at: 0, now: 0)
_ = c.observe(-60, now: 0, eligible: true)
_ = c.observe(-90, now: 0, eligible: true)
_ = c.observe(-90, now: -1, eligible: true)
check(c.samples <= 1, "duplicate or backwards timestamps never count")
c.reset(now: 0)
c.activity(.voice, at: 0, now: 0)
_ = c.observe(-60, now: 1, eligible: true)
_ = c.observe(-70, now: 2.9, eligible: true)
_ = c.observe(-70, now: 3, eligible: true)
_ = c.observe(-70, now: 10, eligible: true)
_ = c.observe(-70, now: 14.9, eligible: true)
check(c.samples == 2, "an operation authorizes RSSI readings for three seconds")
check(c.activeSources(now: 3).isEmpty, "sampling stops at the evidence deadline")
var expired = c
expired.expire(now: 135)
check(expired.samples == 0, "samples expire after two minutes")
c.activity(.voice, at: 62, now: 62)
_ = c.observe(-70, now: 62, eligible: true)
_ = c.observe(-70, now: 63, eligible: false)
check(c.samples == 0 && c.activeSources(now: 63).isEmpty, "lock/disconnect/sleep clears readings and evidence")
_ = c.observe(-70, now: 63.1, eligible: true)
check(c.samples == 0, "resuming needs new evidence")
c.activity(.gestures, at: 62, now: 63.2)
check(c.activeSources(now: 63.2).isEmpty, "pre-reset evidence is stale")
c.activity(.gestures, at: 64, now: 63.2)
check(c.activeSources(now: 63.2).isEmpty, "future evidence is rejected")
c.configure(mask: 2, revision: c.revision + 1, now: 70)
c.activity(.gestures, at: 70, now: 70)
_ = c.observe(-70, now: 70, eligible: true)
c.configure(mask: 4, revision: c.revision + 1, now: 71)
check(c.samples == 0 && c.activeSources(now: 71).isEmpty, "changing switches discards partial capture")
for invalid in [Double.nan, .infinity, 127, -101] {
    c.activity(.voice, at: 72, now: 72)
    check(c.observe(invalid, now: 72, eligible: true) == nil && c.samples == 0, "invalid RSSI excluded")
}
c.configure(mask: 7, revision: c.revision + 1, now: 100)
var mixed: ActivityCalibration.Capture?
for i in 0...4 {
    let now = 100 + Double(i)
    c.activity(i % 2 == 0 ? .voice : .gestures, at: now, now: now)
    mixed = c.observe(-65, now: now, eligible: true)
}
check(mixed?.sources == ["gestures", "voice"], "enabled evidence can be combined")

c.reset(now: 0)
c.activity(.voice, at: 0, now: 4)
check(c.activeSources(now: 4).isEmpty, "delayed evidence cannot authorize calibration")
c.reset(now: 0); c.activity(.voice, at: 0, now: 0)
_ = c.observe(-62, now: 0, eligible: true)
_ = c.observe(-64, now: 0.5, eligible: true)
_ = c.observe(-65, now: 1, eligible: true)
check(c.samples == 3, "near readings can start a capture")
_ = c.observe(-68, now: 1.5, eligible: true)
check(c.samples == 4, "weaker signal preserves the partial capture")
let falling = c.observe(-74, now: 2, eligible: true)
check(falling?.readings == [-62, -64, -65, -68, -74] && falling?.baseline == -65,
      "crossing the old near boundary still completes a median capture")

// Ordinary reading pauses can still gather enough samples from sparse actions.
c.configure(mask: 1, revision: c.revision + 1, now: 0)
var sparse: ActivityCalibration.Capture?
for t in [0.0, 25, 50, 75, 100] {
    c.activity(.keyboardMouse, at: t, now: t)
    sparse = c.observe(-72, now: t, eligible: true)
}
check(sparse?.readings.count == 5 && sparse?.duration == 100, "sparse operations accumulate within two minutes")
c.reset(now: 101); c.activity(.keyboardMouse, at: 101, now: 101)
for i in 0...4 { check(c.observe(-70, now: 101 + Double(i) * 0.1, eligible: true) == nil, "instant burst cannot recalibrate") }
check(c.observe(-70, now: 103, eligible: true) != nil, "burst needs at least two seconds of coverage")

// A single operation from any enabled source can establish a much weaker or
// stronger baseline. Only the RSSI samples, not operations, must span two seconds.
for source in ActivityCalibration.Source.allCases {
    for level in [-90.0, -74, -62, -40] {
        c.configure(mask: source.bit, revision: c.revision + 1, now: 0)
        c.activity(source, at: 0, now: 0)
        var capture: ActivityCalibration.Capture?
        for i in 0...4 {
            let now = Double(i) * 0.5
            capture = c.observe(i == 1 ? -100 : level, now: now, eligible: true)
            if i < 4 { check(capture == nil, "all sources still require five samples and two seconds") }
        }
        check(capture?.baseline == level && capture?.sources == [source.rawValue],
              "one operation can learn any valid signal level: \(source), \(level)")
        check(ProximityCalibration(baseline: capture?.baseline).nearThreshold == level - 6,
              "far threshold follows the new baseline without a delta limit")
        check(c.samples == 0, "completed readings are consumed")
        check(c.observe(level, now: 3, eligible: true) == nil && c.samples == 0,
              "expired operation evidence cannot collect more readings")
    }
}
c.configure(mask: 1, revision: c.revision + 1, now: 0)
var isolatedDrop: ActivityCalibration.Capture?
for i in 0...4 {
    let now = Double(i) * 0.5
    c.activity(.keyboardMouse, at: now, now: now)
    isolatedDrop = c.observe(i == 2 ? -95 : -62, now: now, eligible: true)
}
check(isolatedDrop?.baseline == -62, "one RSSI jump does not move the desk baseline")
for mask in [2, 4, 6, 7] {
    c.configure(mask: mask, revision: c.revision + 1, now: 0)
    // Keyboard evidence is absent or expired. Selected gestures/voice suffice.
    c.activity(.keyboardMouse, at: 0, now: 0)
    var remote: ActivityCalibration.Capture?
    for i in 0...4 {
        let now = 3 + Double(i) * 0.5
        c.activity(.gestures, at: now, now: now)
        c.activity(.voice, at: now, now: now)
        remote = c.observe(-90, now: now, eligible: true)
        if i < 4 { check(remote == nil && c.samples == i + 1, "weak readings accumulate without keyboard evidence") }
    }
    let expected = ActivityCalibration.Source.allCases.filter { $0 != .keyboardMouse && mask & $0.bit != 0 }.map(\.rawValue)
    check(remote?.baseline == -90 && remote?.sources == expected, "gestures/voice can independently or jointly learn weak signals")
}

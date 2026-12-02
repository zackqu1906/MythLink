import Foundation
func check(_ passed: @autoclosure () -> Bool, _ description: String) {
    precondition(passed(), description)
}
let secret = UnlockSecret()
var loads = 0
let fake = Data("test-only-credential".utf8)
check(!secret.prepare(locked: true, load: { loads += 1; return fake }), "never access Keychain on lock screen")
check(!secret.prepare(locked: nil, load: { loads += 1; return fake }), "never access Keychain with unknown session")
check(loads == 0, "blocked preparation makes no credential request")
check(secret.prepare(locked: false, load: { loads += 1; return fake }), "prepare only while unlocked")
for _ in 0..<20 { check(secret.prepare(locked: false, load: { loads += 1; return fake }), "unlocked ticks retain prepared credential") }
check(loads == 1, "no repeated Keychain reads while waiting for any lock")
check(!secret.prepare(locked: true, load: { loads += 1; return fake }) && secret.isPrepared,
      "lock racing preparation preserves the already prepared credential")
check(loads == 1, "lock race never reads Keychain")
check(secret.take(locked: true) == fake, "manual or automatic lock consumes prepared memory")
check(secret.take(locked: true) == nil && !secret.isPrepared, "credential can be consumed only once")
check(secret.prepare(locked: false, load: { fake }), "prepare next lock after unlocking")
check(secret.take(locked: nil) == nil && !secret.isPrepared, "unknown session discards credential")
check(secret.prepare(locked: false, load: { fake }), "prepare again only while unlocked")
check(secret.take(locked: false) == nil && !secret.isPrepared, "never type into an unlocked session")
check(secret.prepare(locked: false, load: { fake }), "prepare before cancellation")
secret.discard()
check(secret.take(locked: true) == nil, "disabled monitor discards credential")
check(!secret.prepare(locked: false, load: { nil }), "denied Keychain access prevents locking")
var host = HostConnectionState()
check(!host.isConnected(now: 0), "host starts disconnected")
host.update(connected: true, now: 1)
check(host.isConnected(now: 3.9) && !host.isConnected(now: 4), "host heartbeat must remain fresh")
host.update(connected: false, now: 5)
check(!host.isConnected(now: 5), "explicit host disconnect takes effect immediately")

for automatic in [false, true] {
    var policy = PresencePolicy()
    policy.observe(now: 0, locked: false, awake: true)
    if automatic { policy.requestLock(now: 1) }
    policy.observe(now: 2, locked: true, awake: true)
    check(policy.ownsLock == automatic && policy.awaitingGesture, "manual and walk locks retain gesture eligibility")
    policy.wokeForLock = true
    policy.observe(now: 8, locked: true, awake: true)
    check(policy.wokeForLock && policy.ownsLock == automatic, "reconnection in same locked session retains ownership and wake")
    check(policy.requestGestureUnlock(now: 9, locked: true, connected: false, permitted: true, awake: true) == nil, "disconnected")
    check(policy.requestGestureUnlock(now: 10, locked: true, connected: true, permitted: true, awake: true) == .unlock, "fresh gesture")
    check(policy.requestGestureUnlock(now: 11, locked: true, connected: true, permitted: true, awake: true) == nil, "single use")
    policy.observe(now: 12, locked: false, awake: true)
    check(!policy.wokeForLock && !policy.awaitingGesture && !policy.ownsLock, "next lock starts a new episode")
}
var detector = WalkSignal()
let levels = [-60.0,-63,-66,-68,-70,-73,-76,-78,-80,-81,-75,-69,-66,-63]
for time in stride(from: 0, through: 13000, by: 100) {
    if time % 1000 == 0 { detector.sample(levels[time / 1000], at: time) }
    if time < 5000 { continue }
    let d = detector.decide(at: time, end: time, score: 0.83, now: time, near: -70)
    if time == 5000 { check(d.walking && d.away, "the first positive score can lock immediately") }
    if time == 13000 { check(d.approach && !d.away, "turning back within the same walking band") }
}
check(!detector.trend(endingAt: 13000, threshold: -60).near, "rise far from the desk cannot wake")
var spike = WalkSignal()
for (i, v) in [-75.0,-74,-76,-75,-50].enumerated() { spike.sample(v, at: i*1000) }
check(!spike.trend(endingAt: 4000, threshold: -70).rising, "isolated upward spike")
spike.reset()
check(!spike.trend(endingAt: 4000, threshold: -70).near, "disconnect clears RSSI history")
check(!detector.decide(at: 14000, end: 12000, score: 1, now: 14000, near: -70).walking, "stale score")
check(!detector.decide(at: 14100, end: 14100, score: 0.82, now: 14100, near: -70).walking, "5s threshold")

// 8F56 trace. Both late readings support departure despite a 3 dB rebound.
var rebound = WalkSignal()
var events: [[String: Any]] = []
let departureLevels = [-68.0, -70, -77, -74, -76, -76, -79, -81]
for time in stride(from: 10000, through: 17500, by: 100) {
    let offset = time - 10000
    if offset % 1000 == 0 { rebound.sample(departureLevels[offset / 1000], at: time) }
    guard offset >= 3900 else { continue }
    let score = offset >= 7400 ? 0.1 : 0.9
    let decision = rebound.decide(at: time, end: time - 200, score: score, now: time, near: -71) {
        events.append($0)
    }
    if offset == 3900 { check(decision.away, "qualifying departure with a final rebound") }
    if offset == 7000 { check(!decision.away, "an RSSI callback newer than the IMU endpoint is excluded") }
    if offset == 7300 { check(decision.away, "same band can lock as soon as the trailing four seconds qualify") }
    if offset == 7400 { check(!decision.away && !decision.approach, "a negative score blocks both directions") }
}
let windows = events.filter { $0["phase"] as? String == "walk_window" }
check(events.first?["phase"] as? String == "band_start" && events.last?["phase"] as? String == "band_end",
      "walking episode boundaries retained for diagnostics")
check(windows.allSatisfy { ($0["window_end_ms"] as! Int) - ($0["window_start_ms"] as! Int) == 5000
                        && ($0["window_end_ms"] as! Int) - ($0["wake_window_start_ms"] as! Int) == 4000 },
      "lock and wake windows share the IMU endpoint")
check(windows.first?["window_end_ms"] as? Int == 13700 && windows.first?["reason"] as? String == "falling"
      && windows.first?["median_drop_db"] as? Double == 6.5 && windows.first?["last_step_db"] as? Double == 3,
      "fixed endpoint and measured rebound logged")
check(windows.last?["away"] as? Bool == true && windows.last?["band_start_ms"] as? Int == 13900,
      "the qualifying retry belongs to the original walk")
var returning = WalkSignal()
for (i, level) in [-75.0, -74, -69, -67, -65].enumerated() { returning.sample(level, at: i * 1000) }
let far = returning.decide(at: 4000, end: 4000, score: 0.99, now: 4000, near: -66)
let near = returning.decide(at: 4050, end: 4000, score: 0.99, now: 4050, near: -67)
check(!far.approach && near.approach && !near.away, "two of the last three groups must reach the live near threshold")
returning.reset()
check(!returning.decide(at: 5000, end: 5000, score: 0.99, now: 5000, near: -70).approach,
      "reconnect discards the previous return window")

func checkDirections(_ levels: [Double], lock: Bool, wake: Bool, _ label: String) {
    var departure = WalkSignal(), arrival = WalkSignal()
    for (index, level) in levels.enumerated() {
        let time = 1000 + index * 1000
        departure.sample(level, at: time)
        arrival.sample(-140 - level, at: time)
    }
    let away = departure.decide(at: 4000, end: 4000, score: 0.83, now: 4000, near: -90)
    let back = arrival.decide(at: 4000, end: 4000, score: 0.83, now: 4000, near: -90)
    check(away.away == lock && back.approach == wake, label)
}
checkDirections([-66, -67.5, -69], lock: false, wake: true, "three readings can wake on their mirrored rise")
checkDirections([-66, -67, -69], lock: false, wake: false, "first rising step of exactly 1 dB")
checkDirections([-66, -68, -69], lock: false, wake: false, "last rising step of exactly 1 dB")
checkDirections([-65, -66, -67, -67], lock: false, wake: true, "wake accepts 1.5 dB median rise and 1 dB separation")
checkDirections([-65.5, -66, -67, -67], lock: false, wake: false, "small median change")
checkDirections([-63, -66, -69, -66.5], lock: false, wake: false, "small end separation")
checkDirections([-65, -66, -72, -67], lock: false, wake: true, "median drop alone cannot lock")
checkDirections([-65, -65, -67, -67], lock: true, wake: true, "both lock differences exactly 2 dB")
checkDirections([-65, -66, -73, -68], lock: true, wake: true, "late rebound still leaves both last readings 2 dB weaker")

var cadence = WalkSignal()
for (i, value) in [-95.0, -60, -61, -64, -63, -45].enumerated() {
    cadence.sample(value, at: i * 1050)
}
let lastFour = cadence.trend(endingAt: 5000, threshold: -70)
check(lastFour.away && lastFour.lockReadings.map(\.time) == [1050, 2100, 3150, 4200],
      "use the latest four inside the scored window, ignoring the fifth-oldest and the future callback")
var edge = WalkSignal()
for (time, level) in [(1000,-60.0), (2050,-61), (3100,-70), (4150,-65)] { edge.sample(level, at: time) }
check(edge.trend(endingAt: 6000, threshold: -70).away, "a reading exactly at the start of the five seconds counts")
check(edge.trend(endingAt: 6001, threshold: -70).reason == "too_few_rssi_samples", "only three remain after the left edge moves")
edge.reset()
for (time, level) in [(1300, -60.0), (2700,-61), (4400,-70), (4500,-65)] { edge.sample(level, at: time) }
check(edge.trend(endingAt: 4500, threshold: -70).away, "each RSSI callback counts even if two arrive close together")

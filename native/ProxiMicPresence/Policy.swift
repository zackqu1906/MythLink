import Foundation

/// The monitor's BLE client may outlive the main app's device connection.
struct HostConnectionState {
    private var updatedAt: Double?
    mutating func update(connected: Bool, now: Double) { updatedAt = connected ? now : nil }
    func isConnected(now: Double) -> Bool {
        updatedAt.map { now >= $0 && now - $0 < 3 } == true
    }
}

/// Tracks the observed login session and confirms OS actions. Only WalkSignal can request a lock.
struct PresencePolicy {
    enum Action { case unlock }
    var thresholdsReady = false
    var lockingEnabled = false
    var ownsLock = false
    var failed = false
    var wokeForLock = false
    private var previouslyLocked = false
    private var observedUnlockedSession = false
    private var lockRequestedAt: Double?
    private var unlockRequestedAt: Double?
    var lockPending: Bool { lockRequestedAt != nil }
    var awaitingGesture: Bool { previouslyLocked && observedUnlockedSession && !failed && unlockRequestedAt == nil }
    var unlockPending: Bool { unlockRequestedAt != nil && !failed }
    mutating func requestLock(now: Double) { lockRequestedAt = now }
    mutating func fail() { failed = true; lockRequestedAt = nil; unlockRequestedAt = nil }
    mutating func observe(now: Double, locked: Bool?, awake: Bool) {
        guard let locked else {
            observedUnlockedSession = false; previouslyLocked = false; ownsLock = false
            lockRequestedAt = nil; unlockRequestedAt = nil; return
        }
        if awake && !locked { observedUnlockedSession = true }
        if locked != previouslyLocked {
            ownsLock = locked && lockRequestedAt.map { now - $0 <= 4 } == true
            lockRequestedAt = nil; unlockRequestedAt = nil; wokeForLock = false
            if !locked { failed = false }
        }
        previouslyLocked = locked
        if let since = lockRequestedAt, now - since > 4 { fail() }
        if let since = unlockRequestedAt, now - since > 5 { fail() }
    }
    mutating func requestGestureUnlock(now: Double, locked: Bool?, connected: Bool,
                                       permitted: Bool, awake: Bool) -> Action? {
        guard locked == true, awaitingGesture, connected, permitted, awake else { return nil }
        unlockRequestedAt = now
        return .unlock
    }
}

import CoreGraphics
import Foundation

/// Screen-space presentation state, separate from the editor's live selection.
/// Hold the palette during edit processing; follow the live caret once settled.
struct ActionPanelAnchor {
    private var utteranceID: String?
    private var holding = false
    private(set) var caret: NSRect?
    private var fallback: NSRect?
    private(set) var origin: NSPoint?
    private var heldSize: NSSize?
    private var pendingMove: (caret: NSRect, since: TimeInterval)?

    var needsCaret: Bool { !holding || origin == nil }
    var usingFallback: Bool { caret == nil && fallback != nil }

    mutating func update(utteranceID: String, editing: Bool, currentSize: NSSize) {
        if self.utteranceID != utteranceID {
            self = ActionPanelAnchor()
            self.utteranceID = utteranceID
        }
        if editing && !holding {
            pendingMove = nil
            holding = true
            if origin != nil { heldSize = currentSize }
        } else if !editing && holding {
            holding = false
            heldSize = nil
        }
    }

    func layoutSize(_ proposed: NSSize, busy: Bool) -> NSSize {
        busy ? (heldSize ?? proposed) : proposed
    }

    mutating func observe(_ next: NSRect?, fallback: NSRect? = nil, settled: Bool = false,
                          now: TimeInterval = ProcessInfo.processInfo.systemUptime) -> NSRect? {
        if self.fallback == nil { self.fallback = fallback }
        guard needsCaret, let next else {
            pendingMove = nil
            return caret ?? self.fallback
        }
        if settled, let caret {
            // IMK can briefly report a screen-corner rect when a sidebar is
            // hovered. Follow nearby motion immediately, but require a distant
            // location to persist longer than those one- or two-poll excursions.
            let tolerance = max(12, caret.height) * 2
            func nearby(_ rect: NSRect) -> Bool {
                abs(next.minX - rect.minX) <= tolerance && abs(next.minY - rect.minY) <= tolerance
            }
            if !nearby(caret) {
                guard let pendingMove, nearby(pendingMove.caret) else {
                    self.pendingMove = (next, now)
                    return caret
                }
                guard now - pendingMove.since >= 0.1 else { return caret }
            }
        }
        pendingMove = nil
        caret = next
        return next
    }

    mutating func place(_ proposed: NSPoint, size: NSSize) -> NSPoint {
        if holding, let origin { return origin }
        origin = proposed
        if holding { heldSize = size }
        return proposed
    }

    var heldOrigin: NSPoint? { holding ? origin : nil }
}

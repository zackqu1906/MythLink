import Foundation

enum HistoryActionMode: String {
    case undo, next, retry
}

let unspecifiedRange = NSRange(location: NSNotFound, length: NSNotFound)

func isValidRange(_ range: NSRange, length: Int? = nil) -> Bool {
    guard range.location != NSNotFound, range.length != NSNotFound,
          range.location >= 0, range.length >= 0,
          range.location <= Int.max - range.length else { return false }
    return length.map { NSMaxRange(range) <= $0 } ?? true
}

enum EditorTextSource: String { case imk, ax, clipboard }

struct EditorTextRange: Equatable {
    let text: String
    let range: NSRange
    var source: EditorTextSource = .imk
    // Selection in the same coordinate space as this body, never a native
    // write target. IMK operation geometry is retained separately.
    var selection: NSRange? = nil
    var readScope: EditorReadScope? = nil
}

/// Describe the text wanted, not an offset copied from another API.
enum EditorReadScope: Equatable {
    case prefix(tail: Int), selected, before(Int), after(Int), document

    func range(at selection: NSRange, documentLength: Int? = nil) -> NSRange? {
        guard isValidRange(selection) else { return nil }
        let range: NSRange
        switch self {
        case .prefix(let tail):
            guard tail >= 0, tail <= 512 * 1024,
                  NSMaxRange(selection) <= 512 * 1024 - tail else { return nil }
            range = NSRange(location: 0, length: NSMaxRange(selection) + tail)
        case .selected: range = selection
        case .before(let count):
            guard count >= 0, count <= selection.location else { return nil }
            range = NSRange(location: selection.location - count, length: count)
        case .after(let count):
            guard count >= 0, count <= 512 * 1024,
                  NSMaxRange(selection) <= Int.max - count else { return nil }
            range = NSRange(location: NSMaxRange(selection), length: count)
        case .document:
            guard let documentLength, isValidRange(selection, length: documentLength) else { return nil }
            range = NSRange(location: 0, length: documentLength)
        }
        guard isValidRange(range), range.length <= 512 * 1024 else { return nil }
        return range
    }

    /// Existing exact-range callers must have a semantic anchor. An interior
    /// range with no relation to the current selection cannot be translated.
    static func anchored(_ range: NSRange, at selection: NSRange) -> EditorReadScope? {
        guard isValidRange(range), isValidRange(selection) else { return nil }
        if range == selection, selection.length > 0 { return .selected }
        if range.location == 0 {
            return .prefix(tail: 0)
        }
        if NSMaxRange(range) == selection.location { return .before(range.length) }
        if range.location == NSMaxRange(selection) { return .after(range.length) }
        return nil
    }
}

struct PreparedEditContext {
    let original: EditorSnapshot
    let dictatedText: String
    let caret: NSRange
}

struct EditorSnapshot: Equatable {
    let text: String?
    let selection: NSRange
    let markedRange: NSRange
    let selectedText: String?
    let documentAccess: Bool
    var readableContext: EditorTextRange? = nil
    var contextReadFailure: String? = nil
    var contextSelection: NSRange? = nil
    var textSelection: NSRange { contextSelection ?? selection }
    var complete: Bool { text != nil && isValidRange(selection, length: (text! as NSString).length) }
}

/// Immutable undo data only: no client, callbacks, timers or pending ASR work.
/// Dictation retains its inserted/replaced span, never a full document copy.
struct CompositionUndoRecord: Equatable {
    let sourceUtteranceID: String
    let original: EditorSnapshot
    let raw: String
    let selection: NSRange
    let editedText: String?
    var retainedUnits: Int {
        let texts = [raw, original.selectedText, editedText, polishOriginal]
        return texts.reduce(original.readableContext?.range.length ?? 0) { $0 + ($1?.utf16.count ?? 0) }
    }
    var committedRange: NSRange? = nil
    var polishOriginal: String? = nil
    var polished = false
    var automaticMode = false
    var routedEditMode = false
    var automaticTask = ""
    var automaticStage = ""
    var automaticTasks: [String] = []
    var restoredEditInstruction = false
    var editBody: EditorTextRange? = nil
    var sentenceBody: EditorTextRange? = nil
}

/// One successful undo, with the exact span and caret it left behind.
/// Replaying this restores the saved result, never ASR or model work.
struct CompositionRedoRecord {
    let result: CompositionUndoRecord
    let before: EditorTextRange
    let selection: NSRange
    let text: String
}

/// A new ASR host never inherits an old host's transaction identifier or work.
/// Removing the session before interruption also suppresses stale IPC callbacks.
final class CompositionSessionLifetime {
    var current: CompositionSession?
    func clear(_ reason: String) {
        let previous = current
        current = nil
        previous?.interrupt(reason)
    }
}

struct CompositionProbe {
    let selection: NSRange
    let markedRange: NSRange
    let markedText: String?
    // Preserve the independent coordinate before adapter normalization.
    var reportedSelection: NSRange? = nil
}

protocol CompositionClient: AnyObject {
    func snapshot() throws -> EditorSnapshot
    func snapshotForBeginning() throws -> EditorSnapshot
    func probe() -> CompositionProbe
    func selection() -> NSRange
    func mark(_ text: String)
    func commit(_ text: String)
    func replace(_ range: NSRange, with text: String)
    func replaceEditing(_ range: NSRange, with text: String, restoringCaret: Int?)
    func replaceEditing(_ range: NSRange, with text: String, restoringCaret: Int?, expected: String)
    func replaceEditingPrefix(_ before: String, with text: String, tail: Int, restoringCaret: Int?)
    var editsPrefixOnly: Bool { get }
    var preparesEditContext: Bool { get }
    func prepareEditContext(instruction: String, selectedText: String, source: EditorTextRange?, candidate: String)
    func discardEditCandidate()
    var preparedEditContext: PreparedEditContext? { get }
    var verifiedReplacementCaret: NSRange? { get }
    var verifiedReplacement: EditorTextRange? { get }
    func undo(_ range: NSRange, with text: String, preferNative: Bool)
    func undo(_ range: NSRange, with text: String, preferNative: Bool, baseline: EditorTextRange?, restoredSource: EditorTextSource?)
    var clientOperationPending: Bool { get }
    var clientOperationFailure: String? { get }
    var clientOperationDiagnostics: [String: Any] { get }
    var lastTextReadDiagnostics: [String: Any] { get }
    var terminalTextReadFailure: String? { get }
    func clearTextReadFailure()
    var compositionTextReadbackReliable: Bool { get }
    func cancelClientOperation()
    /// IMK exact-range read, with an AX body anchored to its own selection on
    /// failure. Call readBody when the caller also needs source coordinates.
    func readText(in range: NSRange) -> String?
    func readIMKText(in range: NSRange) -> String?
    func readBody(in range: NSRange, fallback: EditorReadScope?) -> EditorTextRange?
    func readBody(in range: NSRange, fallback: EditorReadScope?, source: EditorTextSource?, stage: String) -> EditorTextRange?
    func recordBodyValidation(stage: String, baseline: EditorTextRange, observed: EditorTextRange?, matches: Bool)
    func replaceEditingPrefix(_ baseline: EditorTextRange, with text: String, tail: Int, restoringCaret: Int?, stage: String, preservedSource: EditorTextSource?)
    func replaceEditing(_ range: NSRange, with text: String, restoringCaret: Int?, baseline: EditorTextRange, stage: String)
    func discardContextHint()
}

extension CompositionClient {
    func readBody(in range: NSRange, fallback: EditorReadScope?, source: EditorTextSource?, stage: String) -> EditorTextRange? {
        guard let body = readBody(in: range, fallback: fallback), source == nil || body.source == source else { return nil }
        return body
    }
    func recordBodyValidation(stage: String, baseline: EditorTextRange, observed: EditorTextRange?, matches: Bool) {}
    @discardableResult
    func validateBody(_ baseline: EditorTextRange, stage: String) throws -> EditorTextRange {
        let observed = readBody(in: baseline.range, fallback: baseline.readScope, source: baseline.source, stage: stage)
        let matches = observed?.source == baseline.source && observed?.text == baseline.text
        recordBodyValidation(stage: stage, baseline: baseline, observed: observed, matches: matches)
        guard let observed else {
            throw CompositionError.interrupted(terminalTextReadFailure ?? "[B84/\(stage)/\(baseline.source.rawValue)/read_unavailable] 保存基准的来源未提供完整正文")
        }
        guard matches else {
            throw CompositionError.interrupted("[B84/\(stage)/\(baseline.source.rawValue)/body_mismatch] 当前正文与该来源保存的基准不一致")
        }
        return observed
    }
    func replaceEditingPrefix(_ baseline: EditorTextRange, with text: String, tail: Int, restoringCaret: Int?, stage: String, preservedSource: EditorTextSource?) {
        replaceEditingPrefix(baseline.text, with: text, tail: tail, restoringCaret: restoringCaret)
    }
    func replaceEditing(_ range: NSRange, with text: String, restoringCaret: Int?, baseline: EditorTextRange, stage: String) {
        replaceEditing(range, with: text, restoringCaret: restoringCaret, expected: baseline.text)
    }
    func readBody(in range: NSRange, fallback: EditorReadScope?) -> EditorTextRange? {
        readText(in: range).map { EditorTextRange(text: $0, range: range, readScope: fallback) }
    }
    func readIMKText(in range: NSRange) -> String? { readText(in: range) }
    func snapshotForBeginning() throws -> EditorSnapshot {
        let value = try snapshot()
        return EditorSnapshot(text: value.text, selection: value.selection,
            markedRange: unspecifiedRange, selectedText: value.selectedText,
            documentAccess: value.documentAccess, readableContext: value.readableContext,
            contextReadFailure: value.contextReadFailure, contextSelection: value.contextSelection)
    }
    func replaceEditingPrefix(_ before: String, with text: String, tail: Int, restoringCaret: Int?) {
        replaceEditing(NSRange(location: 0, length: before.utf16.count), with: text,
                       restoringCaret: restoringCaret, expected: before)
    }
    func discardContextHint() {}
    var editsPrefixOnly: Bool { false }
    var preparesEditContext: Bool { false }
    func prepareEditContext(instruction: String, selectedText: String, source: EditorTextRange?, candidate: String) {}
    func discardEditCandidate() {}
    var preparedEditContext: PreparedEditContext? { nil }
    func replaceEditing(_ range: NSRange, with text: String, restoringCaret: Int?, expected: String) {
        replaceEditing(range, with: text, restoringCaret: restoringCaret)
    }
    func replaceEditing(_ range: NSRange, with text: String, restoringCaret: Int?) { replace(range, with: text) }
    var verifiedReplacementCaret: NSRange? { nil }
    var verifiedReplacement: EditorTextRange? { nil }
    var clientOperationPending: Bool { false }
    var clientOperationFailure: String? { nil }
    var clientOperationDiagnostics: [String: Any] { [:] }
    var lastTextReadDiagnostics: [String: Any] { [:] }
    var terminalTextReadFailure: String? { nil }
    func clearTextReadFailure() {}
    var compositionTextReadbackReliable: Bool { true }
    func cancelClientOperation() {}
    func undo(_ range: NSRange, with text: String, preferNative: Bool) { replace(range, with: text) }
    func undo(_ range: NSRange, with text: String, preferNative: Bool, baseline: EditorTextRange?, restoredSource: EditorTextSource?) {
        undo(range, with: text, preferNative: preferNative)
    }
    func readText(in range: NSRange) -> String? {
        guard let snapshot = try? snapshot(), let text = snapshot.text,
              isValidRange(range, length: (text as NSString).length) else { return nil }
        return (text as NSString).substring(with: range)
    }
}

enum CompositionError: Error, LocalizedError {
    case interrupted(String)
    case unsupported(String)
    case unconfirmed(String)
    var errorDescription: String? {
        switch self {
        case .interrupted(let s), .unsupported(let s), .unconfirmed(let s): return s
        }
    }
}

/// This owns a single sentence. Offsets are UTF-16 in the named API's space;
/// original.selection and operation geometry remain in IMK coordinates.
/// Its client is only called on the input method's main thread.
final class CompositionSession {
    enum Phase: String {
        case listening, finishing, dictated, polishing, editing, edited, undone, interrupted, error
    }
    /// Settled values only: suspending must not retain an old IMK client or
    /// executable ASR/model work while another input method owns the editor.
    struct Suspension {
        let utteranceID: String
        let revision: Int
        let lastSequence: Int
        fileprivate let original: EditorSnapshot
        fileprivate let phase: Phase
        fileprivate let raw: String
        fileprivate let editRequested: Bool
        fileprivate let automaticMode: Bool
        fileprivate let routedEditMode: Bool
        fileprivate let automaticTask: String
        fileprivate let automaticStage: String
        fileprivate let automaticTasks: [String]
        fileprivate let restoredEditInstruction: Bool
        fileprivate let error: String
        fileprivate let hasModifiedText: Bool
        fileprivate let replacementVerified: Bool
        fileprivate let documentVerified: Bool
        fileprivate let committedRangeVerified: Bool
        fileprivate let committedRange: NSRange?
        fileprivate let instructionRemoved: Bool
        fileprivate let expectedEditBody: EditorTextRange?
        fileprivate let freshEditContext: Bool
        fileprivate let polished: Bool
        fileprivate let polishOriginal: String?
        fileprivate let expectedText: String?
        fileprivate let lastAppliedBody: EditorTextRange?
        fileprivate let committedBody: EditorTextRange?
        fileprivate let undoneBody: EditorTextRange?
        fileprivate let selection: NSRange
        fileprivate let proof: EditorTextRange
        fileprivate let wholeDocument: Bool
        let nextPolishRecord: CompositionUndoRecord?

        func verify(_ snapshot: EditorSnapshot, with client: CompositionClient) throws {
            guard snapshot.selection == selection,
                  !isValidRange(snapshot.markedRange) || snapshot.markedRange.length == 0,
                  !wholeDocument || (snapshot.complete && snapshot.text == proof.text) else {
                throw CompositionError.interrupted("本句文字或光标已变化，未恢复语音操作")
            }
            try client.validateBody(proof, stage: "resume_body")
            let latest = client.probe()
            guard latest.selection == selection,
                  !isValidRange(latest.markedRange) || latest.markedRange.length == 0 else {
                throw CompositionError.interrupted("输入位置已变化，未恢复语音操作")
            }
        }
    }
    let utteranceID: String
    private(set) var original: EditorSnapshot
    private let client: CompositionClient
    private(set) var phase: Phase = .listening
    private(set) var raw = ""
    private(set) var revision = 0
    // Presentation receipt. Resumed sessions and ordinary state refreshes are not new undos.
    private(set) var completedUndoRevision: Int?
    private(set) var editRequested = false
    var automaticMode = false
    var systemUndoTrial = false
    var hostUndoTag: Int64?
    private(set) var systemUndoPending = false
    private var systemRetryOffered = false
    private var instructionCaret: NSRange?
    // Manual gesture intent with one-call LLM routing. Keeps manual controls,
    // but permits creation in a verified empty editor (never unavailable context).
    var routedEditMode = false
    private(set) var automaticTask = ""
    private(set) var automaticStage = ""
    private(set) var automaticTasks: [String] = []
    private(set) var error = ""
    private(set) var lastSequence: Int
    private(set) var hasComposition = false
    private(set) var hasModifiedText = false
    private(set) var replacementVerified = false
    private(set) var documentVerified = false
    private(set) var committedRangeVerified = false
    private(set) var committedRange: NSRange?
    private(set) var instructionRemoved = false
    private var expectedEditBody: EditorTextRange?
    private var expectedEditText: String? { expectedEditBody?.text }
    private var committedBody: EditorTextRange?
    var previousDictation: CompositionUndoRecord?
    private var undoneBody: EditorTextRange?
    private var freshEditContext = false
    private var nativeUndoEligible = true
    private(set) var polished = false
    private var polishOriginal: String?
    private var replacementUndoRange: NSRange?
    private var replacementUndoDeadline: TimeInterval?
    private var polishRestoresRaw = false
    var canRestorePolish: Bool { polishOriginal != nil }
    private(set) var expectedSelection: NSRange
    private(set) var expectedText: String?
    private(set) var expectedMarked: NSRange = unspecifiedRange
    private var lastAppliedBody: EditorTextRange?
    var lastAppliedText: String? { lastAppliedBody?.text }
    private(set) var restoredEditInstruction = false
    private(set) var retryingEdit = false
    private struct PendingReadback {
        let deadline: TimeInterval
        let stage: String
        let check: () throws -> Void
        let continuation: () -> Void
        var failure: Error
    }
    private enum DeferredCommand {
        case update(String, Bool), failure(String), convert, cancel
        case edit(String, Int, String?)
    }
    private let clock: () -> TimeInterval
    private var pendingReadback: PendingReadback?
    private var deferredCommands: [DeferredCommand] = []
    private var finalReceived = false
    private var cancelPending = false
    private var workGeneration = 0
    private var sendingNativeWrite = false
    private var restoringHistory = false
    private enum CompositionSelectionStyle { case unknown, standard, anchor }
    private var compositionSelectionStyle: CompositionSelectionStyle = .unknown
    // Keep sent ownership separate from readback-confirmed expectedMarked: the
    // very first mark can succeed even when its acknowledgement later fails.
    private struct SentComposition {
        var range: NSRange
        let text: String
        var commitSent = false
    }
    private var sentComposition: SentComposition?
    var awaitingReadback: Bool { pendingReadback != nil }
    var readbackStage: String { pendingReadback?.stage ?? "" }
    private(set) var readbackDiagnostics: [String: Any] = [:]
    // Captured at the request boundary, before a verified replacement rebases
    // `original`. Diagnostic metadata only; never used as write authority.
    private(set) var editDiagnostics: [String: Any] = [:]
    private var editRequestStartedAt: TimeInterval = 0
    var onFinishAudio: (() -> Void)?
    var onEdit: ((_ original: String, _ instruction: String, _ revision: Int) -> Void)?
    var onPolish: ((_ text: String, _ revision: Int) -> Void)?
    var onInterrupted: ((String) -> Void)?
    var onDictationCommitted: (() -> Void)?
    var onSettled: ((_ phase: String, _ text: String) -> Void)?
    var onChanged: (() -> Void)?

    init(client: CompositionClient, utteranceID: String, sequence: Int,
         clock: @escaping () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }) throws {
        self.client = client
        self.utteranceID = utteranceID
        self.lastSequence = sequence
        self.clock = clock
        original = try client.snapshotForBeginning()
        // IMK can own a live insertion target without document-range access.
        // Ordinary preedit/commit use the client's current insertion point.
        expectedSelection = original.selection
        expectedText = original.text
        documentVerified = original.complete && original.documentAccess
        expectedEditBody = editOriginal
    }

    // Restoring history performs no client reads. cancel() performs the same
    // exact ownership/readback checks as the most recent sentence.
    init(client: CompositionClient, undo record: CompositionUndoRecord,
         utteranceID: String, sequence: Int, revision: Int,
         clock: @escaping () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }) {
        self.client = client
        self.utteranceID = utteranceID
        self.lastSequence = sequence
        self.revision = revision
        self.clock = clock
        original = record.original
        raw = record.raw
        expectedSelection = record.selection
        expectedText = nil
        expectedEditBody = record.editBody ?? record.editedText.map {
            EditorTextRange(text: $0, range: NSRange(location: record.original.readableContext?.range.location ?? 0, length: $0.utf16.count),
                readScope: client.editsPrefixOnly ? .prefix(tail: record.original.selectedText?.utf16.count ?? 0) : nil)
        }
        lastAppliedBody = record.editedText == nil ? nil : expectedEditBody
        committedBody = record.sentenceBody
        phase = record.editedText == nil ? .dictated : .edited
        finalReceived = true
        hasModifiedText = true
        committedRangeVerified = record.editedText == nil
        committedRange = record.committedRange
        replacementVerified = record.editedText != nil
        instructionRemoved = record.editedText != nil
        nativeUndoEligible = false
        polished = record.polished
        polishOriginal = record.polishOriginal
        automaticMode = record.automaticMode
        routedEditMode = record.routedEditMode
        automaticTask = record.automaticTask
        automaticStage = record.automaticStage
        automaticTasks = record.automaticTasks
        restoredEditInstruction = record.restoredEditInstruction
        if restoredEditInstruction, expectedEditBody == nil, let text = dictatedEditText {
            expectedEditBody = derivedEditBody(text, source: editOriginal, scope: client.editsPrefixOnly ? .prefix(tail: 0) : nil)
        }
    }

    func suspension(sourceUtteranceID: String? = nil) throws -> Suspension {
        guard historyReady else {
            throw CompositionError.unsupported("本句尚未完成，暂不能切回输入法")
        }
        let now = try client.snapshot()
        guard isValidRange(now.selection), now.selection == expectedSelection,
              !isValidRange(now.markedRange) || now.markedRange.length == 0 else {
            throw CompositionError.interrupted("本句文字或光标已变化，未切回输入法")
        }
        if phase != .undone, let expectedText, now.text != expectedText {
            throw CompositionError.interrupted("输入框内容已变化，未切回输入法")
        }
        let owned: EditorTextRange?
        if phase == .dictated, !raw.isEmpty {
            owned = restoredEditInstruction ? expectedEditBody : (committedBody ?? EditorTextRange(text: raw, range: sentenceRange, readScope: .before(raw.utf16.count)))
        } else if phase == .edited { owned = lastAppliedBody }
        else if phase == .undone { owned = undoneBody }
        else { owned = nil }
        if let owned { try client.validateBody(owned, stage: "suspend_owned_body") }
        let proof: EditorTextRange
        if let owned, owned.source != .imk {
            proof = owned
        } else if now.complete, let text = now.text {
            proof = EditorTextRange(text: text, range: NSRange(location: 0, length: text.utf16.count), readScope: .document)
        } else if let owned { proof = owned }
        else if let readable = now.readableContext, !readable.text.isEmpty { proof = readable }
        else if phase == .undone, let selected = original.selectedText {
            proof = EditorTextRange(text: selected, range: NSRange(
                location: committedRange?.location ?? original.selection.location, length: selected.utf16.count),
                source: original.readableContext?.source ?? .imk, readScope: .before(selected.utf16.count))
        } else { throw CompositionError.unsupported("当前输入框无法复核本句，未切回输入法") }
        guard isValidRange(proof.range), proof.text.utf16.count == proof.range.length else {
            throw CompositionError.unsupported("当前输入框无法复核本句，未切回输入法")
        }
        try client.validateBody(proof, stage: "suspend_body")
        let probe = client.probe()
        guard probe.selection == now.selection,
              !isValidRange(probe.markedRange) || probe.markedRange.length == 0 else {
            throw CompositionError.interrupted("本句文字或光标已变化，未切回输入法")
        }
        return Suspension(utteranceID: utteranceID, revision: revision, lastSequence: lastSequence,
            original: original, phase: phase, raw: raw, editRequested: editRequested, automaticMode: automaticMode,
            routedEditMode: routedEditMode, automaticTask: automaticTask,
            automaticStage: automaticStage, automaticTasks: automaticTasks,
            restoredEditInstruction: restoredEditInstruction,
            error: error, hasModifiedText: hasModifiedText, replacementVerified: replacementVerified,
            documentVerified: documentVerified, committedRangeVerified: committedRangeVerified,
            committedRange: committedRange, instructionRemoved: instructionRemoved,
            expectedEditBody: expectedEditBody, freshEditContext: freshEditContext,
            polished: polished, polishOriginal: polishOriginal, expectedText: expectedText,
            lastAppliedBody: lastAppliedBody, committedBody: committedBody, undoneBody: undoneBody,
            selection: now.selection, proof: proof, wholeDocument: now.complete && proof.source == .imk,
            nextPolishRecord: dictationForNextPolish(sourceUtteranceID: sourceUtteranceID))
    }

    init(client: CompositionClient, resuming saved: Suspension, sequence: Int,
         clock: @escaping () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }) throws {
        guard sequence > saved.lastSequence else {
            throw CompositionError.interrupted("输入恢复请求已过期")
        }
        try saved.verify(client.snapshot(), with: client)
        self.client = client
        utteranceID = saved.utteranceID
        revision = saved.revision
        lastSequence = sequence
        self.clock = clock
        original = saved.original
        phase = saved.phase
        raw = saved.raw
        if saved.raw.isEmpty { previousDictation = saved.nextPolishRecord }
        editRequested = saved.editRequested
        automaticMode = saved.automaticMode
        routedEditMode = saved.routedEditMode
        automaticTask = saved.automaticTask
        automaticStage = saved.automaticStage
        automaticTasks = saved.automaticTasks
        restoredEditInstruction = saved.restoredEditInstruction
        error = saved.error
        hasModifiedText = saved.hasModifiedText
        replacementVerified = saved.replacementVerified
        documentVerified = saved.documentVerified
        committedRangeVerified = saved.committedRangeVerified
        committedRange = saved.committedRange
        instructionRemoved = saved.instructionRemoved
        expectedEditBody = saved.expectedEditBody
        freshEditContext = saved.freshEditContext
        polished = saved.polished
        polishOriginal = saved.polishOriginal
        expectedText = saved.expectedText
        expectedSelection = saved.selection
        lastAppliedBody = saved.lastAppliedBody
        committedBody = saved.committedBody
        undoneBody = saved.undoneBody
        finalReceived = true
        nativeUndoEligible = false
    }

    func undoRecord(sourceUtteranceID: String? = nil) -> CompositionUndoRecord? {
        guard !awaitingReadback, !client.clientOperationPending, !hasComposition,
              original.documentAccess, original.selectedText != nil,
              (phase == .dictated && hasModifiedText && (committedRangeVerified || canReplace)) ||
              (phase == .edited && replacementVerified) else { return nil }
        let edited = phase == .edited ? lastAppliedText : nil
        let context = edited != nil || restoredEditInstruction ? editOriginal : nil
        if phase == .edited && (edited == nil || context == nil) { return nil }
        let compact = EditorSnapshot(text: nil, selection: original.selection,
                                     markedRange: unspecifiedRange, selectedText: original.selectedText,
                                     documentAccess: true, readableContext: context, contextSelection: original.contextSelection)
        return CompositionUndoRecord(sourceUtteranceID: sourceUtteranceID ?? utteranceID,
                                     original: compact, raw: raw, selection: expectedSelection,
                                     editedText: edited, committedRange: edited == nil ? committedRange : nil,
                                     polishOriginal: polishOriginal, polished: polished,
                                     automaticMode: automaticMode, routedEditMode: routedEditMode,
                                     automaticTask: automaticTask, automaticStage: automaticStage, automaticTasks: automaticTasks,
                                     restoredEditInstruction: restoredEditInstruction,
                                     editBody: edited != nil || restoredEditInstruction ? expectedEditBody : nil,
                                     sentenceBody: committedBody)
    }

    var historyReady: Bool {
        [.dictated, .edited, .undone].contains(phase) && !hasComposition &&
            !awaitingReadback && !client.clientOperationPending && !sendingNativeWrite &&
            !restoringHistory && !cancelPending && deferredCommands.isEmpty
    }

    func redoRecord(afterUndoing record: CompositionUndoRecord) -> CompositionRedoRecord? {
        guard historyReady else { return nil }
        let generation = workGeneration
        let location: Int
        let before: String
        let result: String
        if let edited = record.editedText, let context = record.original.readableContext {
            guard phase == .dictated else { return nil }
            let relative = NSRange(location: record.original.textSelection.location - context.range.location,
                                   length: record.original.textSelection.length)
            guard isValidRange(relative, length: context.text.utf16.count) else { return nil }
            location = context.range.location
            if client.editsPrefixOnly {
                guard let actual = expectedEditText else { return nil }
                before = actual
            } else { before = (context.text as NSString).replacingCharacters(in: relative, with: record.raw) }
            result = edited
        } else {
            location = record.committedRange?.location ?? record.original.selection.location
            if let unpolished = record.polishOriginal {
                guard phase == .dictated else { return nil }
                before = unpolished
            } else {
                guard phase == .undone, let selected = record.original.selectedText else { return nil }
                before = selected
            }
            result = record.raw
        }
        let range = NSRange(location: location, length: before.utf16.count)
        let baseline = record.editedText != nil ? expectedEditBody : (phase == .undone ? undoneBody : committedBody)
        let proof = baseline ?? EditorTextRange(text: before, range: range,
            readScope: record.editedText != nil && client.editsPrefixOnly ? .prefix(tail: 0) : .before(before.utf16.count))
        let probe = client.probe()
        guard isValidRange(probe.selection), probe.selection == expectedSelection, record.selection.length == 0,
              !isValidRange(probe.markedRange) || probe.markedRange.length == 0,
              (try? client.validateBody(proof, stage: "redo_capture")) != nil,
              generation == workGeneration, historyReady else { return nil }
        return CompositionRedoRecord(result: record, before: proof,
                                     selection: probe.selection, text: result)
    }

    /// Called on a fresh transaction restored from record.result. All writes
    /// remain guarded by the current input-controller activation and revision.
    func restoreRedo(_ record: CompositionRedoRecord) {
        guard historyReady else { return }
        restoringHistory = true
        revision += 1
        error = ""
        awaitReadback("redo_ownership", check: { [unowned self] in
            let probe = client.probe()
            guard probe.selection == record.selection,
                  !isValidRange(probe.markedRange) || probe.markedRange.length == 0 else {
                throw CompositionError.interrupted("文字或光标已变化，未执行重做")
            }
            try client.validateBody(record.before, stage: "redo_ownership")
        }, then: { [unowned self] in
            let generation = workGeneration
            sendNativeWrite {
                if client.editsPrefixOnly, record.result.editedText != nil {
                    let caret = record.text.utf16.count - (record.result.original.selectedText?.utf16.count ?? 0)
                    client.replaceEditingPrefix(record.before, with: record.text, tail: 0, restoringCaret: caret,
                        stage: "redo_prewrite", preservedSource: record.result.original.readableContext?.source)
                } else {
                    client.replaceEditing(record.before.range, with: record.text,
                        restoringCaret: record.result.selection.location, baseline: record.before, stage: "redo_prewrite")
                }
            }
            guard active, workGeneration == generation else { return }
            let range = NSRange(location: record.before.range.location, length: record.text.utf16.count)
            var redoBody: EditorTextRange?
            awaitReadback("replace", check: { [unowned self] in
                let probe = client.probe()
                let receipt = client.verifiedReplacement
                let native = client.editsPrefixOnly ? receipt : nil
                let caret = native != nil ? client.verifiedReplacementCaret : record.result.selection
                redoBody = native ?? ((receipt?.range == range && receipt?.text == record.text)
                    ? receipt : client.readBody(in: range, fallback: .before(record.text.utf16.count)))
                guard probe.selection == caret,
                      !isValidRange(probe.markedRange) || probe.markedRange.length == 0,
                      (native != nil && native!.range.location == range.location && native!.range.length == native!.text.utf16.count) ||
                      (!client.editsPrefixOnly && redoBody?.text == record.text) else {
                    throw CompositionError.unconfirmed("输入框尚未确认重做结果")
                }
            }, then: { [unowned self] in
                restoringHistory = false
                expectedSelection = client.verifiedReplacementCaret ?? record.result.selection
                if let receipt = redoBody {
                    if record.result.editedText != nil {
                        expectedEditBody = receipt; lastAppliedBody = receipt
                    } else { committedBody = receipt }
                }
                onSettled?(phase.rawValue, lastAppliedText ?? raw)
                onChanged?()
            })
        })
    }

    var active: Bool { ![.undone, .interrupted, .error].contains(phase) }
    var canEdit: Bool {
        isValidRange(original.textSelection) && !automaticMode && active && hasComposition && !raw.isEmpty && !finalReceived &&
            [.listening, .finishing].contains(phase) && !editRequested
    }
    var editOriginal: EditorTextRange? {
        guard isValidRange(original.textSelection) else { return nil }
        if client.editsPrefixOnly {
            let end = NSMaxRange(original.textSelection)
            let source = original.complete ? original.text : original.readableContext.flatMap {
                $0.range.location == 0 ? $0.text : nil
            }
            guard isValidRange(original.textSelection), let source, end <= source.utf16.count else { return nil }
            return EditorTextRange(text: (source as NSString).substring(to: end),
                                   range: NSRange(location: 0, length: end),
                                   source: original.readableContext?.source ?? .imk,
                                   selection: original.textSelection, readScope: .prefix(tail: 0))
        }
        if original.complete, let text = original.text {
            return EditorTextRange(text: text, range: NSRange(location: 0, length: (text as NSString).length))
        }
        guard let context = original.readableContext, isValidRange(context.range),
              original.textSelection.location >= context.range.location,
              NSMaxRange(original.textSelection) <= NSMaxRange(context.range),
              (context.text as NSString).length == context.range.length else { return nil }
        return context
    }
    private func derivedEditBody(_ text: String, source: EditorTextRange?, scope: EditorReadScope?) -> EditorTextRange {
        EditorTextRange(text: text, range: NSRange(location: source?.range.location ?? 0, length: text.utf16.count),
                        source: source?.source ?? .imk, readScope: scope)
    }
    // Keep the original scope for native replacement/undo, but expose only the
    // text before the initial caret (or selection start) to the edit model.
    var editRequestText: String? {
        guard let context = editOriginal, context.range.location == 0 else { return nil }
        return (context.text as NSString).substring(to: original.textSelection.location)
    }
    private func editResult(_ text: String) -> String? {
        guard let context = editOriginal, context.range.location == 0 else { return nil }
        if client.editsPrefixOnly { return text + (original.selectedText ?? "") }
        return text + (context.text as NSString).substring(from: original.textSelection.location)
    }
    var editScope: String { editRequestText == nil ? "unavailable" : "before_caret" }
    var editContextAvailable: Bool { original.documentAccess && editRequestText != nil }

    private func recordEditRequest(_ source: String) {
        func numbers(_ range: NSRange) -> [Int] { isValidRange(range) ? [range.location, range.length] : [-1, -1] }
        editRequestStartedAt = clock()
        editDiagnostics = ["schema": 1, "source_complete": original.complete,
            "document_access": original.documentAccess, "source_range": editOriginal.map { numbers($0.range) } ?? [-1, -1],
            "original_selection": numbers(original.textSelection), "original_marked": numbers(original.markedRange),
            "model_source_characters": source.utf16.count, "instruction_characters": raw.utf16.count,
            "native_selection_path": client.preparesEditContext, "retry": retryingEdit]
    }
    private var dictatedEditText: String? {
        guard let context = editOriginal else { return nil }
        let relative = NSRange(location: original.textSelection.location - context.range.location, length: original.textSelection.length)
        guard isValidRange(relative, length: (context.text as NSString).length) else { return nil }
        return (context.text as NSString).replacingCharacters(in: relative, with: raw)
    }
    var cancelLabel: String {
        if canSystemUndo { return "系统撤销" }
        switch phase {
        case .listening, .finishing, .editing, .polishing: return "取消"
        case .dictated where canRestorePolish: return "还原听写"
        case .edited: return "还原听写"
        default: return "撤销"
        }
    }

    var canCancel: Bool {
        guard active, !restoringHistory else { return false }
        if [.finishing, .editing, .edited, .polishing].contains(phase), editRequested || phase != .finishing { return true }
        return !hasComposition ? (!hasModifiedText || canReplace || committedRangeVerified) : original.selectedText != nil
    }
    var canReplace: Bool { original.complete && original.documentAccess && documentVerified }
    var dictatedText: String? {
        guard let text = original.text, isValidRange(original.selection, length: (text as NSString).length) else { return nil }
        return (text as NSString).replacingCharacters(in: original.selection, with: raw)
    }

    func accepts(sequence: Int) -> Bool {
        guard sequence > lastSequence else { return false }
        lastSequence = sequence
        return true
    }

    private func assertOwnership() throws {
        let now = try client.snapshot()
        recordReadback(expected: expectedText, observed: now.text, selection: now.selection, marked: now.markedRange)
        if let expected = expectedText {
            guard now.text == expected else { throw CompositionError.interrupted("输入框内容已变化，本句已停止写入") }
        }
        if isValidRange(expectedSelection), now.selection != expectedSelection {
            throw CompositionError.interrupted("光标或选区已变化，本句已结束")
        }
        if hasComposition, isValidRange(expectedMarked), now.markedRange != expectedMarked {
            throw CompositionError.interrupted("输入组合已由应用接管")
        }
    }

    private func acceptsLiveComposition(_ probe: CompositionProbe) -> Bool {
        guard !client.compositionTextReadbackReliable, !original.complete,
              hasComposition, !raw.isEmpty, isValidRange(probe.markedRange),
              probe.markedRange.length == (raw as NSString).length else { return false }
        let range = probe.markedRange
        let selection = probe.reportedSelection ?? probe.selection
        // A normalized whole-mark selection derives from markedRange itself;
        // it is not independent evidence that the coordinate origin changed.
        if compositionSelectionStyle != .standard, selection == NSRange(location: range.location, length: 0) { return true }
        return compositionSelectionStyle != .anchor &&
            (selection == range || selection == NSRange(location: NSMaxRange(range), length: 0))
    }

    private func adoptComposition(_ probe: CompositionProbe) {
        expectedSelection = probe.selection
        expectedMarked = probe.markedRange
        if sentComposition?.text == raw { sentComposition?.range = probe.markedRange }
    }

    private func assertCompositionOwnership() throws {
        let now = client.probe()
        recordReadback(expected: hasComposition ? raw : nil, observed: now.markedText,
                       selection: now.selection, marked: now.markedRange)
        if now.markedRange != expectedMarked, acceptsLiveComposition(now) { adoptComposition(now) }
        if client.compositionTextReadbackReliable, isValidRange(expectedSelection),
           isValidRange(now.selection), !ownsSelection(now.selection) {
            throw CompositionError.interrupted("光标或选区已变化，本句已结束")
        }
        if hasComposition {
            if isValidRange(expectedMarked), now.markedRange != expectedMarked {
                throw CompositionError.interrupted("输入组合已由应用接管")
            }
            if client.compositionTextReadbackReliable, let text = now.markedText, text != raw {
                throw CompositionError.interrupted("未定稿文字已由应用修改")
            }
        }
    }

    private func acknowledgeComposition(start: Int?) throws {
        let now = client.probe()
        let desired = start.map { NSRange(location: $0, length: (raw as NSString).length) }
        recordReadback(expected: raw, observed: now.markedText, selection: now.selection, marked: now.markedRange,
                       desiredSelection: desired.map { NSRange(location: NSMaxRange($0), length: 0) }, desiredMarked: desired)
        if isValidRange(now.markedRange), now.markedRange.length != (raw as NSString).length {
            throw CompositionError.unconfirmed("输入框未确认完整的未定稿文字")
        }
        if client.compositionTextReadbackReliable, let text = now.markedText, text != raw {
            throw CompositionError.unconfirmed("输入框未确认本次未定稿文字更新")
        }
        let liveStart = acceptsLiveComposition(now) ? now.markedRange.location : start
        if let start = liveStart {
            let desired = NSRange(location: start, length: (raw as NSString).length)
            if (isValidRange(now.markedRange) || !client.compositionTextReadbackReliable), now.markedRange != desired,
               !raw.isEmpty {
                throw CompositionError.unconfirmed("输入框尚未确认未定稿文字的位置")
            }
            if client.compositionTextReadbackReliable, isValidRange(now.selection) {
                let endCaret = NSRange(location: NSMaxRange(desired), length: 0)
                let anchor = NSRange(location: start, length: 0)
                // Some clients keep selectedRange at the document insertion anchor
                // while composing. Learn that convention only from the first ACK,
                // with exact positive marked-text and range readback. A later mouse
                // move cannot change an already confirmed client convention.
                let exactMarkedText = now.markedRange == desired &&
                    (!client.compositionTextReadbackReliable || now.markedText == raw)
                let anchoredSelection = compositionSelectionStyle != .standard && exactMarkedText && now.selection == anchor
                let standardSelection = compositionSelectionStyle != .anchor &&
                    (now.selection == endCaret || (now.markedRange == desired && now.selection == desired))
                // Clearing a preedit can make markedRange/text unavailable. At
                // zero length the anchor and end caret coincide; no marked text
                // is needed to acknowledge that specific, already-owned removal.
                let clearedComposition = raw.isEmpty &&
                    (!isValidRange(now.markedRange) || now.markedRange.length == 0) &&
                    (now.markedText == nil || now.markedText == "") && now.selection == anchor
                guard anchoredSelection || standardSelection || clearedComposition else {
                    throw CompositionError.unconfirmed("输入框尚未确认未定稿文字的光标位置")
                }
                if compositionSelectionStyle == .unknown, !raw.isEmpty {
                    compositionSelectionStyle = anchoredSelection ? .anchor : .standard
                }
                if compositionSelectionStyle == .anchor {
                    recordReadback(expected: raw, observed: now.markedText, selection: now.selection, marked: now.markedRange,
                                   desiredSelection: anchor, desiredMarked: desired)
                }
            }
        }
        expectedText = dictatedText
        adoptComposition(now)
    }

    private func acknowledge(expected: String?, caret: Int?, alternateCaret: Int? = nil, allowUnverifiedDocument: Bool = false) throws {
        let now = try client.snapshot()
        recordReadback(expected: expected, observed: now.text, selection: now.selection, marked: now.markedRange,
                       desiredSelection: caret.map { NSRange(location: $0, length: 0) }, desiredMarked: unspecifiedRange)
        if isValidRange(now.markedRange), now.markedRange.length > 0 {
            throw CompositionError.unconfirmed("输入框尚未确认文字已定稿")
        }
        if let caret, isValidRange(now.selection), now.selection != NSRange(location: caret, length: 0),
           alternateCaret.map({ now.selection != NSRange(location: $0, length: 0) }) ?? true {
            throw CompositionError.unconfirmed("输入框尚未确认本次文字更新后的光标位置")
        }
        if allowUnverifiedDocument {
            // Native dictation commits only our marked range. An app that
            // cannot expose the surrounding document may still finish typing,
            // but must not gain whole-document edit powers. Local undo has
            // its own exact-range verification below.
            documentVerified = original.complete && original.documentAccess && expected != nil && now.text == expected
            let range = NSRange(location: original.selection.location, length: (raw as NSString).length)
            let body = client.readBody(in: range, fallback: .before(raw.utf16.count))
            committedRangeVerified = original.documentAccess && original.selectedText != nil &&
                isValidRange(range) && now.selection == NSRange(location: NSMaxRange(range), length: 0) && body?.text == raw
            committedBody = committedRangeVerified ? body : nil
        } else if let expected, now.text != expected {
            throw CompositionError.unconfirmed("输入框未确认本次文字更新，已停止后续写入")
        }
        expectedText = expected ?? now.text
        expectedSelection = now.selection
        expectedMarked = unspecifiedRange
        sentComposition = nil
    }

    /// Settle an owned composition from a coherent client receipt. The draft
    /// range and the committed document can use different coordinate origins;
    /// the original context snapshot is not a persistent document position.
    private func acknowledgeOwnedCommit(_ text: String, draftOrigin: Int?, expected: String?, allowUnverifiedDocument: Bool) throws {
        let generation = workGeneration
        let now = try client.snapshot()
        guard !isValidRange(now.markedRange) || now.markedRange.length == 0 else {
            throw CompositionError.unconfirmed("输入框尚未确认文字已定稿")
        }
        // A required full-body failure must stay terminal before an optional
        // sentence read can overwrite that read's diagnostic failure.
        if !allowUnverifiedDocument, let expected, now.text != expected {
            throw CompositionError.unconfirmed("输入框未确认本次文字更新，已停止后续写入")
        }
        let length = (text as NSString).length
        // A readable caret still participates in ownership checks. An absent
        // document range cannot turn a normal native commit into a failure.
        let requireCaret = !allowUnverifiedDocument || (client.compositionTextReadbackReliable && isValidRange(now.selection))
        let usableCaret = isValidRange(now.selection) && now.selection.length == 0 && now.selection.location >= length
        if requireCaret && !usableCaret {
            throw CompositionError.unconfirmed("输入框尚未提供定稿后的光标位置")
        }
        let range = usableCaret ? NSRange(location: now.selection.location - length, length: length) : unspecifiedRange
        let draftRange = draftOrigin.map { NSRange(location: $0, length: length) }
        let observedBody = usableCaret ? client.readBody(in: range, fallback: .before(length)) : nil
        let observed = observedBody?.text
        let confirmed = observed == text
        recordReadback(expected: text, observed: observed, selection: now.selection, marked: now.markedRange,
                       desiredSelection: draftRange.map { NSRange(location: NSMaxRange($0), length: 0) },
                       desiredMarked: unspecifiedRange)
        let originChanged = !usableCaret || (draftRange.map { $0 != range } ?? false)
        var confirmedRange = usableCaret && confirmed
        if originChanged && !text.isEmpty {
            // An IMK marked span can use a shifted origin even while selectedRange
            // already tracks the committed caret. A readable, overlapping draft
            // address is unambiguous only when it contains different text.
            confirmedRange = confirmedRange && draftRange.map { draft in
                guard let oldText = client.readIMKText(in: draft) else { return true }
                return oldText != text && observedBody?.source == .imk &&
                    expectedSelection == now.selection && NSIntersectionRange(draft, range).length > 0
            } == true
            if requireCaret && !confirmedRange {
                throw CompositionError.unconfirmed("输入框尚未确认定稿文字的位置")
            }
        }
        let live = client.probe()
        guard active, workGeneration == generation, (!requireCaret || live.selection == now.selection),
              !isValidRange(live.markedRange) || live.markedRange.length == 0 else {
            throw CompositionError.unconfirmed("输入框定稿状态正在更新")
        }
        // Keep a separate committed span, including in history. Never rewrite
        // the original snapshot to pretend it used the new coordinate system.
        // A stale/missing caret must not fail native dictation after the mark
        // ended. Unproven coordinates also must not authorize a later deletion.
        committedRange = allowUnverifiedDocument && text == raw && confirmedRange && live.selection == now.selection &&
            original.documentAccess && original.selectedText != nil ? range : nil
        committedRangeVerified = committedRange != nil
        committedBody = committedRangeVerified ? observedBody : nil
        documentVerified = original.complete && original.documentAccess && expected != nil && now.text == expected
        expectedText = originChanged ? now.text : (expected ?? now.text)
        expectedSelection = live.selection
        expectedMarked = unspecifiedRange
        sentComposition = nil
        if originChanged { client.discardContextHint() }
        readbackDiagnostics["ack_source"] = confirmedRange ? "committed_range" : "composition_end"
        readbackDiagnostics["caret_required"] = requireCaret
    }

    private func recordReadback(expected: String?, observed: String?, selection: NSRange, marked: NSRange,
                                desiredSelection: NSRange? = nil, desiredMarked: NSRange? = nil) {
        func numbers(_ range: NSRange) -> [Int] { isValidRange(range) ? [range.location, range.length] : [-1, -1] }
        readbackDiagnostics = ["expected_characters": expected.map { ($0 as NSString).length } ?? -1,
                               "observed_characters": observed.map { ($0 as NSString).length } ?? -1,
                               "text_matches": expected == observed,
                               "expected_selection": numbers(desiredSelection ?? expectedSelection),
                               "observed_selection": numbers(selection),
                               "expected_marked": numbers(desiredMarked ?? expectedMarked),
                               "observed_marked": numbers(marked)]
    }

    // AppKit clients backed by another process may return a stale read directly
    // after a successful write. Retry only the read on later run-loop ticks.
    private func awaitReadback(_ stage: String, check: @escaping () throws -> Void,
                               then continuation: @escaping () -> Void) {
        let generation = workGeneration
        let clientOperation = ["replace", "undo_replace", "edit_context"].contains(stage)
        let checked = { [unowned self] in
            client.clearTextReadFailure()
            if clientOperation {
                if !client.clientOperationDiagnostics.isEmpty { readbackDiagnostics = client.clientOperationDiagnostics }
                if stage == "edit_context" {
                    // Keep the verification evidence when recovery later
                    // replaces the general readback diagnostics.
                    editDiagnostics["verification"] = client.clientOperationDiagnostics
                }
                if let failure = client.clientOperationFailure { throw CompositionError.unconfirmed(failure) }
                if client.clientOperationPending { throw CompositionError.unconfirmed("正在等待输入框完成操作") }
            }
            try check()
        }
        do {
            try checked()
            guard workGeneration == generation, active || (phase == .error && stage == "recovery") else { return }
            continuation()
        } catch {
            guard workGeneration == generation, active || (phase == .error && stage == "recovery") else { return }
            if let failure = client.terminalTextReadFailure {
                stopOnError(CompositionError.interrupted(failure)); return
            }
            let liveGeometry = !client.compositionTextReadbackReliable &&
                ["mark", "composition_ownership", "selection_ownership"].contains(stage)
            let timeout = client.clientOperationPending ? 3.0 : (liveGeometry ? 1.0 : 0.5)
            pendingReadback = PendingReadback(deadline: clock() + timeout, stage: stage,
                                              check: checked, continuation: continuation, failure: error)
            onChanged?()
        }
    }

    func advanceReadback() {
        if phase == .error, pendingReadback == nil {
            // After the bounded recovery window only observe user/system
            // removal. Never resume a write just because a late read matches.
            guard hasComposition else { return }
            if clearCompositionIfAbsent(client.probe()) { onChanged?() }
            return
        }
        guard var pending = pendingReadback,
              active || (phase == .error && pending.stage == "recovery") else { return }
        guard clock() < pending.deadline else {
            pendingReadback = nil
            if pending.stage == "recovery" { onChanged?() }
            else if pending.stage == "selection_ownership" {
                interrupt("输入位置持续变化，本句已结束", commitIfOwned: false)
            }
            else { stopOnError(pending.failure) }
            return
        }
        let generation = workGeneration
        do {
            try pending.check()
            guard workGeneration == generation else { return }
            pendingReadback = nil
            pending.continuation()
            onChanged?()
            drainDeferredCommands()
        } catch {
            guard workGeneration == generation else { return }
            if let failure = client.terminalTextReadFailure {
                pendingReadback = nil; stopOnError(CompositionError.interrupted(failure)); return
            }
            pending.failure = error
            pendingReadback = pending
        }
    }

    private func withOwnership(_ continuation: @escaping () -> Void) {
        awaitReadback("ownership", check: { [unowned self] in try assertOwnership() }, then: continuation)
    }

    private func withCompositionOwnership(_ continuation: @escaping () -> Void) {
        if hasComposition || !client.compositionTextReadbackReliable {
            awaitReadback("composition_ownership", check: { [unowned self] in try assertCompositionOwnership() }, then: continuation)
        } else { withOwnership(continuation) }
    }

    private func drainDeferredCommands() {
        while active, pendingReadback == nil, !deferredCommands.isEmpty {
            let command = deferredCommands.removeFirst()
            switch command {
            case .update(let text, let final): performUpdate(text, final: final)
            case .failure(let message): performASRFailure(message)
            case .convert: performConvert()
            case .cancel:
                cancelPending = false
                performCancel()
            case .edit(let text, let revision, let error): performEdit(text: text, revision: revision, error: error)
            }
        }
    }

    private var compositionStart: Int? {
        if isValidRange(expectedMarked) { return expectedMarked.location }
        return isValidRange(original.selection) ? original.selection.location : nil
    }

    private func ownsSelection(_ selection: NSRange) -> Bool {
        if hasComposition, compositionSelectionStyle == .anchor, isValidRange(expectedMarked) {
            return selection == NSRange(location: expectedMarked.location, length: 0)
        }
        if selection == expectedSelection { return true }
        guard hasComposition, isValidRange(expectedMarked) else { return false }
        return selection == expectedMarked || selection == NSRange(location: NSMaxRange(expectedMarked), length: 0)
    }

    private func commitOwned(_ text: String, expected: String?, allowUnverifiedDocument: Bool = false, then continuation: @escaping () -> Void) {
        guard active else { return }
        let origin = compositionStart
        let generation = workGeneration
        sentComposition?.commitSent = true
        sendNativeWrite { client.commit(text) }
        guard active, workGeneration == generation else { return }
        hasComposition = false
        awaitReadback("commit", check: { [unowned self] in try acknowledgeOwnedCommit(text, draftOrigin: origin, expected: expected, allowUnverifiedDocument: allowUnverifiedDocument) }, then: continuation)
    }

    /// Partial and final updates share the same composition; final never presses Return.
    func setAutomaticProgress(_ stage: String, tasks: [String]) {
        guard automaticMode, !cancelPending, [.listening, .finishing, .editing].contains(phase),
              ["routing", "routed", "generating", "dictation", "route_failed", "dictation_failed"].contains(stage),
              tasks.count <= 6, tasks.allSatisfy({ ["modify", "insert", "polish", "format", "translate", "compose"].contains($0) }) else { return }
        automaticStage = stage
        automaticTasks = tasks
        onChanged?() // Presentation only: no phase, text, revision or ownership changes.
    }

    func setAutomaticTask(_ task: String) {
        guard automaticMode, !finalReceived, !cancelPending,
              [.listening, .finishing].contains(phase),
              ["dictation", "edit"].contains(task) else { return }
        automaticTask = task
        editRequested = task != "dictation"
    }

    func update(_ text: String, final: Bool) {
        guard [.listening, .finishing].contains(phase), !finalReceived, !cancelPending else { return }
        if final { finalReceived = true }
        if pendingReadback != nil {
            // Intermediate ASR revisions supersede each other, but never a final.
            if case .update(_, false)? = deferredCommands.last { deferredCommands.removeLast() }
            deferredCommands.append(.update(text, final))
            return
        }
        performUpdate(text, final: final)
    }

    private func performUpdate(_ text: String, final: Bool) {
        guard [.listening, .finishing].contains(phase), !cancelPending else { return }
        if final {
            withCompositionOwnership { [unowned self] in
                guard !cancelPending else { drainDeferredCommands(); return }
                writeUpdate(text, final: true)
            }
        } else {
            do { try assertCompositionOwnership(); writeUpdate(text, final: false) }
            catch { stopOnError(error) }
        }
    }

    private func writeUpdate(_ text: String, final: Bool) {
        guard active else { return }
        if text != raw || (!hasComposition && !text.isEmpty) {
            let start = compositionStart
            let generation = workGeneration
            sentComposition = start.map { SentComposition(range: NSRange(location: $0, length: (text as NSString).length), text: text) }
            sendNativeWrite { client.mark(text) }
            guard active, workGeneration == generation else { return }
            hasComposition = true
            hasModifiedText = true
            raw = text
            awaitReadback("mark", check: { [unowned self] in try acknowledgeComposition(start: start) }, then: { [unowned self] in finishUpdate(final: final) })
        } else { finishUpdate(final: final) }
    }

    private func finishUpdate(final: Bool) {
        guard active else { return }
        guard !cancelPending else { onChanged?(); drainDeferredCommands(); return }
        if final, hasComposition {
            withCompositionOwnership { [unowned self] in
                guard !cancelPending else { drainDeferredCommands(); return }
                if editRequested, original.selectedText != nil, canRemoveInstruction() {
                    // Keep the visible instruction until a model result exists.
                    // Cancelling while waiting simply commits this as dictation.
                    completeUpdate(final: true)
                } else {
                    commitOwned(raw, expected: dictatedText, allowUnverifiedDocument: true) { [unowned self] in completeUpdate(final: true) }
                }
            }
        } else { completeUpdate(final: final) }
    }

    private func canRemoveInstruction() -> Bool {
        if client.preparesEditContext {
            return hasComposition && isValidRange(expectedMarked) && original.selectedText != nil
        }
        guard editContextAvailable, let context = editOriginal, let dictated = dictatedEditText else { return false }
        if !client.compositionTextReadbackReliable {
            // The caller has just verified ownership of the live composition.
            // The IMK document cache need not contain that composition yet.
            // Removing our own mark is not a committed document replacement.
            // After the model returns, restore the original selection, then
            // verify the committed original before applying any model result.
            return hasComposition && isValidRange(expectedMarked) && original.selectedText != nil
        }
        // With only a readable window, insertion at its start can mimic a
        // successful replacement while leaving the old suffix behind. Without
        // whole-document proof, do not grant that ambiguous replacement.
        if !original.complete, context.range.length > 0,
           NSMaxRange(original.selection) == context.range.location { return false }
        let range = NSRange(location: context.range.location, length: (dictated as NSString).length)
        guard client.readText(in: range) == dictated else { return false }
        return !original.complete || (try? client.snapshot().text) == dictated
    }

    private func completeUpdate(final: Bool) {
        guard active else { return }
        error = ""
        if final {
            phase = .dictated
            if instructionRemoved, !editRequested { restoreDictation(); return }
            if editRequested, hasComposition { startEditing() }
            else if editRequested {
                editRequested = false
                error = "编辑原文校验未通过，未调用模型，已保留听写"
                if !cancelPending { onSettled?(phase.rawValue, raw) }
            }
            else if !cancelPending {
                onSettled?(phase.rawValue, raw)
                if !raw.isEmpty { onDictationCommitted?() }
            }
        }
        onChanged?()
        drainDeferredCommands()
    }

    func failASR(_ message: String) {
        guard [.listening, .finishing].contains(phase), !cancelPending else { return }
        finalReceived = true
        if pendingReadback != nil {
            deferredCommands = [.failure(message)]
            onFinishAudio?()
            return
        }
        performASRFailure(message)
    }

    private func performASRFailure(_ message: String) {
        withCompositionOwnership { [unowned self] in
            guard !cancelPending else { drainDeferredCommands(); return }
            let complete = { [unowned self] in
                revision += 1
                editRequested = false
                phase = .dictated
                error = message
                onFinishAudio?()
                if !cancelPending { onSettled?(phase.rawValue, raw) }
                onChanged?()
                drainDeferredCommands()
            }
            if hasComposition { commitOwned(raw, expected: dictatedText, allowUnverifiedDocument: true, then: complete) }
            else { complete() }
        }
    }

    func finish() {
        guard phase == .listening else { return }
        phase = .finishing
        onFinishAudio?()
        onChanged?()
    }

    /// Explicit handoff from an in-progress voice sentence to stroke input.
    /// The ordinary stroke start never invokes this method.
    func finishAsDictation() {
        if [.listening, .finishing].contains(phase) {
            editRequested = false
            revision += 1 // Late edit results cannot regain ownership.
            if raw.isEmpty {
                interrupt("已切换到笔画输入", commitIfOwned: false)
            } else {
                finish()
                onChanged?()
            }
        } else if phase == .editing {
            // Reuse the existing verified restoration of dictated text.
            cancel()
        }
    }

    func convert() {
        guard !cancelPending else { return }
        if automaticMode { finish(); return }
        guard isValidRange(original.textSelection) else {
            error = "当前输入框无法读取选区或原文，暂不能编辑，可继续听写"
            onChanged?()
            return
        }
        guard canEdit else {
            error = "请在文字还有下划线时右滑，确认本句为编辑指令"
            onChanged?()
            return
        }
        if [.listening, .finishing].contains(phase) {
            // Conversion ends audio immediately, even while a native write is
            // awaiting confirmation. The final cannot write until that ACK.
            error = ""
            editRequested = true
            phase = .finishing
            onFinishAudio?()
            onChanged?()
        }
    }

    private func performConvert() {
        convert()
    }

    var canSystemUndo: Bool {
        systemUndoTrial && historyReady && !systemUndoPending && !raw.isEmpty
    }

    /// The app owns undo grouping. A delivery receipt is only permission to
    /// offer a retry; the document is first checked when retry is requested.
    func systemUndo(deliver: (@escaping (String?) -> Void) -> Void) {
        guard canSystemUndo else { return }
        let offer = phase == .edited && instructionCaret != nil
        let restoreCaret = replacementUndoRange != nil && (phase == .edited || (phase == .dictated && polished))
        replacementUndoDeadline = nil
        let token = revision
        systemRetryOffered = false
        restoredEditInstruction = false
        systemUndoPending = true
        deliver { [weak self] failure in
            guard let self, self.systemUndoTrial, self.systemUndoPending, self.revision == token else { return }
            self.systemUndoPending = false
            self.revision += 1
            self.error = failure ?? ""
            if failure == nil {
                self.phase = .undone
                self.completedUndoRevision = self.revision
                self.editRequested = false
                self.systemRetryOffered = offer
                self.replacementUndoDeadline = restoreCaret ? self.clock() + 0.35 : nil
            }
            self.onChanged?()
        }
    }

    func retireSystemUndo() {
        replacementUndoRange = nil
        replacementUndoDeadline = nil
        systemUndoTrial = false
        hostUndoTag = nil
        systemUndoPending = false
        systemRetryOffered = false
    }

    // The OS key and its delivery receipt travel independently. Observe only
    // selection geometry after undo, until the editor restores the old span.
    func takeRestoredReplacementSelection() -> NSRange? {
        guard let deadline = replacementUndoDeadline, let range = replacementUndoRange else { return nil }
        guard clock() < deadline, phase == .undone else { replacementUndoDeadline = nil; return nil }
        let probe = client.probe()
        guard replacementUndoDeadline == deadline, clock() < deadline, probe.selection == range,
              !isValidRange(probe.markedRange) || probe.markedRange.length == 0 else { return nil }
        replacementUndoDeadline = nil
        replacementUndoRange = nil
        return range
    }

    var canRetryEdit: Bool {
        ((restoredEditInstruction && phase == .dictated) || (systemRetryOffered && phase == .undone))
            && historyReady && !systemUndoPending && !polished &&
            !raw.isEmpty && editRequestText != nil && dictatedEditText != nil
    }

    private var restoredInstructionRange: NSRange? {
        guard let caret = instructionCaret, isValidRange(caret), caret.length == 0 else { return nil }
        // Use the IMK insertion point, since an AX body can have a different origin.
        if client.editsPrefixOnly { return EditorReadScope.prefix(tail: 0).range(at: caret) }
        guard let before = dictatedEditText, let context = editOriginal else { return nil }
        return derivedEditBody(before, source: context, scope: nil).range
    }

    func retryEdit() {
        guard canRetryEdit, let source = editRequestText, let context = editOriginal,
              let before = dictatedEditText else { return }
        revision += 1
        let requestedRevision = revision
        let systemRetry = systemUndoTrial && systemRetryOffered
        systemRetryOffered = false
        retryingEdit = true
        editRequested = true
        phase = .editing
        error = ""
        // A historical instruction is committed text, never a new preedit.
        // Prove the complete saved scope before issuing another model request.
        awaitReadback("retry_ownership", check: { [unowned self] in
            let probe = client.probe()
            let proof = systemRetry
                ? derivedEditBody(before, source: context, scope: client.editsPrefixOnly ? .prefix(tail: 0) : nil)
                : (expectedEditBody ?? derivedEditBody(before, source: context, scope: client.editsPrefixOnly ? .prefix(tail: 0) : nil))
            let matchesPosition: Bool
            if systemRetry, let caret = instructionCaret, isValidRange(caret), caret.length == 0 {
                matchesPosition = probe.selection == caret || probe.selection == restoredInstructionRange
            } else { matchesPosition = !systemRetry && probe.selection == expectedSelection }
            guard matchesPosition, !isValidRange(probe.markedRange) || probe.markedRange.length == 0 else {
                throw CompositionError.interrupted("原文、指令或光标已变化，未重做编辑")
            }
            try client.validateBody(proof, stage: "retry_ownership")
            if systemRetry {
                expectedSelection = probe.selection
                expectedEditBody = proof
                expectedText = original.complete && !client.editsPrefixOnly ? dictatedText : nil
                instructionRemoved = false
            }
            if original.complete { try assertOwnership() }
        }, then: { [unowned self] in
            guard retryingEdit, editRequested, !cancelPending, revision == requestedRevision else { return }
            if expectedEditBody == nil { expectedEditBody = derivedEditBody(before, source: context, scope: client.editsPrefixOnly ? .prefix(tail: 0) : nil) }
            lastAppliedBody = nil
            if systemRetry { restoredEditInstruction = true }
            recordEditRequest(source)
            onEdit?(source, raw, revision)
            onChanged?()
        })
    }

    private func startEditing() {
        // Routed paths may create in a confirmed empty field. A missing source
        // remains unavailable for every mode; write-range checks are shared.
        guard let source = editRequestText, (automaticMode || routedEditMode || !source.isEmpty),
              !raw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            editRequested = false
            restoreDictation(error: editRequestText == nil ? (original.contextReadFailure ?? "当前输入框未提供光标前的完整原文，已保留听写") :
                (editRequestText?.isEmpty == true ? "光标前没有可编辑文字，已保留听写" : ""))
            return
        }
        revision += 1
        let requestedRevision = revision
        nativeUndoEligible = false
        phase = .editing
        withCompositionOwnership { [unowned self] in
            guard editRequested, !cancelPending, revision == requestedRevision else { drainDeferredCommands(); return }
            error = ""
            if systemUndoTrial, let before = dictatedEditText {
                commitOwned(raw, expected: dictatedText, allowUnverifiedDocument: true) { [unowned self] in
                    freshEditContext = true
                    guard editRequested, revision == requestedRevision, !cancelPending else { drainDeferredCommands(); return }
                    instructionCaret = isValidRange(expectedSelection) && expectedSelection.length == 0 ? expectedSelection : nil
                    expectedEditBody = derivedEditBody(before, source: editOriginal, scope: client.editsPrefixOnly ? .prefix(tail: 0) : nil)
                    recordEditRequest(source)
                    onEdit?(source, raw, revision)
                    onChanged?()
                }
                return
            }
            // Reading the initial IMK context is invisible. Treat it as a model
            // proposal only: native selection verifies the source after the
            // result arrives, before any candidate can replace the document.
            recordEditRequest(source)
            onEdit?(source, raw, revision)
            onChanged?()
        }
    }

    private func prepareFreshEditContext(candidate: String, revision requestedRevision: Int) {
        // This runs only after a model result. Keep the spoken instruction
        // visible until the verified selection is replaced in one native write.
        editDiagnostics["candidate_characters"] = candidate.utf16.count
        editDiagnostics["model_wait_ms"] = (clock() - editRequestStartedAt) * 1000
        let generation = workGeneration
        if hasComposition {
            if var sent = sentComposition { sent.commitSent = true; sentComposition = sent }
            sendNativeWrite { client.commit(raw) }
            guard active, workGeneration == generation else { return }
            hasComposition = false
            expectedMarked = unspecifiedRange
        }
        sendNativeWrite {
            client.prepareEditContext(instruction: raw, selectedText: original.selectedText ?? "",
                                      source: editOriginal, candidate: candidate)
        }
        guard active, workGeneration == generation else { return }
        awaitReadback("edit_context", check: { [unowned self] in
            guard let context = client.preparedEditContext else {
                throw CompositionError.unconfirmed("正在读取当前编辑原文")
            }
            original = context.original
            expectedEditBody = derivedEditBody(context.dictatedText, source: context.original.readableContext, scope: client.editsPrefixOnly ? .prefix(tail: 0) : nil)
            expectedText = nil
            expectedSelection = context.caret
            if systemUndoTrial { instructionCaret = context.caret }
            documentVerified = false
            freshEditContext = true
            committedRangeVerified = true
        }, then: { [unowned self] in
            guard editRequested, revision == requestedRevision else { drainDeferredCommands(); return }
            // The selected context ends at the instruction. Only an original
            // explicit selection can need restoring; untouched suffix stays in place.
            guard let result = editResult(candidate) else { return }
            let resultRange = NSRange(location: 0, length: (result as NSString).length)
            if let receipt = client.verifiedReplacement,
               (client.editsPrefixOnly ?
                    (receipt.range.location == resultRange.location && receipt.range.length == receipt.text.utf16.count) :
                    (receipt.range == resultRange && receipt.text == result)),
               let caret = client.verifiedReplacementCaret {
                expectedEditBody = receipt
                expectedSelection = caret
                committedRangeVerified = false
                replacementVerified = true
                completeEdit(receipt.text)
            } else if cancelPending {
                drainDeferredCommands()
            } else {
                // Keep one model request per instruction. A real source mismatch
                // cannot safely reuse its result; preserve dictation instead of
                // starting another model wait with the native preedit removed.
                revision += 1
                editRequested = false
                restoreDictation(error: "编辑原文读取不一致，已保留听写")
            }
        })
    }

    private func completeEdit(_ text: String) {
        if hostUndoTag != nil, let span = restoredInstructionRange, span.length > 0,
           instructionCaret?.location == NSMaxRange(span) {
            replacementUndoRange = span
        } else { replacementUndoRange = nil }
        retryingEdit = false
        restoredEditInstruction = false
        lastAppliedBody = expectedEditBody ?? derivedEditBody(text, source: editOriginal, scope: client.editsPrefixOnly ? .prefix(tail: original.selectedText?.utf16.count ?? 0) : nil)
        instructionRemoved = true
        phase = .edited
        error = ""
        if !cancelPending { onSettled?(phase.rawValue, text) }
        onChanged?()
        drainDeferredCommands()
    }

    private func withEditOwnership(stage: String = "edit_ownership", _ continuation: @escaping () -> Void) {
        awaitReadback("ownership", check: { [unowned self] in
            guard let context = editOriginal, let expected = expectedEditText else {
                throw CompositionError.unsupported("输入框未提供可校验的编辑原文")
            }
            let probe = client.probe()
            if client.preparesEditContext {
                // The native selection operation checks the original once at
                // the point of replacement. Do not query a stale IMK context
                // window again before that selection has refreshed it.
                guard probe.selection == expectedSelection,
                      !isValidRange(probe.markedRange) || probe.markedRange.length == 0 else {
                    throw CompositionError.interrupted("编辑光标已变化，未执行替换")
                }
                return
            }
            var proof = expectedEditBody ?? derivedEditBody(expected, source: context, scope: nil)
            if client.editsPrefixOnly { proof.readScope = .prefix(tail: instructionRemoved ? (original.selectedText?.utf16.count ?? 0) : 0) }
            let observed = try client.validateBody(proof, stage: stage).text
            recordReadback(expected: expected, observed: observed, selection: probe.selection, marked: probe.markedRange)
            guard observed == expected, probe.selection == expectedSelection,
                  !isValidRange(probe.markedRange) || probe.markedRange.length == 0 else {
                throw CompositionError.interrupted("编辑原文或光标已变化，未执行替换")
            }
            // When full context was available, keep the stronger full-document
            // check as well (including changes beyond the old end of text).
            if original.complete { try assertOwnership() }
        }, then: continuation)
    }

    // NSTextView can preserve a caret in the suffix and shift it by the edit's
    // UTF-16 delta instead of moving it to the replaced range's end. This is a
    // predicted position from the preflight, never an arbitrary readback caret.
    private func suffixCaret(afterReplacing range: NSRange, with text: String) -> Int? {
        guard expectedSelection.length == 0, isValidRange(expectedSelection),
              expectedSelection.location >= NSMaxRange(range) else { return nil }
        return expectedSelection.location - range.length + (text as NSString).length
    }

    private func replaceEditScope(with text: String, restoring: Bool = false, caret: Int? = nil, then continuation: @escaping () -> Void) {
        guard editContextAvailable, let context = editOriginal, let before = expectedEditText else { return }
        let validationStage = restoring ? "undo_edit_prewrite" : (retryingEdit ? "retry_prewrite" : "edit_prewrite")
        withEditOwnership(stage: validationStage + "_ownership") { [unowned self] in
            if cancelPending, !restoring { drainDeferredCommands(); return }
            let generation = workGeneration
            let range = NSRange(location: context.range.location, length: (before as NSString).length)
            let suffix = suffixCaret(afterReplacing: range, with: text)
            let restoredCaret = restoring ? original.textSelection.location + (raw as NSString).length : caret
            sendNativeWrite {
                if client.editsPrefixOnly {
                    client.replaceEditingPrefix(expectedEditBody!, with: text,
                        tail: instructionRemoved ? (original.selectedText?.utf16.count ?? 0) : 0,
                        restoringCaret: restoredCaret, stage: validationStage, preservedSource: context.source)
                } else { client.replaceEditing(range, with: text, restoringCaret: restoredCaret, baseline: expectedEditBody!, stage: validationStage) }
            }
            guard active, workGeneration == generation else { return }
            let result = NSRange(location: range.location, length: (text as NSString).length)
            awaitReadback("replace", check: { [unowned self] in
                let probe = client.probe()
                // The adapter already confirmed this exact write and its caret.
                // Re-reading the full document after caret motion can see a new
                // IMK context window, rather than the document just edited.
                let receipt = client.verifiedReplacement
                let native = client.editsPrefixOnly ? receipt : nil
                let verified = receipt?.range == result && receipt?.text == text
                let observed = native?.text ?? (verified ? text : client.readText(in: result))
                let caret = NSRange(location: restoredCaret ?? NSMaxRange(result), length: 0)
                let positioned = client.verifiedReplacementCaret
                recordReadback(expected: text, observed: observed, selection: probe.selection,
                               marked: probe.markedRange, desiredSelection: positioned ?? caret, desiredMarked: unspecifiedRange)
                guard (client.editsPrefixOnly ?
                       (native != nil && native!.range.location == result.location &&
                        native!.range.length == native!.text.utf16.count) : observed == text),
                      probe.selection == caret || positioned == probe.selection || suffix.map({ probe.selection == NSRange(location: $0, length: 0) }) == true,
                      !isValidRange(probe.markedRange) || probe.markedRange.length == 0 else {
                    throw CompositionError.unconfirmed("输入框尚未确认编辑结果")
                }
                if original.complete && !client.editsPrefixOnly && !verified {
                    guard try client.snapshot().text == text else {
                        throw CompositionError.unconfirmed("输入框尚未确认完整编辑结果")
                    }
                }
                expectedEditBody = native ?? observed.map { derivedEditBody($0, source: receipt, scope: client.editsPrefixOnly ? .prefix(tail: 0) : nil) }
                expectedText = original.complete && !client.editsPrefixOnly ? text : nil
                expectedSelection = probe.selection
                expectedMarked = unspecifiedRange
                documentVerified = original.complete && original.documentAccess && !client.editsPrefixOnly
                committedRangeVerified = false
                replacementVerified = true
            }, then: continuation)
        }
    }

    private func didRestoreDictation(undoingEdit: Bool) {
        if undoingEdit { completedUndoRevision = revision }
        if !cancelPending { onSettled?(phase.rawValue, raw) }
        onChanged?()
        drainDeferredCommands()
    }

    private func restoreDictation(error message: String = "") {
        let undoingEdit = phase == .edited
        if retryingEdit {
            // Model failure/cancel has not changed the restored instruction.
            // Keep it retryable without issuing another document write.
            retryingEdit = false
            editRequested = false
            phase = .dictated
            error = message
            didRestoreDictation(undoingEdit: undoingEdit)
            return
        }
        if freshEditContext, !instructionRemoved, lastAppliedText == nil {
            phase = .dictated
            editRequested = false
            error = message
            didRestoreDictation(undoingEdit: undoingEdit)
            return
        }
        if hasComposition {
            withCompositionOwnership { [unowned self] in
                commitOwned(raw, expected: dictatedText, allowUnverifiedDocument: true) { [unowned self] in
                    phase = .dictated
                    instructionRemoved = false
                    error = message
                    didRestoreDictation(undoingEdit: undoingEdit)
                }
            }
            return
        }
        guard let text = dictatedEditText else {
            stopOnError(CompositionError.unsupported("无法校验原听写内容，未执行恢复"))
            return
        }
        replaceEditScope(with: text, restoring: true) { [unowned self] in
            instructionRemoved = false
            phase = .dictated
            error = message
            // A fresh native replacement may refresh IMK's coordinate origin.
            // Retain that native span separately from the original AX context.
            let range = client.editsPrefixOnly
                ? NSRange(location: expectedSelection.location - raw.utf16.count, length: raw.utf16.count)
                : NSRange(location: original.selection.location, length: raw.utf16.count)
            let sentence = client.readBody(in: range, fallback: .before(raw.utf16.count),
                source: expectedEditBody?.source, stage: "undo_restored_sentence")
            committedRangeVerified = original.documentAccess && original.selectedText != nil &&
                isValidRange(range) && sentence?.text == raw
            committedBody = committedRangeVerified ? sentence : nil
            if let expectedEditBody {
                client.recordBodyValidation(stage: "undo_restored_sentence",
                    baseline: EditorTextRange(text: raw, range: range, source: expectedEditBody.source, readScope: .before(raw.utf16.count)),
                    observed: sentence, matches: sentence?.text == raw)
            }
            if committedRangeVerified { committedRange = range }
            if let failure = client.terminalTextReadFailure { stopOnError(CompositionError.interrupted(failure)); return }
            didRestoreDictation(undoingEdit: undoingEdit)
        }
    }

    private func replaceCommitted(range: NSRange, text: String, expected: String, then continuation: @escaping () -> Void) {
        guard canReplace else {
            stopOnError(CompositionError.unsupported("当前输入框不支持可靠的定稿文字恢复"))
            return
        }
        withOwnership { [unowned self] in
            // A model result still waiting for its preflight has not written
            // anything yet; a cancellation must win before that first write.
            if cancelPending, phase == .editing { drainDeferredCommands(); return }
            let generation = workGeneration
            let suffix = suffixCaret(afterReplacing: range, with: text)
            sendNativeWrite { client.undo(range, with: text, preferNative: nativeUndoEligible) }
            guard active, workGeneration == generation else { return }
            let caret = range.location + (text as NSString).length
            awaitReadback("replace", check: { [unowned self] in try acknowledge(expected: expected, caret: caret, alternateCaret: suffix) }, then: { [unowned self] in
                replacementVerified = true
                continuation()
            })
        }
    }

    var canPolish: Bool {
        !automaticMode && canSuggestReplacement
    }

    var canPolishPrevious: Bool {
        guard let record = previousDictation else { return false }
        return !automaticMode && historyReady && phase == .dictated && raw.isEmpty &&
            !hasModifiedText && !editRequested && error.isEmpty && expectedSelection == record.selection
    }

    func dictationForNextPolish(sourceUtteranceID: String?) -> CompositionUndoRecord? {
        if canPolishPrevious { return previousDictation }
        guard canPolish, committedRangeVerified, committedBody != nil, error.isEmpty,
              !restoredEditInstruction else { return nil }
        return undoRecord(sourceUtteranceID: sourceUtteranceID)
    }

    func verifiedPreviousDictation() -> CompositionUndoRecord? {
        guard canPolishPrevious, let record = previousDictation, let body = record.sentenceBody else { return nil }
        func ownsCaret() -> Bool {
            let probe = client.probe()
            return probe.selection == record.selection && (!isValidRange(probe.markedRange) || probe.markedRange.length == 0)
        }
        guard ownsCaret(), (try? client.validateBody(body, stage: "previous_polish")) != nil, ownsCaret(),
              canPolishPrevious else {
            previousDictation = nil
            if phase == .dictated {
                error = "无法确认上一句的文字或光标位置，已保留原文"
                onChanged?()
            }
            return nil
        }
        return record
    }

    var canSuggestReplacement: Bool {
        !restoringHistory && phase == .dictated && !polished && !editRequested && !hasComposition &&
            !awaitingReadback && !client.clientOperationPending && !raw.isEmpty &&
            (committedRangeVerified || canReplace)
    }

    // Use the cursor in the coordinate space belonging to the captured text.
    var beforeDictationCursor: String {
        let region = original.readableContext
        let full = original.text != nil
        guard let text = original.text ?? region?.text else { return "" }
        let offset = full ? original.selection.location : original.textSelection.location
        let start = full ? 0 : region!.range.location
        guard offset != NSNotFound, offset >= start, offset - start <= text.utf16.count else { return "" }
        let prefix = (text as NSString).substring(to: offset - start)
        return String(prefix.suffix(2400))
    }

    var previewSelection: NSRange { expectedSelection }

    func acceptSuggestion(_ text: String, originalText: String, revision expected: Int) {
        guard revision == expected, canSuggestReplacement, !cancelPending, raw == originalText,
              !text.isEmpty, text != raw else { return }
        if hostUndoTag != nil, isValidRange(sentenceRange), sentenceRange.length > 0,
           expectedSelection == NSRange(location: NSMaxRange(sentenceRange), length: 0) {
            replacementUndoRange = sentenceRange
        }
        revision += 1
        phase = .polishing
        polishRestoresRaw = true
        onChanged?()
        applyPolish(text: text, revision: revision, error: nil)
    }

    func polish(restoringRawOnUndo: Bool) {
        if automaticMode { return }
        guard canPolish else {
            if phase == .dictated && !polished {
                error = "当前输入框无法校验本句文字，暂不能润色"
                onChanged?()
            }
            return
        }
        revision += 1
        error = ""
        phase = .polishing
        polishRestoresRaw = restoringRawOnUndo
        onChanged?()
        withSentenceOwnership { [unowned self] in onPolish?(raw, revision) }
    }

    private var sentenceRange: NSRange {
        committedRange ?? NSRange(location: original.selection.location, length: (raw as NSString).length)
    }

    private func withSentenceOwnership(_ continuation: @escaping () -> Void) {
        let range = sentenceRange
        awaitReadback("polish_ownership", check: { [unowned self] in
            let probe = client.probe()
            guard probe.selection == expectedSelection,
                  !isValidRange(probe.markedRange) || probe.markedRange.length == 0 else {
                throw CompositionError.interrupted("本句文字或光标已变化，未执行润色")
            }
            try client.validateBody(committedBody ?? EditorTextRange(text: raw, range: range, readScope: .before(raw.utf16.count)), stage: "polish_ownership")
            if expectedText != nil { try assertOwnership() }
        }, then: continuation)
    }

    func applyPolish(text: String, revision incomingRevision: Int, error incomingError: String?) {
        guard phase == .polishing, revision == incomingRevision, !cancelPending, !awaitingReadback else { return }
        let text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if let incomingError, !incomingError.isEmpty {
            finishPolish(error: incomingError)
            return
        }
        guard !text.isEmpty else { finishPolish(error: "润色未返回正文，已保留听写"); return }
        let before = raw
        let complete = { [unowned self] in
            restoredEditInstruction = false
            polishOriginal = polishRestoresRaw ? before : nil
            polished = true
            finishPolish()
        }
        if before == text { withSentenceOwnership(complete) }
        else { replaceSentence(with: text, then: complete) }
    }

    private func replaceSentence(with text: String, then continuation: @escaping () -> Void) {
        withSentenceOwnership { [unowned self] in
            let range = sentenceRange
            let before = raw
            let generation = workGeneration
            let result = NSRange(location: range.location, length: (text as NSString).length)
            let nextDocument = expectedText.flatMap { document in
                isValidRange(range, length: (document as NSString).length)
                    ? (document as NSString).replacingCharacters(in: range, with: text) : nil
            }
            sendNativeWrite { client.replaceEditing(range, with: text, restoringCaret: NSMaxRange(result),
                baseline: committedBody ?? EditorTextRange(text: before, range: range, readScope: .before(before.utf16.count)), stage: "polish_prewrite") }
            guard active, workGeneration == generation else { return }
            awaitReadback("replace", check: { [unowned self] in
                let probe = client.probe()
                let receipt = client.verifiedReplacement
                let verified = receipt?.range == result && receipt?.text == text
                let body = verified ? receipt : client.readBody(in: result, fallback: .before(text.utf16.count))
                guard probe.selection == NSRange(location: NSMaxRange(result), length: 0),
                      !isValidRange(probe.markedRange) || probe.markedRange.length == 0,
                      body?.text == text else {
                    throw CompositionError.unconfirmed("输入框尚未确认润色结果")
                }
                if let nextDocument, !verified, try client.snapshot().text != nextDocument {
                    throw CompositionError.unconfirmed("输入框尚未确认润色后的完整内容")
                }
                raw = text
                expectedText = nextDocument
                expectedSelection = probe.selection
                expectedMarked = unspecifiedRange
                committedRange = result
                committedBody = body
                committedRangeVerified = true
                documentVerified = false // Undo only the confirmed sentence range.
                nativeUndoEligible = false
            }, then: continuation)
        }
    }

    private func finishPolish(error message: String = "", undone: Bool = false) {
        phase = .dictated
        revision += 1
        if undone { completedUndoRevision = revision }
        error = message
        if !cancelPending { onSettled?(phase.rawValue, raw) }
        onChanged?()
        drainDeferredCommands()
    }

    func applyEdit(text: String, revision incomingRevision: Int, error incomingError: String?) {
        guard phase == .editing, revision == incomingRevision, !cancelPending else { return }
        if pendingReadback != nil {
            // A second delivery of the same model result must not issue another write.
            if !deferredCommands.contains(where: { if case .edit = $0 { return true }; return false }), readbackStage != "replace" {
                deferredCommands.append(.edit(text, incomingRevision, incomingError))
            }
        } else { performEdit(text: text, revision: incomingRevision, error: incomingError) }
    }

    private func performEdit(text: String, revision incomingRevision: Int, error incomingError: String?) {
        guard phase == .editing, revision == incomingRevision, !cancelPending else { return }
        if let incomingError, !incomingError.isEmpty {
            revision += 1
            editRequested = false
            restoreDictation(error: incomingError)
            return
        }
        let apply = { [unowned self] in
            guard let result = editResult(text) else { return }
            replaceEditScope(with: result, caret: (text as NSString).length) { [unowned self] in
                completeEdit(expectedEditText ?? result)
            }
        }
        if retryingEdit { apply(); return }
        if client.preparesEditContext {
            if hasComposition {
                withCompositionOwnership { [unowned self] in
                    guard !cancelPending else { drainDeferredCommands(); return }
                    prepareFreshEditContext(candidate: text, revision: incomingRevision)
                }
            } else {
                withEditOwnership { [unowned self] in
                    guard !cancelPending else { drainDeferredCommands(); return }
                    prepareFreshEditContext(candidate: text, revision: incomingRevision)
                }
            }
            return
        }
        if hasComposition {
            awaitReadback("ownership", check: { [unowned self] in
                try assertCompositionOwnership()
                guard canRemoveInstruction(), original.selectedText != nil else {
                    throw CompositionError.unconfirmed("原文或指令尚未确认，未应用编辑结果")
                }
            }, then: { [unowned self] in
                guard !cancelPending, let selected = original.selectedText else { drainDeferredCommands(); return }
                commitOwned(selected, expected: original.text, allowUnverifiedDocument: true) { [unowned self] in
                    instructionRemoved = true
                    expectedEditBody = editOriginal
                    apply()
                }
            })
        } else {
            apply()
        }
    }

    func cancel() {
        guard active, !restoringHistory else { return }
        if hasComposition, original.selectedText == nil, [.listening, .finishing].contains(phase), !editRequested {
            error = "当前输入框无法读取原选中文字，暂不能撤销，可继续听写"
            onChanged?()
            return
        }
        if phase == .polishing, pendingReadback == nil || readbackStage == "polish_ownership" {
            clearDeferredWork()
            finishPolish()
            return
        }
        if phase == .dictated, hasModifiedText, !canReplace, !committedRangeVerified {
            error = "当前输入框无法校验本句文字，暂不能撤销"
            onChanged?()
            return
        }
        if phase == .finishing && editRequested {
            editRequested = false
            revision += 1
            onChanged?()
            return
        }
        if phase == .editing, pendingReadback == nil || ["ownership", "retry_ownership"].contains(readbackStage) {
            // No edit has written yet. Drop both the model revision and any
            // read-only preflight immediately, then restore the dictated text.
            clearDeferredWork()
            revision += 1
            editRequested = false
            restoreDictation()
            return
        }
        if pendingReadback != nil {
            guard !cancelPending else { return }
            if readbackStage == "edit_context" { client.discardEditCandidate() }
            cancelPending = true
            finalReceived = true
            deferredCommands = [.cancel]
            if [.listening, .finishing].contains(phase) { onFinishAudio?() }
            onChanged?()
            return
        }
        performCancel()
    }

    private func performCancel() {
        guard active else { return }
        if phase == .dictated, let before = polishOriginal {
            phase = .polishing
            onChanged?()
            let complete = { [unowned self] in
                polishOriginal = nil
                polished = false
                finishPolish(undone: true)
            }
            if before == raw { withSentenceOwnership(complete) }
            else { replaceSentence(with: before, then: complete) }
            return
        }
        if phase == .editing || phase == .edited {
            if phase == .edited { restoredEditInstruction = true }
            revision += 1
            editRequested = false
            restoreDictation()
            return
        }
        if phase == .dictated, hasModifiedText, !hasComposition, !canReplace, committedRangeVerified {
            undoCommittedRange()
            return
        }
        // Restoring the selection replaced by our live preedit only touches
        // that composition. Some clients cannot expose the full document
        // until the preedit ends, even though its range and text are readable.
        // Committed undo still goes through the whole-document check.
        withCompositionOwnership { [unowned self] in cancelOwned() }
    }

    private func undoCommittedRange() {
        guard let selected = original.selectedText, original.documentAccess else { return }
        let range = committedRange ?? NSRange(location: original.selection.location, length: (raw as NSString).length)
        awaitReadback("undo_ownership", check: { [unowned self] in
            let probe = client.probe()
            guard probe.selection == expectedSelection,
                  !isValidRange(probe.markedRange) || probe.markedRange.length == 0 else {
                throw CompositionError.interrupted("本句文字或光标已变化，未执行撤销")
            }
            try client.validateBody(committedBody ?? EditorTextRange(text: raw, range: range, readScope: .before(raw.utf16.count)), stage: "undo_sentence_ownership")
        }, then: { [unowned self] in
            let generation = workGeneration
            let suffix = suffixCaret(afterReplacing: range, with: selected)
            sendNativeWrite { client.undo(range, with: selected, preferNative: nativeUndoEligible,
                baseline: committedBody, restoredSource: original.readableContext?.source) }
            guard active, workGeneration == generation else { return }
            let restored = NSRange(location: range.location, length: (selected as NSString).length)
            awaitReadback("undo_replace", check: { [unowned self] in
                let probe = client.probe()
                let proof = EditorTextRange(text: selected, range: restored,
                    source: original.readableContext?.source ?? .imk, readScope: .before(selected.utf16.count))
                let observedBody = try client.validateBody(proof, stage: "undo_sentence_postwrite")
                let observed = observedBody.text
                recordReadback(expected: selected, observed: observed,
                               selection: probe.selection, marked: probe.markedRange,
                               desiredSelection: NSRange(location: NSMaxRange(restored), length: 0),
                               desiredMarked: unspecifiedRange)
                guard probe.selection == NSRange(location: NSMaxRange(restored), length: 0) ||
                      suffix.map({ probe.selection == NSRange(location: $0, length: 0) }) == true,
                      !isValidRange(probe.markedRange) || probe.markedRange.length == 0,
                      observed == selected else {
                    throw CompositionError.unconfirmed("输入框尚未确认本句撤销")
                }
                expectedSelection = probe.selection
                undoneBody = observedBody
            }, then: { [unowned self] in
                replacementVerified = true
                committedRangeVerified = false
                completeUndo()
            })
        })
    }

    private func cancelOwned() {
        do {
            error = ""
            if phase == .finishing && editRequested {
                // Audio remains ended. A late final is accepted as ordinary dictation.
                editRequested = false
                revision += 1
            } else if phase == .editing {
                revision += 1
                editRequested = false
                restoreDictation()
                return
            } else if phase == .edited {
                revision += 1
                editRequested = false
                restoreDictation()
                return
            } else {
                if hasComposition {
                    guard let selected = original.selectedText else {
                        throw CompositionError.unsupported("输入框未提供原选中文字，无法可靠撤销")
                    }
                    commitOwned(selected, expected: original.text) { [unowned self] in completeUndo() }
                    return
                } else if hasModifiedText {
                    guard let originalText = original.text, let selected = original.selectedText else {
                        throw CompositionError.unsupported("输入框未提供完整上下文，定稿后无法可靠撤销")
                    }
                    let speechRange = NSRange(location: original.selection.location, length: (raw as NSString).length)
                    replaceCommitted(range: speechRange, text: selected, expected: originalText) { [unowned self] in completeUndo() }
                    return
                }
                completeUndo()
            }
            onChanged?()
        } catch { stopOnError(error) }
    }

    private func completeUndo() {
        revision += 1
        if phase == .dictated { completedUndoRevision = revision }
        editRequested = false
        error = ""
        phase = .undone
        clearDeferredWork()
        onFinishAudio?()
        onSettled?(phase.rawValue, "")
        onChanged?()
    }

    @discardableResult
    func commitCompositionRequested() -> Bool {
        if phase == .error, hasComposition || awaitingReadback {
            // A real client lifecycle request takes precedence over the
            // bounded recovery. It must never trigger another cleanup write.
            interrupt("应用结束了当前输入组合", commitIfOwned: false)
            return true
        }
        // A client may flush its input context before any speech text exists.
        // That callback commits marked text; it is not an audio stop request.
        guard active, hasComposition else { return false }
        interrupt("应用结束了当前输入组合")
        return true
    }

    /// User input or lifecycle termination invalidates all asynchronous work first.
    /// Composition is only committed when it is still demonstrably ours.
    func interrupt(_ reason: String, commitIfOwned: Bool = true) {
        guard active || (phase == .error && (hasComposition || awaitingReadback)) else { return }
        let wasActive = active
        let wasAwaiting = awaitingReadback
        clearDeferredWork()
        revision += 1
        editRequested = false
        // A client read/write can synchronously call back into IMK. Make the
        // transaction terminal before cleanup so those callbacks cannot revive
        // it or recursively issue another commit.
        phase = .interrupted
        if wasActive && hasComposition && commitIfOwned && !sendingNativeWrite,
           sentComposition?.commitSent != true {
            do {
                if wasAwaiting {
                    guard let sent = sentComposition, !sent.text.isEmpty,
                          ownsSentComposition(client.probe(), sent: sent) else {
                        throw CompositionError.interrupted("尚未确认当前输入组合归属")
                    }
                } else { try assertCompositionOwnership() }
                sentComposition?.commitSent = true
                sendNativeWrite { client.commit(raw) }
            } catch { /* Never overwrite a user takeover to clean up composition. */ }
        }
        hasComposition = false
        sentComposition = nil
        error = reason
        onFinishAudio?()
        onInterrupted?(reason)
        onChanged?()
    }

    func checkSelection() {
        guard active, !systemUndoPending, !awaitingReadback, isValidRange(expectedSelection) else { return }
        if !client.compositionTextReadbackReliable {
            // A polled coordinate is not a user-input event. The remote client
            // can briefly regress to an old or unavailable range after an ACK.
            // Only the live marked range participates in ownership checks.
            // Completed text is validated again when an undo/edit is requested;
            // polling a cached caret must not retire a successful dictation.
            guard hasComposition else { return }
            awaitReadback("selection_ownership", check: { [unowned self] in
                try assertCompositionOwnership()
            }, then: {})
            return
        }
        let selection = client.selection()
        if isValidRange(selection), !ownsSelection(selection) {
            interrupt("光标或选区已变化，本句已结束", commitIfOwned: false)
        }
    }

    private func stopOnError(_ problem: Error) {
        guard active else { return }
        clearDeferredWork()
        if case CompositionError.unsupported(let message) = problem {
            error = message
            onChanged?()
            return
        }
        revision += 1
        editRequested = false
        phase = .error
        error = problem.localizedDescription
        beginErrorRecovery()
        onFinishAudio?()
        onInterrupted?(error)
        onChanged?()
    }

    private func clearCompositionIfAbsent(_ probe: CompositionProbe) -> Bool {
        guard !isValidRange(probe.markedRange) || probe.markedRange.length == 0 else { return false }
        hasComposition = false
        sentComposition = nil
        expectedMarked = unspecifiedRange
        return true
    }

    private func beginErrorRecovery() {
        guard sentComposition != nil else { return }
        // Error remains terminal for ASR and models. This is only a bounded,
        // one-time native commit of text proven to be our already-visible mark.
        awaitReadback("recovery", check: { [unowned self] in try recoverVisibleComposition() }, then: {})
    }

    private func recoverVisibleComposition() throws {
        let generation = workGeneration
        let probe = client.probe()
        guard phase == .error, workGeneration == generation else { return }
        if clearCompositionIfAbsent(probe) { return }
        guard let sent = sentComposition else {
            throw CompositionError.unconfirmed("当前输入组合无法确认归属，请手动完成或取消")
        }
        hasComposition = true
        recordReadback(expected: sent.text, observed: probe.markedText,
                       selection: probe.selection, marked: probe.markedRange,
                       desiredMarked: sent.range)
        // A prior commit may have completed with stale readback. Replaying it
        // would insert the same text twice once the actual mark has disappeared.
        guard !sent.commitSent else {
            throw CompositionError.unconfirmed("正在等待上一句输入组合结束")
        }
        guard ownsSentComposition(probe, sent: sent) else {
            throw CompositionError.unconfirmed("当前输入组合无法确认归属，请手动完成或取消")
        }
        sentComposition?.commitSent = true
        sendNativeWrite { client.commit(sent.text) }
        guard phase == .error, workGeneration == generation else { return }
        // No replacement, empty-string clearing, caret adjustment, or repeated
        // commit is used to force cleanup. Only confirm that this mark ended.
        if !clearCompositionIfAbsent(client.probe()) {
            throw CompositionError.unconfirmed("正在等待上一句输入组合结束")
        }
    }

    private func clearDeferredWork() {
        client.cancelClientOperation()
        workGeneration += 1
        pendingReadback = nil
        deferredCommands.removeAll()
        cancelPending = false
    }

    private func sendNativeWrite(_ operation: () -> Void) {
        let wasSending = sendingNativeWrite
        sendingNativeWrite = true
        defer { sendingNativeWrite = wasSending }
        operation()
    }

    private func ownsSentComposition(_ probe: CompositionProbe, sent: SentComposition) -> Bool {
        let anchor = NSRange(location: sent.range.location, length: 0)
        let end = NSRange(location: NSMaxRange(sent.range), length: 0)
        let selectionMatches: Bool
        switch compositionSelectionStyle {
        case .anchor: selectionMatches = probe.selection == anchor
        case .standard: selectionMatches = probe.selection == end || probe.selection == sent.range
        case .unknown: selectionMatches = probe.selection == anchor || probe.selection == end || probe.selection == sent.range
        }
        return isValidRange(sent.range) && probe.markedRange == sent.range &&
            (!client.compositionTextReadbackReliable || (probe.markedText == sent.text && selectionMatches))
    }
}

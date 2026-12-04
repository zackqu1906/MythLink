// Execute the production controller against reentrant, local IMK endpoints.
// Only the OS controller base and panel are replaced; no application is touched.
import AppKit
import InputMethodKit
import Carbon

class IMKInputController: NSObject {
    static var onActivate: (() -> Void)?
    func activateServer(_ sender: Any!) { let callback = Self.onActivate; Self.onActivate = nil; callback?() }
    func deactivateServer(_ sender: Any!) {}
    func inputControllerWillClose() {}
    func hidePalettes() {}
    func menu() -> NSMenu! { nil }
    func mark(forStyle style: Int, at range: NSRange) -> [AnyHashable: Any]! {
        [NSAttributedString.Key.underlineStyle: NSUnderlineStyle.double.rawValue]
    }
    func recognizedEvents(_ sender: Any!) -> Int { 0 }
    func client() -> IMKTextInput? { nil }
}
final class ActionPanel {
    var onFinish: (() -> Void)?
    static var sentCount = 0
    func showSent() { Self.sentCount += 1 }
    func showNotice(_ text: String) {}
    static var displayedHints = VoiceHudBindings()
    static var displayedAppearance = VoiceHudAppearance()
    var onCancel: (() -> Void)?
    var onConvert: (() -> Void)?
    var needsPosition: Bool { false }
    var positioningDiagnostics: [String: Any] { [:] }
    func hide() {}
    func configureGestureHints(_ hints: VoiceHudBindings) { Self.displayedHints = hints }
    func configureAppearance(_ value: VoiceHudAppearance) { Self.displayedAppearance = value }
    func update(_ session: CompositionSession, historyDepth: Int, redoAvailable: Bool = false, redoEnabled: Bool = true,
                retryAvailable: Bool = false, historyActionMode: String = "next", manualPolish: Bool = true) {}
    var onPosition: (([Double]) -> Void)?
    func position(caret: NSRect?, clientLevel: Int32) {}
}
final class StrokeCandidatePanel {
    static let punctuationSymbols = ["，", "。", "？", "、", "“", "”", "；", "《", "》", "！", "（", "）", "……", "——", "："]
    static var visible = false
    static var canShow = true
    static var lastTrace: [[Double]] = []
    var exitGestureLabel = "响指"
    var tapHint = ""
    var needsPosition: Bool { false }
    var isVisible: Bool { Self.visible && Self.canShow }
    func hide() { Self.visible = false; Self.lastTrace = [] }
    func update(code: String, candidates: [String], selected: Int, glyphs: [[String: String]] = []) { Self.visible = true }
    func selection(phase: String, progress: Double, direction: String,
                   origin: [Double], points: [[Double]], selectDistance: Double,
                   clearArmed: Bool = false, clearDistance: Double = 30, clearProgress: Double = 0,
                   correctionArmed: Bool = false, correctionProgress: Double = 0,
                   punctuationPull: [String: Any] = [:]) {}
    func correction(enabled: Bool, text: String, message: String, busy: Bool, canUndo: Bool) {}
    func position(caret: NSRect?, clientLevel: Int32) {}
    func trace(points: [[Double]], finished: Bool, style: [String: Any]) { Self.lastTrace = points }
}
final class LocalClient: NSObject, IMKTextInput {
    var onBundle: (() -> Void)?
    var onRead: (() -> Void)?
    var onInsert: (() -> Void)?
    var reads = 0
    var substringReads = 0
    var writes = 0
    var lastReplacement: (String, NSRange)?
    var markedReads = 0
    var text = ""
    var selection = NSRange(location: 0, length: 0)
    var marked = unspecifiedRange
    var testCaret: NSRect = .zero
    var hideDocumentRanges = false
    var bundle = "test.activation"
    func bundleIdentifier() -> String! { let f = onBundle; onBundle = nil; f?(); return bundle }
    func selectedRange() -> NSRange { reads += 1; let f = onRead; onRead = nil; f?(); return hideDocumentRanges ? unspecifiedRange : selection }
    func markedRange() -> NSRange { markedReads += 1; return hideDocumentRanges ? unspecifiedRange : marked }
    func length() -> Int { hideDocumentRanges ? Int(Int32.max) : (text as NSString).length }
    func string(from range: NSRange, actualRange: NSRangePointer!) -> String! {
        substringReads += 1
        guard !hideDocumentRanges, range.length > 0, isValidRange(range, length: (text as NSString).length) else {
            actualRange?.pointee = NSRange(location: 0, length: 0); return nil
        }
        actualRange?.pointee = range
        return (text as NSString).substring(with: range)
    }
    func insertText(_ string: Any!, replacementRange range: NSRange) {
        writes += 1
        let target = isValidRange(range) ? range : (isValidRange(marked) ? marked : selection)
        if !isValidRange(marked), target.length > 0 { lastReplacement = (text, target) }
        let value = string as! String
        text = (text as NSString).replacingCharacters(in: target, with: value)
        selection = NSRange(location: target.location + (value as NSString).length, length: 0)
        marked = unspecifiedRange
        let f = onInsert; onInsert = nil; f?()
    }
    func setMarkedText(_ string: Any!, selectionRange: NSRange, replacementRange: NSRange) {
        writes += 1
        let target = isValidRange(replacementRange) ? replacementRange : (isValidRange(marked) ? marked : selection)
        let value = (string as? NSAttributedString)?.string ?? (string as! String)
        text = (text as NSString).replacingCharacters(in: target, with: value)
        marked = value.isEmpty ? unspecifiedRange : NSRange(location: target.location, length: (value as NSString).length)
        selection = NSRange(location: target.location + selectionRange.location, length: selectionRange.length)
    }
    func attributedSubstring(from range: NSRange) -> NSAttributedString! { nil }
    func characterIndex(for point: NSPoint, tracking mode: IMKLocationToOffsetMappingMode, inMarkedRange: UnsafeMutablePointer<ObjCBool>!) -> Int { NSNotFound }
    func attributes(forCharacterIndex index: Int, lineHeightRectangle: UnsafeMutablePointer<NSRect>!) -> [AnyHashable: Any]! {
        lineHeightRectangle?.pointee = testCaret
        return [:]
    }
    func validAttributesForMarkedText() -> [Any]! { [] }
    func overrideKeyboard(withKeyboardNamed name: String!) { fatalError("must not switch input sources") }
    func selectMode(_ identifier: String!) { fatalError("must not switch input sources") }
    func supportsUnicode() -> Bool { true }
    func windowLevel() -> Int32 { 0 }
    func supportsProperty(_ property: TSMDocumentPropertyTag) -> Bool { !hideDocumentRanges }
    func uniqueClientIdentifierString() -> String! { UUID().uuidString }
    var omitsCaretActualRange = false
    func firstRect(forCharacterRange range: NSRange, actualRange: NSRangePointer!) -> NSRect {
        if testCaret != .zero, !omitsCaretActualRange { actualRange?.pointee = range }
        return testCaret
    }
}
// Use the real controller and transport without consulting another app's AX tree.
final class LocalPrefixSelection: PrefixSelectionDriver {
    let editor: LocalClient
    var afterSelecting: ((NSRange) -> Void)?
    init(_ editor: LocalClient) { self.editor = editor }
    var metadata: [String: Any] { [:] }
    func begin(_ operation: String) {}
    func record(_ event: [String: Any]) {}
    func validateTarget(current: () -> Bool) -> Bool { current() }
    func readSelection(current: () -> Bool) -> NSRange? { current() ? editor.selection : nil }
    func select(_ range: NSRange, from caret: NSRange, current: () -> Bool) -> PrefixSelectionAttempt {
        guard current(), editor.selection == caret,
              isValidRange(range, length: editor.text.utf16.count) else { return .uncertain("target_changed") }
        editor.selection = range
        afterSelecting?(range)
        print("SELECTED_RANGE=\(range.location),\(range.length)")
        return .submitted
    }
}
func check(_ condition: @autoclosure () -> Bool, _ message: String) { if !condition() { fputs("FAIL: \(message)\n", stderr); exit(1) } }
func currentClientID(_ controller: ProxiMicInputController) -> String {
    Mirror(reflecting: controller).children.first { $0.label == "currentClientID" }!.value as! String
}
func drainActivation() {
    RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.10))
}
func firstSentence(_ controller: ProxiMicInputController, _ client: LocalClient) {
    let id = currentClientID(controller)
    controller.receive(["type": "begin", "client_id": id, "utterance_id": "first", "seq": 1])
    controller.receive(["type": "update", "client_id": id, "utterance_id": "first", "seq": 2, "text": "第一", "final": false])
    controller.receive(["type": "update", "client_id": id, "utterance_id": "first", "seq": 3, "text": "第一句话", "final": true])
    check(client.text == "第一句话" && !isValidRange(client.marked), "first Tap did not stream and commit")
}

func currentSession(_ controller: ProxiMicInputController) -> CompositionSession? {
    (Mirror(reflecting: controller).children.first { $0.label == "sessionLifetime" }!.value as! CompositionSessionLifetime).current
}

func suspendSentence(_ controller: ProxiMicInputController, token: String = "return-source") {
    controller.receive(["type": "suspend_input", "client_id": currentClientID(controller),
        "utterance_id": "first", "seq": 4, "token": token, "revision": currentSession(controller)!.revision])
}

// Local clients do not belong to the desktop's foreground application.
IMEService.shared.activationForegroundPID = { ProcessInfo.processInfo.processIdentifier }

#if canImport(CRime)
func runRimeSmoke(sharedData: URL, userData: URL) {
    let app = NSApplication.shared
    let vocabulary = userData.appendingPathComponent("hotwords.json")
    var vocabularySource = vocabulary
    guard let runtime = RimeRuntime(sharedDataDirectory: sharedData, userDataDirectory: userData,
                                    vocabulary: { vocabularySource }) else {
        check(false, "could not initialize the isolated Rime runtime")
        return
    }
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.makeKeyboardSession = { RimeSession(runtime: runtime) }
    client.text = "前后"
    client.selection = NSRange(location: 1, length: 0)
    controller.activateServer(client)
    drainActivation()

    func key(_ characters: String, _ code: Int, modifiers: NSEvent.ModifierFlags = []) -> Bool {
        let event = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: modifiers,
                                     timestamp: 0, windowNumber: 0, context: nil, characters: characters,
                                     charactersIgnoringModifiers: characters, isARepeat: false, keyCode: UInt16(code))!
        return controller.handle(event, client: client)
    }
    func modifier(_ code: Int, _ flags: CGEventFlags, _ timestamp: UInt64) {
        let event = CGEvent(keyboardEventSource: nil, virtualKey: UInt16(code), keyDown: true)!
        event.type = .flagsChanged
        event.flags = flags
        event.timestamp = timestamp
        check(!controller.handle(NSEvent(cgEvent: event)!, client: client), "Rime intercepted a modifier event")
    }
    func type(_ keys: [(String, Int)]) {
        for (letter, code) in keys { check(key(letter, code), "Rime did not consume \(letter)") }
    }
    func selectMode(_ tag: Int) {
        guard let item = controller.menu()?.items.first(where: { $0.tag == tag && $0.action != nil }),
              let action = item.action else {
            check(false, "Rime mode \(tag) missing from input source menu")
            return
        }
        let command: NSDictionary = [kIMKCommandMenuItemName: item, kIMKCommandClientName: client]
        check(app.sendAction(action, to: item.target, from: command), "Rime mode \(tag) menu action failed")
    }

    let nihao = [("n", 45), ("i", 34), ("h", 4), ("a", 0), ("o", 31)]
    selectMode(0)
    func candidatePanel() -> NSPanel? {
        app.windows.first { $0 is NSPanel && $0.isVisible } as? NSPanel
    }
    func candidateRows(_ panel: NSPanel?) -> NSStackView? {
        panel?.contentView?.subviews.compactMap { $0 as? NSStackView }.first
    }
    func languageHUD() -> NSPanel? {
        app.windows.first { $0.identifier?.rawValue == "mythlink-rime-language-hud" && $0.isVisible } as? NSPanel
    }
    func expectLanguageHUD(_ title: String) {
        guard client.testCaret != .zero else { return }
        guard let hud = languageHUD() else { check(false, "language HUD did not show \(title)"); return }
        let labels = hud.contentView?.subviews.compactMap { ($0 as? NSTextField)?.stringValue }
        check(labels == [title], "language HUD did not display only \(title)")
        check(hud.ignoresMouseEvents && !hud.canBecomeKey && !hud.isKeyWindow, "language HUD could take editor focus")
        check(hud.frame.minX >= client.testCaret.maxX && hud.frame.maxY <= client.testCaret.minY,
              "language HUD did not sit below and to the right of the caret")
    }
    func waitForLanguageHUDToHide() {
        let deadline = Date(timeIntervalSinceNow: 1.2)
        while languageHUD() != nil && Date() < deadline {
            _ = RunLoop.current.run(mode: .default, before: min(deadline, Date(timeIntervalSinceNow: 0.04)))
        }
        check(languageHUD() == nil, "language HUD did not dismiss")
    }
    let savedLayout = RimeKeyboardPreferences.layout
    let savedFontSize = RimeKeyboardPreferences.fontSize
    let pageMinusPlusKey = "MythlinkRimePageMinusPlus", pageBracketsKey = "MythlinkRimePageBrackets"
    let secondThirdKey = "MythlinkRimeSelectSecondThird", fourthFifthKey = "MythlinkRimeSelectFourthFifth"
    let asciiPunctuationKey = "MythlinkRimeASCIIPunctuation"
    let shortcutKeys = ["MythlinkRimeEnglishToggleEnabled", "MythlinkRimeEnglishShortcut",
                        "MythlinkRimePageShortcut", "MythlinkRimeCandidateShortcut",
                        pageMinusPlusKey, pageBracketsKey, secondThirdKey, fourthFifthKey, asciiPunctuationKey]
    let priorShortcuts = shortcutKeys.map { UserDefaults.standard.object(forKey: $0) }
    shortcutKeys.forEach { UserDefaults.standard.removeObject(forKey: $0) }
    check(RimeKeyboardPreferences.englishShortcut == .shift, "a fresh English shortcut should be Shift")
    defer {
        RimeKeyboardPreferences.layout = savedLayout
        RimeKeyboardPreferences.fontSize = savedFontSize
        for (key, value) in zip(shortcutKeys, priorShortcuts) { UserDefaults.standard.set(value, forKey: key) }
    }
    if let frame = NSScreen.main?.visibleFrame {
        client.testCaret = NSRect(x: frame.midX, y: frame.midY, width: 1, height: 18)
        RimeKeyboardPreferences.layout = .vertical
        RimeKeyboardPreferences.fontSize = 13
        type(Array(nihao.prefix(2)))
        check(candidateRows(candidatePanel())?.orientation == .vertical, "candidate panel ignored vertical layout")
        RimeKeyboardPreferences.layout = .horizontal
        RimeKeyboardPreferences.fontSize = 18
        type(Array(nihao.dropFirst(2)))
    } else {
        type(nihao)
    }
    check(isValidRange(client.marked) && !controller.permitsContextKey, "pinyin did not own native preedit")
    if client.testCaret == .zero {
        check(key(" ", 49), "pinyin did not consume space")
    } else {
        let panel = candidatePanel()
        let rows = candidateRows(panel)
        let first = rows?.arrangedSubviews.first as? NSButton
        check(rows?.orientation == .horizontal, "candidate panel ignored horizontal layout")
        check(first?.title.hasSuffix("你好") == true, "pinyin candidate panel did not show its first candidate")
        let title = first?.attributedTitle
        let font = title.flatMap { $0.attribute(.font, at: $0.length - 1, effectiveRange: nil) as? NSFont }
        check(font?.pointSize == 18, "candidate panel ignored the font size")
        first?.performClick(nil)
        check(panel?.isVisible == false, "candidate panel stayed visible after mouse selection")
        client.testCaret = .zero
        print("PASS AppKit Rime candidate layouts, font size and mouse selection")
    }
    check(client.text == "前你好后" && !isValidRange(client.marked), "pinyin commit misplaced text: \(client.text)")

    selectMode(1)
    type([("w", 13), ("q", 12), ("i", 34), ("y", 16)])
    check(key("1", 18), "Wubi did not consume its candidate selection key")
    check(client.text == "前你好你后" && !isValidRange(client.marked), "Wubi commit failed: \(client.text)")

    selectMode(2)
    type([("n", 45), ("i", 34), ("h", 4), ("c", 8)])
    check(key(" ", 49), "double pinyin did not consume space")
    check(client.text == "前你好你你好后" && !isValidRange(client.marked), "double pinyin commit failed: \(client.text)")

    let toggle: NSEvent.ModifierFlags = [.control, .shift]
    if let frame = NSScreen.main?.visibleFrame {
        client.testCaret = NSRect(x: frame.midX, y: frame.midY, width: 1, height: 18)
    }
    UserDefaults.standard.set(false, forKey: "MythlinkRimeEnglishToggleEnabled")
    check(RimeKeyboardPreferences.englishShortcut == .disabled && !key(" ", 49, modifiers: toggle)
          && RimeKeyboardMode.current == .doublePinyin && languageHUD() == nil,
          "disabled legacy English shortcut changed the input mode")
    RimeKeyboardPreferences.englishShortcut = .controlShiftSpace
    check(RimeKeyboardPreferences.englishShortcut == .controlShiftSpace, "legacy setting overrode an explicit shortcut")
    UserDefaults.standard.removeObject(forKey: "MythlinkRimeEnglishShortcut")
    UserDefaults.standard.set(true, forKey: "MythlinkRimeEnglishToggleEnabled")
    check(key(" ", 49, modifiers: toggle), "Chinese-to-English shortcut was not consumed")
    expectLanguageHUD("英文")
    let writes = client.writes
    check(!key("a", 0) && client.writes == writes, "English mode intercepted normal typing")
    check(languageHUD() == nil, "language HUD remained visible after typing")
    check(key(" ", 49, modifiers: toggle), "English-to-Chinese shortcut was not consumed")
    expectLanguageHUD("中文")
    waitForLanguageHUDToHide()
    UserDefaults.standard.removeObject(forKey: "MythlinkRimeEnglishToggleEnabled")
    modifier(kVK_Shift, [], 0)
    check(controller.recognizedEvents(client) & Int(NSEvent.EventTypeMask.flagsChanged.rawValue) != 0,
          "Rime did not request modifier events from IMK")
    modifier(kVK_Shift, .maskShift, 1_000_000_000)
    modifier(kVK_Shift, [], 1_100_000_000)
    check(RimeKeyboardMode.current == .english, "a plain Shift tap did not switch to English")
    expectLanguageHUD("英文")
    modifier(kVK_Shift, .maskShift, 2_000_000_000)
    check(!key("A", kVK_ANSI_A, modifiers: .shift), "Rime intercepted uppercase English typing")
    modifier(kVK_Shift, [], 2_100_000_000)
    check(RimeKeyboardMode.current == .english, "Shift+letter switched the input mode")
    modifier(kVK_Shift, .maskShift, 3_000_000_000)
    modifier(kVK_Control, [.maskShift, .maskControl], 3_050_000_000)
    check(!key(" ", kVK_Space, modifiers: toggle), "Shift mode still intercepted Control+Shift+Space")
    modifier(kVK_Control, .maskShift, 3_100_000_000)
    modifier(kVK_Shift, [], 3_150_000_000)
    check(RimeKeyboardMode.current == .english, "a modifier chord switched the input mode")
    modifier(kVK_Shift, .maskShift, 4_000_000_000)
    modifier(kVK_Shift, [], 5_000_000_000)
    check(RimeKeyboardMode.current == .english, "holding Shift switched the input mode")
    modifier(kVK_RightShift, .maskShift, 6_000_000_000)
    modifier(kVK_RightShift, [], 6_100_000_000)
    check(RimeKeyboardMode.current == .doublePinyin, "right Shift did not restore the last Chinese schema")
    expectLanguageHUD("中文")
    RimeKeyboardPreferences.englishShortcut = .disabled
    modifier(kVK_Shift, .maskShift, 7_000_000_000)
    modifier(kVK_Shift, [], 7_100_000_000)
    check(RimeKeyboardMode.current == .doublePinyin, "disabled Shift tap switched the input mode")
    if client.testCaret != .zero {
        let validCaret = client.testCaret
        selectMode(1)
        check(languageHUD() == nil, "changing Chinese schemes displayed a language HUD")
        selectMode(3)
        expectLanguageHUD("英文")
        let click = NSEvent.mouseEvent(with: .leftMouseDown, location: .zero, modifierFlags: [], timestamp: 0,
            windowNumber: 0, context: nil, eventNumber: 0, clickCount: 1, pressure: 1)!
        check(!controller.handle(click, client: client) && languageHUD() == nil,
              "language HUD stayed visible or intercepted a mouse click")
        client.testCaret = .zero
        selectMode(2)
        check(languageHUD() == nil, "language HUD appeared with no usable caret")
        client.testCaret = validCaret
        selectMode(3)
        expectLanguageHUD("英文")
        let service = IMEService.shared
        let previousForeground = service.activationForegroundPID
        service.activationForegroundPID = { 0 }
        drainActivation()
        service.activationForegroundPID = previousForeground
        check(languageHUD() == nil, "language HUD stayed visible after foreground focus moved")
        selectMode(2)
        expectLanguageHUD("中文")
        controller.hidePalettes()
        check(languageHUD() == nil, "language HUD ignored the native palette dismissal")
        client.testCaret = .zero
        print("PASS AppKit language HUD text, caret placement, timeout, continued input and focus loss")
    }
    selectMode(0)
    type(nihao)
    check(key("\u{1b}", 53), "Rime did not consume Escape while composing")
    check(client.text == "前你好你你好后" && !isValidRange(client.marked), "Escape left unconfirmed keyboard text")
    check(!key("c", 8, modifiers: .command), "Rime intercepted the app's copy shortcut")

    if let reference = RimeSession(runtime: runtime), reference.selectSchema(.pinyin) {
        let defaults = UserDefaults.standard
        check(RimeKeyboardPreferences.pageMinusPlus && !RimeKeyboardPreferences.pageBrackets
            && !RimeKeyboardPreferences.selectSecondThird && !RimeKeyboardPreferences.selectFourthFifth,
            "independent shortcuts did not use their defaults")
        defaults.set("brackets", forKey: "MythlinkRimePageShortcut")
        defaults.set("punctuation", forKey: "MythlinkRimeCandidateShortcut")
        check(RimeKeyboardPreferences.pageMinusPlus && RimeKeyboardPreferences.pageBrackets
            && RimeKeyboardPreferences.selectSecondThird && RimeKeyboardPreferences.selectFourthFifth,
            "legacy shortcuts did not migrate")
        defaults.set(false, forKey: pageBracketsKey)
        defaults.set(false, forKey: secondThirdKey)
        check(!RimeKeyboardPreferences.pageBrackets && !RimeKeyboardPreferences.selectSecondThird
            && RimeKeyboardPreferences.selectFourthFifth, "explicit false did not override the legacy shortcut")

        typealias Key = (String, Int, NSEvent.ModifierFlags)
        let shi = [("s", kVK_ANSI_S), ("h", kVK_ANSI_H), ("i", kVK_ANSI_I)]
        let minus: Key = ("-", kVK_ANSI_Minus, []), plus: Key = ("+", kVK_ANSI_Equal, .shift)
        let equal: Key = ("=", kVK_ANSI_Equal, []), keypadPlus: Key = ("+", kVK_ANSI_KeypadPlus, .numericPad)
        let keypadMinus: Key = ("-", kVK_ANSI_KeypadMinus, .numericPad)
        let left: Key = ("[", kVK_ANSI_LeftBracket, []), right: Key = ("]", kVK_ANSI_RightBracket, [])
        let pageUp: Key = ("", kVK_PageUp, []), pageDown: Key = ("", kVK_PageDown, [])
        let second: Key = ("；", kVK_ANSI_Semicolon, []), third: Key = ("‘", kVK_ANSI_Quote, [])
        let fourth: Key = ("，", kVK_ANSI_Comma, []), fifth: Key = ("。", kVK_ANSI_Period, [])
        let number: Key = ("1", kVK_ANSI_1, []), space: Key = (" ", kVK_Space, [])
        let originalText = client.text, originalSelection = client.selection

        func resetEditor() {
            client.text = originalText
            client.selection = originalSelection
        }
        func press(_ stroke: Key) -> Bool {
            key(stroke.0, stroke.1, modifiers: stroke.2)
        }
        func referenceCandidates(secondPage: Bool) -> [String] {
            reference.clear()
            var candidates: [String] = []
            for letter in "shi".utf8 { candidates = reference.processKey(Int32(letter)).composition?.candidates ?? [] }
            if secondPage {
                let next = reference.processKey(0xff56).composition?.candidates ?? []
                check(!next.isEmpty && next != candidates, "pinyin fixture did not produce a second candidate page")
                return next
            }
            return candidates
        }

        for preference in [pageMinusPlusKey, pageBracketsKey, secondThirdKey, fourthFifthKey] {
            defaults.set(true, forKey: preference)
        }
        for (pages, choice, index, useSecondPage) in [
            ([plus], second, 1, true),
            ([right, minus], third, 2, false),
            ([plus, left], fourth, 3, false),
            ([keypadPlus, keypadMinus, equal], fifth, 4, true),
            ([pageDown, pageUp], number, 0, false),
            ([], space, 0, false)
        ] {
            let candidates = referenceCandidates(secondPage: useSecondPage)
            check(candidates.indices.contains(index), "expected pinyin candidate is missing")
            type(shi)
            for page in pages { check(press(page), "Rime did not consume a configured paging key") }
            check(press(choice), "Rime did not consume a configured selection key")
            let committed = (originalText as NSString).replacingCharacters(in: originalSelection, with: candidates[index])
            check(client.text == committed && !isValidRange(client.marked),
                  "Rime \(choice.0) selected the wrong page candidate: got \(client.text), expected \(committed)")
            resetEditor()
        }

        func checkUnboundPunctuation(_ stroke: Key, stockBinding: Bool = true) {
            let firstPage = referenceCandidates(secondPage: false)
            let primary = stockBinding ? reference.finish().commit ?? "" : ""
            check(!stockBinding || primary == firstPage.first, "punctuation fixture could not commit its current candidate")
            let punctuation = reference.processKey(Int32(stroke.0.utf8.first!))
            let suffix = (punctuation.commit ?? "")
                + (punctuation.composition == nil ? "" : reference.finish().commit ?? "")
                + (punctuation.handled ? "" : stroke.0)
            check(!suffix.isEmpty, "punctuation fixture did not provide text for \(stroke.0)")
            type(shi)
            let handled = press(stroke)
            check(handled == punctuation.handled, "Rime handled \(stroke.0) differently from ordinary punctuation")
            if !handled { client.insertText(stroke.0, replacementRange: unspecifiedRange) }
            if isValidRange(client.marked) {
                check(press(space), "Rime did not finish the ordinary punctuation candidate")
            }
            let committed = (originalText as NSString).replacingCharacters(in: originalSelection, with: primary + suffix)
            check(client.text == committed && !isValidRange(client.marked),
                  "disabled shortcut \(stroke.0) still changed candidate pages: got \(client.text), expected \(committed)")
            resetEditor()
        }

        defaults.set(false, forKey: pageMinusPlusKey)
        defaults.set(false, forKey: fourthFifthKey)
        for punctuation: Key in [minus, equal, (",", kVK_ANSI_Comma, []), (".", kVK_ANSI_Period, [])] {
            checkUnboundPunctuation(punctuation)
        }
        defaults.set(false, forKey: secondThirdKey)
        for punctuation: Key in [(";", kVK_ANSI_Semicolon, []), ("'", kVK_ANSI_Quote, [])] {
            checkUnboundPunctuation(punctuation, stockBinding: false)
        }
        defaults.set(true, forKey: asciiPunctuationKey)
        reference.setASCIIPunctuation(true)
        checkUnboundPunctuation((".", kVK_ANSI_Period, []))
        defaults.set(false, forKey: asciiPunctuationKey)
        reference.setASCIIPunctuation(false)
        defaults.set(false, forKey: pageBracketsKey)
        checkUnboundPunctuation(right, stockBinding: false)

        defaults.set(true, forKey: secondThirdKey)
        for modifier: NSEvent.ModifierFlags in [.command, .control, .option] {
            type(shi)
            check(!key(";", kVK_ANSI_Semicolon, modifiers: modifier),
                  "Rime intercepted a command, control or option chord")
            resetEditor()
        }
        print("PASS independent paging and candidate shortcuts, stock paging overrides and ordinary punctuation")
    } else {
        check(false, "pinyin candidate shortcut fixture could not initialize")
    }

    type(nihao)
    let id = currentClientID(controller)
    controller.receive(["type": "begin", "client_id": id, "utterance_id": "after-keyboard", "seq": 1])
    check(client.text == "前你好你你好你好后" && !isValidRange(client.marked), "dictation began with unresolved keyboard preedit: \(client.text)")
    RimeKeyboardPreferences.englishShortcut = .shift
    modifier(kVK_Shift, .maskShift, 8_000_000_000)
    modifier(kVK_Shift, [], 8_100_000_000)
    check(RimeKeyboardMode.current == .pinyin, "Shift tap switched modes while dictation was listening")
    controller.receive(["type": "update", "client_id": id, "utterance_id": "after-keyboard", "seq": 2,
                        "text": "语音", "final": false])
    check(client.text == "前你好你你好你好语音后" && isValidRange(client.marked), "voice partial did not take over at the keyboard caret")
    controller.receive(["type": "update", "client_id": id, "utterance_id": "after-keyboard", "seq": 3,
                        "text": "语音完成", "final": true])
    check(client.text == "前你好你你好你好语音完成后" && !isValidRange(client.marked), "voice commit overwrote keyboard text")
    modifier(kVK_Shift, .maskShift, 9_000_000_000)
    modifier(kVK_Shift, [], 9_100_000_000)
    check(RimeKeyboardMode.current == .english, "Shift tap did not switch modes after the dictation commit")
    modifier(kVK_Shift, .maskShift, 10_000_000_000)
    modifier(kVK_Shift, [], 10_100_000_000)
    check(RimeKeyboardMode.current == .pinyin, "Shift tap did not restore pinyin after the dictation commit")

    type(nihao)
    let reentrantBegin = "during-keyboard-commit"
    client.onInsert = {
        controller.receive(["type": "begin", "client_id": id, "utterance_id": reentrantBegin, "seq": 1])
        check(currentSession(controller)?.utteranceID != reentrantBegin, "voice begin ran inside the keyboard commit")
    }
    check(key(" ", 49), "keyboard could not resume after dictation")
    check(client.text == "前你好你你好你好语音完成你好后" && !isValidRange(client.marked), "keyboard commit overwrote voice text")
    check(currentSession(controller)?.utteranceID == reentrantBegin && currentSession(controller)?.phase == .listening,
          "reentrant voice begin was not delivered after the keyboard commit")
    controller.deactivateServer(client)
    print("PASS Rime pinyin, Wubi, double pinyin, configurable shortcuts and keyboard/dictation handoff")
    runWubiCandidateCodeSmoke(runtime: runtime)
    runKeyboardPolishSmoke(runtime: runtime)
    runRimeVocabularySmoke(runtime: runtime, vocabulary: vocabulary) { vocabularySource = $0 }
}

func runWubiCandidateCodeSmoke(runtime: RimeRuntime) {
    let key = "MythlinkRimeWubiShowCodes"
    let defaults = UserDefaults.standard
    let previous = defaults.object(forKey: key)
    defaults.removeObject(forKey: key)
    defer { defaults.set(previous, forKey: key) }
    guard let session = RimeSession(runtime: runtime), session.selectSchema(.wubi) else {
        check(false, "could not select Wubi for the candidate code test")
        return
    }

    func type(_ input: String) -> RimeComposition? {
        session.clear()
        return input.utf8.reduce(nil) { _, code in session.processKey(Int32(code)).composition }
    }

    check(type("zwo")?.candidateCodes == [], "Wubi candidate codes did not default to off")
    defaults.set(true, forKey: key)
    guard let reverse = type("zwo") else {
        check(false, "Wubi z lookup did not produce candidate context")
        return
    }
    check(reverse.candidates.first == "我" && reverse.candidateCodes.first == "q / trn / trnt",
          "Wubi reverse lookup did not show Rime's actual codes")

    if let frame = NSScreen.main?.visibleFrame {
        let panel = RimeCandidatePanel()
        panel.update(reverse, caret: NSRect(x: frame.midX, y: frame.midY, width: 1, height: 16), clientLevel: 0)
        let window = NSApp.windows.first { $0 is NSPanel && $0.isVisible }
        let rows = window?.contentView?.subviews.first as? NSStackView
        let button = rows?.arrangedSubviews.first as? NSButton
        check(button?.title.hasSuffix("我  q / trn / trnt") == true, "Wubi code is missing from the native panel")
        panel.hide()
    }
    check(session.selectCandidate(0).commit == "我", "the Wubi label leaked into committed text")

    let regular = type("trn")
    check(regular?.candidates.first == "我" && regular?.candidateCodes.first == "trnt",
          "normal Wubi mode must look up the candidate's stored full code")
    let phrase = type("khlg")
    check(phrase?.candidates.first == "中国" && phrase?.candidateCodes.first == "khlg",
          "Wubi phrase code is missing")
    check(session.selectSchema(.pinyin) && type("nihao")?.candidateCodes == [], "Wubi hints leaked into Pinyin")
    check(session.selectSchema(.doublePinyin) && type("nihc")?.candidateCodes == [], "Wubi hints leaked into double Pinyin")
    check(session.selectSchema(.wubi), "could not reselect Wubi")
    defaults.set(false, forKey: key)
    check(type("trn")?.candidateCodes == [], "turning off Wubi codes did not take effect")
    print("PASS Wubi 86 candidate codes, real z-lookup aliases, separate panel labels and clean commits")
}

func runKeyboardPolishSmoke(runtime: RimeRuntime) {
    let service = IMEService.shared
    let savedActivationPID = service.activationForegroundPID
    let savedFront = service.inputContextForeground
    let defaults = UserDefaults.standard
    let enabledKey = "MythlinkRimeKeyboardPolishEnabled"
    let savedEnabled = defaults.object(forKey: enabledKey)
    let pageKey = "MythlinkRimePageMinusPlus"
    let savedPageShortcut = defaults.object(forKey: pageKey)
    let savedMode = RimeKeyboardMode.current
    let controller = ProxiMicInputController(), client = LocalClient()
    let epoch = "keyboard-polish-smoke"
    var events: [[String: Any]] = []
    var mutateWhenSelected = false
    var elapsedAdjustment: TimeInterval = 0
    service.activationForegroundPID = { 501 }
    service.inputContextForeground = { ("test.activation", 501) }
    controller.makeKeyboardSession = { RimeSession(runtime: runtime) }
    controller.makeSelectionDriver = { _, _, _ in
        let driver = LocalPrefixSelection(client)
        driver.afterSelecting = { range in
            if mutateWhenSelected, range.length > 0 { client.text = "前文〔已改〕后文" }
        }
        return driver
    }
    controller.sendKeyboardPolishForTesting = { events.append($0) }
    controller.keyboardPolishUptime = { ProcessInfo.processInfo.systemUptime + elapsedAdjustment }
    defer {
        controller.deactivateServer(client)
        service.transport.onDisconnect?()
        defaults.set(savedEnabled, forKey: enabledKey)
        defaults.set(savedPageShortcut, forKey: pageKey)
        RimeKeyboardMode.current = savedMode
        service.activationForegroundPID = savedActivationPID
        service.inputContextForeground = savedFront
    }

    func key(_ characters: String, _ code: Int, modifiers: NSEvent.ModifierFlags = []) -> Bool {
        let event = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: modifiers,
            timestamp: 0, windowNumber: 0, context: nil, characters: characters,
            charactersIgnoringModifiers: characters, isARepeat: false, keyCode: UInt16(code))!
        return controller.handle(event, client: client)
    }
    func seed() {
        check(!key("c", kVK_ANSI_C, modifiers: .command), "native recovery chord was intercepted")
        client.text = "前文后文"
        client.selection = NSRange(location: 2, length: 0)
    }
    func typePhrase() {
        for _ in 0..<2 {
            for (letter, code) in [("n", kVK_ANSI_N), ("i", kVK_ANSI_I), ("h", kVK_ANSI_H), ("a", kVK_ANSI_A), ("o", kVK_ANSI_O)] {
                check(key(letter, code), "keyboard polish fixture could not type \(letter) in \(RimeKeyboardMode.current) with \(client.text)")
            }
            check(key(" ", kVK_Space), "polish enabled interfered with a keyboard commit")
        }
        check(client.text == "前文你好你好后文", "unexpected source phrase \(client.text)")
    }
    func runLoop(for duration: TimeInterval, until condition: () -> Bool = { false }) {
        let deadline = Date(timeIntervalSinceNow: duration)
        while !condition(), Date() < deadline {
            _ = RunLoop.current.run(mode: .default, before: min(deadline, Date(timeIntervalSinceNow: 0.03)))
        }
    }
    func waitForIdle() { runLoop(for: 1.35) }
    func request() -> [String: Any]? {
        events.last { $0["type"] as? String == "keyboard_polish_request" }
    }
    func host(_ type: String, _ request: [String: Any]?, epoch messageEpoch: String? = nil,
              clientID: String? = nil, requestID: String? = nil, screenContextEnabled: Bool? = nil,
              suggestions: [String]? = nil) {
        var message: [String: Any] = ["type": type, "epoch": messageEpoch ?? epoch,
            "client_id": clientID ?? currentClientID(controller),
            "request_id": requestID ?? request?["request_id"] as? String ?? "stale"]
        if let suggestions { message["suggestions"] = suggestions }
        if let screenContextEnabled { message["screen_context_enabled"] = screenContextEnabled }
        service.transport.onMessage?(message)
    }
    func reply(_ request: [String: Any]?, suggestions: [String] = ["您好。", "你好，很高兴见到你。"]) {
        host("keyboard_polish_result", request, suggestions: suggestions)
    }
    func cancelled(_ request: [String: Any]?) -> Bool {
        guard let id = request?["request_id"] as? String, let cancel = events.last else { return false }
        return cancel["type"] as? String == "keyboard_polish_cancel" && cancel["request_id"] as? String == id
            && cancel["client_id"] as? String == request?["client_id"] as? String
    }
    func panel() -> NSPanel? {
        NSApplication.shared.windows.first { $0 is NSPanel && $0.isVisible } as? NSPanel
    }
    func analysisPanel() -> NSPanel? {
        guard let panel = panel(), panel.ignoresMouseEvents, !panel.canBecomeKey,
              panel.contentView?.subviews.compactMap({ ($0 as? NSTextField)?.stringValue }) == ["分析中…"] else { return nil }
        return panel
    }

    service.transport.onMessage?(["type": "welcome", "epoch": epoch, "protocol": 1])
    controller.activateServer(client)
    runLoop(for: 0.5, until: { controller.permitsContextKey })
    check(controller.permitsContextKey, "keyboard polish fixture did not activate")
    defaults.set(false, forKey: enabledKey)
    seed()
    typePhrase()
    waitForIdle()
    check(events.isEmpty, "keyboard text left the native controller with polish disabled")

    defaults.set(true, forKey: enabledKey)
    seed()
    typePhrase()
    check(request() == nil, "keyboard polish requested before idle")
    waitForIdle()
    let first = request()
    check(first?["text"] as? String == "你好你好" && first?["context_before"] as? String == "前文"
          && first?["context_after"] as? String == "后文" && first?["supports_polish_status"] as? Bool == true
          && first?["supports_polish_screen_context"] as? Bool == true,
          "keyboard request included the wrong phrase, context, or status capability")
    let beforeReply = client.writes
    client.selection = NSRange(location: 0, length: 0)
    reply(first)
    check(client.writes == beforeReply && panel() == nil, "a shifted caret accepted or showed a stale keyboard preview")

    RimeKeyboardMode.current = .wubi
    defaults.set(false, forKey: pageKey)
    seed()
    for _ in 0..<2 {
        for (letter, code) in [("k", kVK_ANSI_K), ("h", kVK_ANSI_H), ("l", kVK_ANSI_L), ("g", kVK_ANSI_G)] {
            check(key(letter, code), "Wubi polish fixture did not accept \(letter)")
        }
    }
    check(key("=", kVK_ANSI_Equal) && client.text.hasPrefix("前文中国中国") && isValidRange(client.marked),
          "Wubi fixture did not commit a prefix while starting the punctuation composition")
    waitForIdle()
    check(request()?["request_id"] as? String == first?["request_id"] as? String,
          "polish sent a request while the Wubi field had marked text")
    check(key("1", kVK_ANSI_1), "Wubi punctuation did not commit")
    waitForIdle()
    let wubi = request()
    check((wubi?["text"] as? String)?.hasPrefix("中国中国") == true,
          "the committed Wubi prefix was lost before the punctuation candidate finished")
    let beforeEsc = client.writes
    check(key("\u{1b}", kVK_Escape) && cancelled(wubi), "Escape did not cancel the pending request before host ACK")
    reply(wubi)
    check(client.writes == beforeEsc && panel() == nil && !key("\u{1b}", kVK_Escape),
          "Escape changed text, allowed a late result, or intercepted an unrelated Escape")
    RimeKeyboardMode.current = .pinyin

    if let frame = NSScreen.main?.visibleFrame {
        client.testCaret = NSRect(x: frame.midX, y: frame.midY, width: 1, height: 18)
        client.omitsCaretActualRange = true
        seed()
        typePhrase()
        waitForIdle()
        let live = request()
        let before = client.writes
        host("keyboard_polish_started", live, epoch: "old-epoch")
        host("keyboard_polish_started", live, clientID: "wrong-client")
        host("keyboard_polish_started", live, requestID: "wrong-request")
        check(panel() == nil, "keyboard analysis started for a mismatched epoch, client, or request")
        host("keyboard_polish_started", live, screenContextEnabled: true)
        let status = analysisPanel()
        check(status.map { abs($0.frame.minX - client.testCaret.minX) < 1 && $0.frame.maxY <= client.testCaret.minY } == true,
              "pending keyboard analysis did not show a passive status at the caret")
        elapsedAdjustment = 25
        reply(live)
        host("keyboard_polish_started", live)
        let rows = panel()?.contentView?.subviews.first as? NSStackView
        let labels = rows?.arrangedSubviews.compactMap { ($0 as? NSButton)?.title }
        check(labels == ["⌥1  您好。", "⌥2  你好，很高兴见到你。"] && panel() === status,
              "a valid delayed screen-context result did not replace analysis in the same window")
        host("keyboard_polish_dismiss", live, requestID: "wrong-request")
        check(panel() === status && panel()?.ignoresMouseEvents == false, "a stale dismiss closed current candidates")
        check(client.writes == before, "showing a keyboard suggestion rewrote the document")
        check(key("2", kVK_ANSI_2, modifiers: .option), "keyboard polish shortcut did not select a visible option")
        check(client.text == "前文你好，很高兴见到你。后文" && client.lastReplacement?.1 == NSRange(location: 2, length: 4),
              "selecting a keyboard option replaced more than the owned phrase")
        check(panel() == nil && cancelled(live), "selecting a suggestion did not retire the displayed offer")
        elapsedAdjustment = 0
        client.omitsCaretActualRange = false

        seed()
        typePhrase()
        waitForIdle()
        let timed = request()
        let beforeExpiry = client.writes
        host("keyboard_polish_started", timed, epoch: "old-epoch", screenContextEnabled: true)
        host("keyboard_polish_started", timed)
        host("keyboard_polish_started", timed, screenContextEnabled: true)
        check(analysisPanel() != nil, "timeout fixture did not start analysis")
        elapsedAdjustment = 20
        runLoop(for: 0.4, until: { panel() == nil })
        reply(timed)
        check(panel() == nil && client.writes == beforeExpiry && cancelled(timed),
              "text-only analysis expired late or allowed a duplicate acknowledgement to extend its deadline")
        elapsedAdjustment = 0

        seed()
        typePhrase()
        waitForIdle()
        let racing = request()
        let beforeDismiss = client.writes
        host("keyboard_polish_started", racing)
        reply(racing)
        check(panel() != nil, "gesture-dismiss race fixture did not show candidates")
        host("keyboard_polish_dismiss", racing)
        host("keyboard_polish_started", racing)
        reply(racing)
        check(panel() == nil && client.writes == beforeDismiss, "matching host dismiss did not clear displayed candidates and late events")

        seed()
        typePhrase()
        waitForIdle()
        let waiting = request()
        host("keyboard_polish_started", waiting, screenContextEnabled: true)
        elapsedAdjustment = 22
        let beforeWaitingEscape = client.writes
        check(analysisPanel() != nil && key("\u{1b}", kVK_Escape) && cancelled(waiting),
              "Escape did not dismiss visible analysis and notify the host")
        check(panel() == nil && client.writes == beforeWaitingEscape, "Escape left analysis visible or wrote to the editor")
        elapsedAdjustment = 0

        seed()
        typePhrase()
        waitForIdle()
        let empty = request()
        host("keyboard_polish_started", empty)
        let beforeEmpty = client.writes
        check(analysisPanel() != nil, "empty-result fixture did not show analysis")
        reply(empty, suggestions: [])
        check(panel() == nil && client.writes == beforeEmpty && cancelled(empty), "empty result left the analysis status displayed")

        seed()
        typePhrase()
        waitForIdle()
        reply(request())
        mutateWhenSelected = true
        let beforeMismatch = client.writes
        check(key("1", kVK_ANSI_1, modifiers: .option), "invalidated preview leaked its shortcut to the editor")
        check(client.writes == beforeMismatch && client.text == "前文〔已改〕后文"
              && client.selection == NSRange(location: 6, length: 0),
              "a mismatched selection wrote a suggestion or left the original text selected")
        mutateWhenSelected = false
        print("PASS AppKit keyboard polish analysis, matched status and dismiss, options and caret restoration")
    }

    seed()
    typePhrase()
    waitForIdle()
    let ocr = request()
    host("keyboard_polish_started", ocr, screenContextEnabled: true)
    let originalWrites = client.writes
    elapsedAdjustment = 21
    runLoop(for: 0.35)
    check(!cancelled(ocr), "screen-context analysis expired on the text-only deadline")
    elapsedAdjustment = 32
    runLoop(for: 0.4, until: { cancelled(ocr) })
    reply(ocr)
    check(cancelled(ocr) && panel() == nil && client.writes == originalWrites,
          "screen-context analysis survived its extended deadline or applied a late result")
    elapsedAdjustment = 0

    seed()
    typePhrase()
    waitForIdle()
    let pending = request()
    host("keyboard_polish_started", pending)
    let status = analysisPanel()
    _ = key("n", kVK_ANSI_N)
    check(status?.isVisible != true && cancelled(pending),
          "continued typing did not cancel the pending keyboard request")
    let duringPreedit = client.writes
    reply(pending)
    check(client.writes == duringPreedit && isValidRange(client.marked), "late keyboard result interrupted regular Rime composition")
    check(key("\u{1b}", kVK_Escape), "could not dismiss the test Rime composition")
    seed()
    typePhrase()
    waitForIdle()
    defaults.set(false, forKey: enabledKey)
    let beforeToggleReply = client.writes
    reply(request())
    check(client.writes == beforeToggleReply && panel() == nil, "turning off keyboard polish let a pending result through")
    print("PASS idle keyboard polish context, Wubi commits, screen-context deadline, continued typing and opt-out")
}

func runRimeVocabularySmoke(runtime: RimeRuntime, vocabulary: URL, changeSource: (URL) -> Void) {
    let word = "青瓜青瓜"
    let personalAlias = "JiuJiuLi"
    let codesKey = "MythlinkRimeWubiShowCodes"
    let priorCodes = UserDefaults.standard.object(forKey: codesKey)
    UserDefaults.standard.set(true, forKey: codesKey)
    defer { UserDefaults.standard.set(priorCodes, forKey: codesKey) }
    func saveWords(to file: URL, version: Int = 2, entries: [[String: Any]]) {
        let payload = try! JSONSerialization.data(withJSONObject: ["version": version, "entries": entries, "blocked": []])
        try! payload.write(to: file, options: .atomic)
    }

    guard let session = RimeSession(runtime: runtime) else {
        check(false, "could not open a session for the shared-vocabulary test")
        return
    }
    func typeCode(_ code: String) -> RimeComposition? {
        var composition: RimeComposition?
        for key in code.utf8 { composition = session.processKey(Int32(key)).composition }
        return composition
    }
    let originalWords: [[String: Any]] = [
        ["word": word, "enabled": true, "manual": true],
        ["word": personalAlias, "enabled": true, "manual": false],
    ]
    saveWords(to: vocabulary, entries: originalWords)
    for (schema, code) in [(RimeSchema.pinyin, "qingguaqinggua"), (.wubi, "grgr"), (.doublePinyin, "qkgxqkgx")] {
        check(session.selectSchema(schema), "could not select \(schema) for shared-vocabulary test")
        let candidates = typeCode(code)
        check(candidates?.candidates.first == word, "enabled hotword not shown in \(schema) for \(code)")
        if schema == .wubi {
            check(candidates?.candidateCodes.first == code, "shared Wubi candidate did not show its exact matched code")
        }
        check(session.processKey(49).commit == word, "shared candidate did not commit with its displayed selection key")
    }
    check(session.selectSchema(.pinyin), "could not restore pinyin")
    check(typeCode("jiujiuli")?.candidates.first == personalAlias, "the enabled literal alias did not surface")
    check(session.processKey(32).commit == personalAlias, "Space did not commit the shared alias")
    check(typeCode("jiujiuli")?.candidates.first == personalAlias, "could not reopen the shared alias candidates")
    saveWords(to: vocabulary, entries: [["word": personalAlias, "enabled": false]])
    let staleSelection = session.processKey(49)
    check(staleSelection.handled && staleSelection.commit == nil
          && staleSelection.composition?.candidates.contains(personalAlias) != true,
          "selecting a disabled hotword committed text or left it on screen")

    session.clear()
    saveWords(to: vocabulary, entries: originalWords)
    check(typeCode("jiujiuli")?.candidates.first == personalAlias, "re-enabling a hotword did not refresh candidates")

    let alternate = vocabulary.deletingLastPathComponent().appendingPathComponent("configured-hotwords.json")
    let alternateAlias = "RingTopic"
    saveWords(to: alternate, version: 1, entries: [["word": alternateAlias, "enabled": true]])
    changeSource(alternate)
    let staleSourceSelection = session.selectCandidate(0)
    check(staleSourceSelection.commit == nil && staleSourceSelection.composition?.candidates.contains(personalAlias) != true,
          "changing the configured library allowed a candidate from the previous library")
    session.clear()
    check(typeCode("ringtopic")?.candidates.first == alternateAlias, "Rime did not adopt the configured library in the same session")
    check(session.processKey(32).commit == alternateAlias, "new library candidate did not commit")
    try! FileManager.default.removeItem(at: alternate)
    check(typeCode("ringtopic")?.candidates.contains(alternateAlias) != true,
          "deleting the configured library left its candidates active")
    print("PASS shared words across Chinese schemas, live opt-out and configured library changes")
}
#endif

if CommandLine.arguments.contains("--rime") {
    #if canImport(CRime)
    let arguments = CommandLine.arguments
    check(arguments.count == 3, "expected --rime <shared-data-directory>")
    let sharedData = URL(fileURLWithPath: arguments[2], isDirectory: true)
    let userData = FileManager.default.temporaryDirectory.appendingPathComponent("mythlink-rime-test-\(UUID())", isDirectory: true)
    do {
        defer { try? FileManager.default.removeItem(at: userData) }
        runRimeSmoke(sharedData: sharedData, userData: userData)
    }
    #else
    check(false, "the controller smoke requires a Rime-enabled build")
    #endif
    exit(0)
}

do {
    let service = IMEService.shared
    service.transport.onMessage?(["type": "welcome", "protocol": 1, "epoch": "metadata-only"])
    let client = LocalClient(), controller = ProxiMicInputController()
    client.text = "上下文"; client.selection = NSRange(location: 3, length: 0)
    controller.activateServer(client); drainActivation()
    check(client.substringReads == 0, "activation read document text before context preparation")
    service.transport.onMessage?(["type": "ping", "epoch": "metadata-only", "request_id": "focus-only", "capture_context": false])
    check(client.substringReads == 0, "metadata focus probe read text before handshake")
    service.transport.onMessage?(["type": "ping", "epoch": "metadata-only", "request_id": "read-context", "capture_context": true])
    check(client.substringReads > 0, "explicit context request did not read document")
    controller.deactivateServer(client)
    print("PASS activation/focus probes defer document reads until context is requested")
}

do {
    let service = IMEService.shared
    let savedFront = service.inputContextForeground
    let controller = ProxiMicInputController(), editor = LocalClient()
    let frame = NSScreen.main!.visibleFrame
    editor.testCaret = NSRect(x: frame.midX, y: frame.midY, width: 1, height: 16)
    service.inputContextForeground = { ("test.activation", ProcessInfo.processInfo.processIdentifier) }
    controller.makeSelectionDriver = { _, _, _ in LocalPrefixSelection(editor) }
    let epoch = "dictation-preview"
    service.transport.onMessage?(["type": "welcome", "protocol": 1, "epoch": epoch])
    service.transport.onMessage?(["type": "configure", "epoch": epoch, "automatic_polish": true])
    controller.activateServer(editor); drainActivation(); firstSentence(controller, editor)
    let token = service.suggestion!.token
    let session = currentSession(controller)!
    check(session.phase == .dictated && editor.text == "第一句话", "raw dictation was not committed before preview")
    service.transport.onMessage?(["type": "dictation_preview_result", "epoch": epoch, "token": token, "text": "第一句话。"])
    check(service.suggestion?.isVisible == true && !session.polished, "passive suggestion missing or already applied")
    controller.receive(["type": "polish", "client_id": currentClientID(controller), "utterance_id": "first", "seq": 4])
    check(session.phase == .dictated, "old polish ran while preview mode enabled")
    controller.receive(["type": "accept_dictation_preview", "client_id": currentClientID(controller),
                        "utterance_id": "first", "seq": 5, "token": token, "revision": session.revision])
    for _ in 0..<12 where session.awaitingReadback { drainActivation() }
    check(editor.text == "第一句话。" && session.polished && service.suggestion == nil,
          "preview acceptance failed: text=\(editor.text) phase=\(session.phase) error=\(session.error) stage=\(session.readbackStage) offered=\(service.suggestion != nil) diagnostics=\(session.readbackDiagnostics)")
    controller.receive(["type": "cancel", "client_id": currentClientID(controller), "utterance_id": "first", "seq": 6])
    for _ in 0..<12 where session.awaitingReadback { drainActivation() }
    check(editor.text == "第一句话", "first undo did not restore raw: \(session.error)")
    service.transport.onMessage?(["type": "dictation_preview_result", "epoch": epoch, "token": token, "text": "迟到"])
    check(service.suggestion == nil && editor.text == "第一句话", "late output resurrected the preview")
    controller.deactivateServer(editor)
    service.transport.onMessage?(["type": "configure", "epoch": epoch, "automatic_polish": false])
    service.inputContextForeground = savedFront
    print("PASS native passive caret preview, mutually exclusive gesture, verified acceptance and undo")
}

for systemUndo in [false, true] {
    let controller = ProxiMicInputController(), editor = LocalClient()
    let service = IMEService.shared
    let savedFront = service.inputContextForeground
    defer { service.inputContextForeground = savedFront }
    service.inputContextForeground = { ("test.activation", ProcessInfo.processInfo.processIdentifier) }
    controller.makeSelectionDriver = { _, _, _ in LocalPrefixSelection(editor) }
    controller.activateServer(editor); drainActivation()
    let id = currentClientID(controller)
    func dictate(_ utterance: String, _ text: String) {
        controller.receive(["type": "begin", "client_id": id, "utterance_id": utterance, "seq": 1,
                            "system_undo_trial": systemUndo, "host_posts_undo": systemUndo])
        controller.receive(["type": "update", "client_id": id, "utterance_id": utterance, "seq": 2,
                            "text": text, "final": true])
    }
    dictate("older", "前文。")
    dictate("source", "上一句")
    dictate("empty", "")
    dictate("empty-again", "")
    check(currentSession(controller)?.raw == "", "empty ASR final adopted historical text")
    controller.receive(["type": "polish", "client_id": id, "utterance_id": "empty-again", "seq": 3])
    let restored = currentSession(controller)!
    check(restored.phase == .polishing && restored.raw == "上一句", "empty dictation lost the previous polish target")
    check(restored.systemUndoTrial == systemUndo, "history polish changed undo mode")
    controller.receive(["type": "polish_result", "client_id": id, "utterance_id": "source", "seq": 99,
                        "revision": restored.revision, "text": "迟到"])
    check(editor.text == "前文。上一句", "accepted a retired sentence result")
    controller.receive(["type": "polish_result", "client_id": id, "utterance_id": "empty-again", "seq": 4,
                        "revision": restored.revision, "text": "上一句。"])
    for _ in 0..<12 where restored.awaitingReadback { drainActivation() }
    check(editor.text == "前文。上一句。" && restored.polished,
          "previous sentence polish failed: \(restored.phase), \(restored.readbackStage), \(restored.error)")
    controller.deactivateServer(editor)
}

for change in ["same-length edit", "moved caret", "new client", "cancelled", "sent"] {
    let controller = ProxiMicInputController(), editor = LocalClient()
    controller.activateServer(editor); drainActivation()
    firstSentence(controller, editor)
    func send(_ type: String, _ seq: Int, _ fields: [String: Any] = [:]) {
        controller.receive(fields.merging(["type": type, "seq": seq, "utterance_id": "empty",
                                           "client_id": currentClientID(controller)]) { _, value in value })
    }
    if change == "sent" {
        controller.receive(["type": "end_input", "outcome": "sent", "client_id": currentClientID(controller),
                            "utterance_id": "first", "seq": 4])
    }
    let target: LocalClient
    if change == "new client" {
        controller.deactivateServer(editor)
        target = LocalClient()
        target.text = editor.text; target.selection = editor.selection
        controller.activateServer(target); drainActivation()
    } else { target = editor }
    send("begin", 1)
    if change == "cancelled" { send("cancel", 2) }
    else { send("update", 2, ["text": "", "final": true]) }
    if change == "same-length edit" { target.text = "别人写的" }
    if change == "moved caret" { target.selection = NSRange(location: 0, length: 0) }
    let writes = target.writes
    send("polish", 3)
    check(currentSession(controller)?.phase != .polishing && target.writes == writes,
          "previous sentence survived \(change)")
    controller.deactivateServer(target)
}

// A key can create a controller before its deferred preparation runs. Our
// authenticated wake event must be consumed even in that interval, without
// inserting a character, moving selection, or requiring a document range.
do {
    let service = IMEService.shared
    service.transport.onMessage?(["type": "welcome", "protocol": 1, "epoch": "context-key-test"])
    let savedFront = service.inputContextForeground
    service.inputContextForeground = { ("test.activation", 504) }
    let client = LocalClient(), controller = ProxiMicInputController()
    client.hideDocumentRanges = true
    let stale = ProxiMicInputController(), staleClient = LocalClient()
    staleClient.hideDocumentRanges = true
    stale.activateServer(staleClient); drainActivation()
    let arm: [String: Any] = ["type": "prepare_input_context", "epoch": "context-key-test", "request_id": "wake",
                             "event_tag": Int64(123456), "application": client.bundle, "foreground_pid": Int32(504)]
    service.transport.onMessage?(arm.merging(["foreground_pid": Int32(505)]) { _, next in next })
    check(service.contextKey.pending == nil, "wrong foreground armed context key")
    service.transport.onMessage?(arm)
    check(service.contextKey.pending != nil, "context key was not armed")
    controller.activateServer(client)
    let own = CGEvent(keyboardEventSource: nil, virtualKey: InputContextKey.keyCode, keyDown: true)!
    own.setIntegerValueField(.eventSourceUserData, value: 123456)
    check(controller.handle(NSEvent(cgEvent: own), client: client), "pending controller leaked own context key")
    check(client.writes == 0 && client.selection == NSRange(location: 0, length: 0), "context key changed text/caret")
    let ordinary = CGEvent(keyboardEventSource: nil, virtualKey: InputContextKey.keyCode, keyDown: true)!
    check(!controller.handle(NSEvent(cgEvent: ordinary), client: client), "ordinary F20 was swallowed")
    drainActivation()
    firstSentence(controller, client)
    controller.deactivateServer(client)
    service.inputContextForeground = savedFront
    print("PASS own context key is consumed during activation; unknown-range dictation still works")
}

do {
    let gate = InputContextKey()
    var clock = 10.0
    gate.now = { clock }
    check(gate.arm(id: "expired", tag: 101, epoch: "e", application: "mail", pid: 1), "gate arm failed")
    check(!gate.consumes(code: 124, tag: 101), "tagged arrow was swallowed")
    clock += 1.1
    check(gate.take(tag: 101) == nil && gate.consumes(code: 90, tag: 101), "late key revived expired request")
    check(gate.arm(id: "cancel", tag: 102, epoch: "e", application: "mail", pid: 1), "second arm failed")
    gate.cancel(id: "unrelated")
    check(gate.pending != nil, "unrelated cancellation affected request")
    gate.cancel(id: "cancel")
    check(gate.take(tag: 102) == nil && gate.consumes(code: 90, tag: 102), "cancelled key leaked or revived request")
    clock += 2
    check(!gate.consumes(code: 90, tag: 102), "event reservation did not expire")
    print("PASS context-key expiry, cancellation and unrelated-event boundaries")
}

// The IPC regression uses the production service and a process-local editor.
if CommandLine.arguments.contains("--return-ipc") {
    var editor = LocalClient()
    if CommandLine.arguments.contains("--with-suffix") { editor.text = "🍎后缀" }
    if CommandLine.arguments.contains("--wechat") { editor.bundle = "com.tencent.xinWeChat" }
    let controller = ProxiMicInputController(), service = IMEService.shared
    controller.makeSelectionDriver = { _, _, _ in LocalPrefixSelection(editor) }
    let receive = service.transport.onMessage
    service.transport.onMessage = { message in
        switch message["type"] as? String {
        case "test_apply_preview":
            guard let session = currentSession(controller) else { fatalError("no active preview session") }
            session.acceptSuggestion("明天我带苹果。", originalText: session.raw, revision: session.revision)
        case "test_collapse_preview":
            let key = CGEvent(keyboardEventSource: nil, virtualKey: 124, keyDown: true)!
            key.setIntegerValueField(.eventSourceUserData, value: message["event_tag"] as! Int64)
            key.flags = []
            if !controller.handle(NSEvent(cgEvent: key)!, client: editor) {
                check(editor.selection.length > 0, "moved an already collapsed caret")
                editor.selection = NSRange(location: NSMaxRange(editor.selection), length: 0)
            }
            print("PREVIEW_UNDO_CARET=\(editor.selection.location),\(editor.selection.length)")
        case "test_reactivate":
            controller.deactivateServer(editor)
            switch message["change"] as? String {
            case "client":
                let other = LocalClient()
                other.text = editor.text
                other.selection = editor.selection
                editor = other
            case "text": editor.text = "不是原句"
            case "caret": editor.selection = NSRange(location: 0, length: 0)
            default: break
            }
            controller.activateServer(editor)
        case "test_local_key":
            print("LOCAL_KEY=" + (message["command"] as? String ?? ""))
            if message["command"] as? String == "system_undo" {
                if message["stripped"] as? Bool == true {
                    let event = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: [.command],
                        timestamp: 0, windowNumber: 0, context: nil, characters: "z", charactersIgnoringModifiers: "z",
                        isARepeat: false, keyCode: 6)!
                    check(!controller.handle(event, client: editor), "IME consumed host-posted ⌘Z")
                }
                guard let saved = editor.lastReplacement else { fatalError("no native replacement to undo") }
                editor.text = saved.0
                editor.selection = saved.1
                editor.lastReplacement = nil
                print("SYSTEM_UNDO_TEXT=" + editor.text)
            } else if message["command"] as? String == "select_all" {
                editor.selection = NSRange(location: 0, length: editor.text.utf16.count)
            } else if message["command"] as? String == "caret_from_end", let count = message["count"] as? Int {
                let prefix = String(editor.text.dropLast(count))
                editor.selection = NSRange(location: prefix.utf16.count, length: 0)
            } else if message["command"] as? String == "caret_backward", let count = message["count"] as? Int {
                let before = (editor.text as NSString).substring(to: editor.selection.location)
                check(count <= before.count, "unexpected local caret movement")
                editor.selection = NSRange(location: String(before.dropLast(count)).utf16.count, length: 0)
            } else if message["command"] as? String == "select_previous", let count = message["count"] as? Int {
                let end = editor.selection.location
                check(count <= end, "unexpected local selection")
                editor.selection = NSRange(location: end - count, length: count)
            } else {
                check(message["command"] as? String == "delete" && editor.selection.length > 0, "unexpected local key")
                editor.insertText("", replacementRange: editor.selection)
                print("AFTER_UNDO=" + editor.text)
            }
        case "test_record_redo":
            print("AFTER_REDO=" + editor.text)
            print("AFTER_REDO_CARET=\(editor.selection.location),\(editor.selection.length)")
        case "test_exit":
            print("FINAL_TEXT=" + editor.text)
            service.transport.stop()
            exit(0)
        default: receive?(message)
        }
    }
    controller.activateServer(editor)
    service.start()
    RunLoop.main.run(until: Date().addingTimeInterval(10))
    fatalError("input source return IPC test timed out")
}

do {
    let old = ProxiMicInputController(), client = LocalClient()
    old.activateServer(client); drainActivation(); firstSentence(old, client)
    let revision = currentSession(old)!.revision
    let writes = client.writes
    suspendSentence(old)
    check(currentSession(old) == nil && IMEService.shared.suspendedInput?.token == "return-source", "suspend did not detach settled input")
    old.deactivateServer(client)
    let next = ProxiMicInputController()
    next.activateServer(client); drainActivation()
    next.receive(["type": "resume_input", "client_id": currentClientID(next), "utterance_id": "first", "seq": 5, "token": "return-source"])
    check(currentSession(next)?.phase == .dictated && currentSession(next)?.revision == revision,
          "new controller did not resume the same settled transaction")
    check(currentSession(next)?.canPolish == true && IMEService.shared.suspendedInput == nil, "resume lost polish or retained a replayable token")
    check(client.writes == writes, "suspend/resume performed a text write")
    next.receive(["type": "polish", "client_id": currentClientID(next), "utterance_id": "first", "seq": 6])
    check(currentSession(next)?.phase == .polishing, "polish gesture could not operate after resume")
    next.deactivateServer(client)
    print("PASS explicit input-source suspension survives native controller replacement")
}

for scenario in ["application", "client", "text", "selection", "mark"] {
    let old = ProxiMicInputController(), client = LocalClient()
    old.activateServer(client); drainActivation(); firstSentence(old, client); suspendSentence(old)
    old.deactivateServer(client)
    let other = scenario == "client" ? LocalClient() : client
    other.text = client.text
    other.selection = client.selection
    if scenario == "application" { other.bundle = "other.application" }
    if scenario == "text" { other.text = "外部替换句" }
    if scenario == "selection" { other.selection = NSRange(location: 0, length: 0) }
    if scenario == "mark" { other.marked = NSRange(location: 0, length: 1) }
    let writes = other.writes
    let next = ProxiMicInputController()
    next.activateServer(other); drainActivation()
    next.receive(["type": "resume_input", "client_id": currentClientID(next), "utterance_id": "first", "seq": 5, "token": "return-source"])
    check(currentSession(next) == nil && other.writes == writes, "resumed over changed \(scenario)")
    check(IMEService.shared.suspendedInput == nil, "failed restoration retained an invalid snapshot")
    next.deactivateServer(other)
    print("PASS input-source resume rejects changed \(scenario) without writing")
}

for scenario in ["new_sentence", "disconnect", "reset"] {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation(); firstSentence(controller, client); suspendSentence(controller)
    switch scenario {
    case "new_sentence": controller.receive(["type": "begin", "client_id": currentClientID(controller), "utterance_id": "new", "seq": 1])
    case "disconnect": controller.hostDisconnected()
    default: controller.receive(["type": "reset", "all": true])
    }
    check(IMEService.shared.suspendedInput == nil, "\(scenario) did not discard suspended input")
    controller.deactivateServer(client)
    print("PASS \(scenario) discards suspended input")
}

// A new BEGIN can inherit history, but must never revive the old sentence or write text.
let historyService = IMEService.shared
historyService.transport.onMessage?(["type": "welcome", "protocol": 1, "epoch": "history-test"])
for scenario in ["same", "client", "text", "caret", "mark", "wrong_token", "toggle", "discard", "newer_begin"] {
    let old = ProxiMicInputController(), editor = LocalClient()
    old.activateServer(editor); drainActivation(); firstSentence(old, editor); suspendSentence(old)
    old.deactivateServer(editor)
    if scenario == "toggle" {
        for enabled in [false, true] {
            historyService.transport.onMessage?(["type": "configure", "epoch": "history-test", "multi_undo_enabled": enabled])
        }
    }
    let next = ProxiMicInputController(), target = scenario == "client" ? LocalClient() : editor
    target.text = scenario == "text" ? "外部替换句" : editor.text
    target.selection = scenario == "caret" ? NSRange(location: 0, length: 0) : editor.selection
    if scenario == "mark" { target.marked = NSRange(location: 0, length: 1) }
    next.activateServer(target); drainActivation()
    let id = currentClientID(next), writes = target.writes
    if scenario == "discard" {
        target.onRead = { historyService.transport.onMessage?(["type": "discard_suspended_input", "epoch": "history-test", "token": "return-source"]) }
    } else if scenario == "newer_begin" {
        target.onRead = { next.receive(["type": "begin", "client_id": id, "utterance_id": "newer", "seq": 1]) }
    }
    next.receive(["type": "begin", "client_id": id, "utterance_id": "second", "seq": 1,
                  "undo_history_token": scenario == "wrong_token" ? "wrong" : "return-source"])
    let history = Mirror(reflecting: next).children.first { $0.label == "undoHistory" }!.value as! CompositionUndoHistory
    check(currentSession(next)?.utteranceID == (scenario == "newer_begin" ? "newer" : "second")
          && currentSession(next)?.phase == .listening, "history verification prevented a fresh BEGIN: \(scenario)")
    check(history.count == (["same", "toggle"].contains(scenario) ? 1 : 0) && historyService.suspendedInput == nil,
          "wrong history or replayable token after BEGIN: \(scenario)")
    check(target.writes == writes, "history transfer wrote old text: \(scenario)")
    if scenario != "newer_begin" {
        next.receive(["type": "update", "client_id": id, "utterance_id": "second", "seq": 2, "text": "", "final": true])
        check(currentSession(next)?.canPolishPrevious == ["same", "toggle"].contains(scenario),
              "empty dictation restored polish across an unverified source switch: \(scenario)")
    }
    next.deactivateServer(target)
    print("PASS cross-sentence input-source history: \(scenario)")
}

do {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation(); firstSentence(controller, client); suspendSentence(controller)
    let id = currentClientID(controller)
    client.onRead = {
        for enabled in [false, true] {
            historyService.transport.onMessage?(["type": "configure", "epoch": "history-test", "multi_undo_enabled": enabled])
        }
    }
    controller.receive(["type": "resume_input", "client_id": id, "utterance_id": "first",
                        "seq": 5, "token": "return-source"])
    check(currentSession(controller)?.phase == .dictated, "disabling earlier history also lost current sentence")
    controller.receive(["type": "begin", "client_id": id, "utterance_id": "after-toggle", "seq": 1])
    let history = Mirror(reflecting: controller).children.first { $0.label == "undoHistory" }!.value as! CompositionUndoHistory
    check(history.count == 1, "legacy configuration cleared history during the editor read")
    controller.deactivateServer(client)
    print("PASS retired settings cannot revoke earlier history during resume")
}

do {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation(); firstSentence(controller, client); suspendSentence(controller)
    controller.receive(["type": "resume_input", "client_id": currentClientID(controller), "utterance_id": "first", "seq": 5, "token": "wrong-token"])
    check(currentSession(controller) == nil && IMEService.shared.suspendedInput?.token == "return-source", "unrelated token consumed suspended input")
    controller.receive(["type": "resume_input", "client_id": currentClientID(controller), "utterance_id": "first", "seq": 5, "token": "return-source"])
    check(currentSession(controller)?.phase == .dictated, "restore after failed source switch could not reattach")
    controller.deactivateServer(client)
    check(IMEService.shared.suspendedInput == nil, "ordinary deactivation saved an unrequested snapshot")
    print("PASS token isolation and reattachment after source-switch failure")
}

do {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation()
    let id = currentClientID(controller)
    controller.receive(["type": "begin", "client_id": id, "utterance_id": "first", "seq": 1])
    controller.receive(["type": "cancel", "client_id": id, "utterance_id": "first", "seq": 2])
    check(currentSession(controller)?.phase == .undone, "empty sentence was not cancelled")
    suspendSentence(controller)
    check(currentSession(controller) == nil && IMEService.shared.suspendedInput == nil && client.writes == 0,
          "final undo did not allow source return without a writable snapshot")
    controller.deactivateServer(client)
    print("PASS final undo returns without retaining unusable empty-field history")
}

do {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation(); firstSentence(controller, client)
    client.onRead = { controller.deactivateServer(client) }
    suspendSentence(controller)
    check(IMEService.shared.suspendedInput == nil, "suspension captured a retired editor")
    print("PASS lifecycle reentry cannot save a stale suspended editor")
}

for stage in ["snapshot", "reply"] {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation(); firstSentence(controller, client); suspendSentence(controller)
    let id = currentClientID(controller)
    let reenter = { controller.receive(["type": "begin", "client_id": id, "utterance_id": "new", "seq": 1]) }
    if stage == "snapshot" { client.onRead = reenter } else { client.onBundle = reenter }
    let writes = client.writes
    controller.receive(["type": "resume_input", "client_id": id, "utterance_id": "first", "seq": 5, "token": "return-source"])
    check(currentSession(controller)?.utteranceID == "new" && IMEService.shared.suspendedInput == nil,
          "resume replaced a reentrant new sentence")
    check(client.writes == writes, "resume reentry wrote old text")
    controller.deactivateServer(client)
    print("PASS new sentence wins over reentrant resume \(stage)")
}

for confirmed in [false, true] {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation(); firstSentence(controller, client); suspendSentence(controller)
    let id = currentClientID(controller), writes = client.writes
    controller.receive(["type": "resume_input", "client_id": id, "utterance_id": "first", "seq": 5, "token": "return-source"])
    if confirmed { controller.receive(["type": "polish", "client_id": id, "utterance_id": "first", "seq": 6]) }
    controller.discardResumedInput(token: "return-source")
    check(confirmed ? currentSession(controller)?.phase == .polishing : currentSession(controller) == nil,
          "resume timeout discarded confirmed work or retained an unacknowledged session")
    check(client.writes == writes, "discarding a resumed session wrote text")
    controller.deactivateServer(client)
    print("PASS resume timeout cleanup, confirmed=\(confirmed)")
}

// Source-launched Mythlink has an empty bundle ID. Committed undo must use
// the same verified native selection/delete protocol as bundled clients.
do {
    let controller = ProxiMicInputController(), client = LocalClient()
    client.bundle = ""
    controller.activateServer(client); drainActivation()
    firstSentence(controller, client)
    let writes = client.writes
    controller.receive(["type": "cancel", "client_id": currentClientID(controller), "utterance_id": "first", "seq": 4])
    let adapter = Mirror(reflecting: controller).children.first { $0.label == "adapter" }!.value as! NativeInputClient?
    check(adapter?.clientOperationPending == true, "unbundled undo skipped native key delivery")
    check(client.writes == writes && client.text == "第一句话", "unbundled undo used an unreliable IMK replacement")
    controller.deactivateServer(client)
    print("PASS unbundled committed undo uses verified native selection before deletion")
}

for outcome in ["sent", "replaced"] {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation()
    firstSentence(controller, client)
    let id = currentClientID(controller)
    let writes = client.writes, sentCount = ActionPanel.sentCount
    controller.receive(["type": "end_input", "outcome": outcome, "client_id": id, "utterance_id": "first", "seq": 4])
    check(currentSession(controller) == nil, "old session survived \(outcome)")
    check(client.writes == writes && client.text == "第一句话", "retiring input changed submitted text")
    check(ActionPanel.sentCount == sentCount + (outcome == "sent" ? 1 : 0), "wrong submitted feedback")
    client.text = ""; client.selection = NSRange(location: 0, length: 0)
    controller.receive(["type": "begin", "client_id": id, "utterance_id": "new-answer", "seq": 1])
    controller.receive(["type": "end_input", "outcome": "sent", "client_id": id, "utterance_id": "first", "seq": 90])
    controller.receive(["type": "update", "client_id": id, "utterance_id": "first", "seq": 91, "text": "旧结果", "final": true])
    check(currentSession(controller)?.utteranceID == "new-answer" && client.text.isEmpty, "late completion replaced a new answer")
    controller.receive(["type": "end_input", "outcome": "sent", "client_id": id, "utterance_id": "new-answer", "seq": 2])
    check(currentSession(controller)?.phase == .listening, "unfinished input was reported as sent")
    controller.receive(["type": "update", "client_id": id, "utterance_id": "new-answer", "seq": 3, "text": "新回答", "final": true])
    check(client.text == "新回答", "next answer failed after retirement")
    controller.deactivateServer(client)
    print("PASS \(outcome) retires native input without writes, fences late replies, and starts a fresh answer")
}

// A short-lived controller must not discard another client's still-pending
// activation. The longer sequence replays the 2026-11-16 14:16:54 trace.
for sequence in ["minimal", "recorded"] {
    let target = ProxiMicInputController(), transient = ProxiMicInputController()
    let editor = LocalClient(), temporary = LocalClient()
    temporary.bundle = ""
    if sequence == "recorded" { transient.activateServer(temporary) }
    target.activateServer(editor)
    if sequence == "recorded" { transient.deactivateServer(temporary) }
    transient.activateServer(temporary)
    transient.deactivateServer(temporary)
    check(editor.reads == 0 && temporary.reads == 0, "callback burst read an unsettled client")
    drainActivation()
    check(IMEService.shared.activeController === target,
          "\(sequence) callback sequence lost the pending target")
    check(target.sendState(includeSnapshot: true, requestID: "after-transient"),
          "\(sequence) target remained stuck preparing")
    firstSentence(target, editor)
    check(temporary.reads == 0 && temporary.writes == 0, "retired transient client was accessed")
    target.deactivateServer(editor)
    check(IMEService.shared.activeController == nil, "completed target resurrected a retired client")
    print("PASS \(sequence) callback burst preserves only the live pending activation")
}

// A pending request is eligible only while its own lifecycle remains open.
for event in ["deactivate", "close"] {
    let target = ProxiMicInputController(), transient = ProxiMicInputController()
    let editor = LocalClient(), temporary = LocalClient()
    target.activateServer(editor)
    transient.activateServer(temporary)
    if event == "close" { target.inputControllerWillClose() }
    else { target.deactivateServer(editor) }
    transient.deactivateServer(temporary)
    drainActivation()
    check(IMEService.shared.activeController == nil, "\(event) restored a retired pending target")
    check(editor.reads == 0 && editor.writes == 0, "\(event) accessed the retired editor")
    print("PASS \(event) cancels a superseded pending activation")
}

// Once a newer client reaches preparation, older pending requests are obsolete.
do {
    let old = ProxiMicInputController(), newest = ProxiMicInputController()
    let oldClient = LocalClient(), newClient = LocalClient()
    old.activateServer(oldClient)
    newest.activateServer(newClient)
    drainActivation()
    firstSentence(newest, newClient)
    newest.deactivateServer(newClient)
    drainActivation()
    check(IMEService.shared.activeController == nil, "settled newer client revived an older request")
    check(oldClient.reads == 0 && oldClient.writes == 0, "superseded pending target was accessed")
    check(!(Mirror(reflecting: old).children.first { $0.label == "preparingActivation" }!.value as! Bool),
          "superseded target remained stuck preparing")
    old.deactivateServer(oldClient)
    print("PASS settled newer activation permanently retires older pending requests")
}

// A preserved pending request still belongs to its original foreground app.
for stage in ["settling", "bundle"] {
    let service = IMEService.shared
    let foreground = service.activationForegroundPID
    var pid: pid_t = 101
    service.activationForegroundPID = { pid }
    let target = ProxiMicInputController(), transient = ProxiMicInputController()
    let editor = LocalClient(), temporary = LocalClient()
    target.activateServer(editor)
    transient.activateServer(temporary)
    transient.deactivateServer(temporary)
    if stage == "settling" { pid = 102 }
    else { editor.onBundle = { pid = 102 } }
    drainActivation()
    check(service.activeController == nil, "\(stage) activation survived a foreground change")
    check(editor.reads == 0 && editor.writes == 0, "\(stage) activation accessed an old foreground editor")
    service.activationForegroundPID = foreground
    target.deactivateServer(editor)
    print("PASS preserved pending activation revalidates foreground at \(stage)")
}

// Remote reads can reenter lifecycle callbacks. Once preparation starts, a
// short-lived successor must not return ownership to that in-flight read.
do {
    let target = ProxiMicInputController(), transient = ProxiMicInputController()
    let editor = LocalClient(), temporary = LocalClient()
    editor.onBundle = {
        transient.activateServer(temporary)
        transient.deactivateServer(temporary)
    }
    target.activateServer(editor); drainActivation()
    check(IMEService.shared.activeController == nil, "transient switch revived an in-flight client read")
    check(editor.reads == 0 && editor.writes == 0, "retired preparation continued accessing its client")
    check(!target.sendState(includeSnapshot: true, requestID: "retired-preparation"),
          "retired preparation published a focus proof")
    target.deactivateServer(editor)
    print("PASS in-flight preparation cannot regain ownership after nested activation")
}

// A previously prepared editor is never a fallback after a transient switch.
do {
    let old = ProxiMicInputController(), transient = ProxiMicInputController()
    let oldClient = LocalClient(), temporary = LocalClient()
    old.activateServer(oldClient); drainActivation(); firstSentence(old, oldClient)
    transient.activateServer(temporary)
    transient.deactivateServer(temporary)
    drainActivation()
    check(IMEService.shared.activeController == nil, "transient switch resurrected an old input session")
    check(!old.sendState(includeSnapshot: true, requestID: "stale-target"), "old session published a focus proof")
    old.deactivateServer(oldClient)
    print("PASS transient switch never revives an already prepared session")
}

for point in ["super", "bundle", "configure", "snapshot"] {
    let old = ProxiMicInputController(), newest = ProxiMicInputController()
    let oldClient = LocalClient(), newClient = LocalClient()
    let reenter = { newest.activateServer(newClient) }
    switch point {
    case "super": IMKInputController.onActivate = reenter
    case "bundle": oldClient.onBundle = reenter
    case "configure": oldClient.onBundle = { oldClient.onBundle = reenter }
    default: oldClient.onRead = reenter
    }
    old.activateServer(oldClient)
    drainActivation()
    check(IMEService.shared.activeController === newest, "stale \(point) activation replaced the newest target")
    old.deactivateServer(oldClient)
    check(IMEService.shared.activeController === newest, "old deactivation cleared new target")
    firstSentence(newest, newClient)
    check(oldClient.writes == 0, "first Tap wrote into the old window")
    newest.deactivateServer(newClient)
    print("PASS reentrant activation at \(point)")
}

// An IMK controller may be reused while its own previous activation is in flight.
do {
    let controller = ProxiMicInputController()
    let oldClient = LocalClient(), newClient = LocalClient()
    oldClient.onBundle = { controller.activateServer(newClient) }
    controller.activateServer(oldClient)
    drainActivation()
    firstSentence(controller, newClient)
    check(oldClient.writes == 0, "same-controller reentry restored an old adapter")
    controller.deactivateServer(newClient)
    print("PASS same-controller reactivation")
}

// Native composition cleanup can itself activate a different target.
do {
    let old = ProxiMicInputController(), newest = ProxiMicInputController()
    let oldClient = LocalClient(), newClient = LocalClient()
    old.activateServer(oldClient)
    drainActivation()
    let id = currentClientID(old)
    old.receive(["type": "begin", "client_id": id, "utterance_id": "cleanup", "seq": 1])
    old.receive(["type": "update", "client_id": id, "utterance_id": "cleanup", "seq": 2, "text": "保留", "final": false])
    oldClient.onInsert = { newest.activateServer(newClient) }
    old.deactivateServer(oldClient)
    check(IMEService.shared.activeController === newest, "cleanup cleared a nested activation")
    drainActivation()
    firstSentence(newest, newClient)
    newest.deactivateServer(newClient)
    print("PASS reactivation during composition cleanup")
}
// A transient activation must never read/write a field before AppKit returns.
do {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client)
    check(client.reads == 0, "activation queried the editor synchronously")
    check(!controller.isUnboundIdleClient, "source recovery interrupted an unfinished activation")
    controller.receive(["type": "begin", "client_id": currentClientID(controller), "utterance_id": "early", "seq": 1])
    check(client.reads == 0 && client.writes == 0, "BEGIN entered an unfinished activation")
    controller.deactivateServer(client)
    drainActivation()
    check(client.reads == 0 && client.writes == 0, "deferred callback resurrected a retired client")
    print("PASS transient activation never queries or writes")
}
// A host ping can arrive while a synchronous IMK read pumps the run loop.
do {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client)
    drainActivation()
    client.onRead = {
        let reads = client.reads
        controller.sendState(includeSnapshot: true, requestID: "nested-ping")
        check(client.reads == reads, "nested state ping recursively read the editor")
    }
    controller.sendState(includeSnapshot: true, requestID: "outer-ping")
    firstSentence(controller, client)
    controller.deactivateServer(client)
    print("PASS reentrant state reads coalesced")
}
print("PASS 8 activation lifecycle regressions")

do {
    let controller = ProxiMicInputController(), client = LocalClient()
    client.hideDocumentRanges = true
    controller.activateServer(client)
    drainActivation()
    check(!controller.isUnboundIdleClient, "unavailable ranges triggered source recovery")
    firstSentence(controller, client)
    let id = currentClientID(controller)
    controller.receive(["type": "cancel", "client_id": id, "utterance_id": "first", "seq": 4])
    check(currentSession(controller)?.phase == .dictated && currentSession(controller)?.error.isEmpty == false,
          "unsupported controller undo blocked dictation or failed silently")
    controller.receive(["type": "begin", "client_id": id, "utterance_id": "second", "seq": 1])
    controller.receive(["type": "update", "client_id": id, "utterance_id": "second", "seq": 2, "text": "继续听写", "final": true])
    check(client.text == "第一句话继续听写" && currentSession(controller)?.phase == .dictated,
          "controller retained an unsupported-operation error across sentences")
    controller.receive(["type": "begin", "client_id": id, "utterance_id": "retired", "seq": 1])
    controller.deactivateServer(client)
    let writes = client.writes
    controller.receive(["type": "update", "client_id": id, "utterance_id": "retired", "seq": 2, "text": "不得写入", "final": true])
    check(client.writes == writes, "range-free dictation bypassed deactivation ownership")
    print("PASS controller permits range-free dictation after failed undo and rejects retired clients")
}


// Exercise the production recovery policy with a simulated OS; never switch
// the machine's real input source from a test.
for scenario in ["normal", "busy", "other_source", "target_changed", "source_changed", "failed"] {
    let recovery = InputSourceRecovery()
    var selected = "voice", target = true, operations: [String] = []
    if scenario == "other_source" { selected = "pinyin" }
    var result = ""
    var scheduled: (() -> Void)?
    recovery.recover(request: "tap", now: 10,
        eligible: { target && scenario != "busy" }, selected: { selected == "voice" },
        leave: {
            operations.append("leave")
            if scenario == "failed" { return false }
            selected = "ascii"
            if scenario == "target_changed" { target = false }
            if scenario == "source_changed" { selected = "pinyin" }
            return true
        }, mayReturn: { target && selected == "ascii" },
        restore: { operations.append("return"); selected = "voice"; return true },
        schedule: { scheduled = $0 }, completion: { result = $0 })
    check(!operations.contains("return"), "source returned before deactivation could drain")
    scheduled?()
    if scenario == "normal" {
        check(result == "refreshed" && operations == ["leave", "return"], "missing client was not recovered")
        var duplicate = ""
        recovery.recover(request: "tap", now: 11, eligible: { true }, selected: { true },
            leave: { fatalError("repeated recovery") }, mayReturn: { true }, restore: { true },
            schedule: { $0() }, completion: { duplicate = $0 })
        check(duplicate == "duplicate", "duplicate recovery ran twice")
        var cooldown = ""
        recovery.recover(request: "tap2", now: 11, eligible: { true }, selected: { true },
            leave: { fatalError("recovery loop") }, mayReturn: { true }, restore: { true },
            schedule: { $0() }, completion: { cooldown = $0 })
        check(cooldown == "cooldown", "recovery was not rate limited")
    } else {
        check(!operations.contains("return"), "recovery overwrote a changed target/source")
        if scenario == "busy" || scenario == "other_source" { check(operations.isEmpty, "recovery touched an active sentence or another source") }
    }
    print("PASS input-source recovery \(scenario)")
}

for scenario in ["cancelled", "source_changed", "target_changed"] {
    let recovery = InputSourceRecovery()
    var allowed = true
    var selected = "voice"
    var callback: (() -> Void)?
    var result = ""
    recovery.recover(request: scenario, now: 10, eligible: { true }, selected: { true },
        leave: { selected = "ascii"; return true }, mayReturn: { allowed && selected == "ascii" },
        restore: { fatalError("restored over a newer action") }, schedule: { callback = $0 }, completion: { result = $0 })
    check(callback != nil && result.isEmpty, "recovery did not yield asynchronously")
    if scenario == "source_changed" { selected = "pinyin" } else { allowed = false }
    callback?()
    check(result == "changed", "delayed recovery ignored newer user action")
    print("PASS asynchronous recovery fences \(scenario)")
}


// Old sender callbacks on a reused controller cannot retire the newer target.
do {
    let controller = ProxiMicInputController()
    let old = LocalClient(), fresh = LocalClient()
    controller.activateServer(old); drainActivation()
    controller.activateServer(fresh); drainActivation()
    controller.deactivateServer(old)
    check(IMEService.shared.activeController === controller, "retired sender ended current activation")
    firstSentence(controller, fresh)
    check(old.writes == 0, "retired sender received new dictation")
    controller.deactivateServer(fresh)
    check(IMEService.shared.activeController == nil, "real deactivation was ignored")
    print("PASS reused controller discards old sender but accepts current deactivation")
}
do {
    let controller = ProxiMicInputController(), client = LocalClient()
    client.marked = NSRange(location: 0, length: 99)
    controller.activateServer(client); drainActivation()
    controller.sendState(includeSnapshot: true, requestID: "startup")
    controller.receive(["type": "begin", "client_id": currentClientID(controller), "utterance_id": "no-old-mark", "seq": 1])
    check(client.markedReads == 0, "activation/BEGIN queried old composition")
    check(client.reads > 0 && client.writes == 0, "selection not retained or old text rewritten")
    controller.deactivateServer(client)
    print("PASS activation/BEGIN reads selection but never old composition")
}
do {
    let controller = ProxiMicInputController(), client = LocalClient()
    client.onRead = { controller.deactivateServer(client) }
    controller.activateServer(client); drainActivation()
    check(client.markedReads == 0, "retired snapshot continued querying remote client")
    check(IMEService.shared.activeController == nil, "retired read resurrected its target")
    print("PASS retired remote snapshot stops immediately")
}

// Delayed switching callbacks must retire preparation before any editor read.
do {
    let controller = ProxiMicInputController(), old = LocalClient(), fresh = LocalClient()
    controller.activateServer(old)
    Timer.scheduledTimer(withTimeInterval: 0.005, repeats: false) { _ in
        controller.sendState(includeSnapshot: true, requestID: "early-ping")
        check(old.reads == 0, "ping bypassed activation settling")
        controller.deactivateServer(old)
        controller.activateServer(fresh)
    }
    drainActivation()
    check(old.reads == 0 && old.writes == 0, "retired preparation touched old client")
    firstSentence(controller, fresh)
    controller.deactivateServer(fresh)
    print("PASS queued deactivate retires preparation before first remote read")
}

// Retired conversion preferences must never intercept function keys, even
// while the sentence is eligible for editing or has just been committed.
for final in [false, true] {
    for code: UInt16 in [96, 97, 98, 100, 101, 109, 103, 111] { // F5–F12
        let service = IMEService.shared
        service.transport.onMessage?(["type": "welcome", "protocol": 1, "epoch": "retired-keys"])
        service.transport.onMessage?(["type": "configure", "epoch": "retired-keys", "mode_switch_shortcut": "F7"])
        let controller = ProxiMicInputController(), client = LocalClient()
        client.text = "原文"; client.selection = NSRange(location: 2, length: 0)
        controller.activateServer(client); drainActivation()
        let id = currentClientID(controller)
        controller.receive(["type": "begin", "client_id": id, "utterance_id": "function-key", "seq": 1])
        controller.receive(["type": "update", "client_id": id, "utterance_id": "function-key", "seq": 2,
                            "text": "改得简短一些", "final": final])
        let session = currentSession(controller)!
        check(final || session.canEdit, "function-key test did not reach editable composition")
        let key = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: [.function], timestamp: 0,
                                  windowNumber: 0, context: nil, characters: "", charactersIgnoringModifiers: "",
                                  isARepeat: false, keyCode: code)!
        check(!controller.handle(key, client: client), "retired function key was consumed")
        check(!session.editRequested && session.phase != .editing, "retired function key requested editing")
        check(client.text == "原文改得简短一些", "function-key takeover lost current text")
        controller.deactivateServer(client)
    }
}
print("PASS retired F5–F12 conversion keys pass through before and after final text, including legacy F7 preference")

// The gesture/toolbar command remains the explicit editing entry point.
do {
    let controller = ProxiMicInputController(), client = LocalClient()
    client.text = "原文"; client.selection = NSRange(location: 2, length: 0)
    controller.activateServer(client); drainActivation()
    let id = currentClientID(controller)
    controller.receive(["type": "begin", "client_id": id, "utterance_id": "gesture-edit", "seq": 1])
    controller.receive(["type": "update", "client_id": id, "utterance_id": "gesture-edit", "seq": 2,
                        "text": "改得简短一些", "final": false])
    controller.receive(["type": "convert", "client_id": id, "utterance_id": "gesture-edit", "seq": 3])
    check(currentSession(controller)!.editRequested, "gesture conversion lost editing intent")
    controller.receive(["type": "update", "client_id": id, "utterance_id": "gesture-edit", "seq": 4,
                        "text": "改得简短一些", "final": true])
    check(currentSession(controller)!.phase == .editing, "gesture conversion did not start editing after final text")
    controller.deactivateServer(client)
    print("PASS gesture conversion still starts editing from the active composition")
}

// UI-only messages must not read/write a client, reconfigure keys or reset a sentence.
do {
    let service = IMEService.shared
    service.transport.onMessage?(["type": "welcome", "protocol": 1, "epoch": "hud-test"])
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation()
    let id = currentClientID(controller)
    controller.receive(["type": "begin", "client_id": id, "utterance_id": "hud-sentence", "seq": 1])
    controller.receive(["type": "update", "client_id": id, "utterance_id": "hud-sentence", "seq": 2,
                        "text": "仍在听写", "final": false])
    let before = (client.reads, client.writes, client.text, client.marked)
    let settings = (service.cancelShortcut, service.multiUndoEnabled)
    service.transport.onMessage?([
        "type": "configure_hud", "epoch": "hud-test",
        "scale_percent": 120,
        "gesture_hints": ["confirm": ["tap", ""], "undo": ["snap", ""], "switch_mode": ["swipe-right", ""]],
        "mode_switch_shortcut": "F1", "cancel_shortcut": "F2", "multi_undo_enabled": !settings.1
    ])
    check(client.reads == before.0 && client.writes == before.1 && client.text == before.2 && client.marked == before.3,
          "HUD configuration touched the active sentence")
    check(service.cancelShortcut == settings.0 && service.multiUndoEnabled == settings.1,
          "HUD configuration applied unrelated voice settings")
    check(ActionPanel.displayedHints.actions["undo"] == ["snap"], "new icons did not reach the active panel")
    check(ActionPanel.displayedAppearance.scalePercent == 120, "HUD size did not reach the active panel")
    controller.receive(["type": "update", "client_id": id, "utterance_id": "hud-sentence", "seq": 3,
                        "text": "仍在听写完成", "final": true])
    check(client.text == "仍在听写完成" && !isValidRange(client.marked), "HUD update interrupted the normal final commit")
    controller.deactivateServer(client)
    print("PASS HUD metadata changes icons without touching voice state or the editor")
}

// A gesture session shows an empty palette immediately, keeps it after a word,
// and rejects delayed events from the previous session in the same IMK client.
do {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation()
    let id = currentClientID(controller)
    controller.receive(["type": "stroke_begin", "client_id": id, "stroke_session": "s1"])
    check(StrokeCandidatePanel.visible && client.writes == 0, "stroke wake must show a blank palette without starting dictation")
    let points = [[0.2, 0.5], [0.8, 0.5]]
    controller.receive(["type": "stroke_trace", "client_id": id, "stroke_session": "s1", "points": points, "finished": true])
    check(StrokeCandidatePanel.lastTrace == points, "native view did not receive the shared canonical path")
    controller.receive(["type": "stroke_update", "client_id": id, "stroke_session": "s1", "code": "一", "candidates": ["二"]])
    controller.receive(["type": "stroke_commit", "client_id": id, "stroke_session": "s1", "request_id": "commit", "text": "二"])
    check(StrokeCandidatePanel.visible && client.text == "二", "committing a word closed stroke mode")
    let writes = client.writes
    controller.receive(["type": "stroke_clear", "client_id": id, "stroke_session": "s1"])
    check(StrokeCandidatePanel.visible && client.writes == writes, "clearing an empty code ended the session or erased committed text")
    controller.receive(["type": "stroke_end", "client_id": id, "stroke_session": "s1"])
    check(!StrokeCandidatePanel.visible && client.text == "二", "exit failed to preserve committed text")
    controller.receive(["type": "stroke_begin", "client_id": id, "stroke_session": "s2"])
    controller.receive(["type": "stroke_update", "client_id": id, "stroke_session": "s1", "code": "一", "candidates": ["一"]])
    controller.receive(["type": "stroke_end", "client_id": id, "stroke_session": "s1"])
    check(client.writes == writes && StrokeCandidatePanel.visible, "stale session changed the new composition")
    controller.deactivateServer(client)
    check(!StrokeCandidatePanel.visible, "empty stroke palette survived losing focus")
    print("PASS gesture stroke session lifecycle and stale-session fence")
}

// Space confirms the first candidate in the same insertion, including predictions.
do {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation()
    let id = currentClientID(controller)
    controller.receive(["type": "stroke_begin", "client_id": id, "stroke_session": "space"])
    controller.receive(["type": "stroke_update", "client_id": id, "stroke_session": "space", "code": "一", "candidates": ["二", "三"]])
    let writes = client.writes
    controller.receive(["type": "stroke_commit", "client_id": id, "stroke_session": "space", "request_id": "wrong", "text": "三 "])
    check(client.writes == writes, "space accepted a non-first candidate")
    controller.receive(["type": "stroke_commit", "client_id": id, "stroke_session": "space", "request_id": "first", "text": "二 "])
    check(client.text == "二 " && client.writes == writes + 1 && !isValidRange(client.marked),
          "candidate and space must replace preedit together")
    controller.receive(["type": "stroke_update", "client_id": id, "stroke_session": "space", "code": "", "prediction": true, "candidates": ["的"]])
    controller.receive(["type": "stroke_commit", "client_id": id, "stroke_session": "space", "request_id": "prediction", "text": "的 "])
    check(client.text == "二 的 ", "space did not confirm the first prediction")
    controller.receive(["type": "stroke_commit", "client_id": id, "stroke_session": "space", "request_id": "empty", "text": " "])
    check(client.text == "二 的  " && StrokeCandidatePanel.visible, "empty space ended stroke mode")
    controller.deactivateServer(client)
    print("PASS candidate plus space is one IMK insertion")
}

// Predictions remain unmarked until confirmed, share the stroke session fence,
// and disappear immediately when the editor takes over.
do {
    let controller = ProxiMicInputController(), client = LocalClient()
    client.text = "你好"; client.selection = NSRange(location: 2, length: 0)
    controller.activateServer(client); drainActivation()
    let id = currentClientID(controller)
    controller.receive(["type": "stroke_begin", "client_id": id, "stroke_session": "predict"])
    let update: [String: Any] = ["type": "stroke_update", "client_id": id, "stroke_session": "predict",
                                "code": "", "prediction": true, "candidates": ["吗", "的"]]
    controller.receive(update)
    check(client.writes == 0 && client.text == "你好" && !isValidRange(client.marked),
          "showing a prediction wrote into the editor")
    controller.receive(["type": "stroke_commit", "client_id": id, "stroke_session": "predict", "request_id": "invalid", "text": "啊"])
    check(client.writes == 0, "a character outside the displayed predictions was committed")
    let commit: [String: Any] = ["type": "stroke_commit", "client_id": id, "stroke_session": "predict", "request_id": "pred1", "text": "吗"]
    controller.receive(commit)
    check(client.writes == 1 && client.text == "你好吗" && StrokeCandidatePanel.visible,
          "a prediction without ink could not be confirmed")
    controller.receive(commit)
    check(client.writes == 1, "a prediction confirmation was replayed")
    controller.receive(update)
    let key = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: [], timestamp: 0,
                              windowNumber: 0, context: nil, characters: "x", charactersIgnoringModifiers: "x",
                              isARepeat: false, keyCode: 7)!
    _ = controller.handle(key, client: client)
    controller.receive(commit)
    check(client.writes == 1 && client.text == "你好吗", "keyboard takeover left stale prediction candidates")
    controller.receive(update)
    controller.receive(["type": "stroke_end", "client_id": id, "stroke_session": "predict"])
    controller.receive(update); controller.receive(commit)
    check(client.writes == 1 && !StrokeCandidatePanel.visible, "prediction revived an ended session")
    controller.deactivateServer(client)
    print("PASS unmarked predictions, explicit confirmation, replay and lifecycle fences")
}

// A successful mode switch requires the real palette to be visible.
do {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client)
    drainActivation()
    let id = currentClientID(controller)
    StrokeCandidatePanel.canShow = false
    controller.receive(["type": "stroke_begin", "client_id": id, "stroke_session": "invisible"])
    let active = Mirror(reflecting: controller).children.first { $0.label == "strokeActive" }!.value as! Bool
    check(!active && !StrokeCandidatePanel.visible && client.writes == 0,
          "an invisible stroke palette left the input method in stroke mode")
    StrokeCandidatePanel.canShow = true
    controller.deactivateServer(client)
    print("PASS invisible stroke palette cancels entry without writing")
}

// Leaving with pending strokes cancels them rather than selecting a candidate.
do {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation()
    let id = currentClientID(controller)
    controller.receive(["type": "stroke_begin", "client_id": id, "stroke_session": "cancel"])
    controller.receive(["type": "stroke_update", "client_id": id, "stroke_session": "cancel", "code": "一", "candidates": ["二"]])
    let key = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: [], timestamp: 0,
                              windowNumber: 0, context: nil, characters: "x", charactersIgnoringModifiers: "x",
                              isARepeat: false, keyCode: 7)!
    check(!controller.handle(key, client: client) && StrokeCandidatePanel.visible && client.text.isEmpty,
          "ordinary typing inside the same field must clear ink without ending stroke mode")
    controller.receive(["type": "stroke_update", "client_id": id, "stroke_session": "cancel", "code": "一", "candidates": ["二"]])
    controller.receive(["type": "stroke_end", "client_id": id, "stroke_session": "cancel"])
    check(client.text.isEmpty && !StrokeCandidatePanel.visible, "stroke exit committed an unselected candidate")
    controller.deactivateServer(client)
    print("PASS stroke exit discards only unconfirmed composition")
}

// Correction captures the current field's preceding text regardless of how it was entered.
for handoff in ["existing-text", "immediate", "source-return", "different-client", "changed-text"] {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation()
    if handoff == "existing-text" {
        client.text = "已有的输入框文本"; client.selection = NSRange(location: client.text.utf16.count, length: 0)
    } else { firstSentence(controller, client) }
    var target = client
    if !["immediate", "existing-text"].contains(handoff) {
        suspendSentence(controller)
        controller.deactivateServer(client)
        if handoff == "different-client" {
            target = LocalClient(); target.text = client.text; target.selection = client.selection
        }
        if handoff == "changed-text" {
            target.text = "另一段内容"; target.selection = NSRange(location: target.text.utf16.count, length: 0)
        }
        controller.activateServer(target); drainActivation()
    }
    let writes = target.writes
    controller.receive(["type": "stroke_begin", "client_id": currentClientID(controller),
                        "stroke_session": "correct-preceding-text", "correction_enabled": true])
    let correction = Mirror(reflecting: controller).children.first { $0.label == "strokeCorrection" }!.value as? StrokeTextCorrection
    check(correction?.valid == true && correction?.preceding.text == target.text,
          "did not capture the current editor's preceding text after \(handoff)")
    check(target.writes == writes, "capturing correction context must not write")
    controller.deactivateServer(target)
    print("PASS preceding-text correction scope: \(handoff)")
}

// Stroke composition uses the existing native client and never starts a voice sentence.
do {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation()
    let id = currentClientID(controller)
    controller.receive(["type": "stroke_update", "client_id": id, "code": "一", "candidates": ["一", "二"], "selected": 0])
    check(client.text == "一" && client.marked.length == 1, "stroke preedit was not marked")
    controller.receive(["type": "stroke_commit", "client_id": "stale", "request_id": "old", "text": "二"])
    check(client.text == "一" && client.marked.length == 1, "stale client committed stroke")
    client.onInsert = { controller.commitComposition(client) }
    controller.receive(["type": "stroke_commit", "client_id": id, "request_id": "one", "text": "二"])
    check(client.text == "二" && client.marked.location == NSNotFound, "stroke commit failed during client reentry")
    let writes = client.writes
    controller.receive(["type": "stroke_commit", "client_id": id, "request_id": "one", "text": "二"])
    check(client.writes == writes, "replayed stroke commit wrote twice")
    controller.deactivateServer(client)
    print("PASS native stroke preedit/commit, ownership and reentry")
}
do {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation()
    let id = currentClientID(controller)
    controller.receive(["type": "begin", "client_id": id, "utterance_id": "voice-before-stroke", "seq": 1])
    controller.receive(["type": "update", "client_id": id, "utterance_id": "voice-before-stroke", "seq": 2,
                        "text": "正在听写", "final": false])
    let before = (client.text, client.writes)
    controller.receive(["type": "stroke_update", "client_id": id, "code": "一", "candidates": ["一"], "selected": 0])
    check(client.text == before.0 && client.writes == before.1, "stroke interrupted active voice composition")
    controller.deactivateServer(client)
    print("PASS active voice composition rejects stroke input")
}
do {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation()
    let id = currentClientID(controller)
    controller.receive(["type": "stroke_update", "client_id": id, "code": "一", "candidates": ["一"], "selected": 0])
    controller.commitComposition(client)
    check(client.text.isEmpty && client.marked.location == NSNotFound, "IME takeover committed raw stroke symbols")
    let writes = client.writes
    controller.receive(["type": "stroke_commit", "client_id": id, "request_id": "late", "text": "一"])
    check(client.writes == writes, "cleared composition accepted late commit")
    controller.deactivateServer(client)
    print("PASS native takeover cancels uncommitted strokes")
}

final class ControllerClipboardFixture: ClipboardReadEnvironment {
    let client: LocalClient
    var now: TimeInterval = 0
    var changeCount = 1
    var contents: ClipboardContents = [["public.utf8-plain-text": Data("保留".utf8)]]
    var onCopy: ((Int64) -> Void)?
    init(_ client: LocalClient) { self.client = client }
    func current() -> Bool { true }
    func selection() -> NSRange { client.selection }
    func marked() -> NSRange { client.marked }
    func backup() throws -> ClipboardContents { contents }
    func text() -> String? { contents.first?["public.utf8-plain-text"].flatMap { String(data: $0, encoding: .utf8) } }
    func restore(_ saved: ClipboardContents, replacing count: Int) throws {
        guard changeCount == count else { throw ClipboardReadError(code: "pasteboard_restore_conflict") }
        contents = saved; changeCount += 1
    }
    func post(_ key: ClipboardReadKey, tag: Int64) throws {
        switch key {
        case .prefix: client.selection = NSRange(location: 0, length: client.selection.location)
        case .suffix: client.selection.length = client.text.utf16.count - client.selection.location
        case .copy:
            contents = [["public.utf8-plain-text": Data((client.text as NSString).substring(with: client.selection).utf8)]]
            changeCount += 1; onCopy?(tag)
        case .collapseStart: client.selection.length = 0
        case .collapseEnd: client.selection = NSRange(location: NSMaxRange(client.selection), length: 0)
        }
    }
    func pump() { now += 0.01 }
}
do {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation(); firstSentence(controller, client)
    let adapter = Mirror(reflecting: controller).children.first { $0.label == "adapter" }!.value as! NativeInputClient
    let environment = ControllerClipboardFixture(client)
    let reader = ClipboardBodyReader(environment)
    reader.onFinished = adapter.clipboardReader?.onFinished
    adapter.configureClipboardReader(reader)
    let original = client.selection, writes = client.writes
    var ownTag: Int64 = 0
    environment.onCopy = { tag in
        ownTag = tag
        let event = CGEvent(keyboardEventSource: nil, virtualKey: 8, keyDown: true)!
        event.flags = .maskCommand; event.setIntegerValueField(.eventSourceUserData, value: tag)
        check(!controller.handle(NSEvent(cgEvent: event), client: client), "active own copy key was swallowed")
        controller.receive(["type": "reset", "all": true])
        check(currentSession(controller)?.phase == .dictated, "host reset ran in the middle of copying")
        check(client.writes == writes, "copy caused preedit/write reentry")
    }
    check(reader.read(.prefix(tail: 0), validationStage: "coordination")?.text == "第一句话", "controller copy failed")
    check(client.selection == original && client.writes == writes, "controller copy moved the caret or wrote text")
    let late = CGEvent(keyboardEventSource: nil, virtualKey: 8, keyDown: true)!
    late.flags = .maskCommand; late.setIntegerValueField(.eventSourceUserData, value: ownTag)
    check(controller.handle(NSEvent(cgEvent: late), client: client), "late own copy key was not consumed")
    RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.03))
    let queued = Mirror(reflecting: controller).children.first { $0.label == "deferredMessages" }!.value as! [[String: Any]]
    check(queued.isEmpty && currentSession(controller)?.phase != .dictated, "deferred reset was lost after copy cleanup")
    controller.deactivateServer(client)
    print("PASS B84 controller serializes copy keys host messages and late delivery")
}


do {
    let controller = ProxiMicInputController(), client = LocalClient()
    controller.activateServer(client); drainActivation(); firstSentence(controller, client)
    let adapter = Mirror(reflecting: controller).children.first { $0.label == "adapter" }!.value as! NativeInputClient
    let environment = ControllerClipboardFixture(client)
    let active = ClipboardBodyReader(environment)
    active.onFinished = adapter.clipboardReader?.onFinished
    adapter.configureClipboardReader(active)
    environment.onCopy = { _ in
        controller.receive(["type": "reset", "all": true])
        controller.deactivateServer(client)
        let queued = Mirror(reflecting: controller).children.first { $0.label == "deferredMessages" }!.value as! [[String: Any]]
        check(queued.isEmpty, "old activation retained deferred reset for the next input session")
    }
    check(active.read(.prefix(tail: 0), validationStage: "retire") == nil, "retired activation returned a copy receipt")
    print("PASS B84 retiring activation discards deferred clipboard messages")
}

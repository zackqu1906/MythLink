import AppKit
import Carbon

enum RimeKeyboardMode: String, CaseIterable {
    case pinyin, wubi, doublePinyin, english

    private static let modeKey = "MythlinkRimeKeyboardMode"
    private static let chineseKey = "MythlinkRimeLastChineseMode"

    static var current: Self {
        get { Self(rawValue: UserDefaults.standard.string(forKey: modeKey) ?? "") ?? .pinyin }
        set {
            UserDefaults.standard.set(newValue.rawValue, forKey: modeKey)
            if newValue != .english { lastChinese = newValue }
        }
    }

    static var lastChinese: Self {
        get {
            guard let saved = Self(rawValue: UserDefaults.standard.string(forKey: chineseKey) ?? ""),
                  saved != .english else { return .pinyin }
            return saved
        }
        set { UserDefaults.standard.set(newValue.rawValue, forKey: chineseKey) }
    }

    var title: String {
        switch self {
        case .pinyin: return "拼音"
        case .wubi: return "五笔 86"
        case .doublePinyin: return "小鹤双拼"
        case .english: return "英文"
        }
    }

    var schema: RimeSchema? {
        switch self {
        case .pinyin: return .pinyin
        case .wubi: return .wubi
        case .doublePinyin: return .doublePinyin
        case .english: return nil
        }
    }
}

enum RimeKeyboardEvent {
    enum CandidateAction: Equatable {
        case page(Int32)
        case select(Int)
    }

    static let shortcutModifiers: NSEvent.ModifierFlags = [.command, .control, .option, .shift, .function]
    static let implicitPagingKeys = Set("-=,.".utf8.map(Int32.init))

    private static let special: [UInt16: Int32] = [
        36: 0xff0d, 76: 0xff8d, 48: 0xff09, 51: 0xff08, 53: 0xff1b,
        115: 0xff50, 116: 0xff55, 117: 0xffff, 119: 0xff57, 121: 0xff56,
        123: 0xff51, 124: 0xff53, 125: 0xff54, 126: 0xff52
    ]

    static func togglesEnglish(_ event: NSEvent) -> Bool {
        event.keyCode == UInt16(kVK_Space)
            && event.modifierFlags.intersection(shortcutModifiers) == [.control, .shift]
    }

    static func candidateAction(_ event: NSEvent) -> CandidateAction? {
        let modifiers = event.modifierFlags.intersection(shortcutModifiers)
        if modifiers == .shift, (event.keyCode == UInt16(kVK_ANSI_Equal) || event.characters == "+"),
           RimeKeyboardPreferences.pageMinusPlus {
            return .page(0xff56)
        }
        guard modifiers.isEmpty else { return nil }
        if event.characters == "+", RimeKeyboardPreferences.pageMinusPlus { return .page(0xff56) }
        switch Int(event.keyCode) {
        case kVK_ANSI_Minus, kVK_ANSI_KeypadMinus: return RimeKeyboardPreferences.pageMinusPlus ? .page(0xff55) : nil
        case kVK_ANSI_Equal, kVK_ANSI_KeypadPlus: return RimeKeyboardPreferences.pageMinusPlus ? .page(0xff56) : nil
        case kVK_ANSI_LeftBracket: return RimeKeyboardPreferences.pageBrackets ? .page(0xff55) : nil
        case kVK_ANSI_RightBracket: return RimeKeyboardPreferences.pageBrackets ? .page(0xff56) : nil
        case kVK_ANSI_Semicolon: return RimeKeyboardPreferences.selectSecondThird ? .select(1) : nil
        case kVK_ANSI_Quote: return RimeKeyboardPreferences.selectSecondThird ? .select(2) : nil
        case kVK_ANSI_Comma: return RimeKeyboardPreferences.selectFourthFifth ? .select(3) : nil
        case kVK_ANSI_Period: return RimeKeyboardPreferences.selectFourthFifth ? .select(4) : nil
        default: return nil
        }
    }

    static func key(_ event: NSEvent) -> (code: Int32, modifiers: Int32)? {
        guard event.modifierFlags.intersection([.command, .control, .option]).isEmpty else { return nil }
        let shift: Int32 = event.modifierFlags.contains(.shift) ? 1 : 0
        if let code = special[event.keyCode] { return (code, shift) }
        guard let characters = event.characters?.unicodeScalars,
              characters.count == 1, let scalar = characters.first,
              (32...126).contains(scalar.value) else { return nil }
        return (Int32(scalar.value), shift)
    }
}

struct RimeShiftTap {
    private var shiftWasDown = false
    private var pressed: (keyCode: UInt16, time: TimeInterval)?

    mutating func observe(_ event: NSEvent, enabled: Bool) -> Bool {
        let modifiers = event.modifierFlags.intersection(RimeKeyboardEvent.shortcutModifiers)
        let shiftDown = modifiers.contains(.shift)
        defer { shiftWasDown = shiftDown }
        let previousPress = pressed
        pressed = nil
        guard enabled, event.type == .flagsChanged,
              [UInt16(kVK_Shift), UInt16(kVK_RightShift)].contains(event.keyCode) else { return false }
        if shiftDown, !shiftWasDown, modifiers == .shift {
            pressed = (event.keyCode, event.timestamp)
        }
        guard modifiers.isEmpty, let previousPress, previousPress.keyCode == event.keyCode else { return false }
        return event.timestamp - previousPress.time <= 0.5
    }
}

final class RimeLanguageHUD {
    private let window = InputPaletteWindow(contentRect: .zero,
        styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: true)
    private let label = NSTextField(labelWithString: "")
    private var dismissTimer: Timer?
    var isVisible: Bool { window.isVisible }

    init() {
        window.identifier = NSUserInterfaceItemIdentifier("mythlink-rime-language-hud")
        window.appearance = NSAppearance(named: .darkAqua)
        window.isFloatingPanel = true
        window.ignoresMouseEvents = true
        window.hidesOnDeactivate = false
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = true
        window.isReleasedWhenClosed = false
        window.animationBehavior = .none
        window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]

        let surface = InputPaletteSurface()
        label.alignment = .center
        label.font = .systemFont(ofSize: 20, weight: .medium)
        label.textColor = .secondaryLabelColor
        label.translatesAutoresizingMaskIntoConstraints = false
        surface.addSubview(label)
        NSLayoutConstraint.activate([
            label.centerXAnchor.constraint(equalTo: surface.centerXAnchor),
            label.centerYAnchor.constraint(equalTo: surface.centerYAnchor)
        ])
        window.contentView = surface
    }

    func show(_ mode: RimeKeyboardMode, caret: NSRect, clientLevel: Int32) {
        guard let screen = NSScreen.screens.first(where: { $0.frame.intersects(caret.insetBy(dx: -1, dy: -1)) }) else {
            hide()
            return
        }
        let bounds = screen.visibleFrame
        let size = NSSize(width: 68, height: InputPaletteStyle.rowHeight + 6)
        let gap = InputPaletteStyle.caretGap
        let below = caret.minY - size.height - gap
        let y = below >= bounds.minY ? below : caret.maxY + gap
        let origin = NSPoint(x: max(bounds.minX, min(caret.maxX + gap, bounds.maxX - size.width)),
                             y: max(bounds.minY, min(y, bounds.maxY - size.height)))
        label.stringValue = mode == .english ? "英文" : "中文"
        window.level = NSWindow.Level(rawValue: max(NSWindow.Level.floating.rawValue, Int(clientLevel) + 1))
        window.setFrame(NSRect(origin: origin, size: size), display: true)
        window.orderFrontRegardless()

        dismissTimer?.invalidate()
        let timer = Timer(timeInterval: 0.85, repeats: false) { [weak self] _ in self?.hide() }
        dismissTimer = timer
        RunLoop.main.add(timer, forMode: .common)
    }

    func hide() {
        dismissTimer?.invalidate()
        dismissTimer = nil
        window.orderOut(nil)
    }
}

private final class RimeCandidateCell: NSButtonCell {
    static let horizontalPadding: CGFloat = 10

    override func drawInterior(withFrame cellFrame: NSRect, in controlView: NSView) {
        super.drawInterior(withFrame: cellFrame.insetBy(dx: Self.horizontalPadding, dy: 0), in: controlView)
    }
}

final class RimeCandidatePanel: NSObject {
    private let window = InputPaletteWindow(contentRect: .zero,
        styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: true)
    var choose: ((Int) -> Void)?

    override init() {
        super.init()
        window.isFloatingPanel = true
        window.becomesKeyOnlyIfNeeded = true
        window.hidesOnDeactivate = false
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = true
        window.isReleasedWhenClosed = false
        window.animationBehavior = .none
        window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
    }

    func showAnalysisStatus(caret: NSRect, clientLevel: Int32) {
        guard let screen = screen(containing: caret) else { hide(); return }
        let label = NSTextField(labelWithString: "分析中…")
        label.font = .systemFont(ofSize: RimeKeyboardPreferences.fontSize, weight: .medium)
        label.textColor = .secondaryLabelColor
        label.translatesAutoresizingMaskIntoConstraints = false
        let surface = InputPaletteSurface()
        surface.addSubview(label)
        NSLayoutConstraint.activate([
            label.centerXAnchor.constraint(equalTo: surface.centerXAnchor),
            label.centerYAnchor.constraint(equalTo: surface.centerYAnchor)
        ])
        let size = NSSize(width: ceil(label.intrinsicContentSize.width) + 28,
                          height: max(InputPaletteStyle.rowHeight, ceil(label.intrinsicContentSize.height) + 12))
        window.ignoresMouseEvents = true
        window.contentView = surface
        position(size: size, caret: caret, clientLevel: clientLevel, bounds: screen.visibleFrame)
    }

    func update(_ composition: RimeComposition, caret: NSRect?, clientLevel: Int32, forceVertical: Bool = false) {
        guard !composition.candidates.isEmpty, let caret, let screen = screen(containing: caret) else { hide(); return }

        let horizontal = !forceVertical && RimeKeyboardPreferences.layout == .horizontal
        let fontSize = RimeKeyboardPreferences.fontSize
        let candidateFont = NSFont.systemFont(ofSize: fontSize, weight: .medium)
        let keyFont = NSFont.monospacedDigitSystemFont(ofSize: max(10, fontSize - 4), weight: .medium)
        let codeFont = composition.candidateCodes.isEmpty ? nil
            : NSFont.monospacedSystemFont(ofSize: max(10, fontSize - 3), weight: .regular)
        let rows = NSStackView()
        rows.orientation = horizontal ? .horizontal : .vertical
        rows.alignment = horizontal ? .centerY : .leading
        rows.spacing = horizontal ? 4 : 2
        let inset: CGFloat = 4
        rows.edgeInsets = NSEdgeInsets(top: inset, left: inset, bottom: inset, right: inset)
        let buttons = composition.candidates.enumerated().map { index, candidate in
            let label = composition.candidateLabels.indices.contains(index)
                ? composition.candidateLabels[index] : String(index + 1)
            let highlighted = index == composition.highlightedIndex
            let title = NSMutableAttributedString()
            if !label.isEmpty {
                title.append(NSAttributedString(string: label + "  ", attributes: [
                    .font: keyFont, .foregroundColor: highlighted ? NSColor.white.withAlphaComponent(0.88) : NSColor.secondaryLabelColor
                ]))
            }
            let candidateAttributes: [NSAttributedString.Key: Any] = [
                .font: candidateFont, .foregroundColor: highlighted ? NSColor.white : NSColor.labelColor
            ]
            title.append(NSAttributedString(string: candidate, attributes: candidateAttributes))
            if let codeFont, composition.candidateCodes.indices.contains(index), !composition.candidateCodes[index].isEmpty {
                title.append(NSAttributedString(string: "  " + composition.candidateCodes[index], attributes: [
                    .font: codeFont, .foregroundColor: highlighted ? NSColor.white.withAlphaComponent(0.88) : NSColor.secondaryLabelColor
                ]))
            }
            let button = NSButton()
            button.cell = RimeCandidateCell(textCell: "")
            button.target = self
            button.action = #selector(selectCandidate(_:))
            button.tag = index
            button.alignment = .left
            button.bezelStyle = .inline
            button.isBordered = false
            button.lineBreakMode = .byTruncatingTail
            button.attributedTitle = title
            if highlighted {
                button.wantsLayer = true
                button.layer?.cornerRadius = InputPaletteStyle.cornerRadius - 4
                button.layer?.backgroundColor = InputPaletteStyle.selection.cgColor
            }
            return button
        }

        let bounds = screen.visibleFrame
        let widths = buttons.map { ceil($0.attributedTitle.size().width) + 2 * RimeCandidateCell.horizontalPadding }
        let totalWidth = widths.reduce(0, +)
        let gaps = horizontal ? rows.spacing * CGFloat(buttons.count - 1) : 0
        let availableWidth = max(1, bounds.width - 2 * inset - gaps)
        let sharedWidth = min(availableWidth, widths.max() ?? 0)
        let widthScale = min(1, availableWidth / totalWidth)
        for (button, width) in zip(buttons, widths) {
            button.translatesAutoresizingMaskIntoConstraints = false
            rows.addArrangedSubview(button)
            NSLayoutConstraint.activate([
                button.widthAnchor.constraint(equalToConstant: horizontal ? floor(width * widthScale) : sharedWidth),
                button.heightAnchor.constraint(equalToConstant: max(InputPaletteStyle.rowHeight, ceil(fontSize) + 12))
            ])
        }

        let surface = InputPaletteSurface()
        rows.translatesAutoresizingMaskIntoConstraints = false
        surface.addSubview(rows)
        NSLayoutConstraint.activate([
            rows.topAnchor.constraint(equalTo: surface.topAnchor),
            rows.leadingAnchor.constraint(equalTo: surface.leadingAnchor),
            rows.trailingAnchor.constraint(equalTo: surface.trailingAnchor),
            rows.bottomAnchor.constraint(equalTo: surface.bottomAnchor)
        ])
        window.ignoresMouseEvents = false
        window.contentView = surface
        position(size: rows.fittingSize, caret: caret, clientLevel: clientLevel, bounds: bounds)
    }

    private func screen(containing caret: NSRect) -> NSScreen? {
        NSScreen.screens.first { $0.frame.intersects(caret) || $0.frame.contains(caret.origin) }
    }

    private func position(size: NSSize, caret: NSRect, clientLevel: Int32, bounds: NSRect) {
        let below = caret.minY - size.height - InputPaletteStyle.caretGap
        let y = below >= bounds.minY ? below : caret.maxY + InputPaletteStyle.caretGap
        let x = max(bounds.minX, min(caret.minX, bounds.maxX - size.width))
        window.level = NSWindow.Level(rawValue: max(NSWindow.Level.floating.rawValue, Int(clientLevel) + 1))
        window.setFrame(NSRect(x: x, y: max(bounds.minY, min(y, bounds.maxY - size.height)),
                               width: size.width, height: size.height), display: true)
        window.orderFrontRegardless()
    }

    func hide() { window.orderOut(nil) }

    var isVisible: Bool { window.isVisible }

    @objc private func selectCandidate(_ sender: NSButton) {
        if sender.window === window { choose?(sender.tag) }
    }
}

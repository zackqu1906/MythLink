import AppKit

enum RimeKeyboardMode: String, CaseIterable {
    case pinyin, wubi, doublePinyin, english

    private static let modeKey = "MythlinkRimeKeyboardMode"
    private static let chineseKey = "MythlinkRimeLastChineseMode"

    static var current: Self {
        get { Self(rawValue: UserDefaults.standard.string(forKey: modeKey) ?? "") ?? .pinyin }
        set {
            UserDefaults.standard.set(newValue.rawValue, forKey: modeKey)
            if newValue != .english { UserDefaults.standard.set(newValue.rawValue, forKey: chineseKey) }
        }
    }

    static var lastChinese: Self {
        guard let saved = Self(rawValue: UserDefaults.standard.string(forKey: chineseKey) ?? ""),
              saved != .english else { return .pinyin }
        return saved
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
    private static let special: [UInt16: Int32] = [
        36: 0xff0d, 76: 0xff8d, 48: 0xff09, 51: 0xff08, 53: 0xff1b,
        115: 0xff50, 116: 0xff55, 117: 0xffff, 119: 0xff57, 121: 0xff56,
        123: 0xff51, 124: 0xff53, 125: 0xff54, 126: 0xff52
    ]

    static func togglesEnglish(_ event: NSEvent) -> Bool {
        let modifiers = event.modifierFlags.intersection([.command, .control, .option, .shift])
        return event.keyCode == 49 && modifiers == [.control, .shift]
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

private final class RimeCandidateWindow: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

final class RimeCandidatePanel: NSObject {
    private let window = RimeCandidateWindow(contentRect: .zero,
        styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: true)
    var choose: ((Int) -> Void)?

    override init() {
        super.init()
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = true
        window.isReleasedWhenClosed = false
        window.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
    }

    func update(_ composition: RimeComposition, caret: NSRect?, clientLevel: Int32) {
        guard !composition.candidates.isEmpty, let caret, let screen = NSScreen.screens.first(where: {
            $0.frame.intersects(caret) || $0.frame.contains(caret.origin)
        }) else { hide(); return }

        let rows = NSStackView()
        rows.orientation = .vertical
        rows.alignment = .leading
        rows.spacing = 2
        rows.edgeInsets = NSEdgeInsets(top: 6, left: 8, bottom: 6, right: 8)
        for (index, candidate) in composition.candidates.enumerated() {
            let label = composition.candidateLabels.indices.contains(index)
                ? composition.candidateLabels[index] : String(index + 1)
            let button = NSButton(title: "\(label)  \(candidate)", target: self, action: #selector(selectCandidate(_:)))
            button.tag = index
            button.alignment = .left
            button.bezelStyle = .inline
            button.isBordered = false
            let highlighted = index == composition.highlightedIndex
            button.font = .systemFont(ofSize: 15, weight: highlighted ? .semibold : .regular)
            button.contentTintColor = highlighted ? .controlAccentColor : .labelColor
            button.lineBreakMode = .byTruncatingTail
            button.widthAnchor.constraint(lessThanOrEqualToConstant: screen.visibleFrame.width - 16).isActive = true
            rows.addArrangedSubview(button)
        }

        let surface = NSVisualEffectView()
        surface.material = .popover
        surface.state = .active
        surface.wantsLayer = true
        surface.layer?.cornerRadius = 9
        surface.layer?.masksToBounds = true
        rows.translatesAutoresizingMaskIntoConstraints = false
        surface.addSubview(rows)
        NSLayoutConstraint.activate([
            rows.topAnchor.constraint(equalTo: surface.topAnchor),
            rows.leadingAnchor.constraint(equalTo: surface.leadingAnchor),
            rows.trailingAnchor.constraint(equalTo: surface.trailingAnchor),
            rows.bottomAnchor.constraint(equalTo: surface.bottomAnchor)
        ])
        window.contentView = surface
        let size = rows.fittingSize
        let bounds = screen.visibleFrame
        let below = caret.minY - size.height - 5
        let y = below >= bounds.minY ? below : caret.maxY + 5
        let x = max(bounds.minX, min(caret.minX, bounds.maxX - size.width))
        window.level = NSWindow.Level(rawValue: max(NSWindow.Level.floating.rawValue, Int(clientLevel) + 1))
        window.setFrame(NSRect(x: x, y: min(y, bounds.maxY - size.height),
                               width: size.width, height: size.height), display: true)
        window.orderFrontRegardless()
    }

    func hide() { window.orderOut(nil) }

    @objc private func selectCandidate(_ sender: NSButton) {
        if sender.window === window { choose?(sender.tag) }
    }
}

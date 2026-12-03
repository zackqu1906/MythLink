import AppKit

enum RimeKeyboardPreferences {
    enum Layout: String, CaseIterable {
        case horizontal, vertical

        var title: String { self == .horizontal ? "横排" : "竖排" }
    }

    static let fontSizes: [CGFloat] = [13, 15, 18]
    private static let layoutKey = "MythlinkRimeCandidateLayout"
    private static let fontSizeKey = "MythlinkRimeCandidateFontSize"
    private static let englishToggleKey = "MythlinkRimeEnglishToggleEnabled"
    private static let asciiPunctuationKey = "MythlinkRimeASCIIPunctuation"

    static var layout: Layout {
        get { Layout(rawValue: UserDefaults.standard.string(forKey: layoutKey) ?? "") ?? .vertical }
        set { UserDefaults.standard.set(newValue.rawValue, forKey: layoutKey) }
    }

    static var fontSize: CGFloat {
        get {
            let size = CGFloat(UserDefaults.standard.double(forKey: fontSizeKey))
            return fontSizes.contains(size) ? size : 15
        }
        set { UserDefaults.standard.set(Double(newValue), forKey: fontSizeKey) }
    }

    static var englishToggleEnabled: Bool {
        get { UserDefaults.standard.object(forKey: englishToggleKey) as? Bool ?? true }
        set { UserDefaults.standard.set(newValue, forKey: englishToggleKey) }
    }

    static var asciiPunctuation: Bool {
        get { UserDefaults.standard.bool(forKey: asciiPunctuationKey) }
        set { UserDefaults.standard.set(newValue, forKey: asciiPunctuationKey) }
    }
}

final class RimeKeyboardPreferencesWindow: NSObject, NSWindowDelegate {
    static let shared = RimeKeyboardPreferencesWindow()
    private static let showNotification = Notification.Name("com.proximic.inputmethod.ProxiMicVoice.showKeyboardPreferences")

    private let chineseModes = RimeKeyboardMode.allCases.filter { $0.schema != nil }
    private lazy var scheme = popup(chineseModes.map(\.title), action: #selector(changeScheme))
    private lazy var layout = popup(RimeKeyboardPreferences.Layout.allCases.map(\.title), action: #selector(changeLayout))
    private lazy var size = popup(RimeKeyboardPreferences.fontSizes.map { "\(Int($0)) pt" }, action: #selector(changeFontSize))
    private lazy var punctuation = popup(["中文", "英文"], action: #selector(changePunctuation))
    private lazy var shortcut = NSButton(checkboxWithTitle: "⌃⇧ 空格", target: self, action: #selector(changeShortcut))
    private lazy var window: NSWindow = {
        let window = NSWindow(contentRect: .zero, styleMask: [.titled, .closable], backing: .buffered, defer: true)
        window.title = "输入法设置"
        window.isReleasedWhenClosed = false
        window.delegate = self

        let controls: [(String, NSControl)] = [
            ("中文方案", scheme), ("候选排列", layout), ("候选字号", size),
            ("标点样式", punctuation), ("中英文切换", shortcut)
        ]
        let rows = controls.map { title, control -> [NSView] in
            control.setAccessibilityLabel(title)
            return [NSTextField(labelWithString: title), control]
        }
        shortcut.setAccessibilityLabel("中英文切换快捷键 Control、Shift 和空格")
        let grid = NSGridView(views: rows)
        grid.rowSpacing = 11
        grid.columnSpacing = 16
        grid.column(at: 0).xPlacement = .trailing
        grid.column(at: 1).xPlacement = .leading
        grid.column(at: 1).width = 168
        grid.translatesAutoresizingMaskIntoConstraints = false
        let content = NSView()
        content.addSubview(grid)
        NSLayoutConstraint.activate([
            grid.centerXAnchor.constraint(equalTo: content.centerXAnchor),
            grid.centerYAnchor.constraint(equalTo: content.centerYAnchor)
        ])
        window.contentView = content
        window.setContentSize(NSSize(width: 320, height: grid.fittingSize.height + 44))
        window.center()
        return window
    }()

    func listenForOpenRequests() {
        DistributedNotificationCenter.default().addObserver(
            self, selector: #selector(openRequested(_:)), name: Self.showNotification,
            object: String(ProcessInfo.processInfo.processIdentifier), suspensionBehavior: .deliverImmediately
        )
    }

    func present() {
        reloadControls()
        if #available(macOS 14.0, *) { NSApp.activate() }
        else { NSApp.activate(ignoringOtherApps: true) }
        window.makeKeyAndOrderFront(nil)
        window.orderFrontRegardless()
    }

    func windowDidBecomeKey(_ notification: Notification) { reloadControls() }

    @objc private func openRequested(_ notification: Notification) {
        ProxiMicInputController.showRimePreferences()
    }

    private func popup(_ titles: [String], action: Selector) -> NSPopUpButton {
        let popup = NSPopUpButton(frame: .zero, pullsDown: false)
        popup.addItems(withTitles: titles)
        popup.target = self
        popup.action = action
        return popup
    }

    private func reloadControls() {
        let mode = RimeKeyboardMode.current
        scheme.selectItem(at: chineseModes.firstIndex(of: mode == .english ? .lastChinese : mode) ?? 0)
        layout.selectItem(at: RimeKeyboardPreferences.Layout.allCases.firstIndex(of: RimeKeyboardPreferences.layout) ?? 0)
        size.selectItem(at: RimeKeyboardPreferences.fontSizes.firstIndex(of: RimeKeyboardPreferences.fontSize) ?? 1)
        punctuation.selectItem(at: RimeKeyboardPreferences.asciiPunctuation ? 1 : 0)
        shortcut.state = RimeKeyboardPreferences.englishToggleEnabled ? .on : .off
    }

    @objc private func changeScheme() {
        let mode = chineseModes[scheme.indexOfSelectedItem]
        if RimeKeyboardMode.current == .english { RimeKeyboardMode.lastChinese = mode }
        else { RimeKeyboardMode.current = mode }
    }

    @objc private func changeLayout() {
        RimeKeyboardPreferences.layout = RimeKeyboardPreferences.Layout.allCases[layout.indexOfSelectedItem]
    }

    @objc private func changeFontSize() {
        RimeKeyboardPreferences.fontSize = RimeKeyboardPreferences.fontSizes[size.indexOfSelectedItem]
    }

    @objc private func changePunctuation() { RimeKeyboardPreferences.asciiPunctuation = punctuation.indexOfSelectedItem == 1 }

    @objc private func changeShortcut() { RimeKeyboardPreferences.englishToggleEnabled = shortcut.state == .on }
}

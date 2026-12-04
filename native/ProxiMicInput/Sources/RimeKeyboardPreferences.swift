import AppKit

enum RimeKeyboardPreferences {
    enum Layout: String {
        case horizontal, vertical
    }

    enum EnglishShortcut: String {
        case controlShiftSpace, shift, disabled
    }

    static let fontSizes: [CGFloat] = [13, 15, 18]
    private static let layoutKey = "MythlinkRimeCandidateLayout"
    private static let fontSizeKey = "MythlinkRimeCandidateFontSize"
    private static let englishToggleKey = "MythlinkRimeEnglishToggleEnabled"
    private static let asciiPunctuationKey = "MythlinkRimeASCIIPunctuation"
    private static let pageShortcutKey = "MythlinkRimePageShortcut"
    private static let candidateShortcutKey = "MythlinkRimeCandidateShortcut"
    private static let pageMinusPlusKey = "MythlinkRimePageMinusPlus"
    private static let pageBracketsKey = "MythlinkRimePageBrackets"
    private static let selectSecondThirdKey = "MythlinkRimeSelectSecondThird"
    private static let selectFourthFifthKey = "MythlinkRimeSelectFourthFifth"
    private static let englishShortcutKey = "MythlinkRimeEnglishShortcut"
    private static let keyboardPolishKey = "MythlinkRimeKeyboardPolishEnabled"
    private static let wubiShowCodesKey = "MythlinkRimeWubiShowCodes"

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

    static var pageMinusPlus: Bool {
        UserDefaults.standard.object(forKey: pageMinusPlusKey) as? Bool ?? true
    }

    static var pageBrackets: Bool {
        (UserDefaults.standard.object(forKey: pageBracketsKey) as? Bool)
            ?? (UserDefaults.standard.string(forKey: pageShortcutKey) == "brackets")
    }

    static var selectSecondThird: Bool {
        UserDefaults.standard.object(forKey: selectSecondThirdKey) as? Bool ?? legacyPunctuationSelection
    }

    static var selectFourthFifth: Bool {
        UserDefaults.standard.object(forKey: selectFourthFifthKey) as? Bool ?? legacyPunctuationSelection
    }

    private static var legacyPunctuationSelection: Bool {
        UserDefaults.standard.string(forKey: candidateShortcutKey) == "punctuation"
    }

    static var englishShortcut: EnglishShortcut {
        get {
            if let shortcut = EnglishShortcut(rawValue: UserDefaults.standard.string(forKey: englishShortcutKey) ?? "") {
                return shortcut
            }
            if let legacy = UserDefaults.standard.object(forKey: englishToggleKey) as? Bool {
                return legacy ? .controlShiftSpace : .disabled
            }
            return .shift
        }
        set { UserDefaults.standard.set(newValue.rawValue, forKey: englishShortcutKey) }
    }

    static var asciiPunctuation: Bool {
        UserDefaults.standard.bool(forKey: asciiPunctuationKey)
    }

    static var keyboardPolishEnabled: Bool {
        UserDefaults.standard.bool(forKey: keyboardPolishKey)
    }

    static var wubiShowCodes: Bool {
        UserDefaults.standard.bool(forKey: wubiShowCodesKey)
    }
}

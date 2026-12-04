import Foundation

#if canImport(CRime)
import func CRime.MythlinkRimeAPI
import func CRime.MythlinkRimeCommit
import func CRime.MythlinkRimeContext
import func CRime.MythlinkRimeTraits
import struct CRime.RimeApi
import typealias CRime.RimeSessionId
#endif

enum RimeSchema: String {
    case pinyin = "luna_pinyin_simp"
    case wubi = "wubi86"
    case doublePinyin = "double_pinyin_flypy"
}

struct RimeComposition {
    let text: String
    let selection: NSRange
    let candidates: [String]
    let candidateLabels: [String]
    let highlightedIndex: Int
    var candidateCodes: [String] = []
}

struct RimeKeyResult {
    let handled: Bool
    let commit: String?
    let composition: RimeComposition?

    fileprivate static let ignored = RimeKeyResult(handled: false, commit: nil, composition: nil)
}

#if canImport(CRime)
final class RimeRuntime {
    fileprivate static let shared: RimeRuntime? = {
        guard let dictionaryDirectory = bundleDataDirectory,
              let applicationSupport = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
        else { return nil }
        let userDataDirectory = applicationSupport.appendingPathComponent("Mythlink/Rime", isDirectory: true)
        let fallbackVocabulary = applicationSupport.appendingPathComponent("ProxiMic Voice/data/hotwords.json")
        return RimeRuntime(sharedDataDirectory: dictionaryDirectory, userDataDirectory: userDataDirectory, vocabulary: {
            guard let path = UserDefaults.standard.string(forKey: "MythlinkRimeHotwordPath"), path.hasPrefix("/") else {
                return fallbackVocabulary
            }
            return URL(fileURLWithPath: path)
        })
    }()

    fileprivate static let bundleDataDirectory: URL? = {
        guard let directory = Bundle.main.resourceURL?.appendingPathComponent("Rime", isDirectory: true),
              FileManager.default.isReadableFile(atPath: directory.appendingPathComponent("default.yaml").path)
        else { return nil }
        return directory
    }()

    fileprivate let api: RimeApi
    fileprivate let personalVocabulary: RimePersonalVocabulary?
    private let wubiTableURL: URL
    fileprivate lazy var wubiCodeHints = Self.loadWubiCodeHints(wubiTableURL)

    init?(sharedDataDirectory: URL, userDataDirectory: URL, vocabulary: (() -> URL)? = nil) {
        guard let api = MythlinkRimeAPI()?.pointee else { return nil }
        do {
            try FileManager.default.createDirectory(at: userDataDirectory, withIntermediateDirectories: true)
        } catch {
            NSLog("Mythlink could not create the Rime data directory: %@", error.localizedDescription)
            return nil
        }

        self.api = api
        self.wubiTableURL = sharedDataDirectory.appendingPathComponent("wubi86.dict.yaml")
        self.personalVocabulary = vocabulary.map {
            RimePersonalVocabulary(source: $0, sharedDataDirectory: sharedDataDirectory)
        }
        var traits = MythlinkRimeTraits()
        traits.min_log_level = 2
        sharedDataDirectory.withUnsafeFileSystemRepresentation { shared in
            userDataDirectory.withUnsafeFileSystemRepresentation { user in
                "rime.mythlink".withCString { appName in
                    traits.shared_data_dir = shared
                    traits.user_data_dir = user
                    traits.app_name = appName
                    api.setup(&traits)
                    api.initialize(&traits)
                }
            }
        }
        if api.start_maintenance(0) != 0 { api.join_maintenance_thread() }
    }

    deinit { api.finalize() }

    private static func loadWubiCodeHints(_ url: URL) -> [String: String] {
        // The code column lists actual candidates, including duplicate words and shorter codes.
        var codes: [String: (length: Int, display: String)] = [:]
        forEachWubiDictionaryEntry(at: url) { text, code, _ in
            guard validWubiCode(code) else { return }
            let word = String(text)
            let length = code.utf8.count
            if let previous = codes[word] {
                if length < previous.length { return }
                if length == previous.length {
                    guard !previous.display.split(separator: " ").contains(code) else { return }
                    codes[word] = (length, previous.display + " / " + code)
                    return
                }
            }
            codes[word] = (length, String(code))
        }
        return codes.mapValues(\.display)
    }
}

private func validWubiCode(_ code: Substring) -> Bool {
    (1...4).contains(code.utf8.count) && code.utf8.allSatisfy { (97...121).contains($0) }
}

final class RimeSession {
    static let isConfigured = RimeRuntime.bundleDataDirectory != nil

    private struct PersonalMenu {
        let input: String
        let words: [String]
        let count: Int
        var highlighted: Int
    }

    private let runtime: RimeRuntime
    private let id: RimeSessionId
    private var schema: RimeSchema?
    private var personalMenu: PersonalMenu?
    private var api: RimeApi { runtime.api }

    convenience init?() {
        guard let runtime = RimeRuntime.shared else { return nil }
        self.init(runtime: runtime)
    }

    init?(runtime: RimeRuntime) {
        let id = runtime.api.create_session()
        guard id != 0 else { return nil }
        self.runtime = runtime
        self.id = id
    }

    deinit { _ = api.destroy_session(id) }

    func selectSchema(_ schema: RimeSchema) -> Bool {
        guard schema.rawValue.withCString({ api.select_schema(id, $0) }) != 0 else { return false }
        self.schema = schema
        personalMenu = nil
        api.set_option(id, "ascii_mode", 0)
        return true
    }

    func setASCIIPunctuation(_ enabled: Bool) {
        let value: Int32 = enabled ? 1 : 0
        if api.get_option(id, "ascii_punct") != value { api.set_option(id, "ascii_punct", value) }
    }

    func processKey(_ keycode: Int32, modifiers: Int32 = 0) -> RimeKeyResult {
        if modifiers == 0, var menu = personalMenu {
            switch keycode {
            case 32: return selectCandidate(menu.highlighted)
            case 49...57 where Int(keycode - 49) < menu.count: return selectCandidate(Int(keycode - 49))
            case 48 where menu.count == 10: return selectCandidate(9)
            case 0xff52, 0xff54:
                let direction = keycode == 0xff52 ? -1 : 1
                menu.highlighted = min(max(0, menu.highlighted + direction), menu.count - 1)
                personalMenu = menu
                return result(handled: true)
            default: break
            }
        }
        if (97...122).contains(keycode), (api.get_input(id)?.pointee ?? 0) == 0, let schema {
            runtime.personalVocabulary?.refresh(for: schema)
        }
        return result(handled: api.process_key(id, keycode, modifiers) != 0)
    }

    func selectCandidate(_ index: Int) -> RimeKeyResult {
        guard index >= 0 else { return .ignored }
        if let menu = personalMenu, menu.words.indices.contains(index) {
            let word = menu.words[index]
            if let schema, let vocabulary = runtime.personalVocabulary {
                vocabulary.refresh(for: schema)
                // A hotword can be disabled while its candidate is already on screen.
                // Refresh the menu without substituting a newly ranked candidate for the user's choice.
                guard vocabulary.candidates(for: menu.input, schema: schema).contains(word) else {
                    return result(handled: true)
                }
            }
            clear()
            return RimeKeyResult(handled: true, commit: word, composition: nil)
        }
        return result(handled: api.select_candidate_on_current_page(id, index - (personalMenu?.words.count ?? 0)) != 0)
    }

    func finish() -> RimeKeyResult {
        guard let input = api.get_input(id), input.pointee != 0 else { return .ignored }
        if let menu = personalMenu, menu.words.indices.contains(menu.highlighted) {
            return selectCandidate(menu.highlighted)
        }
        let rawText = String(cString: input)
        _ = api.commit_composition(id)
        let commit = takeCommit() ?? rawText
        clear()
        return RimeKeyResult(handled: true, commit: commit, composition: nil)
    }

    func processUnboundPunctuation(_ keycode: Int32) -> RimeKeyResult {
        // The stock schemas page for these keys before running the punctuator.
        let prefix = finish().commit
        let punctuation = processKey(keycode)
        guard let prefix else { return punctuation }
        return RimeKeyResult(handled: punctuation.handled, commit: prefix + (punctuation.commit ?? ""),
                             composition: punctuation.composition)
    }

    func clear() {
        api.clear_composition(id)
        personalMenu = nil
    }

    private func context() -> RimeComposition? {
        let previousMenu = personalMenu
        personalMenu = nil
        var value = MythlinkRimeContext()
        guard api.get_context(id, &value) != 0 else { return nil }
        defer { _ = api.free_context(&value) }
        let preedit = value.composition
        guard let preeditText = preedit.preedit, preedit.length > 0 else { return nil }
        let text = String(cString: preeditText)
        // Rime reports the preedit caret in UTF-8 bytes. IMK uses UTF-16 code units.
        let caretByteOffset = max(0, min(Int(preedit.cursor_pos), text.utf8.count))
        let caret = String(decoding: text.utf8.prefix(caretByteOffset), as: UTF8.self).utf16.count

        let menu = value.menu
        let count = max(0, Int(menu.num_candidates))
        let candidates = (0..<count).map { index in
            menu.candidates[index].text.map { String(cString: $0) } ?? ""
        }
        let raw = api.get_input(id).map { String(cString: $0) } ?? ""
        let showWubiCodes = schema == .wubi && RimeKeyboardPreferences.wubiShowCodes
        let isWubiReverseLookup = showWubiCodes && raw.hasPrefix("z")
        let candidateCodes: [String]
        if isWubiReverseLookup {
            candidateCodes = (0..<count).map { index in
                guard let comment = menu.candidates[index].comment else { return "" }
                let codes = String(cString: comment).split(whereSeparator: \.isWhitespace)
                return codes.allSatisfy(validWubiCode) ? codes.joined(separator: " / ") : ""
            }
        } else if showWubiCodes && !candidates.isEmpty {
            candidateCodes = candidates.map { runtime.wubiCodeHints[$0] ?? "" }
        } else {
            candidateCodes = []
        }
        let selectionKeys = Array(menu.select_keys.map { String(cString: $0) } ?? "1234567890")
        let labels = (0..<count).map { index in
            if let label = value.select_labels?[index] { return String(cString: label) }
            return index < selectionKeys.count ? String(selectionKeys[index]) : ""
        }
        if menu.page_no == 0, count < 10, let schema,
           let matched = runtime.personalVocabulary?.candidates(for: raw, schema: schema) {
            let words = Array(matched.lazy.filter { !candidates.contains($0) }.prefix(10 - count))
            if !words.isEmpty {
                let combined = words + candidates
                let highlighted = previousMenu?.input == raw
                    ? min(previousMenu?.highlighted ?? 0, combined.count - 1) : 0
                personalMenu = PersonalMenu(input: raw, words: words, count: combined.count,
                                            highlighted: highlighted)
                var codes = candidateCodes
                if showWubiCodes {
                    let code = RimePersonalVocabulary.normalizedCode(raw)
                    let hint = !isWubiReverseLookup && validWubiCode(code[...]) ? code : ""
                    codes.insert(contentsOf: Array(repeating: hint, count: words.count), at: 0)
                }
                return RimeComposition(
                    text: text, selection: NSRange(location: caret, length: 0),
                    candidates: combined, candidateLabels: "1234567890".prefix(combined.count).map(String.init),
                    highlightedIndex: highlighted, candidateCodes: codes
                )
            }
        }
        return RimeComposition(
            text: text, selection: NSRange(location: caret, length: 0), candidates: candidates,
            candidateLabels: labels, highlightedIndex: Int(menu.highlighted_candidate_index),
            candidateCodes: candidateCodes
        )
    }

    private func result(handled: Bool) -> RimeKeyResult {
        RimeKeyResult(handled: handled, commit: takeCommit(), composition: context())
    }

    private func takeCommit() -> String? {
        var value = MythlinkRimeCommit()
        guard api.get_commit(id, &value) != 0 else { return nil }
        defer { _ = api.free_commit(&value) }
        return value.text.map { String(cString: $0) }
    }
}
#else
final class RimeSession {
    static let isConfigured = false

    init?() { return nil }

    func selectSchema(_ schema: RimeSchema) -> Bool { false }
    func setASCIIPunctuation(_ enabled: Bool) {}
    func processKey(_ keycode: Int32, modifiers: Int32 = 0) -> RimeKeyResult { .ignored }
    func processUnboundPunctuation(_ keycode: Int32) -> RimeKeyResult { .ignored }
    func selectCandidate(_ index: Int) -> RimeKeyResult { .ignored }
    func finish() -> RimeKeyResult { .ignored }
    func clear() {}
}
#endif

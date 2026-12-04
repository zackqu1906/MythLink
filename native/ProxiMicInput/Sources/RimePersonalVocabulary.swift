import Foundation

func forEachWubiDictionaryEntry(at url: URL, _ visit: @escaping (Substring, Substring, Substring?) -> Void) {
    guard let dictionary = try? String(contentsOf: url, encoding: .utf8) else { return }
    dictionary.enumerateLines { line, _ in
        guard !line.hasPrefix("#") else { return }
        let fields = line.split(separator: "\t", maxSplits: 3, omittingEmptySubsequences: false)
        guard fields.count >= 2, !fields[0].isEmpty else { return }
        visit(fields[0], fields[1], fields.count >= 4 && !fields[3].isEmpty ? fields[3] : nil)
    }
}

final class RimePersonalVocabulary {
    private struct Library: Decodable {
        struct Entry: Decodable {
            let word: String
            let enabled: Bool
        }
        let version: Int
        let entries: [Entry]
    }

    private struct FileRevision: Equatable {
        let number: UInt64?
        let modified: Date?
        let size: UInt64?
    }

    private let source: () -> URL
    private let wubiTable: URL
    private var loadedSource: URL?
    private var revision: FileRevision?
    private var words: [String] = []
    private var dictionaries: [RimeSchema: [String: [String]]] = [:]
    private lazy var wubiStems = Self.loadWubiStems(wubiTable)

    init(source: @escaping () -> URL, sharedDataDirectory: URL) {
        self.source = source
        self.wubiTable = sharedDataDirectory.appendingPathComponent("wubi86.dict.yaml")
    }

    func refresh(for schema: RimeSchema) {
        let source = source()
        if source != loadedSource {
            loadedSource = source
            clearLibrary()
        }
        do {
            let attributes = try FileManager.default.attributesOfItem(atPath: source.path)
            let current = FileRevision(number: (attributes[.systemFileNumber] as? NSNumber)?.uint64Value,
                                       modified: attributes[.modificationDate] as? Date,
                                       size: (attributes[.size] as? NSNumber)?.uint64Value)
            if current != revision {
                let library = try JSONDecoder().decode(Library.self, from: Data(contentsOf: source))
                guard library.version == 1 || library.version == 2 else { return }
                words = library.entries.compactMap { $0.enabled ? $0.word : nil }
                dictionaries.removeAll()
                revision = current
            }
        } catch let error as NSError {
            if error.domain == NSCocoaErrorDomain,
               [NSFileNoSuchFileError, NSFileReadNoSuchFileError].contains(error.code) {
                clearLibrary()
            }
            return
        }
        guard dictionaries[schema] == nil else { return }
        var codes: [String: [String]] = [:]
        for word in words {
            guard let code = code(for: word, schema: schema) else { continue }
            codes[code, default: []].append(word)
        }
        dictionaries[schema] = codes
    }

    private func clearLibrary() {
        revision = nil
        words.removeAll()
        dictionaries.removeAll()
    }

    func candidates(for input: String, schema: RimeSchema) -> [String] {
        dictionaries[schema]?[Self.normalizedCode(input)] ?? []
    }

    static func normalizedCode(_ input: String) -> String {
        input.filter { $0 != " " && $0 != "'" }
    }

    private func code(for word: String, schema: RimeSchema) -> String? {
        if Self.isLetters(word.lowercased()) { return word.lowercased() }
        if schema == .wubi {
            let stems = word.compactMap { wubiStems[$0] }
            guard stems.count == word.count else { return nil }
            switch stems.count {
            case 0: return nil
            case 1: return stems[0]
            case 2: return String(stems[0].prefix(2) + stems[1].prefix(2))
            case 3: return String(stems[0].prefix(1) + stems[1].prefix(1) + stems[2].prefix(2))
            default: return String(stems[0].prefix(1) + stems[1].prefix(1) + stems[2].prefix(1) + stems[stems.count - 1].prefix(1))
            }
        }
        guard let romanized = word.applyingTransform(.mandarinToLatin, reverse: false),
              let ascii = romanized.decomposedStringWithCanonicalMapping
                .replacingOccurrences(of: "u\u{0308}", with: "v")
                .applyingTransform(.stripDiacritics, reverse: false) else { return nil }
        let syllables = ascii.lowercased().split(whereSeparator: \.isWhitespace)
        guard !syllables.isEmpty, syllables.allSatisfy({ Self.isLetters(String($0)) }) else { return nil }
        if schema == .pinyin { return syllables.joined() }
        let shortCodes = syllables.compactMap { Self.flypy(String($0)) }
        return shortCodes.count == syllables.count ? shortCodes.joined() : nil
    }

    private static func isLetters(_ text: String) -> Bool {
        !text.isEmpty && text.utf8.allSatisfy { (97...122).contains($0) }
    }

    private static func loadWubiStems(_ table: URL) -> [Character: String] {
        var stems: [Character: String] = [:]
        forEachWubiDictionaryEntry(at: table) { text, inputCode, stem in
            guard text.count == 1, let character = text.first else { return }
            // Rime's code table sometimes records the full stem separately from a short code.
            let code = String(stem ?? inputCode)
            guard code.count <= 4, isLetters(code), code.count > (stems[character]?.count ?? 0) else { return }
            stems[character] = code
        }
        return stems
    }

    // The final codes follow the small-crane algebra in double_pinyin_flypy.schema.yaml.
    private static let flypyFinals = [
        "iu": "q", "ei": "w", "uan": "r", "ue": "t", "ve": "t", "un": "y",
        "uo": "o", "ie": "p", "ong": "s", "iong": "s", "ing": "k", "uai": "k",
        "ai": "d", "en": "f", "eng": "g", "iang": "l", "uang": "l", "ang": "h",
        "ian": "m", "an": "j", "ou": "z", "ia": "x", "ua": "x", "iao": "n",
        "ao": "c", "ui": "v", "in": "b", "a": "a", "o": "o", "e": "e",
        "i": "i", "u": "u", "v": "v",
    ]

    private static func flypy(_ syllable: String) -> String? {
        guard let first = syllable.first else { return nil }
        if "aoe".contains(first) {
            if syllable == "er" || syllable == "ou" { return syllable }
            return flypyFinals[syllable].map { String(first) + $0 }
        }
        let longInitials = ["zh": "v", "ch": "i", "sh": "u"]
        let prefix = String(syllable.prefix(2))
        let initial = longInitials[prefix] ?? String(first)
        let final = String(syllable.dropFirst(longInitials[prefix] == nil ? 1 : 2))
        return flypyFinals[final].map { initial + $0 }
    }
}

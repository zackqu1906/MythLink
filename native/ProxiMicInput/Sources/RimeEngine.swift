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
        return RimeRuntime(sharedDataDirectory: dictionaryDirectory, userDataDirectory: userDataDirectory)
    }()

    fileprivate static let bundleDataDirectory: URL? = {
        guard let directory = Bundle.main.resourceURL?.appendingPathComponent("Rime", isDirectory: true),
              FileManager.default.isReadableFile(atPath: directory.appendingPathComponent("default.yaml").path)
        else { return nil }
        return directory
    }()

    fileprivate let api: RimeApi

    init?(sharedDataDirectory: URL, userDataDirectory: URL) {
        guard let api = MythlinkRimeAPI()?.pointee else { return nil }
        do {
            try FileManager.default.createDirectory(at: userDataDirectory, withIntermediateDirectories: true)
        } catch {
            NSLog("Mythlink could not create the Rime data directory: %@", error.localizedDescription)
            return nil
        }

        self.api = api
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
}

final class RimeSession {
    static let isConfigured = RimeRuntime.bundleDataDirectory != nil

    private let runtime: RimeRuntime
    private let id: RimeSessionId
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
        api.set_option(id, "ascii_mode", 0)
        return true
    }

    func setASCIIPunctuation(_ enabled: Bool) {
        let value: Int32 = enabled ? 1 : 0
        if api.get_option(id, "ascii_punct") != value { api.set_option(id, "ascii_punct", value) }
    }

    func processKey(_ keycode: Int32, modifiers: Int32 = 0) -> RimeKeyResult {
        result(handled: api.process_key(id, keycode, modifiers) != 0)
    }

    func selectCandidate(_ index: Int) -> RimeKeyResult {
        guard index >= 0 else { return .ignored }
        return result(handled: api.select_candidate_on_current_page(id, index) != 0)
    }

    func finish() -> RimeKeyResult {
        guard let input = api.get_input(id), input.pointee != 0 else { return .ignored }
        let rawText = String(cString: input)
        _ = api.commit_composition(id)
        let commit = takeCommit() ?? rawText
        clear()
        return RimeKeyResult(handled: true, commit: commit, composition: nil)
    }

    func clear() { api.clear_composition(id) }

    private func context() -> RimeComposition? {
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
        let selectionKeys = Array(menu.select_keys.map { String(cString: $0) } ?? "1234567890")
        let labels = (0..<count).map { index in
            if let label = value.select_labels?[index] { return String(cString: label) }
            return index < selectionKeys.count ? String(selectionKeys[index]) : ""
        }
        return RimeComposition(
            text: text, selection: NSRange(location: caret, length: 0), candidates: candidates,
            candidateLabels: labels, highlightedIndex: Int(menu.highlighted_candidate_index)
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
    func selectCandidate(_ index: Int) -> RimeKeyResult { .ignored }
    func finish() -> RimeKeyResult { .ignored }
    func clear() {}
}
#endif

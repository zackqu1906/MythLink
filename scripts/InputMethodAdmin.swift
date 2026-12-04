import Foundation
import Carbon
import AppKit

// Fresh installation preserves the input source. Updating a selected IME can
// temporarily release it and conditionally restore the same selection.
let productID = "com.proximic.inputmethod.ProxiMicVoice"
let installation = FileManager.default.homeDirectoryForCurrentUser
    .appendingPathComponent("Library/Input Methods/ProxiMicInput.app")
let systemInstallation = URL(fileURLWithPath: "/Library/Input Methods/ProxiMicInput.app", isDirectory: true)

func openKeyboardSettings() async throws {
    let installed = FileManager.default.fileExists(atPath: installation.path) ? installation : systemInstallation
    let dictionary = installed.appendingPathComponent("Contents/Resources/Rime/default.yaml")
    guard let bundle = Bundle(url: installed), bundle.bundleIdentifier == productID,
          bundle.object(forInfoDictionaryKey: "MythlinkRimeKeyboardSettings") as? Bool == true,
          FileManager.default.isReadableFile(atPath: dictionary.path)
    else { throw SourceSelectionFailure("已安装的 Mythlink 输入法没有键盘设置，请更新输入法。") }

    let workspace = NSWorkspace.shared
    let hostID = "com.proximic.voice"
    guard let host = NSRunningApplication.runningApplications(withBundleIdentifier: hostID).first?.bundleURL
        ?? workspace.urlForApplication(withBundleIdentifier: hostID),
          let route = URL(string: "mythlink://settings/keyboard")
    else { throw SourceSelectionFailure("找不到 MythLink 应用。") }
    let config = NSWorkspace.OpenConfiguration()
    config.addsToRecentItems = false
    config.promptsUserIfNeeded = false
    config.allowsRunningApplicationSubstitution = false
    _ = try await workspace.open([route], withApplicationAt: host, configuration: config)
}

func property(_ source: TISInputSource, _ key: CFString) -> AnyObject? {
    guard let pointer = TISGetInputSourceProperty(source, key) else { return nil }
    return Unmanaged<AnyObject>.fromOpaque(pointer).takeUnretainedValue()
}

func sourceList(includeAllInstalled: Bool) -> [TISInputSource]? {
    guard let list = TISCreateInputSourceList(nil, includeAllInstalled)?.takeRetainedValue() else { return nil }
    return (0..<CFArrayGetCount(list)).map {
        unsafeBitCast(CFArrayGetValueAtIndex(list, $0), to: TISInputSource.self)
    }
}

func allSources(includeAllInstalled: Bool = true) -> [TISInputSource] {
    sourceList(includeAllInstalled: includeAllInstalled) ?? []
}

func sources() -> [TISInputSource] {
    allSources().filter { property($0, kTISPropertyBundleID) as? String == productID }
}

func currentSourceID() -> String {
    guard let source = TISCopyCurrentKeyboardInputSource()?.takeRetainedValue() else { return "" }
    return property(source, kTISPropertyInputSourceID) as? String ?? ""
}

func currentApplication() -> (Int32, String) {
    let front = NSWorkspace.shared.frontmostApplication
    return (front?.processIdentifier ?? 0, front?.bundleIdentifier ?? "")
}

func selectUpdateSource(_ identifier: String) throws {
    guard let source = allSources().first(where: { property($0, kTISPropertyInputSourceID) as? String == identifier }),
          property(source, kTISPropertyInputSourceIsEnabled) as? Bool == true,
          property(source, kTISPropertyInputSourceIsSelectCapable) as? Bool == true else {
        throw SourceSelectionFailure("未找到可用的目标输入法，原选择保持不变")
    }
    guard TISSelectInputSource(source) == noErr else {
        throw SourceSelectionFailure("系统未能切换输入法，请稍后重试")
    }
}

func fallbackKeyboardID() throws -> String {
    let candidates = allSources().filter {
        let identifier = property($0, kTISPropertyInputSourceID) as? String ?? ""
        return identifier.hasPrefix("com.apple.keylayout.")
            && property($0, kTISPropertyInputSourceType) as? String == kTISTypeKeyboardLayout as String
            && property($0, kTISPropertyInputSourceIsASCIICapable) as? Bool == true
            && property($0, kTISPropertyInputSourceIsEnabled) as? Bool == true
            && property($0, kTISPropertyInputSourceIsSelectCapable) as? Bool == true
    }.compactMap { property($0, kTISPropertyInputSourceID) as? String }
    guard let chosen = ["com.apple.keylayout.ABC", "com.apple.keylayout.US"].first(where: candidates.contains)
            ?? candidates.sorted().first else {
        throw SourceSelectionFailure("未找到已启用的系统键盘，请先在系统设置中添加 ABC 后重试")
    }
    return chosen
}

func snapshot() -> [String: Any] {
    let installed = sourceList(includeAllInstalled: true)
    let enabledSources = sourceList(includeAllInstalled: false)
    let matching = (installed ?? []).filter { property($0, kTISPropertyBundleID) as? String == productID }
    let availableIDs = Set((enabledSources ?? []).compactMap {
        property($0, kTISPropertyInputSourceID) as? String
    })
    let parentEnabled = !matching.contains {
        property($0, kTISPropertyInputSourceID) as? String == productID
            && property($0, kTISPropertyInputSourceIsEnabled) as? Bool != true
    }
    let items = matching.map { source -> [String: Any] in
        let identifier = property(source, kTISPropertyInputSourceID) as? String ?? ""
        let enabled = property(source, kTISPropertyInputSourceIsEnabled) as? Bool ?? false
        let selectCapable = property(source, kTISPropertyInputSourceIsSelectCapable) as? Bool ?? false
        return ["id": identifier,
         "name": property(source, kTISPropertyLocalizedName) as? String ?? "",
         "type": property(source, kTISPropertyInputSourceType) as? String ?? "",
         "enabled": enabled,
         "enable_capable": property(source, kTISPropertyInputSourceIsEnableCapable) as? Bool ?? false,
         "select_capable": selectCapable,
         "in_enabled_list": availableIDs.contains(identifier),
         "selectable": enabled && selectCapable && parentEnabled && availableIDs.contains(identifier),
         "selected": property(source, kTISPropertyInputSourceIsSelected) as? Bool ?? false]
    }
    return ["bundle_id": productID, "path": installation.path,
            "installed_list_readable": installed != nil, "enabled_list_readable": enabledSources != nil,
            "installed": Bundle(url: installation)?.bundleIdentifier == productID,
            "sources": items]
}

func fail(_ message: String, code: Int32 = 1) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(code)
}

@main
struct InputMethodAdmin {
    static func main() async throws {
        let command = CommandLine.arguments.dropFirst().first ?? "status"
        var extra: [String: Any] = [:]
        var tisCalls: [[String: Any]] = []
        func failInstall(_ message: String, code: Int32 = 1) -> Never {
            if let data = try? JSONSerialization.data(withJSONObject: ["tis_calls": tisCalls]) {
                FileHandle.standardOutput.write(data)
            }
            fail(message, code: code)
        }
        let voiceIDs: Set<String> = [productID, productID + ".dictation"]
        switch command {
        case "status": break
        case "keyboard-settings":
            do { try await openKeyboardSettings() }
            catch { fail(error.localizedDescription) }
            return
        case "prepare-update":
            do {
                if let handoff = try prepareUpdateSource(voiceIDs: voiceIDs,
                    currentSource: currentSourceID, foreground: currentApplication,
                    fallback: fallbackKeyboardID, select: selectUpdateSource) {
                    extra["update_handoff"] = try JSONSerialization.jsonObject(with: JSONEncoder().encode(handoff))
                } else { extra["update_handoff"] = NSNull() }
            } catch { fail(error.localizedDescription) }
        case "restore-after-update":
            guard CommandLine.arguments.count == 3 else { fail("缺少输入法更新交接信息") }
            do {
                let handoff = try JSONDecoder().decode(UpdateSourceHandoff.self, from: Data(CommandLine.arguments[2].utf8))
                extra["input_source_restored"] = try restoreUpdateSource(handoff, voiceIDs: voiceIDs,
                    currentSource: currentSourceID, foreground: currentApplication, select: selectUpdateSource)
            } catch { fail(error.localizedDescription) }
        case "restore-source":
            let args = CommandLine.arguments
            guard args.count == 6, let pid = Int32(args[2]), pid > 0 else {
                fail("restore-source requires a foreground PID, bundle ID, previous source and expected source")
            }
            // Resolve the target before checking the foreground/source lease.
            let target = allSources().first(where: { property($0, kTISPropertyInputSourceID) as? String == args[4] })
            let result = restoreVoiceSource(previousSource: args[4], expectedSource: args[5], voiceIDs: voiceIDs,
                pid: pid, bundle: args[3], currentSource: currentSourceID, foreground: currentApplication,
                select: { _ in
                    guard let source = target,
                          property(source, kTISPropertyInputSourceIsEnabled) as? Bool == true,
                          property(source, kTISPropertyInputSourceIsSelectCapable) as? Bool == true else {
                        throw SourceSelectionFailure("原输入法不可用，当前输入法保持不变")
                    }
                    guard TISSelectInputSource(source) == noErr else {
                        throw SourceSelectionFailure("系统未能恢复原输入法")
                    }
                })
            FileHandle.standardOutput.write(try JSONEncoder().encode(result))
            FileHandle.standardOutput.write(Data("\n".utf8))
            return
        case "ensure-selected", "refresh-selected", "borrow-source":
            let args = CommandLine.arguments
            let borrow = command == "borrow-source"
            let hostRestoresFocus = args.count == 5 && args[4] == "--host-restores-focus"
            guard (borrow ? args.count == 5 && !args[4].isEmpty : args.count == 4 || hostRestoresFocus),
                  let pid = Int32(args[2]), pid > 0 else {
                fail("ensure-selected requires a foreground PID and bundle ID")
            }
            let modeID = productID + ".dictation"
            selectSourceSession(pid: pid, bundle: CommandLine.arguments[3], modeID: modeID,
                refreshOnly: command == "refresh-selected",
                hostRestoresFocus: hostRestoresFocus,
                expectedSource: borrow ? args[4] : nil,
                currentSource: {
                    guard let source = TISCopyCurrentKeyboardInputSource()?.takeRetainedValue() else { return "" }
                    return property(source, kTISPropertyInputSourceID) as? String ?? ""
                }, select: {
                    guard let source = sources().first(where: { property($0, kTISPropertyInputSourceID) as? String == modeID }),
                          property(source, kTISPropertyInputSourceIsEnabled) as? Bool == true,
                          property(source, kTISPropertyInputSourceIsSelectCapable) as? Bool == true else {
                        throw SourceSelectionFailure("语音输入法尚未安装或启用，请先在输入法设置中安装组件")
                    }
                    guard TISSelectInputSource(source) == noErr else { throw SourceSelectionFailure("自动切换语音输入法失败，请重试") }
                })
        case "select":
            // A queued gesture must not switch the input source of a newly focused app.
            if let argument = CommandLine.arguments.dropFirst(2).first {
                guard let pid = Int32(argument),
                      NSWorkspace.shared.frontmostApplication?.processIdentifier == pid else {
                    fail("前台应用已变化，请重新做切换手势")
                }
            }
            let modeID = productID + ".dictation"
            guard let source = sources().first(where: {
                property($0, kTISPropertyInputSourceID) as? String == modeID
            }) else { fail("未找到 MythLink输入法，请先在输入法设置中安装组件") }
            guard property(source, kTISPropertyInputSourceIsEnabled) as? Bool == true,
                  property(source, kTISPropertyInputSourceIsSelectCapable) as? Bool == true else {
                fail("MythLink输入法尚未启用，请在系统键盘设置中添加")
            }
            // Re-selecting an active IME can reset composition in some clients.
            if property(source, kTISPropertyInputSourceIsSelected) as? Bool != true {
                let status = TISSelectInputSource(source)
                guard status == noErr else { fail("切换语音输入法失败：\(status)") }
            }
            guard let current = TISCopyCurrentKeyboardInputSource()?.takeRetainedValue(),
                  property(current, kTISPropertyInputSourceID) as? String == modeID else {
                fail("系统未确认输入法切换，请点入文本框后重试")
            }
        case "register":
            guard Bundle(url: installation)?.bundleIdentifier == productID else {
                fail("安装位置不是本产品的输入法组件：\(installation.path)")
            }
            let status = TISRegisterInputSource(installation as CFURL)
            tisCalls.append(["api": "TISRegisterInputSource", "os_status": status])
            guard status == noErr else { failInstall("输入法注册失败：\(status)") }
        case "enable":
            do {
                try enableVoiceInputSources(productID: productID, readSources: {
                    (snapshot()["sources"] as? [[String: Any]] ?? []).map {
                        InstallableInputSource(id: $0["id"] as? String ?? "",
                            enabled: $0["enabled"] as? Bool ?? false,
                            enableCapable: $0["enable_capable"] as? Bool ?? false,
                            selectable: $0["selectable"] as? Bool ?? false)
                    }
                }, enable: { identifier in
                    guard let source = sources().first(where: {
                        property($0, kTISPropertyInputSourceID) as? String == identifier
                    }) else { throw SourceEnablePending("系统正在刷新 Mythlink 输入源。") }
                    let result = TISEnableInputSource(source)
                    tisCalls.append(["api": "TISEnableInputSource", "source": identifier, "os_status": result])
                    guard result == noErr else {
                        let stage = identifier == productID ? "输入法组件" : "语音模式"
                        if result == paramErr {
                            throw SourceEnablePending("系统当前不允许启用\(stage)（\(result)）。")
                        }
                        throw SourceSelectionFailure("\(stage)启用失败：\(result)")
                    }
                })
            } catch let error as SourceEnablePending {
                failInstall(error.localizedDescription, code: 2)
            } catch { failInstall(error.localizedDescription) }
        case "disable":
            guard !sources().contains(where: { property($0, kTISPropertyInputSourceIsSelected) as? Bool == true }) else {
                fail("请先手动切回系统拼音或其他输入法，再卸载 MythLink输入法。")
            }
            for source in sources().reversed() {
                if property(source, kTISPropertyInputSourceIsEnabled) as? Bool == true {
                    let status = TISDisableInputSource(source)
                    guard status == noErr else { fail("输入法停用失败：\(status)") }
                }
            }
        default:
            fail("用法：InputMethodAdmin [status|register|enable|disable|keyboard-settings|prepare-update|restore-after-update 交接信息|select [前台进程 ID]|restore-source PID bundle 原输入源 预期输入源]")
        }
        if command == "enable" || command == "register" { extra["tis_calls"] = tisCalls }
        let json = try JSONSerialization.data(withJSONObject: snapshot().merging(extra) { _, new in new }, options: [.prettyPrinted, .sortedKeys])
        FileHandle.standardOutput.write(json)
        FileHandle.standardOutput.write(Data("\n".utf8))
    }
}

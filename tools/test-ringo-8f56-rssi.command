#!/bin/bash
set -euo pipefail

# A standalone CoreBluetooth probe. The embedded usage description allows
# macOS to request Bluetooth access when launched from Terminal.
build_dir=$(mktemp -d "${TMPDIR:-/tmp}/ringo-8f56-rssi.XXXXXX")
trap 'rm -rf "$build_dir"' EXIT
cat > "$build_dir/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>org.mythlink.tools.rssi8f56</string>
<key>CFBundleName</key><string>Ringo8F56 RSSI Test</string>
<key>NSBluetoothAlwaysUsageDescription</key><string>连接 Ringo8F56，测量 RSSI 回调间隔。</string>
</dict></plist>
PLIST
cat > "$build_dir/main.swift" <<'SWIFT'
import Foundation
import CoreBluetooth
import Darwin

func report(_ text: String) { print(text); fflush(stdout) }
func fail(_ text: String) -> Never { report(text); exit(2) }
var now: Double { ProcessInfo.processInfo.systemUptime }

final class Probe: NSObject, CBCentralManagerDelegate, CBPeripheralDelegate {
    // Identifier saved for Ringo8F56 on this Mac. On a different Mac, find it by name.
    let id = UUID(uuidString: "C23BC3B9-2293-AE6A-CD46-F03111E6EC4D")!
    var central: CBCentralManager!
    var ring: CBPeripheral?
    var connected = false
    var pending = false
    var collecting = false
    var readings: [(time: Double, dbm: Int)] = []
    var errors = 0

    func centralManagerDidUpdateState(_ manager: CBCentralManager) {
        switch manager.state {
        case .poweredOn:
            if let known = manager.retrievePeripherals(withIdentifiers: [id]).first,
               known.name == nil || known.name?.caseInsensitiveCompare("Ringo8F56") == .orderedSame {
                connect(known)
            } else {
                manager.scanForPeripherals(withServices: nil)
            }
        case .unsupported: fail("CoreBluetooth 返回 unsupported，当前进程无法访问蓝牙控制器。")
        case .unauthorized: fail("蓝牙权限未获授权。请在“系统设置 → 隐私与安全性 → 蓝牙”中允许终端访问。")
        case .poweredOff: fail("系统蓝牙已关闭。")
        default: break
        }
    }
    func centralManager(_ manager: CBCentralManager, didDiscover device: CBPeripheral,
                        advertisementData: [String: Any], rssi: NSNumber) {
        let name = advertisementData[CBAdvertisementDataLocalNameKey] as? String ?? device.name
        if ring == nil && name?.caseInsensitiveCompare("Ringo8F56") == .orderedSame {
            manager.stopScan()
            connect(device)
        }
    }
    func connect(_ device: CBPeripheral) {
        ring = device
        device.delegate = self
        central.connect(device)
    }
    func centralManager(_ manager: CBCentralManager, didConnect device: CBPeripheral) {
        connected = true
        report("已连接 \(device.name ?? "Ringo8F56")")
    }
    func centralManager(_ manager: CBCentralManager, didFailToConnect device: CBPeripheral, error: Error?) {
        fail("连接失败：\(error?.localizedDescription ?? "原因未知")")
    }
    func centralManager(_ manager: CBCentralManager, didDisconnectPeripheral device: CBPeripheral, error: Error?) {
        fail("测量中断：戒指已断连。")
    }
    func peripheral(_ device: CBPeripheral, didReadRSSI value: NSNumber, error: Error?) {
        guard pending else { return }
        pending = false
        guard collecting else { return }
        if error == nil && (-110 ... -1).contains(value.intValue) {
            readings.append((now, value.intValue))
        } else { errors += 1 }
    }
    func waitForEvent(_ seconds: Double) {
        _ = RunLoop.main.run(mode: .default, before: Date(timeIntervalSinceNow: seconds))
    }
    func measure(hz: Int?) {
        let label = hz.map { "\($0) Hz" } ?? "收到即再读"
        let duration = 15.0
        let interval = hz.map { 1.0 / Double($0) } ?? 0
        var nextRequest = now
        let deadline = now + duration
        var sent = 0
        readings.removeAll(keepingCapacity: true)
        errors = 0
        collecting = true
        while now < deadline {
            if !pending && now >= nextRequest {
                pending = true
                sent += 1
                nextRequest = now + interval
                ring?.readRSSI()
            }
            let wake = pending ? deadline : min(deadline, nextRequest)
            waitForEvent(max(0, min(0.02, wake - now)))
        }
        collecting = false
        let gaps = zip(readings.dropFirst(), readings).map { ($0.time - $1.time) * 1000 }.sorted()
        let changes = zip(readings.dropFirst(), readings).filter { $0.dbm != $1.dbm }.count
        if let first = readings.first, let last = readings.last, last.time > first.time {
            let rate = Double(gaps.count) / (last.time - first.time)
            func percentile(_ p: Double) -> Double { gaps[Int((Double(gaps.count - 1) * p).rounded())] }
            report(String(format: "%@ | %d 请求 / %d 有效 / %d 错误 | %.2f Hz | 间隔 min %.1f / P50 %.1f / P95 %.1f ms | dBm 变化 %d 次", label, sent, readings.count, errors, rate, gaps[0], percentile(0.5), percentile(0.95), changes))
        } else { report("\(label) | \(sent) 请求 / \(readings.count) 有效 / \(errors) 错误，间隔不足以计算频率") }
        // A pending response belongs to this stage, never to the next one.
        let drainUntil = now + 4
        while pending && now < drainUntil { waitForEvent(0.02) }
        if pending { fail("最后一次读取超过 4 秒没有回调，停止测试。") }
    }
}

let probe = Probe()
report("正在连接 Ringo8F56…")
probe.central = CBCentralManager(delegate: probe, queue: .main)
let connectUntil = now + 25
while !probe.connected && now < connectUntil { probe.waitForEvent(0.1) }
guard probe.connected else { fail("25 秒内未连接到 Ringo8F56。") }
report("每档 15 秒。统计电脑收到的有效 RSSI 回调；相同 dBm 的回调也计入。")
for rate in [2, 4, 10, 20] { probe.measure(hz: rate) }
probe.measure(hz: nil)
SWIFT

xcrun swiftc -module-cache-path "${TMPDIR:-/tmp}/mythlink-rssi-modules-${UID}" \
    -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker "$build_dir/Info.plist" \
    "$build_dir/main.swift" -o "$build_dir/RingoRSSITest"
log_dir="$(cd "$(dirname "$0")/.." && pwd)/logs"
mkdir -p "$log_dir"
result="$log_dir/rssi-8f56-$(date +%Y%m%d-%H%M%S)-$$.log"
printf '测试记录：%s\n' "$result"
"$build_dir/RingoRSSITest" | tee "$result"

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: pane
    required property var controller
    required property var host
    readonly property alias messageSection: messageGroup
    readonly property bool hasCalibration: controller.savedCalibration.baseline !== undefined
    spacing: 18
    FigmaTheme { id: theme }
    onVisibleChanged: if (visible && controller) controller.refresh()

    FigmaFormGroup {
        title: "桌前学习与采样"
        description: "选择哪些操作可以用于采集桌前信号，减轻长期漂移的影响。"
        FigmaFormRow {
            title: "根据操作更新基线"
            description: "开启后，采集所选操作后 3 秒内的信号，最近 120 秒内至少 5 个有效读数、采样跨度至少 2 秒后取中位数更新。键鼠、手势和语音使用相同规则，不限制新旧基线的差值。"
            controlWidth: 48
            FigmaSwitch {
                objectName: "proximityBaseline_enabled"
                Layout.alignment: Qt.AlignRight
                Accessible.name: "根据操作更新基线"
                checked: pane.controller.baselineOptions.enabled
                enabled: !pane.controller.busy
                onClicked: {
                    pane.controller.setBaselineOption("enabled", checked)
                    checked = Qt.binding(function() { return pane.controller.baselineOptions.enabled })
                }
            }
        }
        Repeater {
            model: [
                { key: "keyboardMouse", title: "键盘和鼠标操作", description: "系统检测到的按键、移动、点击或滚动。" },
                { key: "gestures", title: "戒指手势操作", description: "当前戒指的有效手势。" },
                { key: "voice", title: "语音输入", description: "本应用新识别到的语音文字。" }
            ]
            delegate: FigmaFormRow {
                required property var modelData
                title: modelData.title
                description: modelData.description
                controlWidth: 48
                FigmaSwitch {
                    objectName: "proximityBaseline_" + modelData.key
                    Layout.alignment: Qt.AlignRight
                    Accessible.name: modelData.title + "用于更新基线"
                    checked: pane.controller.baselineOptions[modelData.key]
                    enabled: pane.controller.baselineOptions.enabled && !pane.controller.busy
                    onClicked: {
                        pane.controller.setBaselineOption(modelData.key, checked)
                        checked = Qt.binding(function() { return pane.controller.baselineOptions[modelData.key] })
                    }
                }
            }
        }
        Label {
            objectName: "proximityBaselineProgress"
            Layout.fillWidth: true
            text: !pane.controller.baselineOptions.enabled ? "已关闭自动更新，保留当前基线。"
                : !pane.controller.baselineOptions.keyboardMouse && !pane.controller.baselineOptions.gestures && !pane.controller.baselineOptions.voice
                    ? "请至少开启一种操作来源。"
                : !pane.controller.enabled ? "开启离开锁屏后开始自动采样；请先完成一次手动校准。"
                : "本轮有效读数：" + (pane.controller.learnedThresholds.activity_calibration_samples || 0)
                    + " / 5。更新时调整靠近门槛（基线 − 6 dB），并保存到当前戒指。"
            color: theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
        }
    }

    FigmaFormGroup {
        objectName: "proximityAdvancedSettings"
        title: "距离检测"
        FigmaFormRow {
            title: "当前信号"
            description: "信号强度会受遮挡影响，不能精确测距。"
            Label {
                objectName: "proximitySignal"
                Layout.alignment: Qt.AlignRight
                text: pane.controller.rssi === "—" ? "暂无信号" : pane.controller.rssi + " dBm"
                color: theme.text; font.pixelSize: 14
            }
        }
        FigmaFormRow {
            title: "已保存的校准"
            description: "手动校准或自动采样完成后更新，同一枚戒指重连时沿用。"
            Label {
                objectName: "proximityCalibrationDetails"
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignRight
                text: !pane.hasCalibration ? "尚未校准"
                    : "基线 " + Number(pane.controller.savedCalibration.baseline).toFixed(1) + " dBm"
                      + "\n靠近阈值 ≥ " + Number(pane.controller.savedCalibration.baseline - 6).toFixed(1) + " dBm"
                      + "\n" + pane.controller.savedCalibration.samples.length + " 个样本"
                color: theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
            }
        }
        ProximitySignalStatus {
            visible: pane.controller.enabled; Layout.fillWidth: true
            namePrefix: "proximityAdvanced"; controller: pane.controller
        }
        Label {
            Layout.fillWidth: true
            text: "开启功能后，快捷键、菜单、系统空闲和远离锁屏均支持手势解锁。同一枚戒指的手势连接就绪后即可使用，无需先离开再返回。锁屏后，识别到走路、窗口最后 4 秒的信号呈上升趋势并达到靠近门槛时，屏幕会亮起一次。解锁仍需使用所选手势。\n\n开启期间保持后台监测，屏幕可以熄灭。合盖或手动睡眠后需先唤醒；重启、注销或切换用户后仍需先使用系统方式登录。完全退出应用后，锁屏与解锁功能停止。"
            color: theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
        }
    }
    Label {
        Layout.fillWidth: true
        text: "功能开启后也支持手动锁屏的手势解锁。持有已连接戒指的人可触发解锁，请妥善保管戒指。"
        color: theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
    }
    FigmaFormGroup {
        objectName: "unlockAuthorization"; title: "解锁授权"
        FigmaFormRow {
            title: "权限检查"; description: "检查自动锁屏组件的系统授权。"
            SettingsStatusAction {
                statusText: pane.controller.permissionReady ? "已授权" : "待授权"
                statusReady: pane.controller.permissionReady
                text: "请求权限"; buttonEnabled: !pane.controller.busy
                onClicked: pane.controller.requestPermissions()
            }
        }
        FigmaFormRow {
            title: "授权排查"
            description: "如授权未生效，核对系统中是否允许“Mythlink 距离锁屏”或对应启动应用；更新后可能需要重新授权。"
            FigmaAction {
                objectName: "proximityRevealComponent"
                Layout.alignment: Qt.AlignRight
                text: "查看组件位置"
                onClicked: pane.controller.revealComponent()
            }
        }

        FigmaFormRow {
            title: "解锁密码"
            descriptionObjectName: "proximityPasswordStatus"
            description: !pane.controller.passwordStatusChecked ? "正在检查已保存的密码授权…"
                : !pane.controller.passwordConfigured ? "通过系统安全输入框，设置这台 Mac 的登录密码。"
                : !pane.controller.passwordAccessReady ? "密码已保存，请允许当前组件访问，并在系统弹窗中选择“始终允许”。"
                : "密码与访问授权已就绪；更改 Mac 登录密码后，请在这里更新。"
            FigmaAction {
                objectName: "proximityConfigurePassword"
                Layout.alignment: Qt.AlignRight
                text: pane.controller.passwordConfigured ? "更新解锁密码" : "设置解锁密码"
                enabled: !pane.controller.busy
                onClicked: pane.controller.configurePassword()
            }
            FigmaAction {
                objectName: "proximityAuthorizePassword"
                Layout.alignment: Qt.AlignRight
                text: "允许访问已存密码"
                visible: pane.controller.passwordConfigured && !pane.controller.passwordAccessReady
                enabled: !pane.controller.busy
                onClicked: pane.controller.authorizePassword()
            }
            FigmaAction {
                objectName: "proximityForgetPassword"
                Layout.alignment: Qt.AlignRight
                text: "删除已存密码"; quiet: true
                visible: pane.controller.passwordConfigured
                enabled: !pane.controller.busy
                onClicked: pane.controller.forgetPassword()
            }
        }
        Label {
            Layout.fillWidth: true
            visible: pane.controller.enabled
            text: "修改密码或重新授权会关闭离开锁屏，完成后请手动开启。"
            color: theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
        }
    }
    FigmaFormGroup {
        id: messageGroup
        title: "锁屏提示"
        description: "可选：在系统锁屏界面显示手势解锁的使用提示。"
        FigmaFormRow {
            title: "提示文字"
            description: "复制后可粘贴到 macOS 的锁屏留言中。"
            controlWidth: Math.min(350, pane.width * 0.51)
            FigmaTextField {
                id: lockMessage
                objectName: "lockScreenMessageEditor"; Layout.fillWidth: true
                Accessible.name: "锁屏提示文字"; text: pane.controller.lockScreenMessage
                onEditingFinished: pane.controller.setLockScreenMessage(text)
            }
            FigmaAction {
                objectName: "proximityCopyLockMessage"
                Layout.alignment: Qt.AlignRight
                text: "复制提示文字"
                onClicked: { pane.controller.setLockScreenMessage(lockMessage.text); pane.controller.copyLockScreenMessage() }
            }
            FigmaAction {
                objectName: "proximityOpenLockSettings"
                Layout.alignment: Qt.AlignRight
                text: "打开系统锁屏设置"
                onClicked: pane.controller.openLockScreenSettings()
            }
        }
        Label {
            Layout.fillWidth: true
            text: "在系统设置中开启“锁定时显示信息”，粘贴并保存；已有留言请保留原文并追加。这是静态提示，手动锁屏或退出应用后也会显示，可随时在系统设置中修改或关闭。"
            color: theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
        }
        Label {
            objectName: "proximityLockMessageStatus"
            Layout.fillWidth: true
            visible: text.length > 0
            text: pane.controller.lockScreenMessageStatus
            color: theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
        }
    }


}

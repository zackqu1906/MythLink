import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Basic as Basic
import QtQuick.Layouts

ColumnLayout {
    id: pane
    required property var controller
    property string expandedSection: "general"
    signal resetScrollRequested()
    onExpandedSectionChanged: resetScrollRequested()
    signal subsectionRequested(string key)
    signal detailRequested(int page)
    signal modelSetupRequested(string kind)
    signal hotwordLibraryRequested()
    signal gpuSetupRequested()
    signal logRequested()
    signal voiceHistoryRequested()
    signal browserSetupRequested(string browser)
    property string modelToolsKind: ""
    readonly property var subsectionGroups: [
        {category: "keyboard", tabs: [
            {key: "keyboard", text: "输入设置", objectName: "keyboardInputSettingsTab"},
            {key: "keyboardAi", text: "AI 润色", objectName: "keyboardAiSettingsButton"}
        ]},
        {category: "audio", tabs: [
            {key: "audio", text: "语音输入", objectName: "speechInputSettingsTab"},
            {key: "notes", text: "语音随记", objectName: "settingsVoiceNotesEntry"}
        ]},
        {category: "devices", tabs: [
            {key: "permissions", text: "系统权限", objectName: "systemPermissionsTab",
                available: Qt.platform.os === "osx" || pane.controller.inlineInput.windowsInputMethodSetup},
            {key: "firmware", text: "戒指", objectName: "settingsFirmwareEntry"},
            {key: "browser", text: "浏览器", objectName: "settingsBrowserEntry", available: Qt.platform.os === "osx"}
        ]}
    ]
    readonly property string sidebarCategory: sidebarCategoryFor(expandedSection)
    readonly property var visibleSubsections: subsectionsFor(sidebarCategory)
    spacing: 18

    function sidebarCategoryFor(subsection) {
        const group = subsectionGroups.find(item => item.tabs.some(tab => tab.key === subsection))
        return group ? group.category : subsection
    }

    function subsectionsFor(category) {
        const group = subsectionGroups.find(item => item.category === category)
        return group ? group.tabs.filter(tab => tab.available !== false) : []
    }

    function defaultSubsectionFor(category) {
        const options = subsectionsFor(sidebarCategoryFor(category))
        return !options.length || options.some(tab => tab.key === category) ? category : options[0].key
    }

    function showModelCatalog(kind) {
        modelToolsKind = ""
        modelCatalog.focusKind = kind
        modelCatalog.reset()
        resetScrollRequested()
    }

    function stage1Sensitivity(threshold) {
        const safe = Math.max(0.001, Math.min(0.05, Number(threshold)))
        return 1 + 9 * Math.log(0.05 / safe) / Math.log(50)
    }

    function thresholdForSensitivity(sensitivity) {
        return 0.05 * Math.pow(0.02, (Number(sensitivity) - 1) / 9)
    }

    FigmaTheme { id: theme }
    Basic.TabBar {
        id: subsectionBar
        objectName: "settingsSubsectionTabs"
        Layout.alignment: Qt.AlignLeft
        visible: pane.visibleSubsections.length > 1
        currentIndex: pane.visibleSubsections.findIndex(tab => tab.key === pane.expandedSection)
        padding: 3
        spacing: 3
        background: Rectangle {
            radius: 9
            color: theme.subtle
            border.color: theme.line
        }
        Repeater {
            id: subsectionButtons
            model: pane.visibleSubsections
            delegate: Basic.TabButton {
                id: tab
                required property int index
                required property var modelData
                objectName: modelData.objectName
                text: modelData.text
                width: 98
                implicitHeight: 30
                hoverEnabled: true
                activeFocusOnTab: true
                font.family: theme.family
                font.pixelSize: 14
                font.weight: checked ? Font.DemiBold : Font.Normal
                onClicked: if (pane.expandedSection !== modelData.key) pane.subsectionRequested(modelData.key)
                Keys.onLeftPressed: requestAdjacent(-1)
                Keys.onRightPressed: requestAdjacent(1)
                function requestAdjacent(offset) {
                    const adjacent = subsectionButtons.itemAt(index + offset)
                    if (adjacent) {
                        pane.subsectionRequested(adjacent.modelData.key)
                        adjacent.forceActiveFocus(Qt.TabFocusReason)
                    }
                }
                background: Rectangle {
                    radius: 6
                    color: tab.checked || tab.down ? theme.selection : tab.hovered ? theme.background : "transparent"
                    border.color: theme.primary
                    border.width: tab.visualFocus ? 2 : 0
                }
                contentItem: Text {
                    text: tab.text
                    font: tab.font
                    color: tab.checked ? theme.primary : theme.muted
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
            }
        }
    }

    PreferencesOverview {
        visible: pane.expandedSection === "records" || pane.expandedSection === "permissions"
        Layout.fillWidth: true
        controller: pane.controller
        section: pane.expandedSection
        onLogRequested: pane.logRequested()
        onVoiceHistoryRequested: pane.voiceHistoryRequested()
    }

    FirmwareUpdateSettings {
        Layout.fillWidth: true
        visible: pane.expandedSection === "firmware"
        updater: pane.controller.firmwareUpdate
    }

    KeyboardInputSettings {
        Layout.fillWidth: true
        visible: pane.expandedSection === "keyboard"
        settings: pane.controller.inlineInput.keyboardPreferences
        showHeading: false
        onVocabularyRequested: pane.hotwordLibraryRequested()
    }

    ColumnLayout {
        id: keyboardAi
        objectName: "keyboardAiSettings"
        Layout.fillWidth: true
        visible: pane.expandedSection === "keyboardAi"
        readonly property var settings: pane.controller.inlineInput.keyboardPreferences
        spacing: 20
        onVisibleChanged: if (visible) settings.refresh()

        FigmaFormRow {
            preferenceStyle: true
            title: "润色建议"
            description: "连续上屏至少 4 个字后停顿约 1 秒。光标附近的文字会交给所选模型，选中建议后替换。"
            PreferenceSwitch {
                objectName: "keyboardPolishSwitch"
                Layout.alignment: Qt.AlignRight
                Accessible.name: "键盘润色建议"
                checked: keyboardAi.settings.values.polishEnabled
                onClicked: keyboardAi.settings.setValue("polishEnabled", checked)
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            title: "屏幕上下文"
            description: "润色时在本机识别前台窗口文字，再用所选模型整理。需要屏幕录制权限。"
            PreferenceSwitch {
                objectName: "keyboardPolishScreenContextSwitch"
                Layout.alignment: Qt.AlignRight
                Accessible.name: "键盘润色的屏幕上下文"
                checked: keyboardAi.settings.values.polishScreenContextEnabled
                onClicked: keyboardAi.settings.setValue("polishScreenContextEnabled", checked)
            }
        }
        ModelPicker {
            Layout.fillWidth: true
            title: "润色模型"
            settings: pane.controller.modelSettings
            usage: "keyboard"
            onConfigureRequested: kind => pane.modelSetupRequested(kind)
        }
        ModelPicker {
            Layout.fillWidth: true
            visible: keyboardAi.settings.values.polishScreenContextEnabled
            title: "屏幕上下文模型"
            settings: pane.controller.modelSettings
            usage: "ocr"
            onConfigureRequested: kind => pane.modelSetupRequested(kind)
        }
        UiNotice {
            Layout.fillWidth: true
            visible: text.length > 0
            text: keyboardAi.settings.error
            warning: true
        }
    }

    FigmaFormGroup {
        flat: true
        objectName: "settingsAudioGroup"
        visible: pane.expandedSection === "audio"
        title: "麦克风与语音"; symbol: "microphone"
        description: "连接期间可修改；正在进行的语音处理完成后，再应用新的音频来源与启停方式。"
        ModelPicker {
            Layout.fillWidth: true
            title: "语音识别模型"
            settings: pane.controller.modelSettings
            usage: "speech"
            onConfigureRequested: kind => pane.modelSetupRequested(kind)
        }
        FigmaFormRow {
            preferenceStyle: true
            title: "热词库"
            FigmaAction {
                objectName: "audioVocabularyButton"
                Layout.alignment: Qt.AlignRight
                text: "管理热词"
                navigation: true
                onClicked: pane.hotwordLibraryRequested()
            }
        }
        ModelPicker {
            Layout.fillWidth: true
            title: "听写与编辑模型"
            settings: pane.controller.modelSettings
            usage: "speechText"
            onConfigureRequested: kind => pane.modelSetupRequested(kind)
        }
        FigmaAction {
            objectName: "enableVoiceFromAudioSettingsButton"
            Layout.alignment: Qt.AlignRight
            visible: pane.controller.connected && !pane.controller.voiceRuntimeReady
            enabled: !pane.controller.voiceRetryPending && !pane.controller.busy && !pane.controller.touchpad.blocksVoice
                && (pane.controller.modelSettings.selections.speech?.rows || []).some(row =>
                    row.id === pane.controller.modelSettings.selections.speech.selected)
            text: pane.controller.voiceRetryPending ? "正在准备语音…" : "启用语音识别"
            primary: true
            onClicked: pane.controller.enableConfiguredVoice()
        }
        UiNotice {
            Layout.fillWidth: true
            visible: pane.controller.connected && !pane.controller.voiceRuntimeReady && text.length > 0
            text: pane.controller.voiceRetryPending ? pane.controller.statusDetail : pane.controller.voiceRuntimeError
            warning: !pane.controller.voiceRetryPending
        }
        UiNotice {
            objectName: "audioSettingsStatus"
            Layout.fillWidth: true
            visible: text.length > 0
            text: pane.controller.audioSettingsStatus
            warning: pane.controller.audioSettingsError
            font.pixelSize: 13; wrapMode: Text.Wrap
        }
        FigmaFormRow {
            preferenceStyle: true
            title: "语音输入设备"
            description: pane.controller.microphoneDevicesError.length > 0
                ? pane.controller.microphoneDevicesError
                : "选择电脑麦克风时，Ring 仅提供手势，无需内置麦克风。"
            AudioInputSelect {
                objectName: "audioSourceCombo"
                Layout.fillWidth: true
                controller: pane.controller
            }
            FigmaAction {
                objectName: "refreshMicrophonesButton"
                Layout.alignment: Qt.AlignRight
                text: pane.controller.microphoneScanBusy ? "检测中…" : "刷新设备"
                quiet: true
                enabled: !pane.controller.microphoneScanBusy
                onClicked: pane.controller.refreshMicrophones()
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            title: "语音启停方式"
            descriptionObjectName: "speechControlModeHint"
            description: (pane.controller.audioSettings.speech_control_mode === "gesture"
                ? "开启语音识别后，" + pane.controller.confirmGestureHint + " 开始，" + pane.controller.endGestureHint + " 结束。"
                : "靠近说话开始，" + pane.controller.endGestureHint + " 结束。"
                  + (pane.controller.audioSettings.audio_source === "microphone" ? "使用选定麦克风检测靠近。" : ""))
            FigmaSelect {
                objectName: "speechControlModeCombo"
                Layout.fillWidth: true
                Accessible.name: "语音启停方式"
                model: ["靠近说话", "手势启停"]
                enabled: !pane.controller.busy
                currentIndex: pane.controller.audioSettings.speech_control_mode === "gesture" ? 1 : 0
                onActivated: pane.controller.speechControlMode = currentIndex === 1 ? "gesture" : "proximity"
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            objectName: "inputEnhancementRow"
            title: "输入增强"
            description: "声音较小时可提高音量，立即生效；不影响靠近检测。"
            Slider {
                objectName: "asrGainSlider"
                Layout.fillWidth: true
                Accessible.name: "输入增强"
                from: 0; to: 12; stepSize: 1
                value: pane.controller.asrGainDb
                onMoved: pane.controller.asrGainDb = value
            }
            Label {
                Layout.alignment: Qt.AlignRight
                text: "+" + pane.controller.asrGainDb.toFixed(0) + " dB"
                color: theme.muted; font.pixelSize: 12
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            objectName: "voiceSensitivityRow"
            visible: pane.controller.speechControlMode === "proximity"
            title: "声音触发灵敏度"
            description: "数值越高越容易触发；连接期间调整会立即生效。"
            Slider {
                id: sensitivity
                objectName: "stage1SensitivitySlider"
                Accessible.name: "声音触发灵敏度"
                Layout.fillWidth: true
                enabled: pane.controller.speechControlMode === "proximity"
                from: 1; to: 10; stepSize: 1
                value: pane.stage1Sensitivity(pane.controller.stage1Threshold)
                onMoved: pane.controller.stage1Threshold = pane.thresholdForSensitivity(value)
            }
            Label {
                Layout.alignment: Qt.AlignRight
                text: Math.round(sensitivity.value) + " / 10"
                color: theme.muted; font.pixelSize: 12
            }
        }
    }

    FigmaFormGroup {
        flat: true
        objectName: "settingsInputGroup"
        visible: pane.expandedSection === "audio"
        title: "输入与控制"; symbol: "pointer"
        description: pane.controller.activeTextModel ? qsTr("当前文本模型：%1").arg(pane.controller.activeTextModel) : qsTr("尚未选择文本模型")
        FigmaFormRow {
            objectName: "qwenThinkingRow"
            preferenceStyle: true
            visible: pane.controller.qwenThinkingAvailable
            title: "Qwen 思考模式"
            description: "通常用 24 个思考 token。遇到释字、组合编辑或较长正文时可用 128 个。需要逐字保留引文时关闭思考。"
            PreferenceSwitch {
                objectName: "qwenThinkingSwitch"
                Layout.alignment: Qt.AlignRight
                Accessible.name: "Qwen 思考模式"
                checked: pane.controller.qwenThinkingEnabled
                onClicked: pane.controller.qwenThinkingEnabled = checked
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            visible: pane.controller.inlineInput.enabled && Qt.platform.os === "osx"
            title: "语音输入后切回原输入法"
            description: "完成后自动切回；润色、撤销及右滑历史操作会临时切回 Mythlink。默认关闭。"
            PreferenceSwitch {
                objectName: "autoReturnInputSourceSwitch"
                Layout.alignment: Qt.AlignRight
                Accessible.name: "语音输入后切回原输入法"
                checked: pane.controller.autoReturnInputSource
                onClicked: pane.controller.autoReturnInputSource = checked
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            visible: pane.controller.inlineInput.enabled && Qt.platform.os === "osx"
            title: "历史操作模式"
            description: pane.controller.historyActionMode === "system_retry"
                ? "左滑调用当前应用的撤销。撤回到刚才的编辑指令后，右滑可用原指令重新生成。旧版输入法或开启自动切回输入法时沿用「撤销和重做」。"
                : pane.controller.historyActionMode === "retry"
                ? "左滑撤销；恢复出编辑指令后，右滑重做，使用原输入再次请求模型。"
                : pane.controller.historyActionMode === "next"
                  ? "左滑上一步，右滑下一步；直接恢复已保存结果，不请求模型。"
                  : "左滑连续撤销；定稿后右滑不操作。"
            FigmaSelect {
                objectName: "historyActionModeCombo"
                Layout.fillWidth: true
                Accessible.name: "历史操作模式"
                model: ["只撤销", "撤销和下一步", "撤销和重做", "无撤销栈撤销"]
                currentIndex: ["undo", "next", "retry", "system_retry"].indexOf(pane.controller.historyActionMode)
                onActivated: pane.controller.historyActionMode = ["undo", "next", "retry", "system_retry"][currentIndex]
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            title: "语音处理模式"
            description: pane.controller.inputRoutingMode === "auto"
                ? "开始后说话，再结束即可自动判断听写或编辑。请先在服务设置中配置自动路由服务器。"
                : pane.controller.inputRoutingMode === "manual_routed_edit"
                  ? "通过手势选择听写或编辑。可在下方选择编辑版本。默认点击结束听写，右滑结束编辑，沿用手动手势设置。"
                  : "先听写，通过转换操作将本句作为编辑指令。"
            FigmaSelect {
                objectName: "inputRoutingModeCombo"
                Layout.fillWidth: true
                Accessible.name: "语音处理模式"
                model: ["自动判断", "手动转换", "手动＋编辑路由"]
                currentIndex: pane.controller.inputRoutingMode === "auto" ? 0 : pane.controller.inputRoutingMode === "manual_routed_edit" ? 2 : 1
                onActivated: pane.controller.inputRoutingMode = ["auto", "manual", "manual_routed_edit"][currentIndex]
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            objectName: "routedEditVariantRow"
            visible: pane.controller.inputRoutingMode === "manual_routed_edit"
            title: "手动编辑版本"
            description: pane.controller.routedEditVariant === "hybrid_edit_v1"
                ? "按口述定位要改的字词，结合上下文处理润色、分行等后续要求。下次录音生效。"
                : pane.controller.routedEditVariant === "six_class_v5"
                ? "可使用原文、屏幕上文和已保存资料，一次返回任务类别和完整正文。下次录音生效。"
                : "可使用原文、屏幕上文和已保存资料，直接返回完整正文。下次录音生效。"
            FigmaSelect {
                objectName: "routedEditVariantCombo"
                Layout.fillWidth: true
                Accessible.name: "手动编辑版本"
                property var variantKeys: ["six_class_v5", "boundary_only_v1", "original_structured_v1", "hybrid_edit_v1"]
                model: ["六分类", "无分类边界", "精简编辑提示词", "规则＋模型编辑（默认）"]
                currentIndex: Math.max(0, variantKeys.indexOf(pane.controller.routedEditVariant))
                onActivated: pane.controller.routedEditVariant = variantKeys[currentIndex]
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            visible: pane.controller.inlineInput.enabled
            title: "听写润色方式"
            description: pane.controller.automaticPolish
                ? "定稿后在后台补全短句、纠正识别错误。光标旁出现建议时，下滑替换，撤销可还原听写。"
                : "用润色手势处理本句听写，默认为下滑。"
            FigmaSelect {
                objectName: "dictationPolishMode"
                Layout.fillWidth: true
                Accessible.name: "听写润色方式"
                model: ["自动润色预览", "下滑润色"]
                currentIndex: pane.controller.automaticPolish ? 0 : 1
                onActivated: pane.controller.automaticPolish = currentIndex === 0
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            visible: pane.controller.inputRoutingMode === "auto" && !(pane.controller.inlineInput.enabled && pane.controller.automaticPolish && pane.controller.desktopOutputEnabled)
            title: "自动模式听写整理"
            description: "开启后用文本模型整理听写；关闭后直接输入语音识别结果，省去整理等待。编辑指令照常处理。"
            PreferenceSwitch {
                objectName: "automaticDictationCleanupSwitch"
                Layout.alignment: Qt.AlignRight
                Accessible.name: "自动模式听写整理"
                checked: pane.controller.automaticDictationCleanupEnabled
                onClicked: pane.controller.automaticDictationCleanupEnabled = checked
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            title: "OCR 截图上文传入"
            description: "将整理后的屏幕文字用于自动判断和编辑。下次录音生效。"
            PreferenceSwitch {
                objectName: "ocrContextSwitch"
                Layout.alignment: Qt.AlignRight
                Accessible.name: "OCR 截图上文传入"
                checked: pane.controller.ocrContextEnabled
                onClicked: pane.controller.ocrContextEnabled = checked
            }
        }
        ModelPicker {
            Layout.fillWidth: true
            visible: pane.controller.ocrContextEnabled
            title: "屏幕上下文模型"
            settings: pane.controller.modelSettings
            usage: "ocr"
            onConfigureRequested: kind => pane.modelSetupRequested(kind)
        }
        FigmaFormRow {
            preferenceStyle: true
            visible: !pane.controller.inlineInput.enabled && pane.controller.inputRoutingMode !== "auto"
            title: "整理听写文本"
            description: "关闭后直接使用识别结果；编辑指令仍会使用文本模型。"
            PreferenceSwitch {
                objectName: "dictationLlmSwitch"
                Layout.alignment: Qt.AlignRight
                Accessible.name: "使用大模型整理听写文本"
                checked: pane.controller.llmEnabled
                onClicked: pane.controller.llmEnabled = checked
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            visible: Qt.platform.os === "windows" || Qt.platform.os === "osx"
            title: "输入到当前光标"
            description: "识别完成后，将结果输入到当前文本框。"
            PreferenceSwitch {
                objectName: "desktopOutputSwitch"
                Layout.alignment: Qt.AlignRight
                Accessible.name: "识别完成后输入到当前光标"
                checked: pane.controller.desktopOutputEnabled
                onClicked: pane.controller.desktopOutputEnabled = checked
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            visible: Qt.platform.os === "windows" && pane.controller.speechControlMode !== "gesture"
            title: "右 Alt 按住说话"
            description: "识别开启时，按键优先于自动靠近检测。"
            PreferenceSwitch {
                objectName: "pushToTalkSwitch"
                Layout.alignment: Qt.AlignRight
                Accessible.name: "启用右 Alt 按住说话"
                enabled: !pane.controller.connected && !pane.controller.busy
                    && pane.controller.speechControlMode !== "gesture"
                checked: pane.controller.pushToTalkEnabled
                onClicked: pane.controller.pushToTalkEnabled = checked
            }
        }
    }

    ColumnLayout {
        objectName: "settingsAgentGroup"
        Layout.fillWidth: true
        visible: pane.expandedSection === "agent"
        AgentSetupRows { agent: pane.controller.agent }
        ModelPicker {
            Layout.fillWidth: true
            visible: pane.controller.agent.workflowPipelineEnabled === true
            title: "Workflow 模型"
            settings: pane.controller.modelSettings
            usage: "agent"
            onConfigureRequested: kind => pane.modelSetupRequested(kind)
        }
    }

    BrowserExtensionSettings {
        visible: pane.expandedSection === "browser" && Qt.platform.os === "osx"
        title: ""
        bridge: pane.controller.browserExtensions
        onSetupRequested: function(browser) { pane.browserSetupRequested(browser) }
    }

    ColumnLayout {
        objectName: "voiceNotesSettings"
        Layout.fillWidth: true
        visible: pane.expandedSection === "notes"
        spacing: 20
        ModelPicker {
            Layout.fillWidth: true
            title: "转写模型"
            settings: pane.controller.modelSettings
            usage: "notesAsr"
            onConfigureRequested: kind => pane.modelSetupRequested(kind)
        }
        ModelPicker {
            Layout.fillWidth: true
            title: "摘要与备忘模型"
            settings: pane.controller.modelSettings
            usage: "notesText"
            onConfigureRequested: kind => pane.modelSetupRequested(kind)
        }
    }

    ColumnLayout {
        objectName: "advancedSettingsPage"
        Layout.fillWidth: true
        visible: pane.expandedSection === "advanced"
        spacing: 18
        FigmaAction {
            objectName: "modelToolsButton"
            visible: !modelCatalog.detailKind || pane.modelToolsKind !== ""
            Layout.alignment: Qt.AlignRight
            text: pane.modelToolsKind ? "返回模型" : "运行设置"
            onClicked: {
                pane.modelToolsKind = pane.modelToolsKind ? "" : "all"
                pane.resetScrollRequested()
            }
        }
        ModelCatalog {
            id: modelCatalog
            Layout.fillWidth: true
            visible: pane.modelToolsKind === ""
            controller: pane.controller.modelSettings
            onResetScrollRequested: pane.resetScrollRequested()
            onToolsRequested: kind => {
                pane.modelToolsKind = kind
                pane.resetScrollRequested()
            }
        }
        AdvancedSettingsPage {
            objectName: "modelRuntimeSettings"
            Layout.fillWidth: true
            visible: pane.modelToolsKind !== ""
            kind: pane.modelToolsKind
            controller: pane.controller
            onGpuSetupRequested: pane.gpuSetupRequested()
        }
    }

    ColumnLayout {
        objectName: "settingsGeneralGroup"
        Layout.fillWidth: true
        visible: pane.expandedSection === "general"
        spacing: 20
        FigmaFormRow {
            preferenceStyle: true
            title: "开机启动"
            description: pane.controller.startup.error
            PreferenceSwitch {
                objectName: "launchAtLoginSwitch"
                Layout.alignment: Qt.AlignRight
                checked: pane.controller.startup.enabled
                enabled: pane.controller.startup.supported
                Accessible.name: "开机启动"
                onClicked: pane.controller.startup.setEnabled(checked)
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            title: "界面语言"
            FigmaSelect {
                objectName: "interfaceLanguageSelect"
                Layout.fillWidth: true
                model: ["简体中文"]
                font.pixelSize: 16
                font.weight: Font.Medium
                leftPadding: 16
                Accessible.name: "界面语言"
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            objectName: "screenshotDirectoryRow"
            title: "截图保存位置"
            description: pane.controller.ringGestures.screenshot.directory
            RowLayout {
                Layout.alignment: Qt.AlignRight
                FigmaAction {
                    objectName: "changeScreenshotDirectoryButton"
                    text: "更改位置"; quiet: true
                    onClicked: pane.controller.ringGestures.screenshot.chooseDirectory()
                }
                FigmaAction {
                    objectName: "openScreenshotDirectoryButton"
                    text: "打开文件夹"; quiet: true
                    onClicked: pane.controller.ringGestures.screenshot.openDirectory()
                }
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            title: "应用版本"
            descriptionObjectName: "settingsAppVersion"
            description: pane.controller.appVersion
        }
        FigmaFormRow {
            preferenceStyle: true
            visible: Qt.platform.os === "osx"
            title: "菜单栏状态"
            description: "显示连接状态和电量，关闭后只保留应用图标。"
            PreferenceSwitch {
                objectName: "menuBarStatusInfoSwitch"
                Layout.alignment: Qt.AlignRight
                Accessible.name: "显示菜单栏连接状态和电量"
                checked: pane.controller.menuBarStatusInfo
                onClicked: pane.controller.menuBarStatusInfo = checked
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            visible: Qt.platform.os === "osx"
            title: "离开锁屏"
            description: "戒指远离时锁屏，也支持手动锁屏后使用所选手势解锁。"
            SettingsStatusAction {
                preferenceStyle: true
                statusObjectName: "proximityOverviewStatus"
                statusText: pane.controller.proximity.enabled ? "已开启" : "未开启"
                statusReady: pane.controller.proximity.enabled
                buttonObjectName: "settingsCategory9"
                text: "设置"
                onClicked: pane.detailRequested(9)
            }
        }
    }

    FigmaFormGroup {
        flat: true
        objectName: "settingsAppearanceGroup"
        visible: pane.expandedSection === "general"
        title: "界面显示"; symbol: "settings"
        FigmaFormRow {
            preferenceStyle: true
            title: "手势触发提示"
            description: "识别到手势时，在屏幕右下角显示提示，支持触摸板左键单击、双击、右键单击和双指纵向滚动。每条显示 1 秒，连续滚动每秒最多提示一次。"
            PreferenceSwitch {
                objectName: "gestureTriggerHintsSwitch"
                Layout.alignment: Qt.AlignRight
                Accessible.name: "手势触发提示"
                checked: pane.controller.gestureTrigger.enabled
                onClicked: pane.controller.gestureTrigger.enabled = checked
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            visible: pane.controller.inlineInput.enabled
            title: "输入法浮窗大小"
            description: "默认使用小浮窗，调整后立即生效。"
            Slider {
                objectName: "voiceHudScaleSlider"
                Layout.fillWidth: true
                Accessible.name: "输入法浮窗大小"
                from: 80; to: 140; stepSize: 10
                value: pane.controller.voiceHudScale
                onMoved: pane.controller.voiceHudScale = Math.round(value)
            }
            RowLayout {
                Layout.fillWidth: true
                Label {
                    objectName: "voiceHudScaleLabel"
                    Layout.fillWidth: true
                    text: pane.controller.voiceHudScale + "%" + (pane.controller.voiceHudScale === 80 ? "（默认）" : "")
                    color: theme.muted; font.pixelSize: 12
                }
                FigmaAction {
                    objectName: "resetVoiceHudScaleButton"
                    text: "恢复默认"; quiet: true
                    enabled: pane.controller.voiceHudScale !== 80
                    onClicked: pane.controller.voiceHudScale = 80
                }
            }
        }
    }
}

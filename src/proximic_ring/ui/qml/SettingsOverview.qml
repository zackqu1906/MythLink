import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Basic as Basic
import QtQuick.Layouts
import "SettingsNavigation.js" as Navigation

ColumnLayout {
    id: pane
    required property var controller
    required property string category
    required property string subsection
    readonly property string expandedSection: subsection || category
    readonly property var visibleSubsections: Navigation.subsectionsFor(category, Qt.platform.os,
        controller.inlineInput.windowsInputMethodSetup)
    signal subsectionRequested(string key)
    signal resetScrollRequested()
    signal modelSetupRequested(string kind)
    signal hotwordLibraryRequested()
    property string modelToolsKind: ""
    signal browserSetupRequested(string browser)
    signal gpuSetupRequested()
    property string diagnosticPeriod: "today"
    signal logRequested()
    signal voiceHistoryRequested()
    signal exportRequested(string kind)
    readonly property bool deviceSettingsLocked: controller.connected || controller.busy
    function stage1Sensitivity(threshold) {
        const safe = Math.max(0.001, Math.min(0.05, Number(threshold)))
        return 1 + 9 * Math.log(0.05 / safe) / Math.log(50)
    }
    function thresholdForSensitivity(value) { return 0.05 * Math.pow(0.02, (Number(value) - 1) / 9) }
    spacing: 16
    FigmaTheme { id: theme }

    function namedChild(item, name) {
        if (item.objectName === name) return item
        for (const child of item.children) {
            const found = namedChild(child, name)
            if (found) return found
        }
        return null
    }
    function sectionItem(name) {
        if (!name) return null
        const sections = {capture: capture, words: words, voicegest: voiceGestures, editing: editing,
            message: lockSettings.messageSection, sampling: lockSettings, asr: modelCatalog,
            textModel: modelCatalog, access: permissions, files: files, records: records, diagnostics: diagnostics}
        return sections[name] || namedChild(pane, name)
    }
    function prepareSection(anchor) {
        if (category !== "models") return
        if (!anchor || anchor === "asr" || anchor === "textModel") {
            modelToolsKind = ""
            modelCatalog.focusKind = anchor === "textModel" ? "llm" : anchor === "asr" ? "asr" : ""
            modelCatalog.reset()
        } else {
            modelToolsKind = anchor === "settingsPage4" || anchor === "asrAdvancedGroup" ? "asr"
                : anchor === "settingsPage5" ? "llm" : "all"
        }
    }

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
        id: capture
        title: "收音"
        visible: pane.expandedSection === "audio"
        ModelPicker {
            Layout.fillWidth: true
            title: "语音识别模型"
            settings: pane.controller.modelSettings
            usage: "speech"
            onConfigureRequested: kind => pane.modelSetupRequested(kind)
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
            objectName: "audioSettingsStatus"
            Layout.fillWidth: true
            visible: text.length > 0
            text: pane.controller.audioSettingsStatus
            warning: pane.controller.audioSettingsError
            font.pixelSize: 13; wrapMode: Text.Wrap
        }
        Rectangle {
            Layout.fillWidth: true; implicitHeight: deviceLayout.implicitHeight + 16
            color: "#EFF2FD"; radius: 8
            GridLayout {
                id: deviceLayout
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                columns: width < 510 ? 1 : 3
                columnSpacing: 8; rowSpacing: 5
                ColumnLayout {
                    Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 3
                    Label { text: "语音输入设备"; font.pixelSize: 14; font.weight: Font.DemiBold; color: theme.text }
                    Label { Layout.fillWidth: true; wrapMode: Text.Wrap; text: pane.controller.microphoneDevicesError || "使用电脑麦克风时，戒指仍可控制手势。"; color: theme.muted; font.pixelSize: 12 }
                }
                RowLayout {
                    Layout.fillWidth: deviceLayout.columns === 1; spacing: 4
                    AudioInputSelect { objectName: "audioSourceCombo"; Layout.fillWidth: true; Layout.minimumWidth: 74; Layout.preferredWidth: 140; implicitHeight: 32; controller: pane.controller }
                    FigmaAction {
                        objectName: "refreshMicrophonesButton"; text: pane.controller.microphoneScanBusy ? "检测中…" : "刷新设备"
                        font.pixelSize: 12; quiet: true; implicitHeight: 32
                        enabled: !pane.controller.microphoneScanBusy
                        onClicked: pane.controller.refreshMicrophones()
                    }
                }
                Image {
                    visible: deviceLayout.columns > 1
                    Layout.preferredWidth: 64; Layout.preferredHeight: 56
                    source: "../assets/figma/redesign-383-9247-ring-product-artwork.png"; fillMode: Image.PreserveAspectFit
                }
            }
        }
        FigmaFormRow {
            preferenceStyle: true; title: "语音启停方式"
            descriptionObjectName: "speechControlModeHint"
            description: pane.controller.audioSettings.speech_control_mode === "gesture"
                ? pane.controller.confirmGestureHint + " 开始，" + pane.controller.endGestureHint + " 结束。"
                : "靠近说话自动开始，" + pane.controller.endGestureHint + " 结束。"
            FigmaEnableControl {
                objectName: "speechControlModeCombo"; Layout.alignment: Qt.AlignRight; implicitWidth: 148
                Accessible.name: "语音启停方式"; offLabel: "靠近说话"; onLabel: "手势启停"
                enabled: !pane.controller.busy; checked: pane.controller.audioSettings.speech_control_mode === "gesture"
                onClicked: pane.controller.speechControlMode = checked ? "proximity" : "gesture"
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            objectName: "inputEnhancementRow"
            title: "输入增强"
            description: "声音较小时可提高音量，立即生效；不影响靠近检测。"
            RowLayout {
                Layout.alignment: Qt.AlignRight; spacing: 6
                PreferenceSlider {
                    objectName: "asrGainSlider"
                    Layout.fillWidth: true
                    Accessible.name: "输入增强"
                    from: 0; to: 12; stepSize: 1
                    value: pane.controller.asrGainDb
                    onMoved: pane.controller.asrGainDb = value
                }
                Label {
                    text: "+" + pane.controller.asrGainDb.toFixed(0) + " dB"
                    color: theme.muted; font.pixelSize: 12
                }
            }
        }
        FigmaFormRow {
            preferenceStyle: true
            objectName: "voiceSensitivityRow"
            visible: pane.controller.speechControlMode === "proximity"
            title: "声音触发灵敏度"
            description: "数值越高，越容易触发录音。"
            RowLayout {
                Layout.alignment: Qt.AlignRight; spacing: 6
                PreferenceSlider {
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
                    text: Math.round(sensitivity.value) + " / 10"
                    color: theme.muted; font.pixelSize: 12
                }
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
                enabled: !pane.deviceSettingsLocked && pane.controller.speechControlMode !== "gesture"
                checked: pane.controller.pushToTalkEnabled
                onClicked: pane.controller.pushToTalkEnabled = checked
            }
        }
    }
    FigmaFormGroup {
        title: "听写"
        visible: pane.expandedSection === "audio"
        FigmaFormRow {
            objectName: "voiceGuideResetRow"
            preferenceStyle: true
            title: "语音听写教学"
            description: pane.controller.desktopOutputEnabled
                ? "重置后，下次在输入框唤起语音，就会从第一步开始。"
                : "重置后，开启「输入到当前光标」，就能在输入框里重新体验。"
            FigmaAction {
                objectName: "resetVoiceGuideButton"
                Layout.alignment: Qt.AlignRight
                Layout.minimumWidth: 88
                text: resetFeedback.running ? "已重置" : "重置教学"
                Accessible.name: resetFeedback.running ? "语音听写教学已重置" : "重置语音听写教学"
                onClicked: {
                    pane.controller.voiceGuideResetRequested()
                    resetFeedback.restart()
                }
                Timer { id: resetFeedback; interval: 2400 }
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
            enabled: pane.controller.inputRoutingMode === "auto" && !(pane.controller.inlineInput.enabled && pane.controller.automaticPolish && pane.controller.desktopOutputEnabled)
            title: "自动模式听写整理"
            description: enabled ? "自动判断时，用文本模型整理听写结果。" : "自动判断且未启用光标旁自动润色预览时可用。"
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
            enabled: !pane.controller.inlineInput.enabled && pane.controller.inputRoutingMode !== "auto"
            title: "整理听写文本"
            description: enabled ? "使用文本模型整理听写结果。" : "手动模式且未启用行内输入法时可用。"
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
            visible: pane.controller.inlineInput.enabled
            title: "输入法浮窗大小"
            description: "默认使用小浮窗，调整后立即生效。"
            PreferenceSlider {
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
    FigmaFormGroup {
        id: editing
        title: "编辑"
        visible: pane.expandedSection === "audio"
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
            enabled: pane.controller.inputRoutingMode === "manual_routed_edit"
            title: "手动编辑版本"
            description: !enabled ? "选择「手动＋编辑路由」后可调节。" : pane.controller.routedEditVariant === "hybrid_edit_v1"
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
    }
    FigmaFormGroup {
        id: words
        title: "热词库"; visible: pane.expandedSection === "audio"
        FigmaFormRow {
            preferenceStyle: true
            FigmaAction {
                objectName: "audioVocabularyButton"
                Layout.alignment: Qt.AlignRight
                text: "管理热词"
                navigation: true
                onClicked: pane.hotwordLibraryRequested()
            }
        }
    }
    FigmaFormGroup {
        id: voiceGestures
        title: "语音手势"; visible: pane.expandedSection === "audio"
        Label {
            objectName: "ringGestureModeLabel"; Layout.fillWidth: true
            text: "输入焦点优先使用语音手势，其余手势按应用配置或全局默认执行。"
            color: theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
        }
        FigmaFormRow {
            title: "切入 MythLink"; visible: pane.controller.appGestures.supported
            description: "只切换输入法。暂停语音识别时也可用。"
            FigmaSelect {
                id: inputSourceGestureSelector
                objectName: "inputSourceGestureSelector"; Layout.fillWidth: true
                model: pane.controller.appGestures.inputSourceOptions
                textRole: "label"; valueRole: "value"; Accessible.name: "切入 MythLink"
                currentIndex: model.findIndex(option => option.value === pane.controller.appGestures.inputSourceGesture)
                onActivated: pane.controller.appGestures.setInputSourceGesture(currentValue)
            }
        }
        VoiceGestureSettingsCard { Layout.fillWidth: true; controller: pane.controller }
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

    FirmwareUpdateSettings {
        visible: pane.expandedSection === "firmware"; Layout.fillWidth: true
        updater: pane.controller.firmwareUpdate
    }
    ProximitySettings {
        id: lockSettings
        visible: pane.category === "autolock"; Layout.fillWidth: true
        controller: pane.controller.proximity; host: pane.controller
    }
    FigmaFormGroup {
        title: "启动与语言"
        visible: pane.category === "general"
        FigmaFormRow {
            Layout.fillWidth: true; title: "开机启动"
            description: pane.controller.startup.error || "登录电脑后启动 MythLink。"
            PreferenceSwitch {
                objectName: "launchAtLoginSwitch"
                checked: pane.controller.startup.enabled
                enabled: pane.controller.startup.supported
                Accessible.name: "开机启动"
                onClicked: pane.controller.startup.setEnabled(checked)
            }
        }
        FigmaFormRow {
            Layout.fillWidth: true; title: "界面语言"; description: "影响整个应用的显示语言。"
            FigmaSelect {
                objectName: "interfaceLanguageSelect"
                Layout.fillWidth: true; model: ["简体中文"]
                leftPadding: 16; Accessible.name: "界面语言"
            }
        }
    }
    FigmaFormGroup {
        title: "界面显示"
        visible: pane.category === "general"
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
            title: "应用版本"
            descriptionObjectName: "settingsAppVersion"
            description: pane.controller.appVersion
        }
    }
    ColumnLayout {
        objectName: "advancedSettingsPage"
        Layout.fillWidth: true
        visible: pane.category === "models"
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

    FigmaFormGroup {
        title: "Codex 与任务"
        objectName: "settingsAgentGroup"
        visible: pane.category === "apps"
        ModelPicker {
            Layout.fillWidth: true
            title: "Workflow 模型"
            settings: pane.controller.modelSettings
            usage: "agent"
            onConfigureRequested: kind => pane.modelSetupRequested(kind)
        }
        AgentSetupRows { agent: pane.controller.agent }
    }
    BrowserExtensionSettings {
        visible: pane.expandedSection === "browser" && Qt.platform.os === "osx"
        bridge: pane.controller.browserExtensions
        onSetupRequested: browser => pane.browserSetupRequested(browser)
    }
    SettingsPermissions {
        id: permissions
        visible: pane.expandedSection === "permissions"; Layout.fillWidth: true
        controller: pane.controller
    }
    ColumnLayout {
        id: records
        objectName: "recordsAndExportsSection"
        visible: pane.category === "records"; Layout.fillWidth: true; spacing: 8
        Repeater {
            model: [
                {key: "export", title: "导出完整记录", detail: "选择语音或手势记录、应用和保存位置。"},
                {key: "gesture", title: "查看手势记录", detail: "查看识别结果，标注误触或动作不符的记录。"}
            ]
            AbstractButton {
                id: launch
                required property var modelData
                objectName: modelData.key === "export" ? "exportVoiceHistoryButton" : "viewGestureHistoryButton"
                Layout.fillWidth: true; implicitHeight: Math.max(60, implicitContentHeight + 20)
                leftPadding: 14; rightPadding: 16; hoverEnabled: true; Accessible.name: modelData.title
                enabled: modelData.key !== "export" || !pane.controller.voiceHistoryExport.busy
                onClicked: modelData.key === "export" ? pane.exportRequested("voice") : pane.controller.gestureHistory.show()
                background: Rectangle { radius: 10; border.color: launch.visualFocus ? theme.primary : theme.line; color: launch.hovered ? theme.subtle : theme.surface }
                contentItem: RowLayout {
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 3
                        Label { text: launch.modelData.title; color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold }
                        Label { Layout.fillWidth: true; wrapMode: Text.Wrap; text: launch.modelData.detail; color: theme.muted; font.pixelSize: 12 }
                    }
                    FigmaIcon { symbol: "chevron-right"; Layout.preferredWidth: 15; Layout.preferredHeight: 15 }
                }
            }
        }
        Repeater {
            model: [pane.controller.voiceHistoryExport, pane.controller.gestureHistory]
            RowLayout {
                required property var modelData
                visible: modelData.message.length > 0 || modelData.path.length > 0
                Layout.fillWidth: true
                UiNotice { objectName: modelData === pane.controller.voiceHistoryExport ? "voiceHistoryExportStatus" : "gestureHistoryExportStatus"; Layout.fillWidth: true; text: modelData.message; warning: modelData.error; wrapMode: Text.Wrap }
                FigmaAction { objectName: modelData === pane.controller.voiceHistoryExport ? "openVoiceHistoryExportFolderButton" : "openGestureHistoryExportFolderButton"; visible: modelData.path.length > 0; text: "打开导出文件夹"; quiet: true; onClicked: modelData.openFolder() }
            }
        }
    }
    FigmaFormGroup {
        id: files
        title: "文件位置"
        visible: pane.category === "records"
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
    }
    FigmaFormGroup {
        id: diagnostics
        title: "运行诊断"; visible: pane.category === "records"
        RecordExportRow {
            Layout.fillWidth: true
            title: "诊断日志"; description: "按时间导出完整运行日志、错误堆栈与设备状态。"
            exporter: pane.controller.diagnosticExport
            rowName: "diagnosticLogExportRow"; viewName: "runtimeLogButton"
            exportName: "settingsExportDiagnosticLogButton"; statusName: "diagnosticLogExportStatus"
            folderName: "openDiagnosticExportFolderButton"
            onViewRequested: pane.logRequested()
            onExportRequested: pane.controller.exportDiagnosticLog(pane.diagnosticPeriod)
        }
        FigmaFormRow {
            title: "诊断日志时间范围"; description: "选择要导出的本机日志范围。"
            FigmaSelect {
                Layout.fillWidth: true; objectName: "diagnosticPeriod"
                model: ["今天", "近一周", "全部"]; Accessible.name: "诊断日志时间范围"
                currentIndex: ["today", "week", "all"].indexOf(pane.diagnosticPeriod)
                onActivated: pane.diagnosticPeriod = ["today", "week", "all"][currentIndex]
            }
        }
    }
}

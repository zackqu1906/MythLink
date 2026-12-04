pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: pane
    objectName: "modelCatalog"
    required property var controller
    property string focusKind: ""
    property string detailKind: ""
    property string detailId: ""
    property string draftAdapter: ""
    property string saveError: ""
    property var detail: ({})
    readonly property var providers: controller ? controller.providers || [] : []
    readonly property bool localDetail: !detailId && draftAdapter ? draftAdapter === "local"
        : detail.local === true || providers.some(provider => provider.kind === detailKind
            && provider.id === detailId && provider.local)
    readonly property var modelOptions: detail.modelOptions || []
    readonly property bool customAsrModel: detailKind === "asr" && localDetail && modelOptions.length > 0
    readonly property var modelChoices: customAsrModel
        ? [...modelOptions, {value: "", label: "自定义模型"}] : modelOptions
    readonly property var providerAssets: ({
        asr: { streaming_sensevoice: "sensevoice", funasr_nano: "fun-asr", volcengine: "volcengine", bailian: "bailian" },
        llm: { bailian: "bailian", volcengine: "volcano-ark", openai: "openai", local: "local-gguf" }
    })
    signal resetScrollRequested()
    signal toolsRequested(string kind)
    spacing: 24

    FigmaTheme { id: theme }
    ListModel { id: draftModels }

    function modelValue(option) {
        return option.value || option.name || ""
    }

    function openProvider(kind, provider) {
        const data = controller.details(kind, provider)
        if (!data || !data.fields) return
        draftAdapter = data.fields.find(field => field.key === "adapter")?.value || ""
        saveError = ""
        detail = data
        detailId = provider
        detailKind = kind
        draftModels.clear()
        for (const item of data.models || []) {
            draftModels.append({ modelId: item.id || "", modelName: item.name || "",
                modelLabel: item.label || "", modelPath: item.path || "",
                customModel: customAsrModel && !modelOptions.some(option => modelValue(option) === item.name),
                installStatus: item.installed === true ? "已安装" : item.installed === false ? "未下载" : "" })
        }
        resetScrollRequested()
    }

    function reset() {
        if (!detailKind) return
        detailKind = ""
        detailId = ""
        draftAdapter = ""
        saveError = ""
        detail = ({})
        draftModels.clear()
        resetScrollRequested()
    }

    function addModel() {
        const names = new Set()
        for (let i = 0; i < draftModels.count; ++i)
            names.add(draftModels.get(i).modelName)
        const next = modelOptions.find(option => !names.has(modelValue(option)))
        if (modelOptions.length && !next && !customAsrModel) return
        draftModels.append({ modelId: "", modelName: next ? modelValue(next) : "",
            modelLabel: next ? next.label || "" : "", modelPath: "",
            customModel: !next && customAsrModel, installStatus: "" })
    }

    function saveProvider() {
        const fields = {}
        const models = []
        for (let i = 0; i < providerFields.count; ++i) {
            const input = providerFields.itemAt(i)
            if (input.appliesToProvider) fields[input.modelData.key] = input.fieldValue
        }
        for (let i = 0; i < draftModels.count; ++i) {
            const input = draftModels.get(i)
            const item = { name: input.modelName, label: input.modelLabel }
            if (input.modelId) item.id = input.modelId
            if (localDetail || (detailId && input.modelPath)) item.path = input.modelPath
            models.push(item)
        }
        if (controller.save(detailKind, detailId, fields, models)) reset()
        else saveError = controller.error || "无法保存服务。"
    }

    onVisibleChanged: if (!visible) reset()

    component ProviderLogo: Rectangle {
        id: logo
        required property string kind
        required property string providerId
        required property string name
        property bool branded: true
        readonly property string asset: branded ? (pane.providerAssets[kind] || {})[providerId] || "" : ""
        implicitWidth: 32
        implicitHeight: 32
        radius: 8
        color: theme.subtle
        border.color: theme.line
        Accessible.ignored: true
        Image {
            id: mark
            objectName: logo.objectName + "Image"
            anchors.centerIn: parent
            width: logo.asset === "openai" ? 30 : 22
            height: width
            fillMode: Image.PreserveAspectFit
            source: logo.asset ? "../assets/providers/" + logo.asset + ".svg" : ""
            visible: status === Image.Ready
        }
        Text {
            objectName: logo.objectName + "Initial"
            anchors.centerIn: parent
            visible: !mark.visible
            text: (Array.from(logo.name.trim())[0] || "?").toUpperCase()
            color: theme.primary
            font.family: theme.family
            font.pixelSize: 15
            font.weight: Font.DemiBold
        }
    }

    component ProviderCard: AbstractButton {
        id: card
        required property var provider
        readonly property string statusText: provider.configured ? "已配置" : "未配置"
        objectName: "modelProviderCard_" + provider.kind + "_" + provider.id
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        implicitHeight: 74
        padding: 14
        hoverEnabled: enabled
        Accessible.name: provider.name + "，" + statusText + "，" + provider.count + " 个模型"
        onClicked: pane.openProvider(provider.kind, provider.id)
        background: Rectangle {
            radius: 10
            color: card.down ? theme.selection : card.hovered ? theme.subtle : theme.background
            border.width: card.visualFocus ? 2 : 1
            border.color: card.visualFocus ? theme.primary : theme.line
        }
        contentItem: RowLayout {
            spacing: 10
            ProviderLogo {
                objectName: "modelProviderLogo_" + card.provider.kind + "_" + card.provider.id
                kind: card.provider.kind
                providerId: card.provider.id
                name: card.provider.name
                branded: card.provider.branded !== false
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: 4
                Label {
                    Layout.fillWidth: true
                    text: card.provider.name
                    font.pixelSize: 16
                    font.weight: Font.Medium
                    color: theme.text
                    elide: Text.ElideRight
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Label { text: card.statusText; font.pixelSize: 12; color: card.provider.configured ? theme.success : theme.muted }
                    Label {
                        text: (card.provider.local && !card.provider.name.startsWith("本地") ? "本地 · " : "")
                            + card.provider.count + " 个模型"
                        font.pixelSize: 12
                        color: theme.muted
                    }
                }
            }
            FigmaIcon { symbol: "chevron-right"; Layout.preferredWidth: 16; Layout.preferredHeight: 16 }
        }
    }

    component ProviderGroup: ColumnLayout {
        id: group
        required property string modelData
        readonly property string kind: modelData
        Layout.fillWidth: true
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            Label {
                Layout.fillWidth: true
                text: group.kind === "asr" ? "语音识别（ASR）" : "文本模型（LLM）"
                color: theme.text
                font.pixelSize: 22
                font.weight: Font.Medium
            }
            FigmaAction {
                objectName: "addModelProvider_" + group.kind
                visible: group.kind === "llm"
                text: "添加服务"
                implicitHeight: 36
                onClicked: pane.openProvider(group.kind, "")
            }
        }
        GridLayout {
            Layout.fillWidth: true
            columns: width >= 490 ? 2 : 1
            uniformCellWidths: true
            columnSpacing: 12
            rowSpacing: 10
            Repeater {
                model: pane.providers.filter(provider => provider.kind === group.kind)
                delegate: ProviderCard { required property var modelData; provider: modelData }
            }
        }
    }

    ColumnLayout {
        Layout.fillWidth: true
        visible: !pane.detailKind
        spacing: 24
        Repeater {
            model: pane.focusKind === "llm" ? ["llm", "asr"] : ["asr", "llm"]
            delegate: ProviderGroup { }
        }
    }

    component ProviderField: FigmaFormRow {
        id: row
        required property var modelData
        readonly property bool appliesToProvider: (!modelData.onlineOnly || !pane.localDetail)
            && (!modelData.localOnly || pane.localDetail)
        readonly property var fieldValue: editor.item ? editor.item.value : modelData.value
        visible: appliesToProvider
        preferenceStyle: true
        title: modelData.label
        controlWidth: width >= 700 ? 340 : 240
        Loader {
            id: editor
            Layout.fillWidth: row.modelData.type !== "bool"
            Layout.alignment: Qt.AlignRight
            sourceComponent: row.modelData.type === "choice" ? selectEditor
                : row.modelData.type === "bool" ? booleanEditor : textEditor
        }
        Component {
            id: selectEditor
            FigmaSelect {
                readonly property var value: currentValue
                objectName: "modelProviderField_" + row.modelData.key
                Accessible.name: row.title
                model: row.modelData.options || []
                textRole: "label"
                valueRole: "value"
                currentIndex: model.findIndex(option => option.value === row.modelData.value)
                onActivated: index => {
                    if (row.modelData.key === "adapter") pane.draftAdapter = model[index].value
                }
            }
        }
        Component {
            id: booleanEditor
            PreferenceSwitch {
                readonly property bool value: checked
                objectName: "modelProviderField_" + row.modelData.key
                Accessible.name: row.title
                checked: row.modelData.value === true
            }
        }
        Component {
            id: textEditor
            RowLayout {
                readonly property string value: field.text
                spacing: 8
                FigmaTextField {
                    id: field
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    objectName: "modelProviderField_" + row.modelData.key
                    Accessible.name: row.title
                    text: row.modelData.value || ""
                    echoMode: row.modelData.type === "secret" && !reveal.checked ? TextInput.Password : TextInput.Normal
                }
                FigmaAction {
                    id: reveal
                    visible: row.modelData.type === "secret"
                    checkable: true
                    quiet: true
                    text: checked ? "隐藏" : "显示"
                    Accessible.name: text + row.title
                }
            }
        }
    }

    ColumnLayout {
        id: editorContent
        objectName: "modelProviderDetail"
        Layout.fillWidth: true
        visible: !!pane.detailKind
        spacing: 20
        RowLayout {
            Layout.fillWidth: true
            spacing: 12
            FigmaBackAction { objectName: "modelCatalogBackButton"; onClicked: pane.reset() }
            ProviderLogo {
                objectName: "modelProviderDetailLogo"
                visible: !!pane.detailId
                kind: pane.detailKind
                providerId: pane.detailId
                name: pane.detail.name || ""
                branded: pane.detail.branded !== false
            }
            Label {
                Layout.fillWidth: true
                text: pane.detail.name || "添加服务"
                color: theme.text
                font.pixelSize: 22
                font.weight: Font.Medium
                elide: Text.ElideRight
            }
            FigmaAction {
                objectName: "modelProviderSaveButton"
                text: "保存"
                primary: true
                onClicked: pane.saveProvider()
            }
        }
        UiNotice {
            objectName: "modelProviderSaveError"
            Layout.fillWidth: true
            visible: text.length > 0
            text: pane.saveError
            warning: true
        }
        FigmaFormGroup {
            flat: true
            visible: providerFields.count > 0
            title: "服务配置"
            Repeater { id: providerFields; model: pane.detail.fields || []; delegate: ProviderField { } }
        }
        FigmaFormGroup {
            flat: true
            title: "模型"
            Repeater {
                model: draftModels
                delegate: FigmaFormRow {
                    id: modelRow
                    required property int index
                    required property string modelName
                    required property string modelLabel
                    required property string modelPath
                    required property bool customModel
                    required property string installStatus
                    preferenceStyle: true
                    title: modelLabel || modelName || "新模型"
                    description: installStatus
                    controlWidth: width >= 700 ? 380 : 290
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        FigmaSelect {
                            visible: pane.modelChoices.length > 0
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            objectName: "modelProviderModelChoice_" + modelRow.index
                            Accessible.name: "模型"
                            model: pane.modelChoices
                            textRole: "label"
                            currentIndex: modelRow.customModel ? pane.modelChoices.length - 1
                                : pane.modelChoices.findIndex(option => pane.modelValue(option) === modelRow.modelName)
                            displayText: currentIndex < 0 ? modelRow.modelName : currentText
                            onActivated: index => {
                                const option = pane.modelChoices[index]
                                const name = pane.modelValue(option)
                                if ((!name && modelRow.customModel) || name === modelRow.modelName) return
                                draftModels.set(modelRow.index, {modelName: name, modelLabel: name ? option.label || "" : "",
                                    customModel: !name, modelPath: "", installStatus: ""})
                            }
                        }
                        FigmaTextField {
                            visible: pane.modelChoices.length === 0
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            objectName: "modelProviderModelName_" + modelRow.index
                            Accessible.name: "模型标识"
                            hintText: "模型标识"
                            text: modelRow.modelName
                            onTextEdited: draftModels.setProperty(modelRow.index, "modelName", text)
                        }
                        FigmaAction {
                            visible: pane.detail.canAddModels !== false
                            text: "移除"
                            quiet: true
                            Accessible.name: "移除" + modelRow.title
                            onClicked: draftModels.remove(modelRow.index)
                        }
                    }
                    FigmaTextField {
                        visible: modelRow.customModel
                        Layout.fillWidth: true
                        objectName: "modelProviderCustomModelName_" + modelRow.index
                        Accessible.name: "模型标识"
                        hintText: "模型标识"
                        text: modelRow.modelName
                        onTextEdited: draftModels.setProperty(modelRow.index, "modelName", text)
                    }
                    FigmaTextField {
                        visible: pane.modelChoices.length === 0 || modelRow.customModel
                        Layout.fillWidth: true
                        objectName: "modelProviderModelLabel_" + modelRow.index
                        Accessible.name: "显示名称"
                        hintText: "显示名称（选填）"
                        text: modelRow.modelLabel
                        onTextEdited: draftModels.setProperty(modelRow.index, "modelLabel", text)
                    }
                    FigmaTextField {
                        visible: pane.localDetail || (!!pane.detailId && modelRow.modelPath.length > 0)
                        Layout.fillWidth: true
                        objectName: "modelProviderModelPath_" + modelRow.index
                        Accessible.name: "模型路径"
                        hintText: "模型路径"
                        text: modelRow.modelPath
                        onTextEdited: draftModels.setProperty(modelRow.index, "modelPath", text)
                    }
                }
            }
            FigmaAction {
                objectName: "addCatalogModelButton"
                Layout.alignment: Qt.AlignRight
                visible: pane.detail.canAddModels !== false
                enabled: pane.customAsrModel || !pane.modelOptions.length || draftModels.count < pane.modelOptions.length
                text: "添加模型"
                onClicked: pane.addModel()
            }
        }
        FigmaAction {
            objectName: "modelProviderToolsButton"
            Layout.alignment: Qt.AlignRight
            visible: !!pane.detailId && (pane.detailKind === "asr" || pane.detailId === "local")
            text: pane.detailKind === "asr" ? "识别运行设置" : "下载内置模型"
            navigation: true
            onClicked: pane.toolsRequested(pane.detailKind)
        }
    }
}

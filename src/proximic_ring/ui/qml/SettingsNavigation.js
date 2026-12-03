.pragma library

var categories = [
    { key: "account", title: "账户", group: "个人", icon: "account", summary: "管理个人资料与登录状态。", terms: "个人资料 用户名 电子邮箱 手机号 编辑资料 登录 退出账户" },
    { key: "voice", title: "语音", group: "设备与输入", icon: "mic", summary: "设置收音方式、听写输出和语音编辑。", terms: "收音 麦克风 语音输入设备 输入增强 声音触发灵敏度 靠近 语音启停 热词库 输入法浮窗 听写 润色 编辑 OCR 截图 路由 历史操作 语音手势 定稿 撤回" },
    { key: "ring", title: "戒指与固件", group: "设备与输入", icon: "ring", summary: "查看固件版本并更新戒指。", terms: "硬件 蓝牙 设备 OTA 更新 Ringo 版本" },
    { key: "autolock", title: "自动锁屏", group: "设备与输入", icon: "lock", summary: "调整桌前信号的采样来源、检查距离检测状态，并设置锁屏提示。", terms: "离开 解锁 密码 权限 授权 桌前 基线 采样 校准 距离 RSSI 锁屏提示 键盘 鼠标" },
    { key: "general", title: "通用与界面", group: "应用", icon: "settings", summary: "设置应用的启动方式和桌面显示。", terms: "开机启动 语言 菜单栏 版本 手势触发提示" },
    { key: "models", title: "模型服务", group: "应用", icon: "cpu", summary: "分别配置语音识别、文本处理和自动路由服务。", terms: "ASR 实时识别 本地高精度 豆包 火山 百炼 千问 Qwen GPU API 模型地址 文本处理 LLM Clef 自动路由 服务端" },
    { key: "apps", title: "扩展与集成", group: "应用", icon: "plug", summary: "管理 Codex、任务推荐与浏览器扩展。", terms: "Codex Agent Workflow 语义召回 下一步推荐 自动整理 浏览器 Chrome Safari 安装" },
    { key: "permissions", title: "系统与权限", group: "系统与数据", icon: "lock", summary: "查看系统授权和输入法组件状态。", terms: "蓝牙 麦克风 辅助功能 屏幕录制 授权 输入法 修复 安装 更新" },
    { key: "records", title: "记录与导出", group: "系统与数据", icon: "history", summary: "管理截图保存位置、记录导出与诊断日志。", terms: "截图保存位置 文件夹 运行日志 语音记录 手势记录 诊断 完整记录" }
]

function entry(key) {
    return categories.find(function(item) { return item.key === key })
}

// Search indexes setting names and public aliases only. Personal values and
// credentials never become search terms.
var targets = {
    account: [["个人资料", "", "用户名 昵称 姓名 邮箱 手机 账户登录 登出 编辑资料"]],
    voice: [
        ["语音输入设备","audioSourceCombo","收音 麦克风 刷新设备"],
        ["语音启停方式","speechControlModeCombo","靠近说话 手势启停"],
        ["输入增强","inputEnhancementRow","收音 音量 增益"],
        ["声音触发灵敏度","voiceSensitivityRow","阈值 靠近"],
        ["右 Alt 按住说话","pushToTalkSwitch","录音","windows"],
        ["重置语音听写教学","voiceGuideResetRow","重置教学 重新体验 新手引导 教程"],
        ["输入到当前光标","desktopOutputSwitch","输出 听写"],
        ["听写润色方式","dictationPolishMode","润色 下滑 自动预览"],
        ["自动模式听写整理","automaticDictationCleanupSwitch","整理"],
        ["整理听写文本","dictationLlmSwitch","手动"],
        ["语音输入后切回原输入法","autoReturnInputSourceSwitch","切换","osx"],
        ["输入法浮窗大小","voiceHudScaleSlider","HUD 显示比例"],
        ["语音处理模式","inputRoutingModeCombo","语音编辑 自动 手动 路由"],
        ["手动编辑版本","routedEditVariantRow","分类 提示词"],
        ["OCR 截图上文传入","ocrContextSwitch","上下文 屏幕文字"],
        ["历史操作模式","historyActionModeCombo","撤销 重做","osx"],
        ["个人热词","words","热词库 添加 词条 自动学习"],
        ["语音手势","voicegest","开始 定稿 语音修改 撤回 发送"],
        ["切入 MythLink","inputSourceGestureSelector","输入法 手势","osx"]
    ],
    ring: [["戒指固件更新","","当前版本 蓝牙 设备 OTA 升级"]],
    autolock: [["桌前学习与采样","sampling","基线 键盘 鼠标 手势 语音"],["距离检测","proximityAdvancedSettings","RSSI 校准 信号"],["解锁授权","unlockAuthorization","权限 密码 组件"],["锁屏提示","message","锁屏留言 复制"]],
    general: [["开机启动","launchAtLoginSwitch","登录"],["界面语言","interfaceLanguageSelect","中文"],["手势触发提示","gestureTriggerHintsSwitch","触控"],["菜单栏状态","menuBarStatusInfoSwitch","电量","osx"],["应用版本","settingsAppVersion","版本号"]],
    models: [["默认模型","asr","语音识别 文本处理"],["语音识别服务","settingsPage4","ASR 本地 火山 豆包 百炼 SenseVoice FunASR Qwen Audio 热词"],["文本处理服务","textModel","LLM 服务地址 API Key 火山 方舟 DeepSeek 百炼 OpenAI 本地 自定义"],["自动路由服务器","clefServerHost","Clef 地址 公网端口"],["本地识别性能","asrAdvancedGroup","NVIDIA GPU 加速","windows"]],
    apps: [["Codex 与任务","","Agent Workflow 召回 下一步推荐"],["浏览器","browserExtensionSettings","Chrome Safari 安装扩展","osx"]],
    permissions: [["应用权限","access","系统授权"],["蓝牙","settingsBluetoothButton","设备","osx"],["麦克风","settingsMicrophoneButton","录音权限","osx"],["辅助功能","settingsAccessibilityButton","授权","osx"],["屏幕录制","openScreenRecordingPermissionsButton","权限 录屏","osx"],["Ring 输入法","settingsInputMethodButton","安装 更新 修复"]],
    records: [["导出完整记录","records","语音 手势 按应用导出"],["查看手势记录","viewGestureHistoryButton","标注 误触"],["截图保存位置","files","目录 文件夹"],["运行诊断","diagnostics","诊断日志 时间范围"]]
}

function search(query, platform, speechControlMode) {
    query = query.trim().toLowerCase()
    var results = []
    for (const category of categories) {
        if (category.key === "autolock" && platform !== "osx") continue
        if (!query || category.title.toLowerCase().includes(query)) results.push(category)
        if (!query) continue
        for (const [title, anchor, aliases, os] of targets[category.key] || []) {
            if (anchor === "voiceSensitivityRow" && speechControlMode !== "proximity") continue
            if ((!os || platform === os) && (title + aliases).toLowerCase().includes(query)) {
                results.push({key:category.key, title:title, anchor:anchor, icon:category.icon, group:category.title})
            }
        }
    }
    return results
}

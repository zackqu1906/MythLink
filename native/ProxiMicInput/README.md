# ProxiMicInput

常规构建默认使用已验证的 B72 编辑、光标校验及撤销实现，无需测试版开关或其他 worktree。

新配置默认使用「自动润色预览」和「无撤销栈撤销」。左滑调用当前应用的撤销，撤回到刚才的编辑指令后可右滑重新生成。

使用「无撤销栈撤销」时，前缀语音编辑和重做按本次提交的文字确认插入边界。输入法根据每次写入的实际读数判断光标偏移。普通编辑在 IMK 报告提交末尾时对已绑定的输入框取一次 AX 选区，单次可选 AX 查询的消息超时为 12 毫秒。读数一致且正文通过校验时可直接完成。AX 取样不可用时照常核对正文。原选中文字的恢复使用其已核验的边界。

在项目根目录执行 `python3 tools/report_ime_right_context.py` 可查看 Codex 每次编辑的光标右侧长度、请求的右方向键次数、按键回执和移动后右侧剩余长度。也可用 `--app` 指定应用标识。诊断只保存状态和计数，距离以 UTF-16 码元和扩展字素簇分别记录，无法核实时显示「—」。

若 IMK 已报告末尾而 AX 光标靠前，输入法会在 AX 自己的坐标内比对整个输入框和提交正文。空行被编辑器折叠时，还需先确认写前选区覆盖整段正文，并匹配实测的空行偏移规律。只有两次取样的正文和位置一致，才按光标右侧的实际字符簇数发一批右方向键，再核对正文和最终落点。此判断适用于符合条件的应用。日志中的 `caret_sample_ms` 记录最近一次快速光标查询的实际耗时。

```sh
/bin/zsh scripts/build-input-method.sh
```

组件输出到 `.build/input-method/ProxiMicInput.app`。`scripts/build-macos.sh` 调用同一入口，并将该组件及 `InputMethodAdmin` 放入主应用。构建号从 72 基线按源码和工具链指纹递增；相同输入沿用已有构建号。错误标签与选区日志文件名读取实际构建号，不固定为 B72。普通组件构建不会安装或切换输入法。

## Rime 中文键盘试用

在 macOS 上准备词库并构建输入法。第一步下载固定版本的 Rime 和方案原始数据，在本机预编译词库。签名使用本项目现有的 macOS 构建配置。

```sh
bash scripts/setup-rime-macos.sh
MYTHLINK_ENABLE_RIME=1 /bin/zsh scripts/build-input-method.sh
MYTHLINK_ENABLE_RIME=1 bash scripts/start-ui.sh
```

在 MythLink 设置中安装或更新输入法，再选中 macOS 菜单栏里的「Mythlink 语音」。在同一输入源菜单可选「拼音」「五笔 86」「小鹤双拼」和「英文」。按 `Control + Shift + Space` 在英文和上一次选用的中文方案间切换。候选可用空格、数字或鼠标选取，`Page Up`／`Page Down` 翻页，`Esc` 取消组字。启动听写前，输入法会先确认当前键盘组字，再从同一光标位置开始听写。

从 MythLink 应用的「设置 → 键盘输入」或 macOS 输入法菜单的「输入法设置…」可打开同一个设置窗口。可调整中文方案、候选横排或竖排、候选字号、中文或英文标点和中英文切换快捷键开关。

键盘组字和用户词频在本机处理。Rime 用户目录为 `~/Library/Application Support/Mythlink/Rime`。试用版默认使用朙月拼音简化字，双拼固定使用小鹤键位。要将 Rime 放入完整 macOS 安装包，构建时同样设置 `MYTHLINK_ENABLE_RIME=1`。

准备词库后可运行 `/bin/zsh scripts/test-input-method.sh --rime`，在本地 IMK 测试编辑器里核对三种输入方案和听写接续。

## 编辑与撤销约定

- 编辑只选取本次上文，先用 AX；确定不可用时退回 `⌘⇧↑`。通过选区校验后由 IMK 提交，光标后的内容不参与重写。
- 润色及传统撤销路径先快速取样。AX 和 IMK 持续报告稳定偏差才按差值发送一批方向键，回执后重新取样并核对正文。
- 光标恢复后，两次稳定、完整的实际正文读回建立撤销基准。基准可能与模型输出不同；不以模型输出替代应用实际接收的正文。
- 撤销、重做以及历史恢复仍校验所属输入框、正文和光标。必需的精确正文读取先用 IMK；无返回、范围不完整或 UTF-16 长度不符时才尝试受目标及选区保护的 AX 读取。完整 IMK 正文不匹配不能通过 AX 绕过。
- 两种接口均不可读时停止操作；不伪造撤销基准。字符串比较沿用 Swift 的 Unicode 规范等价语义，范围仍以 UTF-16 计数。

单次选区诊断位于 `~/Library/Logs/Mythlink/IMESelection/build<构建号>-<操作编号>.jsonl`。主程序日志保留正文读取来源、撤销基准范围、光标修正前后读数、失败阶段及错误码；只记录元数据，不记录正文。

## 回归

```sh
/bin/zsh scripts/test-input-method.sh
.runtime/venv/bin/python -m pytest -o addopts= -q \
  tests/test_input_method_build.py tests/test_input_method_installer.py \
  tests/test_wechat_native_keys.py tests/test_inline_state.py
```

原生套件覆盖 B70/B71/B72 选区、光标、IMK/AX 正文回退和撤销基准；控制器与 Python IPC 集成验证连续撤销/重做、输入法切换后的历史恢复、中间光标与后文保留、撤销后重新编辑。IPC 使用本地输入框与注入的选区驱动，不操作其他应用。AppKit 测试需要可用的 macOS 图形会话。

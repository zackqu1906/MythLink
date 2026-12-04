# Mythlink 戒指走步模型 · 固件容量评估

这是桌面应用所用 01-5s 模型的戒指端 C 实现。三个全连接层的 16,704 个矩阵权重以 IEEE FP16 存储，占 33,408 字节。推理时逐个转为 FP32 参与乘加。偏置、归一化、特征提取和分数计算均使用 FP32。每次调用 `walk_score()` 返回最近 5 秒的走路分数，范围 0 到 1。桌面端的走路阈值为 0.83。原始 FP32 模型的 SHA-256 为 `0bb130f53ef26bf2caa5c085efa7fd7c9eaf0bbb027867eab0243e00c3843c14`。

## 容量结论

**先按约 41.4 KiB Flash 和 4.3 KiB RAM 核对 dev15 余量。** 原 FP32 独立构建占 75,788 字节 Flash，FP16 权重版本节省 33,404 字节。RAM 数字假设新增一份输入窗口，包含两组样例观察到的栈水位。正式线程需要额外栈余量。

| 资源 | 字节 | 测量口径 |
|---|---:|---|
| 模块自己的只读常量 | 38,792 | 网络参数、标准化常量、窗函数、FFT 与频带表 |
| 模块自己的机器码 | 2,120 | 模块目标文件，可写全局数据为 0 |
| **链接后 Flash 合计** | **42,384** | 含上述两项、所需数学与 C 库。按 .text 3,488 + .rodata 38,816 + .data 初值 80 求和 |
| 推理工作区 | 2,612 | 每个同时执行的推理一份 |
| 输入窗口 | 1,500 | 若传感器已有连续的 250 × 3 个 int16，可直接复用 |
| C 库可写数据 | 80 | 独立链接拉入的 newlib 状态，已有同一库时可能共享 |
| 调用栈观测值 | 212 | 两组 Cortex-M33 模拟样例的填充水位，含这两条路径上的库调用 |
| **上述 RAM 合计** | **4,404** | 含独立输入窗。复用窗口时对应 2,904 字节 |

使用 Arm GNU Toolchain 14.3.Rel1、Cortex-M33、硬浮点、`-Os`、newlib-nano 和链接垃圾回收。实际 Flash 增量取决于 dev15 的工具链、已链接的数学函数及分区对齐。待核对的是签名镜像的分区余量、目标线程栈、板上运行时间和电流。评估 ZIP 的 `reference/` 目录提供目标文件、容量评估 ELF、链接 map 和编译器栈报告。

## 结果核对

按原始参与者划分重放戒指录制，逐窗对照桌面 FP32 TorchScript 模型。主机 C 在阈值 0.83 下的结果如下。

| 数据集 | 真实窗口 | 判定变化 | 参考分数距阈值 ≤ 0.01 的窗口 | 平均绝对分差 | 最大绝对分差 |
|---|---:|---:|---:|---:|---:|
| 验证集 | 8,312 | 0 | 73 | 0.00002912 | 0.00021937 |
| 测试集 | 13,621 | 0 | 51 | 0.00003019 | 0.00022453 |

Cortex-M33 模拟器运行交付的 Arm ELF，重放同一批 21,933 个真实窗口，两个数据集均有 0 个判定变化。Arm 测试集的平均绝对分差为 0.00003019，最大为 0.00022447。静止样例得分 0.06160393，周期运动样例得分 0.97196072。

核对 FP32 计算精度时，另用相同矩阵权重先舍入 FP16 再转回 FP32 的 TorchScript 模型作为参照。主机 C 和 Arm ELF 在两个数据集上的最大绝对分差均小于 0.000006。

## 接入 dev15 做容量对照

将 `walk_model.c`、`walk_model.h` 和 `walk_weights.inc` 放在同一目录，只编译 `walk_model.c`，使用项目原有的 CPU、浮点 ABI 和优化选项，链接标准 C 数学库。Arm GNU 的 Cortex-M33 评估构建使用 `-mfp16-format=ieee`，由硬件将权重转为 FP32。其他 C99 构建可使用内置的软件转换。权重通过 `static const` 编入只读段，推理使用调用方传入的工作区，无堆分配。工作区可以在每次推理后复用，多个同时执行的调用各自需要一份。

```c
#include "walk_model.h"

static walk_workspace gait_work;

float score_latest_window(const int16_t last_5s[WALK_WINDOW_SAMPLES][WALK_AXES])
{
    return walk_score(&gait_work, last_5s);
}
```

输入是 250 帧连续的 50 Hz 三轴加速度，按时间从旧到新排列，顺序为 x、y、z，单位为 2048 counts/g 的原始 int16。采样中断后重新积满一窗再推理。若复用桌面端的 200 Hz 输入，需在调用前做等价的 41 点、20 Hz 低通和四倍降采样，按生产实现舍入回 int16。容量表覆盖从 50 Hz 窗口到分数的算法。200 Hz 滤波、窗口采集、任务调度和 BLE 上报由设备工程决定。

用同一套 dev15 配置分别构建基线和接入版本，让正常代码路径实际消费返回值，避免链接器裁掉推理代码。对比两次 map 的 Flash 和 RAM，再检查签名后镜像是否落在该设备 OTA slot 的可用范围内。RAM 预算还需纳入推理线程的可用栈与中断余量。

## 复现

```sh
make selftest
make size
```

`make selftest` 在主机上校验静止和周期运动两组分数，无需 Python。可以把 `selftest.c` 单独编成开发板测试程序。`make size` 使用 PATH 中的 Arm GNU 裸机工具链，生成 `build/walk_model.o`、栈用量文件、`build/walk_size.elf` 和 map。可以用 `CROSS_COMPILE` 指定工具名前缀。`walk_size.elf` 以推理函数为入口，用于容量评估。它没有设备启动代码。

### 可选的开发工具

- `python check_arm.py build/walk_size.elf` 使用 Unicorn 2.1.4 在 Cortex-M33 模拟器上运行上述两个窗口并读取栈水位。
- `python verify.py --model /path/to/walk-5s.model` 使用主机 C 编译器、NumPy 和 PyTorch 对照桌面模型。加上 `--training-project /path/to/Mythlink-Walk-Training` 会重放原验证集和测试集。录制目录默认是训练工程旁的 `Mythlink-Labeled-Data`，也可用 `--archives` 指定。要在 Unicorn 上重放同一批窗口，加上 `--arm-elf reference/walk_size.elf`。
- `python export_weights.py --model /path/to/walk-5s.model` 可从指定版本的桌面模型重建权重和查找表。交付包已内置生成结果。

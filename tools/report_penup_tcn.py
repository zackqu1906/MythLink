"""Readable, audit-friendly report and fixed-example plots for pen-up TCN."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from analyze_stroke_layout import chain

ROOT = Path(__file__).resolve().parents[1]
NAMES = {
    'frozen_linear_imu': '原冻结 IMU 线性校正',
    'linear_shape': '线性笔形先验（含网页数据）',
    'shape_mlp': '非线性笔形对照',
    'air_tcn': '仅空中段 TCN',
    'context_tcn': '前后接触上下文 TCN',
    'shuffled_tcn': '训练和测试均打乱 IMU 的 TCN',
    'context_test_shuffled': '同一上下文模型，测试时打乱 IMU',
}


def center(points):
    return (points.min(axis=0) + points.max(axis=0)) / 2


def write_report(folder, report):
    scores = report['subsets']['all']
    count = report['data']
    lines = ['# 参考抬笔专家模型的时序校正实验', '', '日期：2026-11-30。', '',
             '**结果：实现了专门预测笔间位移的小型时序网络，确实能利用 IMU 信息，但当前没有同时改善方向、布局和候选排序的稳定优势。未替换正式输入法。**', '',
             '## 参考了什么，做了哪些改动', '',
             '- 参考 [Mixture-of-experts for handwriting trajectory reconstruction from IMU sensors（Pattern Recognition 2025）](https://arxiv.org/html/2607.26708v1) 的接触/抬笔分工、TCN 时序建模及边界上下文思路。',
             '- 接触段继续保留原 SDK 点列，仅新增抬笔端点专家。输入连续六轴旧固件 token，输出下一笔的相对落点位移，不生成完整三维空中路径。',
             '- 前后各取最多 200 ms 的接触数据，连同整个空中段，分别重采样到 32/64/32 帧。保留三段实际时长；加速度通道原样保留，陀螺通道用与旧基线相同的观测内零偏估计。未假定 token 是 SI 单位或直接做重力扣除。',
             '- 3 个非因果残差 TCN 块，16 通道，膨胀率 1/2/4。预测相对于既有笔形先验的残差；SmoothL1 位移损失加方向余弦约束。',
             '- 这是论文思路的本地改编，不是 MOE-CI 完整复现：没有使用笔的预训练权重、公开配对数据、压力传感器和倾斜平面真值。标准字形仍是弱标签，不是实测落点。',
             '- 需要下一笔接触数据和整字归一化，属于整字离线校正，未验证实时部署。', '',
             '## 数据与验证隔离', '',
             f"- 时序训练：原 {count['train_samples']} 次空间采集、{count['train_pairs']} 对关系。网页的 {count['web_shape_samples']} 次可用轨迹只进入公共笔形先验，未伪造缺失 IMU。",
             '- 内部验证：从原训练集按汉字留出 5 个字，所有该字书写均在验证侧；内部笔形先验也只在训练侧拟合，避免先验泄漏。留出字为：' + '、'.join(count['validation_characters']) + '。',
             '- 每个模型采用种子 11/29/47；最多 240 轮，验证 MSE 连续 30 轮不改善则停止。各自选定轮数后，在原完整训练数据上重训。没有用历史测试成绩选择轮数、参数或种子。',
             f"- 测试仍为原 {count['test_samples']} 次、85 个字、{count['test_pairs']} 对关系，未进入本轮训练或早停。该测试集此前已被多轮分析，属于探索性固定评估，不是新的盲测。",
             '- 同一批配对对照：线性笔形、非线性笔形、仅空中段 TCN、带上下文 TCN、打乱 IMU 训练的 TCN，以及对真实模型仅在测试时打乱 IMU。',
             '- 打乱以完整六轴窗口为单位，在不同物理书写之间置换；笔形、目标、行顺序、接触边界对应的分段形式和时长均保持不变。',
             '- 下表神经网络结果为预设三个种子的预测坐标平均，再评分；不是最好种子，也不是三个准确率的平均。逐种子成绩另列。', '',
             '## 固定历史测试集', '',
             '| 方法 | 相邻中心误差↓ | 布局误差↓ | 明确方向↑ | 有歧义候选正确↑ |',
             '|---|---:|---:|---:|---:|']
    for mode, title in NAMES.items():
        s = scores[mode]
        lines.append(f"| {title} | {s['mean_relation_error']:.3f} | {s['mean_layout_rmse']:.3f} | {s['clear_direction_accuracy']:.1%} | {s['ambiguous_combined_correct']}/{s['ambiguous_samples']} |")
    lines += ['', '误差为笔画 RMS 弦长归一化单位，不是毫米。90 次只有一个同码候选，不用于宣称候选排序有效。候选权重保持 0.25；这不是整套输入法的准确率。', '',
              '仅空中段 TCN 的方向和布局略好于原冻结模型，但候选正确数更少。增加前后接触上下文后候选排序较好，却降低了方向准确率；不能宣称上下文带来一致改善。', '',
              '## 三个种子的稳定性', '',
              '| 方法 | 种子 | 停止轮数 | 明确方向 | 布局误差 | 有歧义候选正确 |', '|---|---:|---:|---:|---:|---:|']
    runs = {(r['mode'], r['seed']): r for r in report['runs']}
    for mode, values in report['seed_scores'].items():
        for s in values:
            run = runs[(mode, s['seed'])]
            lines.append(f"| {NAMES[mode]} | {s['seed']} | {run['epochs']} | {s['clear_direction_accuracy']:.1%} | {s['mean_layout_rmse']:.3f} | {s['ambiguous_combined_correct']}/{s['ambiguous_samples']} |")
    lines += ['', '上下文模型集成的 30/40 高于每个单种子的 27/40、29/40、29/40，不能把集成成绩说成任意一次训练都能达到的成绩。', '',
              '## IMU 是否贡献了信息', '',
              '| 对照：上下文 TCN 减去… | 明确方向差值的 95% 区间（百分点） | 候选修正 / 破坏 |', '|---|---:|---:|']
    titles = {'context_vs_shape': '非线性笔形对照', 'context_vs_no_context': '仅空中段 TCN',
              'context_vs_shuffled_training': '打乱 IMU 训练', 'context_vs_shuffled_test': '测试时打乱 IMU',
              'context_vs_frozen': '原冻结 IMU 校正'}
    for key, v in report['comparisons'].items():
        lo, hi = v['clear_direction_delta_ci95']
        lines.append(f"| {titles[key]} | {100*lo:.2f} 至 {100*hi:.2f} | {len(v['helped_ids'])} / {len(v['hurt_ids'])} |")
    lines += ['', '区间来自按字符聚类的 2000 次配对 bootstrap；未做多重比较校正，只作探索性参考。测试时打乱会产生分布外组合，因此性能下降只能证明模型使用了信号，不能单独证明学到了稳定可迁移的真实位移。重新用打乱信号训练的对照更保守，其方向差值区间仍包含零。', '',
              '## 完全未见字符子集', '',
              '| 方法 | 样本数 | 明确方向↑ | 布局误差↓ | 有歧义候选正确↑ |', '|---|---:|---:|---:|---:|']
    for mode, title in NAMES.items():
        s = report['subsets']['unseen_characters'][mode]
        lines.append(f"| {title} | {s['n_characters']} | {s['clear_direction_accuracy']:.1%} | {s['mean_layout_rmse']:.3f} | {s['ambiguous_combined_correct']}/{s['ambiguous_samples']} |")
    lines += ['', '## 对比图与产物', '',
              '![固定历史样例](comparison.png)', '',
              '沿用上一份历史报告已选定的四个样例，未按本轮 TCN 成绩重新挑选。每行使用统一坐标尺度，仅平移居中；保留实际接触笔形。', '',
              '- protocol.json：评估前写出的固定结构、训练设置与局限。',
              '- split.json：训练/内部验证/历史测试 ID，来源路径和 SHA-256。',
              '- report.json：全部模型与逐种子结果、逐字坐标、候选得分、配对对照。',
              '- 各 .pt：模型权重、训练集统计量、笔形先验、所选轮数、种子。',
              '- 新增的六轴提取选项不改变原历史提取默认行为；原冻结模型 SHA-256 已核验未变。', '',
              '## 复现', '', '```powershell',
              '.runtime/venv/Scripts/python.exe tools/train_penup_tcn.py',
              'python tools/report_penup_tcn.py',
              '.runtime/venv/Scripts/python.exe -m pytest tests/test_penup_tcn.py tests/test_historical_layout_alignment.py tests/test_stroke_layout_correction.py tests/test_stroke_relations_analysis.py tests/test_web_practice_layout.py -q',
              '```', '',
              '后续值得验证公开配对数据预训练或更丰富的端点监督；当前小样本弱监督结果不构成方法不可行的证明，也不足以支持替换现有识别器。']
    (folder / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def plot(folder, report):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei', 'DejaVu Sans']
    plt.rcParams['axes.unicode_minus'] = False
    prior = ROOT / 'data/diagnostics/historical-layout-correction'
    chosen = json.loads((prior / 'plot-data.json').read_text(encoding='utf-8'))
    stored = {it['id']: it for it in json.loads((prior / 'all-plot-data.json').read_text(encoding='utf-8'))}
    rows = {(r['mode'], r['id']): r for r in report['rows']}
    modes = ('reference', 'frozen_linear_imu', 'air_tcn', 'context_tcn')
    titles = ('标准字形（弱标签）', '原冻结线性校正', '仅空中段 TCN', '带上下文 TCN')
    fig, axes = plt.subplots(len(chosen), len(modes), figsize=(12, 10))
    for i, sample in enumerate(chosen):
        source = stored[sample['id']]
        local = [np.array(s) - np.array(s)[0] for s in source['raw']]
        paths = []
        for mode in modes:
            strokes = ([np.array(v) for v in source['reference']] if mode == 'reference'
                       else chain(local, np.array(rows[(mode, sample['id'])]['gaps'])))
            offset = np.mean([center(v) for v in strokes], axis=0)
            paths.append([s-offset for s in strokes])
        all_points = np.vstack([s for path in paths for s in path])
        radius = max(float(np.abs(all_points).max())*1.2, .5)
        for j, (mode, strokes) in enumerate(zip(modes, paths)):
            ax = axes[i, j]
            for k, points in enumerate(strokes):
                color = plt.get_cmap('tab10')(k % 10)
                ax.plot(points[:, 0], points[:, 1], color=color, linewidth=2)
                ax.scatter(*points[0], color=color, s=12)
                ax.annotate(str(k+1), points[0], xytext=(3, 3), textcoords='offset points', fontsize=8)
            ax.set_xlim(-radius, radius)
            ax.set_ylim(radius, -radius)
            ax.set_aspect('equal')
            ax.set_xticks([])
            ax.set_yticks([])
            if i == 0:
                ax.set_title(titles[j], fontsize=12)
            if j == 0:
                ax.set_ylabel(source['character'], fontsize=23, rotation=0, labelpad=20)
            if mode != 'reference':
                ax.set_xlabel(f"布局误差 {rows[(mode, sample['id'])]['metrics']['layout_rmse']:.3f}", fontsize=9)
    fig.suptitle('固定历史样例：只改变笔间位置，保留接触笔形', fontsize=15)
    fig.tight_layout(rect=(0, 0, 1, .96))
    fig.savefig(folder / 'comparison.png', dpi=160)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folder', type=Path, default=ROOT / 'data/diagnostics/penup-tcn')
    args = parser.parse_args()
    report = json.loads((args.folder / 'report.json').read_text(encoding='utf-8'))
    write_report(args.folder, report)
    plot(args.folder, report)
    print(args.folder / 'README.md')


if __name__ == '__main__':
    main()

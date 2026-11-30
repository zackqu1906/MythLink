"""Build a reviewable report from the frozen historical replay results."""
import json
from pathlib import Path
import numpy as np
from collections import Counter
from analyze_stroke_relations import center

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'data/diagnostics/historical-layout-correction'


def main():
    report=json.loads((OUT/'report.json').read_text(encoding='utf-8'))
    data=json.loads((OUT/'all-plot-data.json').read_text(encoding='utf-8'))
    by_mode={mode:{r['id']:r for r in report['rows'] if r['mode']==mode} for mode in ('uncorrected','frozen_model')}
    ordered=sorted(data,key=lambda it:by_mode['frozen_model'][it['id']]['metrics']['layout_rmse'])
    chosen=[ordered[round(q*(len(ordered)-1))] for q in (.1,.4,.7,.95)]
    for it in chosen:
        for key in ('reference','raw','corrected'):
            strokes=[np.array(v) for v in it[key]];offset=np.mean([center(v) for v in strokes],axis=0)
            it[key]=[(s-offset).tolist() for s in strokes]
        it['raw_error']=by_mode['uncorrected'][it['id']]['metrics']['layout_rmse']
        it['corrected_error']=by_mode['frozen_model'][it['id']]['metrics']['layout_rmse']
    (OUT/'plot-data.json').write_text(json.dumps(chosen,ensure_ascii=False),encoding='utf-8')
    rows=list(by_mode['frozen_model'].values());ambiguous=[r for r in rows if r['candidate_count']>1]
    rng=np.random.default_rng(20261124);dates=sorted({r['session'][:8] for r in ambiguous});deltas=[]
    for _ in range(2000):
        sample=[r for date in rng.choice(dates,len(dates),replace=True) for r in ambiguous if r['session'][:8]==date]
        deltas.append(np.mean([int(r['predicted']['combined']==r['character'])-int(r['predicted']['shape']==r['character']) for r in sample]))
    interval=np.quantile(deltas,[.025,.975]).tolist()
    additional=dict(ambiguous_samples=len(ambiguous),single_candidate_samples=len(rows)-len(ambiguous),
        shape_correct=sum(r['predicted']['shape']==r['character'] for r in ambiguous),
        corrected_correct=sum(r['predicted']['combined']==r['character'] for r in ambiguous),
        helped=sum(r['predicted']['shape']!=r['character']==r['predicted']['combined'] for r in ambiguous),
        hurt=sum(r['predicted']['shape']==r['character']!=r['predicted']['combined'] for r in ambiguous),
        delta_percentile95_by_date_bootstrap=interval)
    (OUT/'ranking-audit.json').write_text(json.dumps(additional,indent=2),encoding='utf-8')
    lines=['# 历史单字输入：冻结空间校正模型的独立回放', '',
        '日期：2026-11-24。结论：历史输入确实保留了 IMU token；固定使用上一轮导出的模型后，漂移明显减小，但新字上下左右关系没有稳定改善。', '',
        '## 数据是否存在', '',
        '检查 data/stroke-test 顶层的 206 个 JSONL（约 3.53 GB），其中有 46 个接触诊断日志。按首个实际数据包审计：19 段真实旧式 0x2105 六轴 token、15 段真实 Raw2、11 段无传感器数据包、1 段合成记录。旧式 token 与训练输入采用同一种 float16 解码；Raw2 未经单位和坐标验证，本次不套旧模型。', '',
        '19 段兼容记录最终在其中 13 段筛出 130 次完整单字输入、85 个不同字、525 对相邻笔画。来自 10 月 19/22/23/27/30 日和 11 月 3/7 日，共 7 天。14 次写的是训练中出现过的字符，116 次是新字符；所有 130 次物理书写样本都不是训练样本。', '',
        '## 冻结与对齐', '',
        f"固定模型：phase_shape；SHA-256：`{report['model_sha256']}`。没有重新训练、调参数、调候选权重，也没有根据这批结果更换模型。", '',
        '- 仅使用每次连接最初连续的 legacy token 段，遇到处理器重置、包序列缺口或格式改变即停止使用后续部分；不猜测重置后的帧编号。',
        '- 由 collector_result 得到接触起止帧，把 sdk_batch 中的 dx/dy 重新累计；只有重建轨迹与上层 stroke.points 逐点一致时才接受对齐。仅靠记录时间相近不算匹配。',
        '- 整字要求至少两笔、没有中途改笔或无法追踪的输入、笔数及五类笔画编码与标准字形一致。写前几笔就选字的输入不纳入本次完整字实验。',
        '- 笔间不足 4 帧或超过 5 秒不纳入；保留首笔前/末笔后各 200 ms 的连续 token 上下文。当前窗口与原专门采集的按钮起止窗口不同，可能影响去偏置。',
        '- 推断只使用轨迹和 token；字名和模板在预测结束后才用于评估。标签来自用户当时确认上屏的字，是回溯标签，不是平板实测位置，也不保证用户每次选字都正确。', '',
        '## 固定模型效果', '',
        '空间误差单位是笔画 RMS 弦长归一化单位，不是毫米。参照是标准字形；不能解释为真实指尖定位精度。', '',
        '| 指标 | 未校正 | 固定校正模型 |', '|---|---:|---:|']
    a=report['summary']['uncorrected'];b=report['summary']['frozen_model']
    for key,label in [('mean_relation_error','相邻笔画中心位移误差'),('mean_layout_rmse','整字笔画中心布局误差')]:
        lines.append(f"| {label} | {a[key]:.3f} | {b[key]:.3f} |")
    for key,label in [('direction_accuracy','全部关系强制四分类'),('clear_direction_accuracy','明确方向关系准确率')]:
        lines.append(f"| {label} | {a[key]:.1%} | {b[key]:.1%} |")
    lines+=['', '按是否见过字符拆分（均为新书写样本）：', '',
        '| 字符类别 | 次数 | 笔间关系数 | 校正前明确方向 | 校正后明确方向 |', '|---|---:|---:|---:|---:|']
    for key,label in [('seen_characters','训练见过的字'),('unseen_characters','训练没见过的字')]:
        x=report['subsets'][key]['uncorrected'];y=report['subsets'][key]['frozen_model']
        lines.append(f"| {label} | {y['n_characters']} | {y['n_gaps']} | {x['clear_direction_accuracy']:.1%} | {y['clear_direction_accuracy']:.1%} |")
    lines+=['', '校正明显把散开的笔画拉回紧凑布局，但新字的方向正确率没有改善。这支持“能抑制漂移”，不支持“已经普遍恢复准确的空间关系”。训练见过字符的结果较好，但仅有 14 次，不宜扩大解释。', '',
        '## 候选排序：必须排除只有一个候选的情况', '',
        '候选集合取标准字库中与完整五类笔画编码一致的所有字符，使用上一轮固定的“笔形距离 + 0.25 × 相邻中心位置平方误差”，不含语言模型与频率先验。并非当时整套输入法的候选算法。', '',
        '130 次里有 90 次在这个条件下只有一个候选，无论算法怎样都能排第一。不能把全体 90.8% 当作空间算法的识别率。只看真正存在歧义的 40 次：', '',
        '- 仅笔形：26/40（65%）。',
        '- 笔形 + 未校正位置：25/40（62.5%）。',
        '- 笔形 + 固定校正模型：28/40（70%）。',
        '- 相对仅笔形，修正了 4 次，破坏了 2 次，净增 2 次。',
        f'- 按日期聚类的 2000 次配对 bootstrap，增益 95% 百分位区间为 {interval[0]:.1%} 至 {interval[1]:.1%}。仅 7 天且筛选后样本少，不足以证明稳定收益。', '',
        '筛选要求完整、规范编码和可对齐，本身排除了不少困难输入。因此这些指标仅描述本子集，不代表所有历史输入或日常输入准确率。', '',
        '## 产物与复现', '',
        '- report.json：每段日志筛选统计、全部逐字预测、候选距离、见过/没见过字的拆分指标。',
        '- ranking-audit.json：去除单候选后的候选收益和日期聚类区间。',
        '- heldout-layouts.png / .pdf：按校正后布局误差 10/40/70/95 百分位选例，同一行同尺度。', '',
        '```powershell', '.runtime/venv/Scripts/python.exe tools/evaluate_historical_layout_correction.py',
        '.runtime/venv/Scripts/python.exe tools/report_historical_layout_correction.py',
        'python tools/plot_stroke_layout_correction.py --directory data/diagnostics/historical-layout-correction --title "历史单字输入：冻结模型回放"',
        '```', '', '本轮测试保持原模型与原日志不变。下一步应针对新字或同笔形不同位置补监督，不能仅凭字形变紧凑就继续加大候选权重。']
    (OUT/'README.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(additional,ensure_ascii=False))


if __name__=='__main__':main()

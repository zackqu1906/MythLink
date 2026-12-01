"""Add verified web-practice contact trajectories to the shape layout prior.

Native stroke-ink logs do not contain pen-up IMU. This experiment therefore
updates only the existing geometry-only control, never inventing gyro frames.
The historical 130-sample benchmark stays outside training and tuning.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import gzip
import hashlib
import json
from pathlib import Path

import numpy as np
from sklearn.linear_model import Ridge
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from analyze_stroke_layout import load_medians, template_strokes, unit
from analyze_stroke_relations import center, geometry_features
from evaluate_historical_layout_correction import extract
from optimize_stroke_layout import (
    aggregate, candidate_cost, geometry_metrics, load_items, relation_gap_target,
)

ROOT = Path(__file__).resolve().parents[1]
ALPHAS = (1., 10., 100.)


def timestamp(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def native_compositions(rows):
    """Track unedited, contiguous recognized strokes through delivered commits.

    A code mismatch invalidates that composition until an explicit empty-code
    restart. Never fill missing strokes, silently undo, or guess edited order.
    """
    states = {}
    commits = []
    for row in rows:
        sid = row.get('session')
        if not sid:
            continue
        state = states.setdefault(sid, dict(code='', strokes=[], valid=True))
        kind = row.get('kind')
        if kind == 'stroke':
            if row.get('disposition') != 'recognized':
                state['valid'] = False
                continue
            before = row.get('code_before')
            if before == '':
                state.update(code='', strokes=[], valid=True)
            category = row.get('recognition', {}).get('category', '')
            code = row.get('code', '')
            if (not state['valid'] or before != state['code'] or
                    len(category) != 1 or category not in 'hspnz' or code != before + category):
                state['valid'] = False
                continue
            state['strokes'].append(row)
            state['code'] = code
        elif kind == 'commit' and row.get('delivered'):
            commits.append(dict(row=row, strokes=list(state['strokes']),
                                valid=state['valid'] and row.get('code') == state['code']))
            states[sid] = dict(code='', strokes=[], valid=True)
        elif kind in ('delete_one', 'clear_strokes', 'manual_stroke', 'undo_stroke', 'delete_character'):
            state['valid'] = False
    return commits


def match_commits(web, native, tolerance=1.):
    """Unique character/time match, in order, with no native commit reused."""
    result = []
    previous = -1
    for event in web:
        hits = [(i, c) for i, c in enumerate(native)
                if c['row'].get('character') == event.get('character') and
                abs(timestamp(c['row']['timestamp']) - timestamp(event['timestamp'])) <= tolerance]
        if len(hits) != 1 or hits[0][0] <= previous:
            result.append((event, None, 'no_unique_native_commit'))
        else:
            previous = hits[0][0]
            result.append((event, hits[0][1], None))
    return result


def normalized_item(strokes, template, **metadata):
    scale = unit([v[-1] - v[0] for v in strokes])
    template_scale = unit([v[-1] - v[0] for v in template])
    if min(scale, template_scale) < 1e-6:
        raise ValueError('degenerate_scale')
    normalized = [(v - v[0]) / scale for v in strokes]
    tn = [v / template_scale for v in template]
    return dict(**metadata, strokes=strokes, scale=scale, normalized=normalized,
                template=tn, center_target=np.diff([center(v) for v in tn], axis=0),
                target=np.array([b[0] - a[-1] for a, b in zip(tn, tn[1:])]))


def web_items(web_data, native_rows, codes, templates):
    events = sorted((e for e in web_data['events'] if e.get('kind') == 'commit'
                     and e.get('mode') == 'system' and e.get('delivered')),
                    key=lambda e: (timestamp(e['timestamp']), e['sequence']))
    native = native_compositions(native_rows)
    items, audits = [], []
    for event, composition, reason in match_commits(events, native):
        ch = event.get('target')
        audit = dict(sequence=event['sequence'], timestamp=event['timestamp'],
                     character=ch, submitted=event.get('character'), correct=event.get('correct'),
                     round=event.get('round_number'), matched=composition is not None)
        audits.append(audit)
        if reason:
            audit['status'] = reason
            continue
        commit = composition['row']
        audit.update(native_source=commit.get('_source'), native_line=commit.get('_line'),
                     delta_ms=1000 * (timestamp(commit['timestamp']) - timestamp(event['timestamp'])),
                     code=commit.get('code'), canonical_code=codes.get(ch))
        if not event.get('correct') or event.get('character') != ch:
            audit['status'] = 'incorrect_web_commit'
            continue
        if not composition['valid']:
            audit['status'] = 'edited_or_incomplete_stroke_chain'
            continue
        rows = composition['strokes']
        code = commit.get('code', '')
        if len(rows) < 2:
            audit['status'] = 'fewer_than_two_strokes'
            continue
        if ch not in templates:
            audit['status'] = 'missing_template'
            continue
        if len(code) != len(rows) or not codes[ch].startswith(code):
            audit['status'] = 'noncanonical_stroke_sequence'
            continue
        strokes = []
        for row in rows:
            payload = row.get('input') or {}
            contact = payload.get('contact') or {}
            points = np.array(payload.get('points', []), dtype=float)
            if (points.ndim != 2 or points.shape[1] != 2 or len(points) < 2 or
                    not np.isfinite(points).all() or contact.get('complete') is not True or
                    contact.get('end_step', 0) - contact.get('start_step', 0) != len(points)):
                break
            strokes.append(points)
        if len(strokes) != len(rows):
            audit['status'] = 'incomplete_contact_points'
            continue
        try:
            item = normalized_item(strokes, templates[ch][:len(strokes)],
                                   id=f"web:{event['sequence']}:{event['timestamp']}", character=ch,
                                   session=event['timestamp'][:10], date=event['timestamp'][:10],
                                   code=code, full_character=code == codes[ch])
        except ValueError as exc:
            audit['status'] = str(exc)
            continue
        # A processor reset is safe for independent local geometry, but NOT for
        # reconstructing an IMU window; preserve this distinction in the dataset.
        item['contacts'] = [r['input']['contact'] for r in rows]
        item['source_lines'] = [dict(path=r.get('_source'), line=r.get('_line')) for r in rows]
        item['web_sequence'] = event['sequence']
        item['imu_available'] = False
        items.append(item)
        audit.update(status='included_full' if item['full_character'] else 'included_prefix',
                     strokes=len(strokes), pairs=len(strokes)-1,
                     stream_ids=sorted({c['stream_id'] for c in item['contacts']}))
    return items, audits


def shape_features(observation):
    strokes = observation['normalized']
    return np.array([geometry_features(a, b) for a, b in zip(strokes, strokes[1:])])


def train_shape(items, alpha):
    return make_pipeline(StandardScaler(), Ridge(alpha=alpha)).fit(
        np.vstack([shape_features(it) for it in items]),
        np.vstack([relation_gap_target(it) for it in items]))


def choose_alpha(items):
    groups = [it['character'] for it in items]
    scores = {alpha: [] for alpha in ALPHAS}
    for train, val in GroupKFold(n_splits=3).split(items, groups=groups):
        tr, va = [items[i] for i in train], [items[i] for i in val]
        assert not {it['character'] for it in tr} & {it['character'] for it in va}
        for alpha in ALPHAS:
            model = train_shape(tr, alpha)
            scores[alpha].extend(float(np.mean((model.predict(shape_features(it)) -
                                                relation_gap_target(it)) ** 2)) for it in va)
    means = {a: float(np.mean(v)) for a, v in scores.items()}
    return min(means, key=means.get), means


def export_model(model, items, alpha):
    scaler, reg = model.steps[0][1], model.steps[1][1]
    return dict(schema='web-practice-shape-layout-v1', alpha=alpha,
                feature_mean=scaler.mean_.tolist(), feature_scale=scaler.scale_.tolist(),
                coefficients=reg.coef_.tolist(), intercept=reg.intercept_.tolist(),
                train_ids=[it['id'] for it in items], train_characters=sorted({it['character'] for it in items}),
                uses_imu=False, limitations='Experimental geometry prior; template weak labels, not measured pen-up motion.')


def predict_exported(model, observation):
    x = shape_features(observation)
    return ((x - np.array(model['feature_mean'])) / np.array(model['feature_scale']) @
            np.array(model['coefficients']).T + np.array(model['intercept']))


def load_historical(codes, templates, existing):
    wanted = {r['id'] for r in existing['rows']}
    groups = defaultdict(list)
    for ch in sorted(templates):
        groups[codes[ch]].append(ch)
    items = []
    # Read only files contributing to the pre-existing, fixed benchmark.
    for name in sorted({r['session'] for r in existing['rows']}):
        extracted, _ = extract(ROOT / 'data/stroke-test' / name, codes)
        for it in extracted:
            if it['id'] not in wanted:
                continue
            item = normalized_item(it['strokes'], templates[it['character']],
                                   id=it['id'], character=it['character'], session=it['session'],
                                   date=it['session'][:8], group=groups[it['code']])
            items.append(item)
    assert {it['id'] for it in items} == wanted, 'Historical benchmark changed or cannot be reconstructed'
    return items


def evaluate(model, items, templates, name):
    result = []
    for it in items:
        # Inference gets observed geometry only: never pass character/template.
        gaps = predict_exported(model, dict(normalized=it['normalized']))
        predicted, costs = candidate_cost(it, gaps, templates)
        result.append(dict(id=it['id'], character=it['character'], session=it['session'],
                           mode=name, gaps=gaps.tolist(), candidate_count=len(it['group']),
                           predicted=predicted, costs=costs, metrics=geometry_metrics(it, gaps)))
    return result


def summarize(rows):
    if not rows:
        return None
    result = aggregate(rows)
    ambiguous = [r for r in rows if r['candidate_count'] > 1]
    result.update(unique_characters=len({r['character'] for r in rows}), ambiguous_samples=len(ambiguous),
                  ambiguous_shape_correct=sum(r['predicted']['shape'] == r['character'] for r in ambiguous),
                  ambiguous_combined_correct=sum(r['predicted']['combined'] == r['character'] for r in ambiguous))
    return result


def paired_delta(before, after):
    by_id = {r['id']: r for r in before}
    groups = defaultdict(list)
    helped, hurt = [], []
    for r in after:
        b = by_id[r['id']]
        groups[r['character']].append((b, r))
        if r['candidate_count'] > 1:
            was = b['predicted']['combined'] == r['character']
            now = r['predicted']['combined'] == r['character']
            if now and not was:
                helped.append(r['id'])
            elif was and not now:
                hurt.append(r['id'])
    rng = np.random.default_rng(20261130)
    keys = sorted(groups)
    direction_deltas = []
    for _ in range(2000):
        sample = [v for ch in rng.choice(keys, len(keys), replace=True) for v in groups[ch]]
        a = [x for _, r in sample for x in r['metrics']['clear_directions']]
        b = [x for r, _ in sample for x in r['metrics']['clear_directions']]
        direction_deltas.append(float(np.mean(a) - np.mean(b)))
    return dict(helped_ids=helped, hurt_ids=hurt,
                clear_direction_delta_ci95=np.quantile(direction_deltas, [.025, .975]).tolist(),
                bootstrap='2000 paired resamples clustered by character, seed 20261130')


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def write_summary(report, audit, output):
    training = report['training']
    a = report['subsets']['all']['old_shape']
    b = report['subsets']['all']['old_plus_web_shape']
    frozen = report['subsets']['all']['existing_frozen_imu']
    lo, hi = report['comparison']['clear_direction_delta_ci95']
    included = [r for r in audit['rows'] if r['status'].startswith('included')]
    full = '、'.join(r['character'] for r in included if r['status'] == 'included_full')
    prefix = '、'.join(r['character'] for r in included if r['status'] == 'included_prefix')
    lines = [
        '# 网页练习数据加入空间关系训练', '',
        '实验日期：2026-11-30。已完成数据对齐、训练和独立历史数据对照。', '',
        '**结论：加入可用网页轨迹后，笔形空间先验的布局误差小幅下降，方向准确率和候选排序没有稳定收益。主程序日志不含连续离屏 IMU，因此这次只更新几何先验，不能解释为 IMU 位移恢复提升。未替换正式输入法或原冻结模型。**', '',
        '## 数据来源与覆盖', '',
        f"- 网页导出：`{audit['web']}`。累计 {audit['tested_targets']} 个目标字，{audit['attempts']} 次上屏尝试（包括错误和重试）。",
        f"- 主程序日志：`{audit['native']}`。按相同提交字符、时间差不超过 1 秒、顺序一致且唯一匹配，找到 {audit['matched']} 次提交；都来自第二轮。第一轮 212 次及第二轮前 92 次未在此文件中匹配到。",
        '- 网页上屏日志是标签和时间来源；主程序 stroke-ink.jsonl 提供每笔接触点列、帧号、识别编码。普通 diagnostic.log 的 points 字段是点数，不是完整轨迹，不能用它补造缺失点列或 IMU。',
        '- 已检查源码定义的日志目录及本机相关应用目录。当前主程序 native 记录不含笔间原始六轴流；独立 stroke-test 的 Raw2 诊断也不能直接当成这些书写的配套 IMU。', '',
        '| 匹配后的处理 | 次数 |', '|---|---:|',
        f"| 可用完整字 | {training['full_samples']} |",
        f"| 可用标准笔顺前缀 | {training['prefix_samples']} |",
        f"| 编码不能直接对应标准前缀 | {report['audit_statuses'].get('noncanonical_stroke_sequence', 0)} |",
        f"| 改笔或笔画链不完整 | {report['audit_statuses'].get('edited_or_incomplete_stroke_chain', 0)} |",
        f"| 少于两笔，无法产生相邻关系 | {report['audit_statuses'].get('fewer_than_two_strokes', 0)} |",
        f"| 网页提交错误 | {report['audit_statuses'].get('incorrect_web_commit', 0)} |", '',
        '编码不一致可能来自识别错误、笔顺变体或其他差异，本轮不强行分配空间标签。', '',
        f"最终新增 **{training['added_samples']} 次书写、{training['added_characters']} 个字、{training['added_pairs']} 对相邻笔画**。加上原 {training['old_samples']} 次专门采集，共 {training['old_samples'] + training['added_samples']} 次训练样本。", '',
        f'- 完整字：{full}。', f'- 前缀：{prefix}。',
        '- 前缀仅使用实际写出的部分。例如“如”记录了前 5 笔，就只使用模板前 5 笔的关系，绝不补出第 6 笔。',
        '- 对每笔检查完整接触标记、有限坐标、点数等于帧区间长度，并核对连续编码。处理器重置可保留独立笔形，但不能据此推断 IMU 连续；重置信息保存在训练样本中。', '',
        '## 对照与隔离', '',
        '- 对照：仅原数据训练笔形先验；实验：原数据 + 新网页数据训练同一笔形先验。输入均为现有 14 维相邻笔形特征，输出笔间校正量。',
        f"- Ridge alpha={report['method']['alpha']:g}，由原训练集按字符分组的 3 折验证选定；两组保持同一特征、正则化参数和候选权重。未用历史测试结果调参数。",
        '- 监督来自标准字形相邻笔画中心关系，是弱标签。没有 iPad 实测坐标，不能报告毫米精度。推断只接收局部点列，不接收字名或模板。',
        '- 固定测试集仍为历史 130 次、85 个字、525 对关系；不加入训练。新增网页字与这 85 个测试字没有重合。',
        '- 新增数据来自 11 月 18 日，测试来自 10 月 19 日至 11 月 7 日的 7 天；这是跨日期回溯测试，不是训练后新采集的前瞻测试。', '',
        '## 固定历史测试集结果', '',
        '| 指标 | 原数据：笔形先验 | 加网页数据：同一笔形先验 |', '|---|---:|---:|',
        f"| 相邻中心位移误差 ↓ | {a['mean_relation_error']:.3f} | {b['mean_relation_error']:.3f} |",
        f"| 整字中心布局误差 ↓ | {a['mean_layout_rmse']:.3f} | {b['mean_layout_rmse']:.3f} |",
        f"| 明确上下左右准确率 ↑ | {a['clear_direction_accuracy']:.1%} | {b['clear_direction_accuracy']:.1%} |",
        f"| 有歧义候选排第一正确数 ↑ | {a['ambiguous_combined_correct']}/{a['ambiguous_samples']} | {b['ambiguous_combined_correct']}/{b['ambiguous_samples']} |", '',
        f"布局误差下降 {(1-b['mean_layout_rmse']/a['mean_layout_rmse']):.1%}。误差为按笔画 RMS 弦长归一化的相对值。方向提升的按字符配对 bootstrap 95% 区间为 {lo*100:.2f} 至 {hi*100:.2f} 个百分点，包含零。",
        f"候选排序修正 {len(report['comparison']['helped_ids'])} 次，破坏 {len(report['comparison']['hurt_ids'])} 次，净收益为零；90 个只有单候选的样本不用于说明排序收益。", '',
        '## 训练未见字符子集', '',
        '| 指标 | 加入前 | 加入后 |', '|---|---:|---:|',
    ]
    u = report['subsets']['unseen_training_characters']
    ua, ub = u['old_shape'], u['old_plus_web_shape']
    lines.extend([
        f"| 书写次数 / 不同字 | {ua['n_characters']} / {ua['unique_characters']} | {ub['n_characters']} / {ub['unique_characters']} |",
        f"| 布局误差 ↓ | {ua['mean_layout_rmse']:.3f} | {ub['mean_layout_rmse']:.3f} |",
        f"| 明确方向准确率 ↑ | {ua['clear_direction_accuracy']:.1%} | {ub['clear_direction_accuracy']:.1%} |",
        f"| 有歧义候选正确数 ↑ | {ua['ambiguous_combined_correct']}/{ua['ambiguous_samples']} | {ub['ambiguous_combined_correct']}/{ub['ambiguous_samples']} |", '',
        f"原先冻结的 IMU + 笔形模型作为另一个参考：明确方向 {frozen['clear_direction_accuracy']:.1%}，有歧义候选 {frozen['ambiguous_combined_correct']}/{frozen['ambiguous_samples']}。新增网页模型没有超过它的方向准确率；两者模型不同，不能用它们的差值归因于新增数据。", '',
        '## 产物', '',
        '- alignment-audit.json：全部 354 次网页提交的逐条匹配状态、时间差、原始日志行号及排除原因。',
        '- training-samples.json：新增 24 次接触轨迹与标准字形弱标签，显式标记 imu_available=false。',
        '- old_shape.json / old_plus_web_shape.json：可复现的实验模型，包含训练样本 ID。',
        '- report.json：来源 SHA-256、训练参数、两组模型和原冻结模型的逐字评估、置信区间。', '',
        '## 复现', '', '```powershell',
        f'.runtime/venv/Scripts/python.exe tools/train_web_practice_layout.py --web "{audit["web"]}"',
        '.runtime/venv/Scripts/python.exe -m pytest tests/test_web_practice_layout.py tests/test_stroke_layout_correction.py tests/test_historical_layout_alignment.py tests/test_stroke_relations_analysis.py -q',
        '```', '',
        '不能把未匹配的 304 次当成已丢失所有记录：网页结果仍在；当前缺的是可供这次训练使用的对应完整轨迹。后续若找到其他主程序日志，可重新对齐，无需重采已经可恢复的样本。',
    ])
    (output / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--web', type=Path, required=True)
    parser.add_argument('--native', type=Path, default=ROOT / 'logs/stroke-ink.jsonl')
    parser.add_argument('--output', type=Path, default=ROOT / 'data/diagnostics/web-practice-layout')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    frozen_path = ROOT / 'data/diagnostics/stroke-layout-correction/experimental-model.json'
    frozen_hash = digest(frozen_path)
    web = json.loads(args.web.read_text(encoding='utf-8'))
    if web.get('schema') != 'ring-writing-practice':
        raise ValueError('Not a web practice export')
    native = [dict(json.loads(line), _source=str(args.native), _line=i)
              for i, line in enumerate(args.native.read_text(encoding='utf-8').splitlines(), 1) if line.strip()]
    glyph_path = ROOT / 'src/proximic_ring/assets/stroke-glyphs.json.gz'
    glyphs = json.loads(gzip.decompress(glyph_path.read_bytes()))['characters']
    codes = {ch: v['code'] for ch, v in glyphs.items() if v.get('code')}
    archive = ROOT / 'tmp/hanzi-writer-data-2.0.1.tgz'
    medians = load_medians(archive, set(codes))
    templates = {ch: template_strokes(v) for ch, v in medians.items() if len(v) == len(codes[ch])}
    added, audit = web_items(web, native, codes, templates)
    write_json(args.output / 'alignment-audit.json', dict(
        web=str(args.web), native=str(args.native), web_sha256=digest(args.web), native_sha256=digest(args.native),
        tested_targets=web['tested_count'], attempts=len(audit), matched=sum(r['matched'] for r in audit),
        statuses=dict(Counter(r['status'] for r in audit)), rows=audit))
    if not added:
        raise ValueError('No trustworthy trajectory pairs; saved audit, did not train')
    serial = []
    for it in added:
        serial.append({k: ([v.tolist() for v in value] if k in ('strokes', 'normalized', 'template')
                          else value.tolist() if isinstance(value, np.ndarray) else value)
                       for k, value in it.items()})
    write_json(args.output / 'training-samples.json', dict(
        schema='web-practice-layout-weak-labels-v1', imu_available=False,
        label_source='Correct web target + exact canonical full/prefix code; standard glyph weak labels, not measured position.',
        samples=serial))
    old, _, _, sources = load_items(ROOT / 'data/recordings/stroke-layout', archive)
    existing_path = ROOT / 'data/diagnostics/historical-layout-correction/report.json'
    existing = json.loads(existing_path.read_text(encoding='utf-8'))
    assert existing['model_sha256'] == frozen_hash, 'Frozen model no longer matches reference results'
    print('Aligned web samples:', len(added), 'pairs:', sum(len(it['target']) for it in added), flush=True)
    test = load_historical(codes, templates, existing)
    assert not {it['id'] for it in old + added} & {it['id'] for it in test}
    web_dates = {it['date'].replace('-', '') for it in added}
    assert not web_dates & {it['date'] for it in test}
    alpha, scores = choose_alpha(old)
    models = {}
    rows = []
    for name, training in [('old_shape', old), ('old_plus_web_shape', old + added)]:
        fitted = train_shape(training, alpha)
        artifact = export_model(fitted, training, alpha)
        models[name] = artifact
        write_json(args.output / (name + '.json'), artifact)
        for it in training:
            np.testing.assert_allclose(fitted.predict(shape_features(it)), predict_exported(artifact, it), atol=1e-10)
        rows.extend(evaluate(artifact, test, templates, name))
    # Unmodified frozen IMU model is a contextual reference, not the matched control.
    rows.extend({**r, 'mode': 'existing_frozen_imu'} for r in existing['rows'] if r['mode'] == 'frozen_model')
    trained_chars = {it['character'] for it in old + added}
    subsets = {}
    for name, selected in [('all', rows), ('unseen_training_characters',
                                          [r for r in rows if r['character'] not in trained_chars])]:
        subsets[name] = {mode: summarize([r for r in selected if r['mode'] == mode])
                         for mode in ('old_shape', 'old_plus_web_shape', 'existing_frozen_imu')}
    before = [r for r in rows if r['mode'] == 'old_shape']
    after = [r for r in rows if r['mode'] == 'old_plus_web_shape']
    report = dict(
        method=dict(features='Existing 14-dimensional adjacent local-stroke geometry, no IMU or character input',
                    target='Same template adjacent-center target minus observed local offsets as original correction',
                    alpha=alpha, alpha_old_training_cv=scores,
                    tuning='Alpha selected on original 100 training samples only, grouped by character; fixed for both models',
                    split='Add web date 2026-11-18; test fixed historical samples from seven earlier dates. Retrospective test.',
                    limitations='Only canonical prefixes/full characters with complete logged contact paths. Weak template labels; selected small subset; no pen-up raw IMU.'),
        sources=sources + [dict(path=str(p), sha256=digest(p)) for p in (args.web, args.native, existing_path, glyph_path, archive)],
        frozen_imu_model_sha256=frozen_hash,
        training=dict(old_samples=len(old), added_samples=len(added), added_characters=len({it['character'] for it in added}),
                      added_pairs=sum(len(it['target']) for it in added),
                      full_samples=sum(it['full_character'] for it in added),
                      prefix_samples=sum(not it['full_character'] for it in added),
                      added_characters_list=sorted({it['character'] for it in added})),
        audit_statuses=dict(Counter(r['status'] for r in audit)), subsets=subsets,
        comparison=paired_delta(before, after), rows=rows)
    assert digest(frozen_path) == frozen_hash
    write_json(args.output / 'report.json', report)
    write_summary(report, json.loads((args.output / 'alignment-audit.json').read_text(encoding='utf-8')), args.output)
    print(json.dumps({k: report[k] for k in ('training', 'audit_statuses', 'subsets', 'comparison')}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

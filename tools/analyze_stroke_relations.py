"""Exploratory four-way relations from historical layout captures (weak labels).

No production recognizer changes. Features never contain prompted character,
template coordinates, or stroke index. Splits hold out sessions or characters.
"""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score
from sklearn.model_selection import LeaveOneGroupOut, GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from analyze_stroke_layout import load_tokens, load_medians, template_strokes, stroke_cost

ROOT = Path(__file__).resolve().parents[1]
LABELS = ['up', 'down', 'left', 'right']


def direction(vector, scale):
    x, y = vector
    a, b = abs(x), abs(y)
    label = ('right' if x >= 0 else 'left') if a >= b else ('down' if y >= 0 else 'up')
    clear = max(a, b) >= .05 * scale and max(a, b) >= 1.5 * min(a, b)
    return LABELS.index(label), bool(clear)


def center(points):
    return (points.min(axis=0)+points.max(axis=0))/2


def signatures(strokes, target):
    all_points = np.vstack(strokes)
    scale = float(np.ptp(all_points, axis=0).max())
    vectors = [center(b)-center(a) if target == 'relation' else b[0]-a[-1]
               for a, b in zip(strokes, strokes[1:])]
    return [direction(v, scale) for v in vectors]


def imu_features(values):
    # No physical-unit assumption: original firmware tokens, nominal 5 ms steps.
    q = np.quantile(values, [.1, .5, .9], axis=0)
    chunks = np.array_split(values, 4)
    return np.r_[len(values)*.005, values.mean(axis=0), values.std(axis=0),
                 q.ravel(), values.sum(axis=0)*.005,
                 np.concatenate([chunk.mean(axis=0) for chunk in chunks])]


def geometry_features(a, b):
    size = max(np.ptp(np.vstack([a-a[0], b-b[0]]), axis=0).max(), 1e-6)
    values = []
    for points in (a, b):
        p = (points-points[0])/size
        values.extend(np.r_[p[-1], np.ptp(p, axis=0), center(p),
                           np.linalg.norm(np.diff(p, axis=0), axis=1).sum()])
    return values


def load_data(folder, archive):
    sessions, duplicates, seen = [], [], {}
    for path in sorted(folder.glob('*.json')):
        data = json.loads(path.read_text(encoding='utf-8'))
        if data.get('schema') != 'ring-stroke-layout-collection':
            continue
        digest = hashlib.sha256(json.dumps(data['samples'], sort_keys=True).encode()).hexdigest()
        sid = data['sessionId']
        if sid in seen:
            if digest != seen[sid]:
                raise ValueError('Conflicting session duplicates: '+sid)
            duplicates.append(path.name)
            continue
        if not path.with_suffix('.tokens.jsonl').exists():
            continue
        seen[sid] = digest
        sessions.append((path, data))
    characters = set(s['task']['character'] for _, d in sessions for s in d['samples'])
    medians = load_medians(archive, characters)
    templates = {ch:template_strokes(v) for ch,v in medians.items()}
    rows, samples, skipped = [], [], Counter()
    inventory = []
    for path, data in sessions:
        tokens = load_tokens(path.with_suffix('.tokens.jsonl'))
        inventory.append(dict(file=str(path.relative_to(ROOT)), session=data['sessionId'],
            samples=len(data['samples']), createdAt=data['createdAt'], notes=data['setupNotes'],
            unique_token_frames=len(tokens), sample_sha256=seen[data['sessionId']]))
        for sample in data['samples']:
            task = sample['task']; ch = task['character']; contacts = sample['contacts']
            template = templates.get(ch)
            if template is None or len(contacts) != len(template):
                skipped['stroke_count_or_template'] += 1
                continue
            points = [np.array([[p['x'],p['y']] for p in c['points']],float) for c in contacts]
            sample_id = f"{data['sessionId']}:{sample['taskIndex']}"
            signatures_by_target = {target:signatures(template,target) for target in ('relation','gap')}
            samples.append(dict(id=sample_id, character=ch, group=task['group'], session=data['sessionId'],
                                points=points))
            for k,(a,b) in enumerate(zip(contacts,contacts[1:])):
                # Strict interior excludes contact boundary frames.
                keys = [(sample['tokenEpoch'],t) for t in range(a['endStep']+1,b['startStep'])]
                if len(keys)<4:
                    skipped['short_or_overlapping_gap']+=1;continue
                if any(key not in tokens for key in keys):
                    skipped['missing_gap_tokens']+=1;continue
                values=np.array([tokens[key] for key in keys],float)
                if values.shape[1]!=6 or not np.isfinite(values).all():
                    skipped['invalid_tokens']+=1;continue
                rows.append(dict(sample_id=sample_id,session=data['sessionId'],character=ch,
                    group=task['group'],gap_index=k,frames=len(values),
                    imu=imu_features(values).tolist(),geometry=geometry_features(points[k],points[k+1]),
                    **{target:signatures_by_target[target][k][0] for target in signatures_by_target},
                    **{target+'_clear':signatures_by_target[target][k][1] for target in signatures_by_target}))
    return rows,samples,templates,dict(sessions=inventory,duplicates=duplicates,skipped=dict(skipped))


def metrics(y,p):
    cm=confusion_matrix(y,p,labels=range(4))
    return dict(n=len(y), accuracy=float(accuracy_score(y,p)),
        macro_f1=float(f1_score(y,p,labels=range(4),average='macro',zero_division=0)),
        per_class_recall={name:float(cm[i,i]/cm[i].sum()) if cm[i].sum() else None for i,name in enumerate(LABELS)},
        confusion_true_rows_predicted_columns=cm.tolist())


def evaluate(rows,target,clear,split,features):
    selected=[r for r in rows if not clear or r[target+'_clear']]
    y=np.array([r[target] for r in selected])
    x=np.array([r['imu'] if features=='imu' else r['geometry'] if features=='geometry'
                else r['imu']+r['geometry'] for r in selected])
    groups=np.array([r['session' if split=='session' else 'character'] for r in selected])
    splitter=LeaveOneGroupOut() if split=='session' else GroupKFold(n_splits=5)
    predicted=np.zeros(len(y),int); probabilities=np.zeros((len(y),4));majority=np.zeros(len(y),int)
    folds=[]
    for train,test in splitter.split(x,y,groups):
        assert not set(groups[train]) & set(groups[test])
        model=make_pipeline(StandardScaler(), LogisticRegression(C=1.,class_weight='balanced',max_iter=2000))
        model.fit(x[train],y[train]);predicted[test]=model.predict(x[test])
        probabilities[np.ix_(test,model.classes_)]=model.predict_proba(x[test])
        majority[test]=Counter(y[train]).most_common(1)[0][0]
        folds.append(dict(test_groups=sorted(set(groups[test])),**metrics(y[test],predicted[test])))
    return dict(**metrics(y,predicted),majority_baseline=metrics(y,majority),folds=folds,
                class_counts=dict(Counter(LABELS[v] for v in y))),[
        dict(sample_id=r['sample_id'],gap_index=r['gap_index'],truth=int(t),predicted=int(p),
             probability=q.tolist()) for r,t,p,q in zip(selected,y,predicted,probabilities)]


def candidate_check(samples,templates,rows,predictions,target):
    """Fixed-weight rerank of prompted same-code sets, not production candidates."""
    lookup={(p['sample_id'],p['gap_index']):p for p in predictions}
    details=[]
    for sample in samples:
        ch=sample['character']; group=sample['group'];points=sample['points']
        observations=[lookup.get((sample['id'],k)) for k in range(len(points)-1)]
        if any(o is None for o in observations):
            continue
        costs={};signs={}
        for candidate in group:
            template=templates[candidate]
            if len(template)!=len(points):continue
            geom=stroke_cost([p[-1]-p[0] for p in points],[p[-1]-p[0] for p in template])
            signature=signatures(template,target)
            # Unclear candidate geometry contributes no evidence, not a confident class.
            terms=[np.log(max(o['probability'][label],1e-6)/.25) if clear else 0.
                   for o,(label,clear) in zip(observations,signature)]
            costs[candidate]=dict(shape=geom,shape_plus_relation=geom-.25*float(np.mean(terms)))
            signs[candidate]=[label if clear else None for label,clear in signature]
        predicted={m:min(costs,key=lambda c:costs[c][m]) for m in ('shape','shape_plus_relation')}
        details.append(dict(sample_id=sample['id'],character=ch,group=group,predicted=predicted,costs=costs,
            four_way_signatures=signs))
    return dict(n=len(details),weight=.25,
        accuracy={m:sum(d['predicted'][m]==d['character'] for d in details)/len(details)
                  for m in ('shape','shape_plus_relation')} if details else {},
        helped=sum(d['predicted']['shape']!=d['character']==d['predicted']['shape_plus_relation'] for d in details),
        hurt=sum(d['predicted']['shape']==d['character']!=d['predicted']['shape_plus_relation'] for d in details),
        details=details)


def write_summary(report, output):
    lines=['# 旧空间数据：相邻笔画四方向可行性分析', '',
        '分析日期：2026-11-24。结论：值得继续做定向采集，但当前旧数据不能证明加入笔间 IMU 四分类会改善候选排序。没有修改生产识别器，也没有发布模型。', '',
        '## 数据核对', '',
        '- 2026-10-30 同一参与者的两次采集，每次 50 个字，25 个不同字，每字每次会话 2 次；合计 100 个字、236 对相邻笔画。两次会话开始时间相差约 10 分钟，不是跨天或跨人测试。',
        '- 两份 P01 导出文件与原会话 samples 哈希一致，已排除重复计数。236 个笔间窗口均有完整 token；这不等于接触检测边界绝对准确。',
        '- 原每笔坐标从零开始，没有实测整字位置；四方向由 hanzi-writer 标准字形推导，是弱标签，不能当作本人真实空间运动的真值。',
        '- 数据是旧固件的六轴 token，不宣称是物理单位 raw IMU。第一会话佩戴备注仍是占位文本，第二会话记录右食指根部、灯朝上、按键朝右、桌面书写。', '',
        '## 目标与方法', '',
        '主要目标 relation：下一笔包围盒中心相对上一笔包围盒中心的方向。X 向右，Y 向下。取位移绝对值较大的轴，输出上下左右。辅助目标 gap：上一笔终点到下一笔起点的移动方向。两者不能混用。', '',
        '明确关系子集要求：主轴位移至少为另一轴的 1.5 倍，且至少占标准字形最大宽高的 5%。否则仍在 all 试验强制四分类，在 clear 试验排除。相交、接近重合与斜向关系不应在实际产品中强行当作可靠的四分类。', '',
        '固定模型：训练折内 StandardScaler + class-balanced LogisticRegression，C=1，无参数搜索。IMU 特征为笔间六轴均值、标准差、分位数、积分和四段均值；形状特征为两笔局部的起终向量、宽高、中心和长度，不含整字绝对位置。没有把提示字、模板坐标、笔画编号作为输入特征。', '',
        '会话留出：A 训练 B 测试，再反向；同一会话不混入训练和测试。字符留出：按字符分组的 5 折，同一个字的所有采集始终在同一折，但训练和测试仍共享佩戴会话，所以不等于跨佩戴泛化。', '',
        '## 笔画位置关系结果', '',
        '| 测试方式 | 数据 | 输入 | 样本数 | 准确率 | 四类宏 F1 |',
        '|---|---|---|---:|---:|---:|']
    for split,title in [('session','会话留出'),('character','字符留出')]:
        for subset,stitle in [('all','全部（含斜向/接近）'),('clear','明确方向')]:
            for feature,ftitle in [('geometry','仅笔形'),('imu','仅笔间 token'),('combined','笔形 + token')]:
                d=report['results'][f'relation/{subset}/{split}/{feature}']
                lines.append(f"| {title} | {stitle} | {ftitle} | {d['n']} | {d['accuracy']:.1%} | {d['macro_f1']:.3f} |")
    lines += ['', '全部关系类别：上 16、下 92、左 56、右 72；始终猜下的基线为 39.0%，不能把 25% 当作这里唯一的基线。明确方向只有上 8、下 92、左 20、右 64，显著不均衡。仅笔形在明确子集达到 90.8%，反映字形/笔形规律可预测这些模板标签，不能解释为已从 IMU 测到了位置。', '',
        '仅 token 的会话留出准确率 50.0%，两个测试方向分别 41.5% 和 58.5%。笔形 + token 为 70.3%，低于仅笔形的 78.8%。这只是一个固定简单模型的结果，不是所有 IMU 模型的上限。', '',
        '辅助的抬手移动方向在旧数据中没有“下”类；明确子集更只剩上、左。因此它不能验证完整的移动方向四分类。report.json 保留了全部辅助结果；缺失类按零计入四类宏 F1，不能把它当成均衡四分类成绩。', '',
        '## 四分类本身能区分什么', '',
        '即使四方向预测完全正确，以下标准模板仍拥有相同的相邻笔画中心方向序列：未/末，人/八/入，儿/几，天/夫，大/丈，刀/力，己/已。方向序列丢掉了距离、长短、接触/相交和出头程度。甲/申等则确有不同，说明关系信息的价值取决于候选组。', '',
        '## 候选重排试验', '',
        '仅在原采集提示的 11 组同码候选内离线排序，不是完整输入法准确率。基线使用每笔起终向量的 RMS 归一化距离。新增关系项固定权重 0.25，取预测概率相对均匀概率的平均对数证据；模板中不明确的关系不加分减分。概率未经独立校准，未搜索权重。', '',
        '| 关系预测来源 | 仅笔形 Top-1 | 加关系 Top-1 | 修正 | 破坏 |',
        '|---|---:|---:|---:|---:|']
    for split,title in [('session','会话留出'),('character','字符留出')]:
        d=report['ranking'][split]
        lines.append(f"| {title} | {d['accuracy']['shape']:.1%} | {d['accuracy']['shape_plus_relation']:.1%} | {d['helped']} | {d['hurt']} |")
    lines += ['', '生产代码 stroke_vectors.py 已用每笔向量辅助候选评分，目前不使用离屏位移。本次没有接入生产：固定融合在这批数据上没有带来收益。历史 report-*.json 的较高正负号成绩使用同会话其他样本拟合空间修正，并按阈值筛选；既非这里的四分类，也非跨会话评估，不能直接挪作新方案的准确率。', '',
        '## 建议下一步', '',
        '保留用户看到的上/下/左/右输出，内部允许低置信度不参与排序；第一阶段只作为软证据，不硬删候选。用 iPad 标注每笔实际包围盒/轨迹，直接得到相邻笔画位置关系，未必需要恢复空中路径。', '',
        '优先做同一对笔画、同样大小/笔形、仅改变相对位置的配对任务，四方向均衡，另采斜向、重叠和相交作为不确定对照。这样笔形本身无法替模型猜答案。至少分两个重新佩戴的会话，保留独立测试会话；先每方向 20–30 次做试采，再按错误分布补数据。', '',
        '随后再加入自然汉字，考察同码候选的实际收益。若很多歧义来自相交/出头而非方向，第二阶段再加少量关系属性，无需回到连续三维轨迹恢复。', '',
        '## 复现', '', '```powershell',
        '.runtime/venv/Scripts/python.exe tools/analyze_stroke_relations.py',
        '```', '', '输出 report.json（全部指标、混淆矩阵、分折结果、候选逐例分数）、pairs.json（每对笔画的特征与弱标签）、predictions-session.json / predictions-character.json（折外预测）。原始采集文件未改动。']
    (output/'summary.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folder',type=Path,default=ROOT/'data/recordings/stroke-layout')
    parser.add_argument('--glyphs',type=Path,default=ROOT/'tmp/hanzi-writer-data-2.0.1.tgz')
    parser.add_argument('--output',type=Path,default=ROOT/'data/diagnostics/stroke-relations')
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    rows,samples,templates,audit=load_data(args.folder,args.glyphs)
    report=dict(audit=audit,labels=LABELS,method=dict(
        target='relation: next minus previous stroke bounding-box center; gap: next start minus previous end',
        label_source='hanzi-writer template WEAK labels, NOT observed world coordinates',
        clear_rule='dominant axis >= 1.5 * other axis and >= 5% of template character extent',
        classifier='train-fold standardized logistic regression C=1, balanced classes; no tuning',
        split='leave-one-session-out or 5-fold character-group-held-out',
        note='token units, not raw physical IMU; no random gap split; no prompted identity in features'),
        total_pairs=len(rows),total_characters=len(samples),results={},ranking={})
    for target in ('relation','gap'):
        for clear in (False,True):
            for split in ('session','character'):
                for features in ('geometry','imu','combined'):
                    key=f'{target}/{"clear" if clear else "all"}/{split}/{features}'
                    result,pred=evaluate(rows,target,clear,split,features)
                    report['results'][key]=result
                    if target=='relation' and not clear and features=='combined':
                        report['ranking'][split]=candidate_check(samples,templates,rows,pred,target)
                        (args.output/f'predictions-{split}.json').write_text(json.dumps(pred,indent=2),encoding='utf-8')
    report['template_signatures']={ch:{target:[dict(direction=LABELS[label],clear=clear)
        for label,clear in signatures(strokes,target)] for target in ('relation','gap')}
        for ch,strokes in templates.items()}
    (args.output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    (args.output/'pairs.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
    write_summary(report,args.output)
    print(json.dumps({k:v for k,v in report.items() if k not in ('results','ranking','template_signatures')},ensure_ascii=False,indent=2))
    for key,v in report['results'].items():
        print(key, 'n',v['n'],'accuracy',round(v['accuracy'],3),'macro_f1',round(v['macro_f1'],3),'counts',v['class_counts'])
    for key,v in report['ranking'].items():print('ranking',key,{k:x for k,x in v.items() if k!='details'})


if __name__=='__main__':main()

"""Template-supervised pen-up displacement correction, evaluated out of session.

Only training labels enter the regressor. Test-time calibration uses observed
contact motion, never character/template identity. Whole-character offline use.
"""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

import numpy as np
from sklearn.linear_model import Ridge
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from analyze_stroke_layout import (load_tokens, load_medians, template_strokes,
    gyro_window, contact_segments, fit_map, reconstruct, unit, chain, stroke_cost)
from analyze_stroke_relations import center, direction, geometry_features

ROOT=Path(__file__).resolve().parents[1]
MODELS=('shape_prior','global_affine','adaptive_affine','adaptive_shape','phase_shape')
ALPHAS=(1.,10.,100.)


def load_items(folder,archive):
    sessions=[]; seen=set()
    for p in sorted(folder.glob('*.json')):
        d=json.loads(p.read_text(encoding='utf-8'))
        if d.get('schema')!='ring-stroke-layout-collection' or d['sessionId'] in seen or not p.with_suffix('.tokens.jsonl').exists():continue
        seen.add(d['sessionId']);sessions.append((p,d))
    medians=load_medians(archive,{s['task']['character'] for _,d in sessions for s in d['samples']})
    templates={ch:template_strokes(m) for ch,m in medians.items()}
    items=[];skipped=Counter()
    for p,d in sessions:
        tokens=load_tokens(p.with_suffix('.tokens.jsonl'))
        for s in d['samples']:
            ch=s['task']['character'];t=templates[ch]
            if len(s['contacts'])!=len(t):skipped['count']+=1;continue
            gyro,missing=gyro_window(tokens,s)
            if gyro is None:skipped['missing']+=1;continue
            strokes=[np.array([[v['x'],v['y']] for v in c['points']],float) for c in s['contacts']]
            scale=unit([v[-1]-v[0] for v in strokes]); ts=unit([v[-1]-v[0] for v in t])
            if min(scale,ts)<1e-6:skipped['scale']+=1;continue
            normalized=[v/scale for v in strokes];tn=[v/ts for v in t]
            gaps=np.array([b[0]-a[-1] for a,b in zip(tn,tn[1:])])
            centers=np.diff(np.array([center(v) for v in tn]),axis=0)
            items.append(dict(id=f"{d['sessionId']}:{s['taskIndex']}",session=d['sessionId'],
                character=ch,group=s['task']['group'],sample=s,gyro=gyro,
                pairs=contact_segments(s,gyro),strokes=strokes,normalized=normalized,
                scale=scale,target=gaps,center_target=centers,template=tn))
    return items,templates,dict(skipped),[dict(path=str(p.relative_to(ROOT)),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
        token_sha256=hashlib.sha256(p.with_suffix('.tokens.jsonl').read_bytes()).hexdigest()) for p,_ in sessions]


def global_map(items):
    result=fit_map([p for it in items for p in it['pairs']])
    if result is None:raise ValueError('Too few contact calibration segments')
    return result


def adapt_map(pairs,prior):
    """Regularized contact-only calibration; no targets, no templates."""
    g=np.array([p[0] for p in pairs]);d=np.array([p[1] for p in pairs])
    if len(g)<3:return prior.copy()
    gram=g.T@g
    penalty=max(float(np.trace(gram)/3)*.1,1e-9)
    return (prior.T+np.linalg.solve(gram+penalty*np.eye(3),g.T@(d-g@prior.T))).T


def features(item,mapping,mode):
    strokes=item['normalized'];s=item['sample'];gyro=item['gyro'];scale=item['scale']
    m=adapt_map(item['pairs'],mapping) if mode.startswith(('adaptive','phase')) else mapping
    _,gaps=reconstruct(s,gyro,m);gaps=np.array(gaps)/scale
    values=[]
    for k,(a,b) in enumerate(zip(s['contacts'],s['contacts'][1:])):
        # Match reconstruct(): integrations after prior end through next start.
        start=a['endStep']-s['windowStartStep'];end=b['startStep']-s['windowStartStep']+1
        segment=gyro[start:end]
        if len(segment)<4:raise ValueError('Gap too short for phase features')
        geom=geometry_features(strokes[k],strokes[k+1])
        duration=len(segment)*.005
        phase=np.concatenate([part.sum(axis=0)@m.T/scale for part in np.array_split(segment,4)])
        if mode=='shape_prior':v=geom
        elif mode in ('global_affine','adaptive_affine'):v=np.r_[gaps[k],duration]
        elif mode=='adaptive_shape':v=np.r_[gaps[k],duration,geom]
        elif mode=='phase_shape':v=np.r_[phase,duration,geom]
        else:raise ValueError(mode)
        values.append(v)
    return np.array(values)


def train(items,mode,alpha):
    mapping=global_map(items)
    x=np.vstack([features(it,mapping,mode) for it in items]);y=np.vstack([relation_gap_target(it) for it in items])
    reg=make_pipeline(StandardScaler(),Ridge(alpha=alpha)).fit(x,y)
    return mapping,reg


def relation_gap_target(item):
    # center(next)-center(previous) = gap + local offset of observed strokes.
    local=np.array([a[-1]-center(a)+center(b)-b[0]
                    for a,b in zip(item['normalized'],item['normalized'][1:])])
    return item['center_target']-local


def predict(model,item,mode):
    mapping,reg=model
    return reg.predict(features(item,mapping,mode))


def choose_alpha(items,mode):
    groups=np.array([it['character'] for it in items]);errors={a:[] for a in ALPHAS}
    for tr,va in GroupKFold(n_splits=3).split(items,groups=groups):
        train_items=[items[i] for i in tr];val_items=[items[i] for i in va]
        assert not {i['character'] for i in train_items}&{i['character'] for i in val_items}
        for alpha in ALPHAS:
            model=train(train_items,mode,alpha)
            errors[alpha].extend(float(np.mean((predict(model,it,mode)-relation_gap_target(it))**2)) for it in val_items)
    scores={a:float(np.mean(v)) for a,v in errors.items()}
    return min(scores,key=scores.get),scores


def geometry_metrics(item,gaps):
    placed=chain(item['normalized'],gaps)
    observed_centers=np.array([center(v) for v in placed]);target_centers=np.array([center(v) for v in item['template']])
    # Translation only: no target-dependent rotation, scale fit, or deformation.
    centered_error=(observed_centers-observed_centers.mean(axis=0))-(target_centers-target_centers.mean(axis=0))
    relations=np.diff(observed_centers,axis=0)
    target_rel=item['center_target'];extent=float(np.ptp(np.vstack(item['template']),axis=0).max())
    labels=[direction(v,extent) for v in target_rel]
    predictions=[direction(v,extent)[0] for v in relations]
    clear=[int(p==label) for p,(label,c) in zip(predictions,labels) if c]
    return dict(gap_errors=np.linalg.norm(gaps-item['target'],axis=1).tolist(),
        relation_errors=np.linalg.norm(relations-target_rel,axis=1).tolist(),
        layout_rmse=float(np.sqrt(np.mean(np.sum(centered_error**2,axis=1)))),
        directions=[int(p==label) for p,(label,_) in zip(predictions,labels)],clear_directions=clear)


def candidate_cost(item,gaps,templates):
    observed=[center(v) for v in chain(item['normalized'],gaps)]
    rel=np.diff(observed,axis=0);cost={}
    for ch in item['group']:
        t=templates[ch];scale=unit([v[-1]-v[0] for v in t]);tn=[v/scale for v in t]
        shape=stroke_cost([v[-1]-v[0] for v in item['strokes']],[v[-1]-v[0] for v in t])
        layout=float(np.mean(np.sum((rel-np.diff([center(v) for v in tn],axis=0))**2,axis=1)))
        cost[ch]=dict(shape=shape,layout=layout,combined=shape+.25*layout)
    return {key:min(cost,key=lambda ch:cost[ch][key]) for key in ('shape','layout','combined')},cost


def aggregate(rows):
    gaps=[v for row in rows for v in row['metrics']['gap_errors']]
    relations=[v for row in rows for v in row['metrics']['relation_errors']]
    return dict(n_characters=len(rows),n_gaps=len(gaps),mean_gap_error=float(np.mean(gaps)),
        median_gap_error=float(np.median(gaps)),p90_gap_error=float(np.quantile(gaps,.9)),
        mean_relation_error=float(np.mean(relations)),mean_layout_rmse=float(np.mean([r['metrics']['layout_rmse'] for r in rows])),
        direction_accuracy=float(np.mean([v for r in rows for v in r['metrics']['directions']])),
        clear_direction_accuracy=float(np.mean([v for r in rows for v in r['metrics']['clear_directions']])),
        top1={key:float(np.mean([r['predicted'][key]==r['character'] for r in rows])) for key in ('shape','layout','combined')})


def evaluate(items,templates,split):
    groups=np.array([it['session'] if split=='session' else it['group'] for it in items])
    splitter=GroupKFold(n_splits=len(set(groups)) if split=='session' else 5)
    rows=[];folds=[]
    for tr,te in splitter.split(items,groups=groups):
        train_items=[items[i] for i in tr];test_items=[items[i] for i in te]
        assert not set(groups[tr])&set(groups[te])
        models={};choices={};map_=global_map(train_items)
        for mode in MODELS:
            alpha,scores=choose_alpha(train_items,mode)
            models[mode]=train(train_items,mode,alpha)
            choices[mode]=dict(alpha=alpha,inner_mse=scores)
        # Candidate family chosen WITHOUT outer labels; shape-only is a fair option.
        selected=min(MODELS,key=lambda m:min(choices[m]['inner_mse'].values()))
        folds.append(dict(test_groups=sorted(set(groups[te])),choices=choices,selected=selected))
        for it in test_items:
            n=len(it['target'])
            pred={mode:predict(model,it,mode) for mode,model in models.items()}
            pred['selected']=pred[selected]
            pred['uncorrected']=np.array(reconstruct(it['sample'],it['gyro'],map_)[1])/it['scale']
            pred['adaptive_uncorrected']=np.array(reconstruct(it['sample'],it['gyro'],adapt_map(it['pairs'],map_))[1])/it['scale']
            pred['zero_gap']=np.zeros((n,2))
            pred['mean_gap']=np.tile(np.vstack([v['target'] for v in train_items]).mean(axis=0),(n,1))
            for mode,gaps in pred.items():
                predicted,costs=candidate_cost(it,gaps,templates)
                rows.append(dict(id=it['id'],session=it['session'],character=it['character'],group=it['group'],
                    mode=mode,selected_model=selected if mode=='selected' else mode,
                    gaps=gaps.tolist(),metrics=geometry_metrics(it,gaps),predicted=predicted,costs=costs))
    summary={mode:aggregate([r for r in rows if r['mode']==mode]) for mode in sorted({r['mode'] for r in rows})}
    return dict(summary=summary,folds=folds,rows=rows)


def export_model(items,output):
    choices={}
    for mode in MODELS:
        alpha,scores=choose_alpha(items,mode);choices[mode]=dict(alpha=alpha,mse=min(scores.values()))
    mode=min(choices,key=lambda k:choices[k]['mse'])
    mapping,reg=train(items,mode,choices[mode]['alpha']);scaler,ridge=reg.steps[0][1],reg.steps[1][1]
    artifact=dict(schema=1,mode=mode,choices=choices,train_ids=[it['id'] for it in items],
        contact_map=mapping.tolist(),feature_mean=scaler.mean_.tolist(),feature_scale=scaler.scale_.tolist(),
        coefficients=ridge.coef_.tolist(),intercept=ridge.intercept_.tolist(),
        limitations='Experimental all-data fit. Not independently validated. Old firmware token units only. Whole-character offline normalization and contact calibration.')
    (output/'experimental-model.json').write_text(json.dumps(artifact,indent=2),encoding='utf-8')
    return artifact


def apply_exported(artifact,observation):
    """Observation needs sample/gyro/pairs/strokes/normalized/scale only."""
    x=features(observation,np.array(artifact['contact_map']),artifact['mode'])
    z=(x-np.array(artifact['feature_mean']))/np.array(artifact['feature_scale'])
    return z@np.array(artifact['coefficients']).T+np.array(artifact['intercept'])


def bootstrap_character_delta(result,mode='selected',iterations=2000):
    rows=[r for r in result['rows'] if r['mode']==mode]
    chars=sorted({r['character'] for r in rows});rng=np.random.default_rng(20261124)
    delta=[]
    for _ in range(iterations):
        chosen=rng.choice(chars,len(chars),replace=True)
        subset=[r for ch in chosen for r in rows if r['character']==ch]
        delta.append(np.mean([int(r['predicted']['combined']==r['character'])-int(r['predicted']['shape']==r['character']) for r in subset]))
    return dict(method='2000 paired bootstrap resamples clustered by character; seed 20261124',
                top1_delta_percentile95=np.quantile(delta,[.025,.975]).tolist())


def write_plot_data(items,report,output):
    selected={r['id']:r for r in report['session']['rows'] if r['mode']=='selected'}
    raw={r['id']:r for r in report['session']['rows'] if r['mode']=='uncorrected'}
    # Deterministic quartiles of corrected error; not cherry-picked best cases.
    ordered=sorted(items,key=lambda it:selected[it['id']]['metrics']['layout_rmse'])
    examples=[ordered[round(q*(len(ordered)-1))] for q in (.10,.40,.70,.95)]
    data=[]
    for it in examples:
        def translated(strokes):
            offset=np.mean([center(v) for v in strokes],axis=0)
            return [(s-offset).tolist() for s in strokes]
        data.append(dict(id=it['id'],character=it['character'],model=selected[it['id']]['selected_model'],
            reference=translated(it['template']),
            raw=translated(chain(it['normalized'],np.array(raw[it['id']]['gaps']))),
            corrected=translated(chain(it['normalized'],np.array(selected[it['id']]['gaps']))),
            raw_error=raw[it['id']]['metrics']['layout_rmse'],
            corrected_error=selected[it['id']]['metrics']['layout_rmse']))
    (output/'plot-data.json').write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folder',type=Path,default=ROOT/'data/recordings/stroke-layout')
    parser.add_argument('--glyphs',type=Path,default=ROOT/'tmp/hanzi-writer-data-2.0.1.tgz')
    parser.add_argument('--output',type=Path,default=ROOT/'data/diagnostics/stroke-layout-correction')
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    items,templates,skipped,sources=load_items(args.folder,args.glyphs)
    report=dict(sources=sources,skipped=skipped,method=dict(target='template adjacent-center displacement minus observed within-stroke center offsets; RMS chord normalization',
        units='normalized stroke RMS units, NOT mm',test_inputs='only contact trajectories and gyro tokens, no character labels',
        bias='median quietest 10% gyro norms within whole character',
        tuning='nested 3-fold character CV, alpha in [1,10,100], select mode on training folds only',
        scoring='centers after translation alignment only; same-code candidate score shape + 0.25 * adjacent-center error',
        caveat='exploratory reuse of 2 previously inspected sessions; template consistency, not measured real position'))
    for split in ('session','group'):
        report[split]=evaluate(items,templates,split)
        report[split]['uncertainty']=bootstrap_character_delta(report[split])
        print(split,json.dumps(report[split]['summary'],ensure_ascii=False),flush=True)
    artifact=export_model(items,args.output);report['exported_model']=artifact['mode']
    (args.output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    write_plot_data(items,report,args.output)
    print('saved',args.output,flush=True)


if __name__=='__main__':main()

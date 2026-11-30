"""Frozen-model test on historical real single-character input diagnostics.

Conservatively use only initial uninterrupted legacy-token epochs; verify
contact trajectories against recorded SDK moves before assigning token steps.
"""
from __future__ import annotations
import argparse
from collections import Counter,defaultdict,deque
import gzip
import hashlib
import json
from pathlib import Path
import sys
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from ring_python_sdk.touchpad.core import parse_tokens
from analyze_stroke_layout import (load_medians,template_strokes,unit,gyro_window,contact_segments,reconstruct,chain)
from optimize_stroke_layout import apply_exported,geometry_metrics,candidate_cost,aggregate
from analyze_stroke_relations import center


def verified_contact(points,candidates,moves,now):
    points=np.asarray(points,float)
    for c in reversed(candidates):
        start,end=c['start_step'],c['end_step']
        if not c['accepted'] or end-start!=len(points) or not 0<=now-c['mono']<=2:continue
        if any(k not in moves for k in range(start,end)):continue
        reconstructed=np.vstack([np.zeros(2),np.cumsum([moves[k] for k in range(start+1,end)],axis=0)])
        if np.allclose(reconstructed,points,rtol=1e-8,atol=1e-7):
            return dict(startStep=start,endStep=end-1,
                points=[dict(x=float(p[0]),y=float(p[1]),step=start+i) for i,p in enumerate(points)])
    return None


def extract(path,codes,*,include_imu=False):
    tokens={};moves={};collectors=deque(maxlen=30);stack=[];cases=[];counts=Counter()
    step=0;lastseq=None;lastuptime=None;bad=False;stop_reason='eof';footer=None
    with path.open(encoding='utf-8') as stream:
        for line in stream:
            # Probability/velocity records can dominate logs and are not needed.
            if not any(f'"kind": "{k}"' in line for k in ('session','token_packet','processor_reset','sdk_batch','collector_result','application_event','session_end')):continue
            d=json.loads(line);kind=d['kind']
            if kind=='session':
                if d.get('synthetic'):return [],dict(excluded='synthetic')
            elif kind=='processor_reset':stop_reason='first_processor_reset';break
            elif kind=='session_end':footer=d
            elif kind=='token_packet':
                b=bytes.fromhex(d['hex'])
                if b[:2]!=b'\x21\x05':stop_reason='incompatible_packet_format';break
                try:seq,uptime,values=parse_tokens(b)
                except ValueError:stop_reason='invalid_token_packet';break
                if lastseq is not None:
                    delta=(seq-lastseq)&65535
                    if delta==0 or delta>=32768:counts['duplicate_packets']+=1;continue
                    if delta!=1 or (uptime<lastuptime and lastuptime-uptime<0x80000000):
                        stop_reason='packet_sequence_gap_or_reboot';break
                lastseq,lastuptime=seq,uptime
                for v in values:
                    step+=1;tokens[(0,step)]=v.tolist()
                counts['token_packets']+=1
            elif kind=='sdk_batch':
                for e in d['events']:
                    if e['kind']=='move':
                        if e['step']>step:
                            stop_reason='sdk_step_ahead_of_tokens';bad=True;break
                        moves[e['step']]=(e['dx'],e['dy'])
                if bad:break
            elif kind=='collector_result':collectors.append(d)
            elif kind=='application_event':
                k=d['event_kind'];e=d['event'];counts[k]+=1
                if k=='stroke':
                    contact=verified_contact(e['points'],collectors,moves,d['mono'])
                    code=e.get('code','');category=e.get('result',{}).get('category')
                    if contact is None or not code or code[-1:]!=category:
                        stack=[];counts['unaligned_stroke']+=1;continue
                    if len(code)==1:stack=[]
                    if code!=''.join(v['category'] for v in stack)+category:
                        stack=[];counts['composition_mismatch']+=1;continue
                    stack.append(dict(contact=contact,category=category))
                elif k=='commit':
                    ch=e.get('character','');code=e.get('code','')
                    if len(ch)!=1 or ch not in codes:counts['commit_without_template']+=1
                    elif len(stack)<2:counts['commit_too_few_aligned_strokes']+=1
                    elif code!=codes[ch] or code!=''.join(v['category'] for v in stack):counts['commit_partial_or_noncanonical']+=1
                    else:
                        cs=[v['contact'] for v in stack]
                        if any(b['startStep']-a['endStep']<4 for a,b in zip(cs,cs[1:])):counts['overlap_or_short_gap']+=1
                        elif any(b['startStep']-a['endStep']>1000 for a,b in zip(cs,cs[1:])):counts['gap_over_5s']+=1
                        else:cases.append(dict(id=f'{path.stem}:{counts["commit"]}',character=ch,code=code,
                            sample=dict(contacts=cs,tokenEpoch=0,windowStartStep=max(1,cs[0]['startStep']-40),
                                        windowEndStep=cs[-1]['endStep']+40)))
                    stack=[]
                elif k in ('delete_one','clear_strokes','manual_stroke','undo_stroke','delete_character','input_focus'):
                    stack=[]
    if footer and footer.get('dropped_records',0):return [],dict(excluded='diagnostic_log_dropped_records',counts=dict(counts))
    result=[]
    for case in cases:
        s=case['sample'];gyro,missing=gyro_window(tokens,s)
        if gyro is None:counts['missing_context_tokens']+=1;continue
        strokes=[np.array([[p['x'],p['y']] for p in c['points']],float) for c in s['contacts']]
        scale=unit([v[-1]-v[0] for v in strokes])
        if scale<1e-6:counts['degenerate']+=1;continue
        result.append(dict(**case,session=path.name,strokes=strokes,normalized=[v/scale for v in strokes],
            gyro=gyro,scale=scale,pairs=contact_segments(s,gyro)))
        if include_imu:
            # Opt-in only: preserve the exact six-channel legacy observations,
            # including acceleration, for sequence-model experiments.
            result[-1]['imu']=np.asarray([tokens[(s['tokenEpoch'],k)]
                for k in range(s['windowStartStep'],s['windowEndStep']+1)],dtype=float)
    return result,dict(counts=dict(counts),frames=step,stop_reason=stop_reason,eligible=len(result))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--records',type=Path,default=ROOT/'data/stroke-test')
    p.add_argument('--model',type=Path,default=ROOT/'data/diagnostics/stroke-layout-correction/experimental-model.json')
    p.add_argument('--output',type=Path,default=ROOT/'data/diagnostics/historical-layout-correction')
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    artifact=json.loads(args.model.read_text());frozen_hash=hashlib.sha256(args.model.read_bytes()).hexdigest()
    glyphs=json.loads(gzip.decompress((ROOT/'src/proximic_ring/assets/stroke-glyphs.json.gz').read_bytes()))['characters']
    codes={ch:v['code'] for ch,v in glyphs.items() if v.get('code')}
    medians=load_medians(ROOT/'tmp/hanzi-writer-data-2.0.1.tgz',set(codes))
    templates={ch:template_strokes(v) for ch,v in medians.items() if len(v)==len(codes[ch])}
    groups=defaultdict(list)
    for ch in sorted(templates):groups[codes[ch]].append(ch)
    inventory=[];rows=[];plot=[];chars=set();dates=set()
    train_chars=set('人八入儿几土士工刀力大丈天夫午牛田由甲申未末己已巳')
    for path in sorted(args.records.glob('*-contact-*.jsonl')):
        cases,audit=extract(path,codes)
        audit['file']=path.name;inventory.append(audit)
        if not cases:continue
        print(path.name,'eligible',len(cases),flush=True)
        for it in cases:
            ch=it['character']
            if ch not in templates or len(templates[ch])!=len(it['strokes']):continue
            # Freeze the inference BEFORE evaluating against any template.
            observation={k:it[k] for k in ('sample','gyro','pairs','strokes','normalized','scale')}
            corrected=apply_exported(artifact,observation)
            baseline=np.array(reconstruct(it['sample'],it['gyro'],np.array(artifact['contact_map']))[1])/it['scale']
            t=templates[ch];ts=unit([v[-1]-v[0] for v in t]);tn=[v/ts for v in t]
            it.update(template=tn,target=np.array([b[0]-a[-1] for a,b in zip(tn,tn[1:])]),
                center_target=np.diff([center(v) for v in tn],axis=0),group=groups[it['code']])
            chars.add(ch);dates.add(path.name[:8])
            for mode,gaps in [('uncorrected',baseline),('frozen_model',corrected)]:
                pred,cost=candidate_cost(it,gaps,templates)
                rows.append(dict(id=it['id'],session=it['session'],character=ch,mode=mode,
                    seen_training_character=ch in train_chars,candidate_count=len(it['group']),
                    metrics=geometry_metrics(it,gaps),predicted=pred,costs=cost,gaps=gaps.tolist()))
            plot.append(dict(id=it['id'],character=ch,model=artifact['mode'],reference=[v.tolist() for v in tn],
                raw=[v.tolist() for v in chain(it['normalized'],baseline)],
                corrected=[v.tolist() for v in chain(it['normalized'],corrected)]))
    report=dict(model_sha256=frozen_hash,model_mode=artifact['mode'],training_overlap_samples=0,
        label_source='User committed character; not independent prompted ground truth. Full canonical stroke count/code only.',
        alignment='Initial uninterrupted 0x2105 token epoch; exact recorded SDK movement reconstruction of contacts; 200 ms context per side.',
        candidates='All available hanzi-writer templates of the exact canonical code; fixed shape + 0.25 * center relation cost; no language prior.',
        inventory=inventory,characters=sorted(chars),dates=sorted(dates),rows=rows,
        summary={mode:aggregate([r for r in rows if r['mode']==mode]) for mode in ('uncorrected','frozen_model')} if rows else {})
    report['subsets']={name:{mode:aggregate([r for r in rows if r['mode']==mode and bool(r['seen_training_character'])==seen])
        for mode in ('uncorrected','frozen_model') if any(r['mode']==mode and bool(r['seen_training_character'])==seen for r in rows)}
        for name,seen in [('seen_characters',True),('unseen_characters',False)]}
    assert hashlib.sha256(args.model.read_bytes()).hexdigest()==frozen_hash
    (args.output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    (args.output/'all-plot-data.json').write_text(json.dumps(plot,ensure_ascii=False),encoding='utf-8')
    print(json.dumps(dict(summary=report['summary'],subsets=report['subsets'],characters=len(chars),dates=sorted(dates)),ensure_ascii=False,indent=2))


if __name__=='__main__':main()

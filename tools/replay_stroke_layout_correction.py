"""Apply an experimental correction to recorded trajectories without glyph labels."""
import argparse
import json
from pathlib import Path
import numpy as np
from analyze_stroke_layout import load_tokens,gyro_window,contact_segments,unit,chain
from optimize_stroke_layout import apply_exported


def replay(session,tokens,artifact):
    rows=[];skipped=[]
    for sample in session['samples']:
        sid=f"{session['sessionId']}:{sample['taskIndex']}"
        gyro,missing=gyro_window(tokens,sample)
        if gyro is None:
            skipped.append(dict(id=sid,reason='missing_tokens',frames=missing));continue
        strokes=[np.array([[p['x'],p['y']] for p in c['points']],float) for c in sample['contacts']]
        scale=unit([s[-1]-s[0] for s in strokes]) if strokes else 0
        if len(strokes)<2 or scale<=1e-6:
            skipped.append(dict(id=sid,reason='too_few_strokes_or_degenerate_scale'));continue
        observation=dict(sample=sample,gyro=gyro,pairs=contact_segments(sample,gyro),strokes=strokes,
                         normalized=[s/scale for s in strokes],scale=scale)
        gaps=apply_exported(artifact,observation)
        rows.append(dict(id=sid,gaps_normalized=gaps.tolist(),scale_sdk_units=scale,
            placed_strokes_normalized=[s.tolist() for s in chain(observation['normalized'],gaps)],
            overlaps_training=sid in artifact['train_ids']))
    return dict(schema=1,model=artifact['mode'],note='Inference uses no prompted character or glyph. Training overlaps are NOT held-out evaluation.',
                samples=rows,skipped=skipped)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('session',type=Path)
    p.add_argument('--model',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    session=json.loads(args.session.read_text(encoding='utf-8'))
    artifact=json.loads(args.model.read_text(encoding='utf-8'))
    result=replay(session,load_tokens(args.session.with_suffix('.tokens.jsonl')),artifact)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print('replayed',len(result['samples']),'training overlaps',sum(r['overlaps_training'] for r in result['samples']))


if __name__=='__main__':main()

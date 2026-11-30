"""Paper-inspired pen-up endpoint expert, with fixed historical evaluation.

Keeps contact trajectories; predicts only inter-stroke gaps. This is an
adaptation of MOE-CI's separation/context idea, not a replication of its pen
models or supervised hover trajectories. Legacy tokens are not treated as SI
IMU measurements. Whole-character offline inference, weak glyph supervision.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import random

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from analyze_stroke_layout import load_tokens, load_medians, template_strokes, unit
from analyze_stroke_relations import center, geometry_features
from evaluate_historical_layout_correction import extract
from optimize_stroke_layout import load_items, relation_gap_target, geometry_metrics, candidate_cost
from train_web_practice_layout import (
    train_shape, export_model, predict_exported, summarize, write_json, paired_delta,
)

ROOT = Path(__file__).resolve().parents[1]
PAPER = 'https://arxiv.org/html/2607.26708v1'
SEEDS = (11, 29, 47)
MODES = ('shape_mlp', 'air_tcn', 'context_tcn', 'shuffled_tcn')
SIZES = (32, 64, 32)
CONTEXT = 40  # At most 200 ms from each neighboring contact.


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def interpolate(sequence, length):
    if len(sequence) < 1:
        raise ValueError('Empty sensor segment')
    old = np.arange(len(sequence), dtype=float)
    new = np.linspace(0, len(sequence) - 1, length)
    return np.stack([np.interp(new, old, sequence[:, k]) for k in range(sequence.shape[1])], axis=1)


def observations(item):
    """Reads observed sensors, local paths and contact frames only; no labels."""
    sample = item['sample']
    raw = np.asarray(item['imu'], float).copy()
    if raw.shape != (sample['windowEndStep'] - sample['windowStartStep'] + 1, 6):
        raise ValueError('Six-channel window and frame boundaries disagree')
    if not np.isfinite(raw).all():
        raise ValueError('Invalid IMU values')
    # Same observation-only per-character gyro bias estimate as the old baseline.
    norms = np.linalg.norm(raw[:, 3:], axis=1)
    raw[:, 3:] -= np.median(raw[norms <= np.quantile(norms, .1), 3:], axis=0)
    result = []
    contacts = sample['contacts']
    origin = sample['windowStartStep']
    for i, (a, b) in enumerate(zip(contacts, contacts[1:])):
        end = a['endStep'] - origin
        start = b['startStep'] - origin
        pre = max(a['startStep'] - origin, end - CONTEXT + 1)
        post = min(b['endStep'] - origin + 1, start + CONTEXT)
        if not 0 <= pre <= end < start < post <= len(raw) or start - end < 4:
            raise ValueError('Invalid/short pen-up window')
        segments = (raw[pre:end+1], raw[end+1:start], raw[start:post])
        sequence = np.concatenate([interpolate(v, n) for v, n in zip(segments, SIZES)])
        result.append(dict(
            sequence=sequence.astype(np.float32),
            durations=np.log1p(np.array([len(v)*.005 for v in segments])).astype(np.float32),
            geometry=np.array(geometry_features(item['normalized'][i], item['normalized'][i+1]), np.float32),
            offset=np.array(item['normalized'][i][-1]-center(item['normalized'][i])+
                            center(item['normalized'][i+1])-item['normalized'][i+1][0], np.float32),
            bounds=(origin+pre, origin+end, origin+start, origin+post-1)))
    return result


def pack_observations(items):
    """Build inference arrays without requiring character names or templates."""
    rows, ids = [], []
    for item in items:
        obs = observations(item)
        for ob in obs:
            rows.append(ob)
            ids.append(item['id'])
    return dict(sequence=np.stack([v['sequence'] for v in rows]),
                durations=np.stack([v['durations'] for v in rows]),
                geometry=np.stack([v['geometry'] for v in rows]),
                offset=np.stack([v['offset'] for v in rows]),
                ids=ids)


def pack(items):
    result = pack_observations(items)
    result['target'] = np.vstack([relation_gap_target(it) for it in items]).astype(np.float32)
    return result


def shuffle_sensors(data, seed):
    """Permute six-channel windows across physical samples, not labels.

    Geometry, durations, outputs, row ordering and targets are untouched. Donor identity
    is used only to avoid same-sample pairings; no character labels are read.
    """
    rng = np.random.default_rng(seed)
    ids = np.array(data['ids'])
    n = len(ids)
    order = rng.permutation(n)
    for _ in range(n * 2):
        wrong = np.flatnonzero(ids == ids[order])
        if not len(wrong):
            break
        i = int(wrong[0])
        options = np.flatnonzero((ids != ids[order[i]]) & (ids[order] != ids[i]))
        if not len(options):
            raise ValueError('Cannot shuffle a single-sample dataset')
        j = int(rng.choice(options))
        order[i], order[j] = order[j], order[i]
    if np.any(ids == ids[order]):
        raise ValueError('Failed to produce across-sample permutation')
    changed = dict(data, sequence=data['sequence'][order].copy())
    return changed, order


def scaler(data):
    result = {}
    for key in ('sequence', 'geometry', 'durations'):
        axes = (0, 1) if key == 'sequence' else 0
        result[key] = dict(mean=data[key].mean(axis=axes).tolist(),
                           std=np.maximum(data[key].std(axis=axes), 1e-5).tolist())
    return result


def tensors(data, stats, mode, prior):
    result = {}
    for key in ('sequence', 'geometry', 'durations'):
        s = stats[key]
        value = np.clip((data[key] - np.array(s['mean'])) / np.array(s['std']), -8., 8.)
        if mode == 'air_tcn' and key == 'sequence':
            value[:, :SIZES[0]] = 0
            value[:, -SIZES[2]:] = 0
        if mode == 'air_tcn' and key == 'durations':
            value[:, [0, 2]] = 0
        result[key] = torch.tensor(value, dtype=torch.float32)
    if 'target' in data:
        result['target'] = torch.tensor(data['target'], dtype=torch.float32)
    result['offset'] = torch.tensor(data['offset'], dtype=torch.float32)
    # Geometry-only ridge is fitted on the same training split, never validation.
    x = (data['geometry'] - np.array(prior['feature_mean'])) / np.array(prior['feature_scale'])
    pred = x @ np.array(prior['coefficients']).T + np.array(prior['intercept'])
    result['prior'] = torch.tensor(pred, dtype=torch.float32)
    return result


class TemporalBlock(nn.Module):
    def __init__(self, channels, dilation):
        super().__init__()
        self.layers = nn.Sequential(
            nn.Conv1d(channels, channels, 3, padding=dilation, dilation=dilation), nn.GELU(),
            nn.Dropout(.1), nn.Conv1d(channels, channels, 3, padding=dilation, dilation=dilation),
            nn.GELU())

    def forward(self, x):
        return x + self.layers(x)


class EndpointExpert(nn.Module):
    def __init__(self, mode):
        super().__init__()
        self.mode = mode
        self.geometry = nn.Sequential(nn.Linear(14, 24), nn.GELU())
        if mode != 'shape_mlp':
            self.temporal = nn.Sequential(nn.Conv1d(6, 16, 1), nn.GELU(),
                                          *[TemporalBlock(16, d) for d in (1, 2, 4)])
        width = 24 if mode == 'shape_mlp' else 24 + 16*3 + 3
        self.head = nn.Sequential(nn.Linear(width, 24), nn.GELU(), nn.Dropout(.1), nn.Linear(24, 2))
        # Starts at the existing geometry baseline, not arbitrary displacement.
        nn.init.zeros_(self.head[-1].weight)
        nn.init.zeros_(self.head[-1].bias)

    def forward(self, batch):
        features = [self.geometry(batch['geometry'])]
        if self.mode != 'shape_mlp':
            x = self.temporal(batch['sequence'].transpose(1, 2))
            features.extend(part.mean(dim=2) for part in torch.split(x, SIZES, dim=2))
            features.append(batch['durations'])
        return batch['prior'] + self.head(torch.cat(features, dim=1))


def loss_value(predicted, batch):
    position = F.smooth_l1_loss(predicted, batch['target'], beta=.25)
    truth = batch['target'] + batch['offset']
    observed = predicted + batch['offset']
    valid = truth.norm(dim=1) > .05
    angular = (1 - F.cosine_similarity(observed[valid], truth[valid], dim=1, eps=1e-6)).mean()
    return position + .1 * angular if valid.any() else position


def fit(train_items, extra_shape, mode, seed, *, validation=None, epochs=240):
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    train_data = pack(train_items)
    val_data = pack(validation) if validation is not None else None
    permutation = None
    if mode == 'shuffled_tcn':
        train_data, permutation = shuffle_sensors(train_data, seed+1000)
        if val_data is not None:
            val_data, _ = shuffle_sensors(val_data, seed+2000)
    stats = scaler(train_data)
    prior_items = train_items + extra_shape
    prior = export_model(train_shape(prior_items, 10.), prior_items, 10.)
    train_batch = tensors(train_data, stats, mode, prior)
    val_batch = tensors(val_data, stats, mode, prior) if val_data is not None else None
    model = EndpointExpert(mode)
    optimizer = torch.optim.AdamW(model.parameters(), lr=.001, weight_decay=.01)
    best, best_epoch, stale = float('inf'), 0, 0
    history = []
    order_rng = np.random.default_rng(seed)
    for epoch in range(1, epochs+1):
        model.train()
        order = order_rng.permutation(len(train_data['ids']))
        for start in range(0, len(order), 64):
            batch = {k: v[order[start:start+64]] for k, v in train_batch.items()}
            optimizer.zero_grad(set_to_none=True)
            loss = loss_value(model(batch), batch)
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.)
            optimizer.step()
        if val_batch is not None:
            model.eval()
            with torch.no_grad():
                # Identical validation criterion for all model/control variants.
                score = float(F.mse_loss(model(val_batch), val_batch['target']))
            history.append(dict(epoch=epoch, validation_mse=score))
            if score < best-1e-6:
                best, best_epoch, stale = score, epoch, 0
            else:
                stale += 1
            if stale >= 30:
                break
    model.eval()
    info = dict(seed=seed, mode=mode, epochs=epochs if validation is None else best_epoch,
                validation_mse=None if validation is None else best, history=history,
                parameter_count=sum(p.numel() for p in model.parameters()),
                train_ids=[it['id'] for it in train_items],
                shape_prior_ids=[it['id'] for it in prior_items],
                validation_ids=[] if validation is None else [it['id'] for it in validation],
                train_permutation=None if permutation is None else permutation.tolist(),
                stats=stats, prior=prior)
    return model, info


def infer(model, info, data, *, shuffle_seed=None):
    if shuffle_seed is not None:
        data, _ = shuffle_sensors(data, shuffle_seed)
    batch = tensors(data, info['stats'], info['mode'], info['prior'])
    model.eval()
    with torch.no_grad():
        return model(batch).numpy()


def metric_rows(items, predictions, templates, mode):
    rows = []
    index = 0
    for it in items:
        n = len(it['normalized'])-1
        gaps = predictions[index:index+n]
        index += n
        predicted, costs = candidate_cost(it, gaps, templates)
        rows.append(dict(id=it['id'], character=it['character'], session=it['session'], mode=mode,
                         gaps=gaps.tolist(), candidate_count=len(it['group']), predicted=predicted,
                         metrics=geometry_metrics(it, gaps), costs=costs))
    assert index == len(predictions)
    return rows


def load_all():
    folder = ROOT / 'data/recordings/stroke-layout'
    archive = ROOT / 'tmp/hanzi-writer-data-2.0.1.tgz'
    old, _, _, sources = load_items(folder, archive)
    for source in sources:
        path = ROOT / source['path']
        sid = json.loads(path.read_text(encoding='utf-8'))['sessionId']
        tokens = load_tokens(path.with_suffix('.tokens.jsonl'))
        for it in old:
            if it['session'] == sid:
                s = it['sample']
                it['imu'] = np.asarray([tokens[(s['tokenEpoch'], k)] for k in
                                       range(s['windowStartStep'], s['windowEndStep']+1)], float)
    glyphs = json.loads(gzip.decompress((ROOT / 'src/proximic_ring/assets/stroke-glyphs.json.gz').read_bytes()))['characters']
    codes = {ch: v['code'] for ch, v in glyphs.items() if v.get('code')}
    medians = load_medians(archive, set(codes))
    templates = {ch: template_strokes(v) for ch, v in medians.items() if len(v) == len(codes[ch])}
    groups = defaultdict(list)
    for ch in sorted(templates):
        groups[codes[ch]].append(ch)
    path = ROOT / 'data/diagnostics/historical-layout-correction/report.json'
    previous = json.loads(path.read_text(encoding='utf-8'))
    wanted = {r['id'] for r in previous['rows']}
    test = []
    for name in sorted({r['session'] for r in previous['rows']}):
        path = ROOT / 'data/stroke-test' / name
        cases, _ = extract(path, codes, include_imu=True)
        sources.append(dict(path=str(path), sha256=sha(path)))
        for it in cases:
            if it['id'] not in wanted:
                continue
            t = templates[it['character']]
            scale = unit([v[-1]-v[0] for v in t])
            tn = [v/scale for v in t]
            it.update(template=tn, center_target=np.diff([center(v) for v in tn], axis=0),
                      target=np.array([b[0]-a[-1] for a, b in zip(tn, tn[1:])]), group=groups[it['code']])
            test.append(it)
    assert {it['id'] for it in test} == wanted
    web_path = ROOT / 'data/diagnostics/web-practice-layout/training-samples.json'
    web = json.loads(web_path.read_text(encoding='utf-8'))['samples']
    for it in web:
        for key in ('strokes', 'normalized', 'template'):
            it[key] = [np.array(v, float) for v in it[key]]
        for key in ('target', 'center_target'):
            it[key] = np.array(it[key], float)
    sources.append(dict(path=str(web_path), sha256=sha(web_path)))
    return old, web, test, templates, previous, sources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'data/diagnostics/penup-tcn')
    parser.add_argument('--max-epochs', type=int, default=240)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(2)
    torch.use_deterministic_algorithms(True)
    frozen_path = ROOT / 'data/diagnostics/stroke-layout-correction/experimental-model.json'
    frozen_hash = sha(frozen_path)
    # Persist the fixed protocol BEFORE any new model sees historical scores.
    protocol = dict(paper=PAPER, seeds=SEEDS, modes=MODES, max_epochs=args.max_epochs,
                    context_frames=CONTEXT, resampled_segment_lengths=SIZES,
                    loss='SmoothL1(beta=.25) + .1 cosine center-direction loss',
                    early_stopping='30 epochs without MSE improvement; character-disjoint validation inside old 100 only',
                    alpha=10., learning_rate=.001, weight_decay=.01, batch_size=64,
                    limitations='Paper-inspired endpoint expert, not MOE-CI reproduction. No pen model weights or public dataset pretraining. Legacy tokens, weak template labels, offline next-contact context. Historical set reused across earlier experiments.')
    write_json(args.output / 'protocol.json', protocol)
    old, web, test, templates, previous, sources = load_all()
    assert previous['model_sha256'] == frozen_hash
    chars = sorted({it['character'] for it in old})
    val_chars = set(np.random.default_rng(20261130).choice(chars, 5, replace=False))
    train_items = [it for it in old if it['character'] not in val_chars]
    val_items = [it for it in old if it['character'] in val_chars]
    inner_web = [it for it in web if it['character'] not in val_chars]
    assert not {it['character'] for it in train_items + inner_web} & val_chars
    assert not {it['id'] for it in old+web} & {it['id'] for it in test}
    test_data = pack_observations(test)
    write_json(args.output / 'split.json', dict(validation_characters=sorted(val_chars),
        train_ids=[it['id'] for it in train_items], validation_ids=[it['id'] for it in val_items],
        final_train_ids=[it['id'] for it in old], shape_only_extra_ids=[it['id'] for it in web],
        test_ids=[it['id'] for it in test], sources=sources))
    print('Data ready:', len(old), 'IMU training,', len(web), 'shape-only extra,', len(test), 'historical tests.', flush=True)
    rows = []
    baseline = export_model(train_shape(old+web, 10.), old+web, 10.)
    baseline_predictions = np.vstack([predict_exported(baseline, dict(normalized=it['normalized'])) for it in test])
    rows.extend(metric_rows(test, baseline_predictions, templates, 'linear_shape'))
    rows.extend({**r, 'mode': 'frozen_linear_imu'} for r in previous['rows'] if r['mode'] == 'frozen_model')
    runs, seed_scores = [], {}
    for mode in MODES:
        predictions = []
        shuffled_predictions = []
        seed_scores[mode] = []
        for seed in SEEDS:
            _, selection = fit(train_items, inner_web, mode, seed, validation=val_items, epochs=args.max_epochs)
            print(mode, seed, 'selected epoch', selection['epochs'], 'val MSE', round(selection['validation_mse'], 5), flush=True)
            model, info = fit(old, web, mode, seed, epochs=selection['epochs'])
            info['selection'] = selection
            torch.save(dict(state_dict=model.state_dict(), info=info), args.output / f'{mode}-{seed}.pt')
            pred = infer(model, info, test_data, shuffle_seed=seed+3000 if mode == 'shuffled_tcn' else None)
            predictions.append(pred)
            seed_scores[mode].append(dict(seed=seed, **summarize(metric_rows(test, pred, templates, mode))))
            if mode == 'context_tcn':
                shuffled_predictions.append(infer(model, info, test_data, shuffle_seed=seed+3000))
            runs.append(info)
        mean_predictions = np.mean(predictions, axis=0)
        mode_rows = metric_rows(test, mean_predictions, templates, mode)
        rows.extend(mode_rows)
        write_json(args.output / f'{mode}-rows.json', mode_rows)
        print(mode, json.dumps(summarize(mode_rows), ensure_ascii=False), flush=True)
        if shuffled_predictions:
            rows.extend(metric_rows(test, np.mean(shuffled_predictions, axis=0), templates, 'context_test_shuffled'))
    modes = sorted({r['mode'] for r in rows})
    train_chars = {it['character'] for it in old+web}
    subsets = {name: {mode: summarize([r for r in selected if r['mode'] == mode]) for mode in modes}
               for name, selected in [('all', rows), ('unseen_characters', [r for r in rows if r['character'] not in train_chars])]}
    by_mode = {mode: [r for r in rows if r['mode'] == mode] for mode in modes}
    comparisons = {name: paired_delta(by_mode[a], by_mode[b]) for name, a, b in (
        ('context_vs_shape', 'shape_mlp', 'context_tcn'),
        ('context_vs_no_context', 'air_tcn', 'context_tcn'),
        ('context_vs_shuffled_training', 'shuffled_tcn', 'context_tcn'),
        ('context_vs_shuffled_test', 'context_test_shuffled', 'context_tcn'),
        ('context_vs_frozen', 'frozen_linear_imu', 'context_tcn'))}
    report = dict(protocol=protocol, data=dict(train_samples=len(old), train_pairs=len(pack(old)['ids']),
        web_shape_samples=len(web), test_samples=len(test), test_pairs=len(test_data['ids']),
        validation_characters=sorted(val_chars)), sources=sources, subsets=subsets,
        seed_scores=seed_scores, comparisons=comparisons, runs=runs, rows=rows,
        frozen_model_sha256=frozen_hash)
    assert sha(frozen_path) == frozen_hash
    write_json(args.output / 'report.json', report)
    print('Saved:', args.output, flush=True)


if __name__ == '__main__':
    main()

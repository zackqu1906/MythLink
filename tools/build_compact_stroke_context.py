"""Pack Wanxiang and an optional corpus overlay into indexed context assets."""
import argparse
from collections import Counter, defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from proximic_ring.touchpad.stroke.compact_context import write_compact_context
from proximic_ring.touchpad.stroke.stroke_common import common_characters


def corpus_contexts(rows, minimum_count=2):
    counts = defaultdict(Counter)
    allowed = common_characters()
    for row in rows:
        for run in re.findall(r'[\u3400-\u9fff]+', row['text']):
            for index, char in enumerate(run):
                if char in allowed:
                    for length in range(1, min(index, 3) + 1):
                        counts[run[index-length:index]][char] += 1
    return {context: [sum(followers.values()), ''.join(sorted(followers)),
                      [followers[char] for char in sorted(followers)]]
            for context, followers in counts.items() if sum(followers.values()) >= minimum_count}


def main():
    assets = ROOT / 'src/proximic_ring/assets'
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, default=assets / 'stroke-context-wanxiang.json.gz')
    parser.add_argument('--output', type=Path, default=assets / 'stroke-context-wanxiang.ctx')
    parser.add_argument('--corpus', type=Path, help='Experiment training-arms.json; uses real_large THUCNews rows')
    parser.add_argument('--overlay-output', type=Path, default=assets / 'stroke-context-news.ctx')
    args = parser.parse_args()
    with gzip.open(args.base, 'rt', encoding='utf-8') as stream:
        base = json.load(stream)
    write_compact_context(args.output, base)
    print(f'{args.output}: {args.output.stat().st_size} bytes')
    if args.corpus:
        corpus = json.loads(args.corpus.read_text(encoding='utf-8'))
        rows = [row for row in corpus['arms']['real_large'] if row['source'] == 'THUCNews']
        contexts = corpus_contexts(rows)
        data = dict(version=1, maxContext=3, contexts=contexts, weight=.5, minimumCount=2,
                    sources=dict(name='THUCNews title subset', sentences=len(rows),
                                 url='https://github.com/649453932/Chinese-Text-Classification-Pytorch',
                                 corpusSha256=hashlib.sha256(args.corpus.read_bytes()).hexdigest(),
                                 textSha256=hashlib.sha256('\n'.join(row['text'] for row in rows).encode()).hexdigest(),
                                 note='Public research corpus. See upstream data terms before redistribution.'))
        write_compact_context(args.overlay_output, data)
        print(f'{args.overlay_output}: {len(contexts)} contexts, {args.overlay_output.stat().st_size} bytes')


if __name__ == '__main__':
    main()

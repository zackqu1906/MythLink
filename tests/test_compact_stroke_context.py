import gzip
import json
from pathlib import Path

import pytest

from proximic_ring.touchpad.stroke.compact_context import (
    CACHE_BLOCKS, CACHE_ROWS, CompactContexts, write_compact_context,
)
from proximic_ring.touchpad.stroke.stroke_common import common_characters
from proximic_ring.touchpad.stroke.stroke_context import StrokeContext


ASSETS = Path(__file__).resolve().parents[1] / 'src/proximic_ring/assets'


def test_packaged_index_matches_every_original_row_and_bounds_cache():
    with gzip.open(ASSETS / 'stroke-context-wanxiang.json.gz', 'rt', encoding='utf-8') as stream:
        original = json.load(stream)
    compact = CompactContexts(ASSETS / 'stroke-context-wanxiang.ctx')
    try:
        assert not compact._cache and not compact._blocks
        assert compact.metadata == {k: v for k, v in original.items() if k != 'contexts'}
        assert list(compact) == sorted(original['contexts'])
        for context, row in original['contexts'].items():
            assert compact[context] == row
        assert len(compact._cache) <= CACHE_ROWS
        assert len(compact._blocks) <= CACHE_BLOCKS
    finally:
        compact.close()


def test_roundtrip_zero_low_bytes_missing_context_and_atomic_failure(tmp_path):
    path = tmp_path / 'context.ctx'
    data = dict(maxContext=3, contexts={'一': [5, '个刀', [3, 2]], '开始': [2, '了', [2]]})
    write_compact_context(path, data)
    before = path.read_bytes()
    compact = CompactContexts(path)
    try:
        assert compact['一'] == data['contexts']['一']
        assert compact['开始'] == data['contexts']['开始']
        assert compact.get('不存在') is None
        assert compact.get('abcdef') is None
        assert compact.get('') is None
    finally:
        compact.close()
    with pytest.raises(ValueError):
        write_compact_context(path, dict(contexts={'一': [3, '个', []]}))
    assert path.read_bytes() == before


def test_invalid_file_is_rejected(tmp_path):
    path = tmp_path / 'bad.ctx'
    path.write_bytes(b'BADMAGIC' + bytes(8))
    with pytest.raises(ValueError, match='header'):
        CompactContexts(path)


def test_production_entry_point_uses_lazy_tables_and_news_predictions():
    predictor = StrokeContext(model='wanxiang')
    baseline = StrokeContext(model='wanxiang', vocabulary=False)
    assert isinstance(predictor.data['contexts'], CompactContexts)
    assert isinstance(predictor._vocabulary, CompactContexts)
    assert not predictor.data['contexts']._cache
    assert predictor._vocabulary.metadata['sources']['sentences'] == 20000
    assert predictor._vocabulary.metadata['minimumCount'] == 2
    assert '焦' in predictor.suggestions('光学变', allowed_characters=common_characters())[:3]
    assert predictor.suggestions('光学变 ', allowed_characters=common_characters()) == []
    assert predictor.suggestions('英文ABC', allowed_characters=common_characters()) == []
    assert predictor.suggestions('光学变', allowed_characters={'焦'}) == ['焦']
    # Expanded zero-stroke suggestions preserve the handwriting score scale.
    assert predictor.stroke_bonuses('光学变', '焦化') == baseline.stroke_bonuses('光学变', '焦化')
    assert predictor.suggestions('光学变', limit=0) == []


def test_custom_data_and_legacy_models_do_not_open_supplemental_assets():
    predictor = StrokeContext(dict(maxContext=3, total=2, unigrams={'好': 2},
                                  contexts={'你': [2, '好', [2]]}))
    assert predictor._vocabulary is None
    assert predictor.suggestions('你') == ['好']
    assert StrokeContext()._vocabulary is None

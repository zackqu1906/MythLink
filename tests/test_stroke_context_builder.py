"""Regression coverage for octagram's escaped zero low-byte encoding."""
import importlib.util
from pathlib import Path
import struct

import numpy as np
import pytest


_spec = importlib.util.spec_from_file_location(
    'build_stroke_context_wanxiang',
    Path(__file__).resolve().parents[1] / 'tools/build_stroke_context_wanxiang.py',
)
builder = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(builder)


@pytest.mark.parametrize(('char', 'encoded'), [
    ('一', (0xE1, 0x8E)), ('开', (0xE1, 0x9F)), ('需', (0xE1, 0xD7)),
    ('天', (0x99, 0x29)), ('中', (0x8E, 0x2D)),
])
def test_encoding_matches_upstream_examples(char, encoded):
    assert builder.encodable(char)
    assert builder.encode_char(char) == encoded


def test_scalar_and_vector_reads_follow_escaped_bytes(tmp_path):
    # Minimal Darts fixture for the independently encoded keys 一 (E1 8E)
    # and 天 (99 29), with two distinct terminal values.
    units = np.zeros(2048, dtype='<u4')
    units[0] = 1 << 10
    units[224] = (256 << 10) | 0xE1
    units[366] = (512 << 10) | (1 << 8) | 0x8E
    units[878] = 0x80000000 | 123
    units[152] = (512 << 10) | 0x99
    units[689] = (1024 << 10) | (1 << 8) | 0x29
    units[1713] = 0x80000000 | 456
    header = bytearray(64)
    header[:len(b'Rime::Grammar/1.0')] = b'Rime::Grammar/1.0'
    struct.pack_into('<IIi', header, 32, 0, len(units), 24)
    path = tmp_path / 'small.gram'
    path.write_bytes(header + units.tobytes())
    gram = builder.Gram(path)
    assert gram.walk('一') == 366
    assert gram.walk('天') == 689
    assert gram.walk('开') == -1
    children = gram.extend(np.array([0]), ['一', '天', '开'])
    assert children.tolist() == [[366, 689, -1]]
    assert gram.leaf(children[0, :2]).tolist() == [123, 456]


def test_dictionary_keeps_zero_low_byte_contexts_and_followers():
    counts = builder.inside_words([('开始', 10), ('需要', 20), ('唯一', 30), ('一般', 40)],
                                 set('开始需要唯一一般'))
    assert counts[1]['开']['始'] == 10
    assert counts[1]['需']['要'] == 20
    assert counts[1]['唯']['一'] == 30
    assert counts[1]['一']['般'] == 40

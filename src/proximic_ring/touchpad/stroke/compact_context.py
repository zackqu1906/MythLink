"""Memory-mapped context rows in independently compressed 64 KiB blocks.

Layout: header, zlib JSON metadata, sorted fixed-width index, compressed blocks.
Each index entry stores a UTF-16BE key, block offset and uncompressed row offset.
Rows contain an integer total followed by Unicode/count pairs. Both decoded-row
and decompressed-block caches have fixed limits independent of corpus size.
"""
from collections import OrderedDict
from collections.abc import Mapping
import json
import mmap
import os
from pathlib import Path
import struct
import threading
import tempfile
import zlib


MAGIC = b'MYTHCTX2'
HEADER = struct.Struct('<8sII')
INDEX = struct.Struct('>6sIH')
LENGTH = struct.Struct('<I')
ROW = struct.Struct('<IH')
FOLLOWER = struct.Struct('<HI')
CACHE_ROWS = 128
BLOCK_BYTES = 65535
CACHE_BLOCKS = 4


def context_key(text):
    if not 1 <= len(text) <= 3 or not all('\u3400' <= char <= '\u9fff' for char in text):
        raise KeyError(text)
    return text.encode('utf-16-be').ljust(6, b'\0')


class CompactContexts(Mapping):
    """Map rows on demand. Metadata is small; the context table stays on disk."""
    def __init__(self, path):
        self._cache = OrderedDict()
        self._blocks = OrderedDict()
        self._lock = threading.RLock()
        with Path(path).open('rb') as source:
            self._map = mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            magic, self._count, metadata_size = HEADER.unpack_from(self._map)
            self._index_start = HEADER.size + metadata_size
            self._rows_start = self._index_start + self._count * INDEX.size
            if magic != MAGIC or self._rows_start > len(self._map):
                raise ValueError('Invalid compact context header')
            self.metadata = json.loads(zlib.decompress(self._map[HEADER.size:self._index_start]))
        except Exception:
            self._map.close()
            raise

    def __len__(self):
        return self._count

    def __iter__(self):
        for index in range(self._count):
            key, _, _ = INDEX.unpack_from(self._map, self._index_start + index * INDEX.size)
            yield key.decode('utf-16-be').rstrip('\0')

    def __getitem__(self, text):
        key = context_key(text)
        with self._lock:
            if text in self._cache:
                self._cache.move_to_end(text)
                return self._cache[text]
            low, high = 0, self._count
            while low < high:
                middle = (low + high) // 2
                found, offset, row_offset = INDEX.unpack_from(
                    self._map, self._index_start + middle * INDEX.size)
                if found < key:
                    low = middle + 1
                elif found > key:
                    high = middle
                else:
                    start = self._rows_start + offset
                    if offset in self._blocks:
                        self._blocks.move_to_end(offset)
                        raw = self._blocks[offset]
                    else:
                        if start + LENGTH.size > len(self._map):
                            raise ValueError('Truncated compact context block')
                        length = LENGTH.unpack_from(self._map, start)[0]
                        start += LENGTH.size
                        if start + length > len(self._map):
                            raise ValueError('Truncated compact context block')
                        raw = zlib.decompress(self._map[start:start + length])
                        if len(raw) > BLOCK_BYTES:
                            raise ValueError('Oversized compact context block')
                        self._blocks[offset] = raw
                        if len(self._blocks) > CACHE_BLOCKS:
                            self._blocks.popitem(last=False)
                    if row_offset + ROW.size > len(raw):
                        raise ValueError('Invalid compact context row')
                    total, count = ROW.unpack_from(raw, row_offset)
                    start = row_offset + ROW.size
                    end = start + count * FOLLOWER.size
                    if end > len(raw):
                        raise ValueError('Truncated compact context row')
                    followers = list(FOLLOWER.iter_unpack(raw[start:end]))
                    row = [total, ''.join(chr(char) for char, _ in followers),
                           [count for _, count in followers]]
                    self._cache[text] = row
                    if len(self._cache) > CACHE_ROWS:
                        self._cache.popitem(last=False)
                    return row
            raise KeyError(text)

    def close(self):
        with self._lock:
            self._cache.clear()
            self._blocks.clear()
            self._map.close()

    def __del__(self):
        mapped = getattr(self, '_map', None)
        if mapped is not None:
            mapped.close()


def write_compact_context(path, data):
    """Build a deterministic index, retaining follower order and integer counts."""
    metadata = {key: value for key, value in data.items() if key != 'contexts'}
    metadata_bytes = zlib.compress(json.dumps(metadata, ensure_ascii=False,
                                            separators=(',', ':')).encode('utf-8'), 9)
    index = bytearray()
    payload = bytearray()
    block = bytearray()
    for text, (total, followers, counts) in sorted(data['contexts'].items()):
        if len(followers) != len(counts) or len(set(followers)) != len(followers):
            raise ValueError(f'Invalid followers for {text!r}')
        raw = ROW.pack(total, len(followers)) + b''.join(FOLLOWER.pack(ord(char), count)
                                          for char, count in zip(followers, counts))
        if len(raw) > BLOCK_BYTES:
            raise ValueError(f'Context row is too large: {text!r}')
        if len(block) + len(raw) > BLOCK_BYTES:
            compressed = zlib.compress(block, 9)
            payload.extend(LENGTH.pack(len(compressed)) + compressed)
            block.clear()
        index.extend(INDEX.pack(context_key(text), len(payload), len(block)))
        block.extend(raw)
    if block:
        compressed = zlib.compress(block, 9)
        payload.extend(LENGTH.pack(len(compressed)) + compressed)
    target = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.context-', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(HEADER.pack(MAGIC, len(data['contexts']), len(metadata_bytes))
                         + metadata_bytes + index + payload)
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

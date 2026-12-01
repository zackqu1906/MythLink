"""Decode stored MIC frames to 16 kHz mono signed little-endian PCM, without gain."""
from __future__ import annotations

from collections.abc import Iterator
import struct

from ring_python_sdk.core.mic_recording import iter_mic_recording_blocks
from .adpcm import decode_ima_adpcm_frame


def iter_mic_recording_pcm(data: bytes, encode: int) -> Iterator[bytes]:
    """Use one decoder per recording; reject damaged, duplicate or missing frames."""
    if encode not in (1, 2):
        raise ValueError(f"unsupported MIC recording codec: {encode}")
    decoder = None
    if encode == 2:
        from .opus_codec import OpusBlockDecoder
        decoder = OpusBlockDecoder()
    previous_seq = None
    for block in iter_mic_recording_blocks(data):
        if previous_seq is not None and block.seq != ((previous_seq + 1) & 0xFFFFFFFF):
            raise ValueError(f"non-contiguous MIC recording frame: {block.seq}")
        previous_seq = block.seq
        if decoder is not None:
            yield decoder.decode_block(block.payload)
        else:
            frame = block.payload
            if len(frame) < 6:
                raise ValueError("truncated ADPCM header")
            _, index, reserved, samples = struct.unpack_from('<hBBH', frame)
            if index > 88 or reserved != 0 or samples != 1600 or len(frame) != 6 + samples // 2:
                raise ValueError("invalid ADPCM frame header or length")
            yield decode_ima_adpcm_frame(frame)

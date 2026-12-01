import asyncio
import errno
import struct
from types import SimpleNamespace

import pytest

from proximic_ring.audio.ring import RingAudioSource
from ring_python_sdk import RingSession
from ring_python_sdk.audio.recording import iter_mic_recording_pcm
from ring_python_sdk.core.constants import MIC_RECORD_FLAG_ADPCM
from ring_python_sdk.core.mic_recording import MicRecordingDownloadError, MicRecordingListItem


def _adpcm_recording(seq=0):
    block = struct.pack("<hBBH", 0, 0, 0, 1600) + bytes(800)
    return struct.pack("<IIH", seq, 150, len(block)) + block


def test_sdk_downloads_and_decodes_adpcm_recording():
    raw = _adpcm_recording()

    async def run():
        session = RingSession("Ringo", 0.05)

        class Client:
            drop_second_page = False

            async def write_gatt_char(self, _characteristic, request, **_kwargs):
                recording_id, offset, limit = struct.unpack_from("<IIH", request, 2)
                chunk = raw[offset : offset + limit]
                end = offset + len(chunk)
                if offset and self.drop_second_page:
                    return
                session._demux(0, b"\x20\x0c" + struct.pack(
                    "<IIH", recording_id, offset, len(chunk),
                ) + chunk)
                session._demux(0, b"\x20\x0d" + struct.pack(
                    "<IIBhB", recording_id, end, end == len(raw), 0, 1,
                ))

        session.client = Client()
        assert await session.mic_recording_download(4, 500, expected_bytes=len(raw)) == raw
        assert session.mic_recording_last_read_end.encode == 1
        session._demux(0, b"\x20\x10" + struct.pack(
            "<IIIIqB", 4, len(raw), 100, 150, 1800000000000, MIC_RECORD_FLAG_ADPCM,
        ))
        assert session._mic_record_finished_event.is_set()
        await session.wait_mic_recording_finished(0.05)
        assert not session._mic_record_finished_event.is_set()
        assert session.mic_recording_finished_items[4].start_unix_ms == 1800000000000
        session.client.drop_second_page = True
        with pytest.raises(MicRecordingDownloadError, match="timed out"):
            await session.mic_recording_download(4, 500)

    asyncio.run(run())
    assert list(iter_mic_recording_pcm(raw, 1)) == [bytes(3200)]
    with pytest.raises(ValueError, match="non-contiguous"):
        list(iter_mic_recording_pcm(raw + _adpcm_recording(seq=2), 1))


def test_sync_retries_incomplete_history_before_marking_latest_known():
    raw = _adpcm_recording()
    latest = MicRecordingListItem(5, len(raw), 100, 300, 1800000000000, MIC_RECORD_FLAG_ADPCM)
    earlier = MicRecordingListItem(3, len(raw), 100, 100, 1799999999800, MIC_RECORD_FLAG_ADPCM)
    stale = MicRecordingListItem(4, len(raw) + 1, 100, 200, 1799999999900, MIC_RECORD_FLAG_ADPCM)
    saved = []

    async def run():
        def accept(address, item, data, catalogue_head):
            record = (address, item, data, catalogue_head)
            if record not in saved:
                saved.append(record)

        source = RingAudioSource(
            recording_observer=accept,
        )

        class Session:
            mic_recording_last_read_end = SimpleNamespace(encode=1)
            mic_recording_finished_items = {3: earlier, 4: stale, 5: latest}
            failed = True

            async def mic_recording_download(self, recording_id, _page_size, **_kwargs):
                if recording_id < 3:
                    raise OSError(errno.ENOENT, "expired from flash")
                if self.failed and recording_id == 3:
                    raise MicRecordingDownloadError("transient failure")
                return raw

        session = Session()
        with pytest.raises(MicRecordingDownloadError):
            await source._sync_recordings(session, "test-ring", latest, None)
        assert [(item.recording_id, head) for _, item, _, head in saved] == [(4, False)]
        assert session.mic_recording_finished_items[3] == earlier

        session.failed = False
        await source._sync_recordings(session, "test-ring", latest, None)
        assert [(item.recording_id, head) for _, item, _, head in saved] == [(4, False), (3, False), (5, True)]
        assert session.mic_recording_finished_items == {4: stale}

    asyncio.run(run())
    assert all(address == "test-ring" and item.encode == 1 and data == raw for address, item, data, _ in saved)
    assert saved[0][1].start_unix_ms == 0
    assert saved[0][1].start_uptime_ms == 150
    assert saved[1][1] == earlier
    assert saved[-1][1] == latest

import asyncio
import errno
import struct
from types import SimpleNamespace

import numpy as np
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
        assert await session.wait_mic_recording_finished(0.05)
        assert not session._mic_record_finished_event.is_set()
        assert not await session.wait_mic_recording_finished(0.001)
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


@pytest.mark.parametrize("mode", ["interrupted", "poll", "healthy", "computer", "busy", "retry"])
def test_live_audio_after_flash_note_sync(monkeypatch, tmp_path, mode):
    import ring_python_sdk
    from proximic_ring.asr.controller import ProximitySessionController
    from proximic_ring.audio import ring as ring_module
    from test_public_sdk_integration import audio_packet

    raw = _adpcm_recording()
    note = MicRecordingListItem(0, len(raw), 100, 150, 1800000000000, MIC_RECORD_FLAG_ADPCM)
    metadata = struct.pack("<IIIIqB", 0, len(raw), 100, 150, 1800000000000, MIC_RECORD_FLAG_ADPCM)
    for name, value in (("_INITIAL_MIC_SETTLE_S", 0), ("_WATCHDOG_POLL_S", .01),
                        ("_MIC_RESTART_PAUSE_S", .01), ("_POST_RECORDING_PCM_GRACE_S", .08),
                        ("_INITIAL_PCM_TIMEOUT_S", .12), ("_RECORDING_POLL_S", .1)):
        monkeypatch.setattr(ring_module, name, value)

    async def run():
        first_list = asyncio.Event()
        saved = asyncio.Event()
        loop = asyncio.get_running_loop()
        session = RingSession("Ringo", .1)
        session.session_dir = tmp_path
        session.target_address = "test-ring"

        class Peer:
            is_connected = True
            live = False
            starts = 0
            has_note = False
            recording = False
            mic_command_during_recording = False

            async def write_gatt_char(self, _uuid, packet, *, response):
                if self.recording and packet[:2] in (b"\x20\x00", b"\x20\x01"):
                    self.mic_command_during_recording = True
                if packet.startswith(b"\x20\x00\x01"):
                    self.starts += 1
                    self.live = not (mode == "retry" and self.starts == 2)
                    if self.live:
                        session._demux(0, audio_packet(0))
                elif packet == b"\x20\x01":
                    self.live = False
                elif packet == b"\x20\x06":
                    session._demux(0, b"\x20\x07" + struct.pack("<BIIhIq", self.recording, 0, 0, 0, 0, 0))
                elif packet == b"\x20\x08":
                    first_list.set()
                    if self.has_note:
                        session._demux(0, b"\x20\x09" + metadata)
                    session._demux(0, b"\x20\x0a" + struct.pack("<I", 0 if self.has_note else 0xFFFFFFFF))
                elif packet.startswith(b"\x20\x0b"):
                    session._demux(0, b"\x20\x0c" + struct.pack("<IIH", 0, 0, len(raw)) + raw)
                    session._demux(0, b"\x20\x0d" + struct.pack("<IIBhB", 0, len(raw), True, 0, 1))

        peer = Peer()

        async def connect():
            session.client = peer
            return True

        async def disconnect():
            peer.is_connected = False

        def accept(address, item, data, head):
            assert (address, item, data, head) == ("test-ring", note, raw, True)
            loop.call_soon_threadsafe(saved.set)

        monkeypatch.setattr(session, "connect", connect)
        monkeypatch.setattr(session, "disconnect", disconnect)
        monkeypatch.setattr(ring_python_sdk, "RingSession", lambda **kwargs: session)
        source = RingAudioSource(recording_observer=accept, audio_enabled=mode != "computer")
        source._start_stream.set()
        source._watchdog_armed.set()
        task = asyncio.create_task(source._run_async())
        try:
            await asyncio.wait_for(first_list.wait(), 1)
            # Button capture interrupted live packets, but BLE is still connected
            # and the SDK still considers the previously opened MIC active.
            peer.live = mode == "healthy"
            peer.has_note = True
            if mode != "poll":
                session._demux(0, b"\x20\x10" + metadata)
            await asyncio.wait_for(saved.wait(), 1)
            peer.recording = mode == "busy"
            for seq in range(1, 61):
                if peer.recording and seq == 15:
                    assert peer.starts == 1 and not peer.live
                    peer.recording = False
                if peer.live:
                    session._demux(0, audio_packet(seq))
                    if mode != "healthy":
                        break
                await asyncio.sleep(.02)
            assert peer.is_connected
            assert not peer.mic_command_during_recording
            if mode == "computer":
                assert peer.starts == 0
                return
            assert peer.live, "no live microphone audio after the note was synced"
            assert peer.starts == {"healthy": 1, "retry": 3}.get(mode, 2)

            source._clear_queue()
            utterances = []
            gate = ProximitySessionController(
                SimpleNamespace(submit=utterances.append, close=lambda: None),
                start_on_gesture=True, pre_roll_s=0, min_utterance_s=.02,
            )
            for seq, gesture_action in enumerate(("start", "end", "start", "end"), 100):
                assert gate.request_gesture_toggle() == gesture_action
                session._demux(0, audio_packet(seq))
                assert not source._queue.empty()
                gate.process(source.read(1600), [])
            assert len(utterances) == 2 and all(np.any(audio) for audio in utterances)
        finally:
            source._stop.set()
            await asyncio.wait_for(task, 1)

    asyncio.run(run())

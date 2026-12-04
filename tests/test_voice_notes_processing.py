from dataclasses import replace
from datetime import datetime, timedelta
import json
import struct
import threading
import time
import wave

import pytest
from PySide6.QtWidgets import QApplication

from proximic_ring.asr.factory import ASRBackendSettings
from proximic_ring.text_processing.model import LLMSettings
from proximic_ring.ui.voice import voice_notes
from ring_python_sdk.core.constants import MIC_RECORD_FLAG_ADPCM
from ring_python_sdk.core.mic_recording import MicRecordingListItem


def wait_for(app, condition):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return
        time.sleep(0.01)
    assert condition()


def test_ring_recording_sync_status_stays_visible_during_memo_save_warning(tmp_path):
    app = QApplication.instance() or QApplication([])
    controller = voice_notes.VoiceNotesController(tmp_path, settings, lambda *_: [])
    try:
        assert not controller.syncing
        controller.syncStatusRequested.emit(voice_notes.RECORDING_SYNC_MESSAGE)
        wait_for(app, lambda: controller.syncing)
        assert controller.statusMessage == voice_notes.RECORDING_SYNC_MESSAGE
        controller._set_memo_save_failed(True)
        assert controller.syncing and controller.statusWarning
        controller._set_memo_save_failed(False)
        assert controller.syncing and not controller.statusWarning

        controller.syncStatusRequested.emit("同步录音失败，稍后重试")
        wait_for(app, lambda: not controller.syncing)
        assert controller.statusWarning
        controller.syncStatusRequested.emit("")
        wait_for(app, lambda: not controller.statusMessage)
        assert not controller.syncing
    finally:
        controller.close()


def recording():
    adpcm = struct.pack("<hBBH", 0, 0, 0, 1600) + bytes(800)
    raw = struct.pack("<IIH", 1, 500, len(adpcm)) + adpcm
    item = MicRecordingListItem(7, len(raw), 100, 500, 1_700_000_023_456, MIC_RECORD_FLAG_ADPCM)
    return raw, item


def settings():
    return "mock", ASRBackendSettings(), LLMSettings()


def test_voice_note_preserves_recording_and_retries_only_memo_extraction(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    calls = []
    selections = []

    class Backend:
        def transcribe(self, audio):
            calls.append(len(audio))
            return "周三和设计同学确认原型。"

    def format_note(transcript, _settings, _recorded_at):
        if calls == [1600]:
            calls.append("formatter unavailable")
            raise RuntimeError("offline")
        return [{"kind": "todo", "text": transcript.replace("确认", "评审"), "due_at": None}]

    monkeypatch.setattr(voice_notes, "asr_backend_kind", lambda _: "batch")
    monkeypatch.setattr(voice_notes, "create_asr_backend", lambda *_: Backend())
    controller = voice_notes.VoiceNotesController(tmp_path, settings, format_note, play_audio=selections.append)
    raw, item = recording()
    expected_time = datetime.fromtimestamp(item.start_unix_ms / 1000).strftime("%Y-%m-%d %H:%M:%S")

    try:
        controller.accept("ring-one", replace(item, start_unix_ms=0), raw, False)
        assert controller.entries[0]["recordedAt"] == "录音 #8"
        controller.accept("ring-one", item, raw, False)
        assert not controller.knows("ring-one", item)
        assert controller.entries[0]["recordedAt"] == expected_time
        controller.accept("ring-one", item, raw, True)
        assert controller.knows("ring-one", item)
        wait_for(app, lambda: controller.canRetry)
        row, = controller.entries
        assert row["transcript"] == "周三和设计同学确认原型。"
        assert row["audioAvailable"]
        folder = tmp_path / row["id"]
        assert (folder / "recording.bin").read_bytes() == raw
        assert json.loads((folder / "note.json").read_text(encoding="utf-8"))["recorded_ms"] == item.start_unix_ms
        with wave.open(str(folder / "recording.wav"), "rb") as audio:
            assert (audio.getnchannels(), audio.getframerate(), audio.getnframes()) == (1, 16000, 1600)
        controller.playRecording("")
        controller.playRecording("../elsewhere")
        controller.playRecording(row["id"])
        assert selections == [(folder / "recording.wav").resolve()]
        controller.set_playing_path(str(selections[0]))
        assert controller.playingId == row["id"]
        controller.playback_failed(str(selections[0]))
        assert controller.playbackErrorId == row["id"]
        controller.set_playing_path("")
        controller.playRecording(row["id"])
        assert not controller.playingId and not controller.playbackError
        controller.retryRecording(row["id"])
        wait_for(app, lambda: controller.entries[0]["memoItems"])
        assert calls == [1600, "formatter unavailable"]
        memo, = controller.entries[0]["memoItems"]
        assert memo["text"] == "周三和设计同学评审原型。"
        assert not memo["dueAt"] and not memo["completed"]
        controller.setMemoCompleted(row["id"], memo["id"], True)
        assert controller.entries[0]["memoItems"][0]["completed"]
    finally:
        controller.close()

    restored = voice_notes.VoiceNotesController(tmp_path, settings, format_note)
    try:
        assert restored.knows("ring-one", item)
        assert not restored.knows("ring-two", item)
        assert restored.entries[0]["memoItems"] == [{**memo, "completed": True}]
        assert restored.entries[0]["recordedAt"] == expected_time
        assert restored.entries[0]["audioAvailable"]
        assert not restored.canRetry
    finally:
        restored.close()


def test_transcription_retries_twice_then_manual_retry_uses_existing_audio(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    calls = []

    class Backend:
        def transcribe(self, audio):
            calls.append(len(audio))
            if len(calls) < 6:
                raise RuntimeError("temporarily unavailable")
            return "会议室是 203。"

    monkeypatch.setattr(voice_notes, "_TRANSCRIPTION_RETRY_DELAYS", (0, 0))
    monkeypatch.setattr(voice_notes, "asr_backend_kind", lambda _: "batch")
    monkeypatch.setattr(voice_notes, "create_asr_backend", lambda *_: Backend())
    controller = voice_notes.VoiceNotesController(tmp_path, settings, lambda *_: [])
    raw, item = recording()
    try:
        controller.accept("ring-one", item, raw, True)
        wait_for(app, lambda: controller.canRetry)
        row, = controller.entries
        assert row["error"].startswith("转写失败") and row["audioAvailable"]
        assert calls == [1600] * 3
        controller.retryRecording(row["id"])
        assert not controller.canRetry
        assert controller.entries[0]["status"] == "正在转写…"
        wait_for(app, lambda: controller.entries[0]["transcript"] and not controller.entries[0]["status"])
        assert calls == [1600] * 6
        assert not controller.canRetry
        stored = json.loads((tmp_path / row["id"] / "note.json").read_text(encoding="utf-8"))
        assert stored["complete"] and stored["memo_items"] == []
    finally:
        controller.close()


def test_legacy_recording_backfill_uses_saved_transcript_and_late_date(tmp_path):
    app = QApplication.instance() or QApplication([])
    started = threading.Event()
    release = threading.Event()
    calls = []
    raw, item = recording()
    initial = voice_notes.VoiceNotesController(tmp_path, settings, lambda *_: [])
    initial.accept("ring-one", replace(item, start_unix_ms=0), raw, False)
    (row,) = initial.entries
    initial.close()
    note_path = tmp_path / row["id"] / "note.json"
    old = json.loads(note_path.read_text(encoding="utf-8"))
    old.update(transcript="明天下午三点发图。", summary="明天下午发图。", complete=True)
    note_path.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")

    def format_note(transcript, _settings, recorded_at):
        calls.append((transcript, recorded_at))
        started.set()
        assert release.wait(3)
        return [{"kind": "todo", "text": "发图", "due_at": None,
                 "date_text": "明天", "time_text": "下午三点"}]

    controller = voice_notes.VoiceNotesController(tmp_path, settings, format_note)
    try:
        controller.resume()
        assert started.wait(3)
        controller.accept("ring-one", item, raw, True)
        release.set()
        wait_for(app, lambda: controller.entries[0]["memoItems"])
        recorded_at = datetime.fromtimestamp(item.start_unix_ms / 1000).astimezone()
        row, = controller.entries
        assert row["recordedDate"] == recorded_at.date().isoformat()
        due = datetime.fromisoformat(row["memoItems"][0]["dueAt"])
        assert due.date() == recorded_at.date() + timedelta(days=1)
        assert due.hour == 15
        assert calls == [(old["transcript"], None)]
        stored = json.loads(note_path.read_text(encoding="utf-8"))
        assert stored["summary"] == old["summary"] and stored["memo_items"][0]["due_at"]
    finally:
        release.set()
        controller.close()


@pytest.mark.parametrize(("name", "interval", "tail"), [
    ("volcengine", 0.2, 0.125),
    ("streaming_sensevoice", 0.01, 0.01),
])
def test_recording_replay_matches_cloud_packet_duration(tmp_path, monkeypatch, name, interval, tail):
    path = tmp_path / "recording.wav"
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes((30 * 16000 + 2000) * 2))

    current_time = 0.0
    sent = []
    finished = []
    calls = []

    def advance(interval):
        nonlocal current_time
        current_time += interval
        return False

    class Backend:
        def set_session_context(self, context):
            calls.append(context)

        def start(self):
            calls.append("start")

        def feed(self, audio):
            sent.append((len(audio), current_time))
            advance(0.01)

        def finish(self, audio):
            finished.append((len(audio), current_time))
            return "转写结果"

        def abort(self):
            calls.append("abort")

    monkeypatch.setattr(voice_notes, "monotonic", lambda: current_time)
    monkeypatch.setattr(voice_notes, "asr_backend_kind", lambda _: "streaming")
    monkeypatch.setattr(voice_notes, "create_streaming_asr_backend", lambda *_: Backend())
    snapshots = iter([['星河计划'], ['小魏']])
    controller = voice_notes.VoiceNotesController(tmp_path, settings, lambda *_: [],
                                                  hotwords_provider=lambda: next(snapshots))
    monkeypatch.setattr(controller._closed, "wait", advance)
    try:
        assert controller._transcribe(path, name, ASRBackendSettings()) == "转写结果\n转写结果"
        if name == "volcengine":
            assert calls == [{"hotwords": ["星河计划"]}, "start", {"hotwords": ["小魏"]}, "start", "abort"]
        else:
            assert calls == ["start", "start", "abort"]
        assert [samples for samples, _ in sent] == [3200] * 150 + [2000]
        assert [timestamp for _, timestamp in sent] == pytest.approx([i * interval for i in range(151)])
        assert [samples for samples, _ in finished] == [480000, 2000]
        assert [timestamp for _, timestamp in finished] == pytest.approx([
            150 * interval, 150 * interval + tail,
        ])
    finally:
        controller.close()

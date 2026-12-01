import struct
import time
import wave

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


def test_voice_note_preserves_recording_and_retries_only_summary(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    calls = []

    class Backend:
        def transcribe(self, audio):
            calls.append(len(audio))
            return "周三和设计同学确认原型。"

    def summarize(transcript, _settings):
        if calls == [1600]:
            calls.append("summary unavailable")
            raise RuntimeError("offline")
        return transcript.replace("确认", "评审")

    monkeypatch.setattr(voice_notes, "asr_backend_kind", lambda _: "batch")
    monkeypatch.setattr(voice_notes, "create_asr_backend", lambda *_: Backend())
    settings = lambda: ("mock", ASRBackendSettings(), LLMSettings())
    controller = voice_notes.VoiceNotesController(tmp_path, settings, summarize)
    adpcm = struct.pack("<hBBH", 0, 0, 0, 1600) + bytes(800)
    raw = struct.pack("<IIH", 1, 500, len(adpcm)) + adpcm
    item = MicRecordingListItem(7, len(raw), 100, 500, 1_700_000_000_000, MIC_RECORD_FLAG_ADPCM)

    try:
        controller.accept("ring-one", item, raw, False)
        assert not controller.knows("ring-one", item)
        controller.accept("ring-one", item, raw, True)
        assert controller.knows("ring-one", item)
        wait_for(app, lambda: controller.canRetry)
        row, = controller.entries
        assert row["transcript"] == "周三和设计同学确认原型。"
        folder = tmp_path / row["id"]
        assert (folder / "recording.bin").read_bytes() == raw
        with wave.open(str(folder / "recording.wav"), "rb") as audio:
            assert (audio.getnchannels(), audio.getframerate(), audio.getnframes()) == (1, 16000, 1600)
        controller.retry()
        wait_for(app, lambda: controller.entries[0]["summary"] == "周三和设计同学评审原型。")
        assert calls == [1600, "summary unavailable"]
    finally:
        controller.close()

    restored = voice_notes.VoiceNotesController(tmp_path, settings, summarize)
    try:
        assert restored.knows("ring-one", item)
        assert not restored.knows("ring-two", item)
        assert restored.entries[0]["summary"] == "周三和设计同学评审原型。"
        assert not restored.canRetry
    finally:
        restored.close()

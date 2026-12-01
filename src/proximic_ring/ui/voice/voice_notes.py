from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import queue
import threading
import wave

from PySide6.QtCore import QObject, Property, Qt, Signal, Slot

from ...asr.factory import asr_backend_kind, create_asr_backend, create_streaming_asr_backend
from ...audio.pcm import decode_pcm16le


class VoiceNotesController(QObject):
    changed = Signal()
    syncStatusChanged = Signal()
    syncStatusRequested = Signal(str)
    playbackChanged = Signal()
    _imported = Signal(str)
    _progressed = Signal(str, bool)

    def __init__(self, root: Path, settings, summarize, parent=None, *, play_audio=None):
        super().__init__(parent)
        self._root = root.resolve()
        self._settings = settings
        self._summarize = summarize
        self._play_audio = play_audio
        self._lock = threading.Lock()
        self._notes = {}
        self._known = set()
        self._queued = set()
        self._jobs = queue.SimpleQueue()
        self._closed = threading.Event()
        self._worker = None
        self._sync_status = ""
        self._playing_id = ""
        self._playback_error_id = ""
        self._playback_error = ""
        for path in root.glob("*/note.json"):
            try:
                note = json.loads(path.read_text(encoding="utf-8"))
                if note["id"] == path.parent.name and (path.parent / "recording.bin").is_file():
                    self._remember(note)
            except (OSError, ValueError, TypeError, KeyError):
                continue
        self._imported.connect(self._queue_note, Qt.ConnectionType.QueuedConnection)
        self._progressed.connect(self._update_progress, Qt.ConnectionType.QueuedConnection)
        self.syncStatusRequested.connect(self.set_sync_status, Qt.ConnectionType.QueuedConnection)

    @staticmethod
    def _device_id(device):
        return sha256(device.encode()).hexdigest()[:24]

    def _remember(self, note):
        if note["catalogue_head"]:
            device_id = note["id"].split("-", 1)[0]
            self._known.add((device_id, note["recording_id"], note["bytes"],
                             note["recorded_ms"], note["uptime_ms"]))
        self._notes[note["id"]] = dict(note)

    def knows(self, device, item):
        key = (self._device_id(device), item.recording_id, item.bytes,
               item.start_unix_ms, item.start_uptime_ms)
        with self._lock:
            return key in self._known

    def accept(self, device, item, raw, catalogue_head):
        """Persist the original before acknowledging a download to the BLE loop."""
        note_id = f"{self._device_id(device)}-{item.recording_id}-{sha256(raw).hexdigest()[:24]}"
        note = {
            "id": note_id,
            "recording_id": item.recording_id,
            "bytes": item.bytes,
            "recorded_ms": item.start_unix_ms,
            "uptime_ms": item.start_uptime_ms,
            "duration_ms": item.duration_ms,
            "encode": item.encode,
            "catalogue_head": catalogue_head,
            "transcript": "",
            "summary": "",
            "complete": False,
            "error": "",
        }
        with self._lock:
            previous = self._notes.get(note_id)
            if previous is not None:
                if ((catalogue_head and not previous["catalogue_head"])
                        or (item.start_unix_ms and not previous["recorded_ms"])):
                    updated = {
                        **previous, "recorded_ms": item.start_unix_ms or previous["recorded_ms"],
                        "uptime_ms": item.start_uptime_ms, "duration_ms": item.duration_ms,
                        "catalogue_head": catalogue_head or previous["catalogue_head"],
                    }
                    self._save_note(updated)
                    if not self._closed.is_set():
                        self._progressed.emit(note_id, False)
                return
            folder = self._root / note_id
            folder.mkdir(parents=True, exist_ok=True)
            temporary = folder / "recording.bin.tmp"
            temporary.write_bytes(raw)
            temporary.replace(folder / "recording.bin")
            self._save_note(note)
        if not self._closed.is_set():
            self._imported.emit(note_id)

    def _save_note(self, note):
        previous = self._notes.get(note["id"])
        if previous is not None:
            if ((previous["recorded_ms"] and not note["recorded_ms"])
                    or (previous["catalogue_head"] and not note["catalogue_head"] and not note["recorded_ms"])):
                note.update(recorded_ms=previous["recorded_ms"], uptime_ms=previous["uptime_ms"],
                            duration_ms=previous["duration_ms"])
            note["catalogue_head"] = previous["catalogue_head"] or note["catalogue_head"]
        path = self._root / note["id"] / "note.json"
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(note, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)
        self._remember(note)

    @Property("QVariantList", notify=changed)
    def entries(self):
        with self._lock:
            notes = list(self._notes.values())
        # Use durable IDs to position earlier clips whose wall clock is unavailable.
        groups = {}
        for note in notes:
            groups.setdefault(note["id"].split("-", 1)[0], []).append(note)
        ranked = []
        for group in groups.values():
            timestamp = 0
            for note in sorted(group, key=lambda item: item["recording_id"], reverse=True):
                timestamp = note["recorded_ms"] or timestamp
                ranked.append((timestamp, note["recording_id"], note))
        rows = []
        for _, _, note in sorted(ranked, key=lambda item: item[:2], reverse=True):
            note_id = note["id"]
            recorded_at = ""
            if note["recorded_ms"] > 0:
                try:
                    recorded_at = datetime.fromtimestamp(note["recorded_ms"] / 1000).strftime("%Y-%m-%d %H:%M:%S")
                except (OSError, ValueError, OverflowError):
                    pass
            seconds = round(note["duration_ms"] / 1000)
            status = ""
            if note_id in self._queued:
                status = "正在生成摘要…" if note["transcript"] else "正在转写…"
            elif note["complete"] and not note["transcript"]:
                status = "未识别到文字"
            elif not note["complete"] and not note["error"]:
                status = "等待处理"
            rows.append({
                "id": note_id,
                "recordedAt": recorded_at or f"录音 #{note['recording_id'] + 1}",
                "duration": f"{seconds // 60}:{seconds % 60:02d}",
                "audioAvailable": self._audio_path(note_id).is_file(),
                "summary": note["summary"],
                "transcript": note["transcript"],
                "status": status,
                "error": "" if note_id in self._queued else note["error"],
            })
        return rows

    def _audio_path(self, note_id):
        return self._root / note_id / "recording.wav"

    def _note_for_audio_path(self, audio_path):
        if not audio_path:
            return ""
        path = Path(audio_path)
        note_id = path.parent.name
        with self._lock:
            return note_id if note_id in self._notes and path == self._audio_path(note_id) else ""

    @Property(str, notify=playbackChanged)
    def playingId(self):
        return self._playing_id

    @Property(str, notify=playbackChanged)
    def playbackErrorId(self):
        return self._playback_error_id

    @Property(str, notify=playbackChanged)
    def playbackError(self):
        return self._playback_error

    @Slot(str)
    def playRecording(self, note_id):
        if not note_id or self._play_audio is None:
            return
        path = self._audio_path(note_id)
        if self._note_for_audio_path(str(path)) != note_id:
            return
        self._set_playback_error("", "")
        try:
            if path.resolve(strict=True) != path or not path.is_file():
                raise ValueError("invalid recording path")
        except (OSError, RuntimeError, ValueError):
            self._set_playback_error(note_id, "录音文件无法读取")
            return
        self._play_audio(path)

    def set_playing_path(self, audio_path):
        note_id = self._note_for_audio_path(audio_path)
        if note_id != self._playing_id:
            self._playing_id = note_id
            self.playbackChanged.emit()

    def playback_failed(self, audio_path):
        note_id = self._note_for_audio_path(audio_path)
        if note_id:
            self._set_playback_error(note_id, "录音播放失败，请重试")

    def _set_playback_error(self, note_id, message):
        if (note_id, message) != (self._playback_error_id, self._playback_error):
            self._playback_error_id, self._playback_error = note_id, message
            self.playbackChanged.emit()

    @Property(str, notify=syncStatusChanged)
    def statusMessage(self):
        return self._sync_status

    @Property(bool, notify=syncStatusChanged)
    def statusWarning(self):
        return bool(self._sync_status and "失败" in self._sync_status)

    @Slot(str)
    def set_sync_status(self, status):
        if self._sync_status != status:
            self._sync_status = status
            self.syncStatusChanged.emit()

    @Property(bool, notify=changed)
    def canRetry(self):
        with self._lock:
            return any(note["error"] and note_id not in self._queued
                       for note_id, note in self._notes.items())

    def resume(self):
        with self._lock:
            pending = [note_id for note_id, note in self._notes.items()
                       if not note["complete"] and not note["error"]]
        for note_id in pending:
            self._queue_note(note_id)

    @Slot()
    def retry(self):
        with self._lock:
            failed = [note_id for note_id, note in self._notes.items() if note["error"]]
        for note_id in failed:
            self._queue_note(note_id)

    @Slot(str)
    def _queue_note(self, note_id):
        if self._closed.is_set() or note_id in self._queued:
            return
        self._queued.add(note_id)
        self._jobs.put((note_id, self._settings()))
        if self._worker is None:
            self._worker = threading.Thread(target=self._run, name="RingoVoiceNotes", daemon=True)
            self._worker.start()
        self.changed.emit()

    @Slot(str, bool)
    def _update_progress(self, note_id, finished):
        if finished:
            self._queued.discard(note_id)
        self.changed.emit()

    def close(self):
        if self._closed.is_set():
            return
        self._closed.set()
        self._jobs.put(None)

    def _run(self):
        while not self._closed.is_set():
            job = self._jobs.get()
            if job is None or self._closed.is_set():
                return
            note_id, settings = job
            try:
                self._process(note_id, *settings)
            except OSError as exc:
                with self._lock:
                    self._notes[note_id] = {**self._notes[note_id], "error": "语音随记保存失败，请重试"}
                print(f"[voice-notes] 保存失败：{type(exc).__name__}")
            if not self._closed.is_set():
                self._progressed.emit(note_id, True)

    def _process(self, note_id, backend_name, asr_settings, llm_settings):
        with self._lock:
            note = dict(self._notes[note_id])
        note["error"] = ""
        if not note["transcript"]:
            error = "录音解码失败，请重试"
            try:
                audio_path = self._export_audio(note)
                if self._closed.is_set():
                    return
                self._progressed.emit(note_id, False)
                error = "转写失败，请检查语音识别设置后重试"
                note["transcript"] = self._transcribe(audio_path, backend_name, asr_settings)
            except Exception as exc:
                note["error"] = error
                print(f"[voice-notes] {error}：{type(exc).__name__}")
            if self._closed.is_set():
                return
            with self._lock:
                self._save_note(note)
            self._progressed.emit(note_id, False)

        if note["transcript"] and not self._closed.is_set():
            try:
                note["summary"] = self._summarize(note["transcript"], llm_settings)
            except Exception as exc:
                note["error"] = "摘要生成失败，请检查文本模型设置后重试"
                print(f"[voice-notes] 摘要生成失败：{type(exc).__name__}")
        if self._closed.is_set():
            return
        note["complete"] = not note["error"]
        with self._lock:
            self._save_note(note)

    def _export_audio(self, note):
        from ring_python_sdk.audio.recording import iter_mic_recording_pcm

        target = self._audio_path(note["id"])
        folder = target.parent
        if target.is_file():
            return target
        raw = (folder / "recording.bin").read_bytes()
        temporary = folder / "recording.wav.tmp"
        with wave.open(str(temporary), "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            for pcm in iter_mic_recording_pcm(raw, note["encode"]):
                wav.writeframesraw(pcm)
        temporary.replace(target)
        return target

    def _transcribe(self, path, name, settings):
        streaming = asr_backend_kind(name) == "streaming"
        create = create_streaming_asr_backend if streaming else create_asr_backend
        with wave.open(str(path), "rb") as wav:
            if not wav.getnframes() or self._closed.is_set():
                return ""
            backend = create(name, settings)
            try:
                set_cancel_event = getattr(backend, "set_cancel_event", None)
                if callable(set_cancel_event):
                    set_cancel_event(self._closed)
                results = []
                # Keep each recognition session bounded for the real-time backends.
                while not self._closed.is_set() and (pcm := wav.readframes(30 * 16000)):
                    part = decode_pcm16le(pcm)
                    if streaming:
                        backend.start()
                        if name != "funasr_nano":
                            for offset in range(0, part.size, 3200):
                                if self._closed.is_set():
                                    return ""
                                backend.feed(part[offset:offset + 3200])
                        text = backend.finish(part)
                    else:
                        text = backend.transcribe(part)
                    if text and text.strip():
                        results.append(text.strip())
                return "\n".join(results)
            finally:
                cleanup = getattr(backend, "abort", None) or getattr(backend, "close", None)
                if callable(cleanup):
                    cleanup()

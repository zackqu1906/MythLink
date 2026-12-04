"""Reusable recognition runtime used by the customer UI.

The CLI remains the diagnostic entry point.  This module supplies the same
Ring/ProxiMic/ASR chain with cooperative start/stop and event callbacks so a UI
does not need to spawn or scrape a terminal process.
"""

from __future__ import annotations

from argparse import Namespace
from collections import deque
import ctypes
from dataclasses import dataclass, field, replace
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import TYPE_CHECKING, Callable

import numpy as np

from ..asr import ASRBackendCache
from ..audio import MicrophoneSource, RingAudioSource
from ..audio.microphone import SYSTEM_DEFAULT_MICROPHONE
from ..audio.reconfiguration import AudioInputPipeline
from ..audio.live_audio_settings import LiveAudioSettings
from ..cli import _build_detector, _build_session_controller
from .detection.events import Stage2Event
from .hotwords import ASR_HOTWORD_BACKENDS
from ..gestures.gesture_settings import BoundGestureEvent, GestureBindings
from .runner import format_event

if TYPE_CHECKING:
    from ring_python_sdk.core.mic_recording import MicRecordingListItem


# ``ctypes.wintypes`` is not portable: importing it on macOS raises
# ``ValueError: _type_ 'v' not supported`` before the UI can create a window.
# Keep every Win32-only import behind the same platform guard as its use.
if os.name == "nt":
    from ctypes import wintypes


WINDOWS_DESKTOP_INPUT_SUPPORTED = os.name == "nt"
DESKTOP_TEXT_INJECTION_SUPPORTED = (
    WINDOWS_DESKTOP_INPUT_SUPPORTED or sys.platform == "darwin"
)
ASR_GAIN_DB_MIN = 0.0
ASR_GAIN_DB_MAX = 12.0
ASR_GAIN_DB_DEFAULT = 0.0
IMU_SAMPLE_RATE_HZ = 50
GESTURE_STATUS_INTERVAL_S = 5.0
GESTURE_HEALTH_INTERVAL_S = 0.1
GESTURE_HEALTH_HEARTBEAT_S = 1.0
IMU_BUFFER_SECONDS = 45.0
IMU_LEAD_IN_MS = 300.0
_ASR_CONTEXT_CAPTURE_MAX_CHARS = 1600


def _gesture_health_status(stats: dict, failed: bool = False) -> str:
    if failed or stats.get("error"):
        return "error"
    # Firmware sends confirmed events only. Silence is normal, not a stalled
    # inference stream. START readiness and link health govern availability.
    return "running" if stats.get("stream_ready") else "starting"


class _ReadOnlyContextClipboard:
    """Fail closed if a context read ever tries to disturb the clipboard."""

    @staticmethod
    def _unsupported(*_args, **_kwargs):
        raise RuntimeError("ASR context capture forbids clipboard access")

    snapshot = _unsupported
    restore = _unsupported
    set_text = _unsupported
    text = _unsupported


def _context_target_key(target: object) -> str:
    accessibility_id = str(getattr(target, "accessibility_id", "") or "")
    uia_control = getattr(target, "uia_control", None)
    control_handle = int(getattr(target, "control_handle", 0) or 0)
    if accessibility_id:
        control_identity = accessibility_id
    elif uia_control is not None:
        control_identity = "uia:" + ".".join(
            str(value) for value in getattr(uia_control, "runtime_id", ())
        )
    elif control_handle:
        control_identity = f"control:{control_handle}"
    elif (
        int(getattr(target, "screen_width", 0) or 0) > 0
        and int(getattr(target, "screen_height", 0) or 0) > 0
    ):
        control_identity = ":".join(
            (
                "bounds",
                str(int(getattr(target, "screen_x", 0) or 0)),
                str(int(getattr(target, "screen_y", 0) or 0)),
                str(int(getattr(target, "screen_width", 0) or 0)),
                str(int(getattr(target, "screen_height", 0) or 0)),
            )
        )
    else:
        control_identity = "unresolved"
    return ":".join(
        (
            str(int(getattr(target, "process_id", 0) or 0)),
            str(int(getattr(target, "window_handle", 0) or 0)),
            control_identity,
        )
    )


def _context_error_reason(prefix: str, exc: BaseException) -> str:
    detail = "_".join(str(exc).split())[:160]
    suffix = f":{detail}" if detail else ""
    return f"{prefix}:{type(exc).__name__}{suffix}"


def _with_hotwords(context_provider, hotwords_provider):
    """Read an immutable vocabulary snapshot per utterance, even without editor context."""
    def capture():
        try:
            context = dict(context_provider() or {}) if context_provider is not None else {}
        except Exception:
            context = {"status": "unavailable", "source": "input_method", "reason": "context_unavailable"}
        try:
            context["hotwords"] = list(hotwords_provider())
        except Exception:
            context["hotwords"] = []
        return context
    return capture


def _asr_context_provider(backend, ime_context_provider, hotwords_provider):
    context = _volcengine_context_provider(ime_context_provider) if backend == "volcengine" else None
    if hotwords_provider is not None and backend in ASR_HOTWORD_BACKENDS:
        return _with_hotwords(context, hotwords_provider)
    return context


def _volcengine_context_provider(
    ime_context_provider: Callable[[], dict[str, object]] | None = None,
) -> Callable[[], dict[str, object]]:
    """Read IME context on macOS; Windows retains its read-only UIA adapter."""
    if sys.platform == "darwin":
        if ime_context_provider is not None:
            return ime_context_provider
        return lambda: {
            "status": "unavailable", "source": "input_method",
            "reason": "input_method_not_connected",
        }

    adapter = None

    def capture() -> dict[str, object]:
        nonlocal adapter
        if not DESKTOP_TEXT_INJECTION_SUPPORTED:
            return {
                "status": "unavailable",
                "source": "focused_text",
                "reason": "platform_unsupported",
            }
        target = None
        try:
            if adapter is None:
                from ..desktop.desktop_target import WindowsDesktopTextTarget

                adapter = WindowsDesktopTextTarget(_ReadOnlyContextClipboard())
            target = adapter.capture_reference()
            # Context capture is deliberately observation-only.  It never
            # falls back to Select-All/Copy, so it cannot move the caret,
            # replace a selection, or modify the user's clipboard.
            context_observer = getattr(adapter, "observe_context_text", None)
            if callable(context_observer):
                snapshot = context_observer(
                    target,
                    max_chars=_ASR_CONTEXT_CAPTURE_MAX_CHARS,
                )
            else:
                snapshot = adapter.observe_text(target)
            full_text = str(snapshot.text or "").rstrip()
        except BaseException as exc:
            reason = _context_error_reason("focused_text_unreadable", exc)
            result = {
                "status": "unavailable",
                "source": "focused_text",
                "reason": reason,
            }
            accessibility_probe = str(
                getattr(
                    adapter,
                    "last_context_accessibility_probe",
                    "",
                )
                or ""
            )
            if accessibility_probe:
                result["ax_manual_accessibility"] = accessibility_probe
            if target is not None:
                result["target_key"] = _context_target_key(target)
                result["application"] = str(
                    getattr(target, "process_name", "")
                    or getattr(target, "window_title", "")
                    or "unknown"
                )
            return result
        application = str(
            getattr(target, "process_name", "")
            or getattr(target, "window_title", "")
            or "unknown"
        )
        observed_source_char_count = getattr(
            adapter, "last_context_source_char_count", None
        )
        source_char_count = (
            max(len(full_text), int(observed_source_char_count))
            if isinstance(observed_source_char_count, int)
            and observed_source_char_count >= 0
            else len(full_text)
        )
        if not full_text:
            result = {
                "status": "empty",
                "source": "focused_text",
                "reason": "empty_focused_text",
                "source_char_count": 0,
                "target_key": _context_target_key(target),
                "application": application,
            }
        else:
            result = {
                "status": "captured",
                "source": "focused_text",
                "text": full_text[-_ASR_CONTEXT_CAPTURE_MAX_CHARS:],
                "source_char_count": source_char_count,
                "target_key": _context_target_key(target),
                "application": application,
            }
        read_method = str(getattr(adapter, "last_context_read_method", "") or "")
        if read_method:
            result["read_method"] = read_method
        accessibility_probe = str(
            getattr(
                adapter,
                "last_context_accessibility_probe",
                "",
            )
            or ""
        )
        if accessibility_probe:
            result["ax_manual_accessibility"] = accessibility_probe
        return result

    return capture


class _ImuSampleBuffer:
    """Bounded, thread-safe bridge from BLE callbacks to utterance records."""

    def __init__(
        self,
        *,
        sample_rate_hz: int = IMU_SAMPLE_RATE_HZ,
        buffer_seconds: float = IMU_BUFFER_SECONDS,
    ) -> None:
        self.sample_rate_hz = int(sample_rate_hz)
        self._max_age_ns = int(float(buffer_seconds) * 1_000_000_000)
        self._rows: deque[dict] = deque()
        self._lock = threading.Lock()

    def append(self, row: dict) -> None:
        received_ns = int(row["host_monotonic_ns"])
        cutoff_ns = received_ns - self._max_age_ns
        with self._lock:
            self._rows.append(dict(row))
            while self._rows and int(
                self._rows[0]["host_monotonic_ns"]
            ) < cutoff_ns:
                self._rows.popleft()

    @staticmethod
    def _device_clock_offset_ms(rows: list[dict]) -> float | None:
        """Map Ring uptime to host time using the last sample of each BLE packet."""
        packet_tails: dict[int, dict] = {}
        fallback: list[dict] = []
        for row in rows:
            if "device_uptime_ms" not in row or "host_monotonic_ns" not in row:
                continue
            fallback.append(row)
            packet_seq = row.get("packet_seq")
            if packet_seq is None:
                continue
            key = int(packet_seq)
            current = packet_tails.get(key)
            if current is None or float(row["device_uptime_ms"]) > float(
                current["device_uptime_ms"]
            ):
                packet_tails[key] = row
        anchors = list(packet_tails.values()) or fallback
        if not anchors:
            return None
        offsets = [
            int(row["host_monotonic_ns"]) / 1_000_000
            - float(row["device_uptime_ms"])
            for row in anchors
        ]
        return float(np.median(offsets))

    def slice_for_audio(
        self,
        *,
        audio_start_monotonic_ns: int,
        audio_end_monotonic_ns: int,
    ) -> tuple[list[dict], dict]:
        start_ms = int(audio_start_monotonic_ns) / 1_000_000
        end_ms = int(audio_end_monotonic_ns) / 1_000_000
        lower_ms = start_ms - IMU_LEAD_IN_MS
        with self._lock:
            buffered = [dict(row) for row in self._rows]
        clock_offset_ms = self._device_clock_offset_ms(buffered)
        alignment_method = (
            "device_uptime_packet_tail_v2"
            if clock_offset_ms is not None
            else "host_receive_fallback_v2" if buffered else "unavailable"
        )
        aligned: list[tuple[dict, float]] = []
        for row in buffered:
            if clock_offset_ms is not None and row.get("device_uptime_ms") is not None:
                sample_host_ms = float(row["device_uptime_ms"]) + clock_offset_ms
            else:
                alignment_method = "host_receive_fallback_v2"
                sample_host_ms = int(row["host_monotonic_ns"]) / 1_000_000
            if lower_ms <= sample_host_ms <= end_ms:
                aligned.append((row, sample_host_ms))

        selected: list[dict] = []
        for row, sample_host_ms in aligned:
            compact = {
                "relative_to_audio_start_ms": round(sample_host_ms - start_ms, 3),
            }
            if row.get("accel_ms2") is not None:
                compact["accel_ms2"] = row["accel_ms2"]
            if row.get("gyro_dps") is not None:
                compact["gyro_dps"] = row["gyro_dps"]
            selected.append(compact)

        sample_indexes = sorted(
            {
                int(row["sample_index"])
                for row, _sample_host_ms in aligned
                if row.get("sample_index") is not None
            }
        )
        dropped_samples = 0
        if len(sample_indexes) >= 2:
            dropped_samples = max(
                0,
                sample_indexes[-1] - sample_indexes[0] + 1 - len(sample_indexes),
            )
        return selected, {
            "sample_rate_hz": self.sample_rate_hz,
            "dropped_samples": dropped_samples,
            "alignment_method": alignment_method,
        }


def apply_asr_gain(audio_16k: object, gain_db: float) -> np.ndarray:
    """Apply bounded ASR-only gain without changing detector input or timing."""

    gain_db = float(gain_db)
    if not np.isfinite(gain_db):
        raise ValueError("ASR gain must be finite")
    if not ASR_GAIN_DB_MIN <= gain_db <= ASR_GAIN_DB_MAX:
        raise ValueError(
            f"ASR gain must be between {ASR_GAIN_DB_MIN:g} and "
            f"{ASR_GAIN_DB_MAX:g} dB"
        )
    audio = np.asarray(audio_16k, dtype=np.float32).reshape(-1)
    if gain_db == 0.0 or not audio.size:
        return audio
    scale = np.float32(10.0 ** (gain_db / 20.0))
    return np.clip(audio * scale, -1.0, 1.0).astype(np.float32, copy=False)


def normalize_funasr_nano_hotwords(value: str) -> tuple[str, ...]:
    """Normalize UI-friendly separators and remove duplicate Nano hotwords."""

    words: list[str] = []
    seen: set[str] = set()
    for item in re.split(r"[,，;；\r\n]+", str(value or "")):
        word = item.strip()
        identity = word.casefold()
        if not word or identity in seen:
            continue
        seen.add(identity)
        words.append(word)
    return tuple(words)


class SilentTranscriptOverlay:
    """Disable the legacy Tk preview when QML owns the transcript overlay."""

    def show_partial(self, _text: str) -> None:
        return None

    def show_final(self, _text: str) -> None:
        return None

    def show_error(self, _message: str) -> None:
        return None

    def close(self) -> None:
        return None


def external_window_has_focus() -> bool:
    """Return false when the foreground window belongs to this UI process."""
    if os.name != "nt":
        return True
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.argtypes = ()
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = (
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    )
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    foreground = user32.GetForegroundWindow()
    if not foreground:
        return False
    process_id = wintypes.DWORD()
    user32.GetWindowThreadProcessId(foreground, ctypes.byref(process_id))
    return process_id.value != os.getpid()


@dataclass(frozen=True)
class RuntimeSettings:
    ring_name: str = "Ringo"
    ring_selector: str | None = None
    ring_device: object | None = None
    ring_timeout_s: float = 8.0
    # Public 1.4.0 firmware supplies independent ADPCM blocks; consumers get PCM16.
    encoding: str = "adpcm"
    data_dir: Path = Path("data")
    audio_source: str = "ring"
    microphone_device: str = ""  # Empty means explicitly auto-detect DJI only.
    speech_control_mode: str = "proximity"

    detector_model: Path | None = None
    stage1_threshold: float = 0.005
    stage2_threshold: float | None = None
    stage2_delay_s: float = 0.30
    stage2_active_interval_s: float = 0.20

    asr_backend: str = "streaming_sensevoice"
    asr_model: str = "iic/SenseVoiceSmall"
    asr_device: str = "cpu"
    asr_language: str = "zh"
    streaming_sensevoice_repo: Path | None = None
    funasr_nano_repo: Path | None = None
    funasr_nano_hotwords: str = ""
    asr_gain_db: float = ASR_GAIN_DB_DEFAULT

    asr_pre_roll_s: float = 1.0
    asr_end_rejects: int = 5
    asr_stage1_inactivity_s: float = 1.25
    asr_min_duration_s: float = 0.40
    asr_max_duration_s: float = 15.0
    # The desktop UI opts into tap; headless/offline callers keep auto END.
    asr_end_on_tap: bool = False
    gesture_bindings: GestureBindings = GestureBindings()

    desktop_output: bool = WINDOWS_DESKTOP_INPUT_SUPPORTED
    push_to_talk: bool = WINDOWS_DESKTOP_INPUT_SUPPORTED
    # Passed only to the selected online ASR backend.  Environment-variable
    # lookup inside that backend remains available for CLI compatibility.
    asr_api_key: str = field(default="", repr=False)
    # Dataset capture is optional. Gesture consumers independently request IMU.
    collect_imu: bool = False
    imu_sample_rate_hz: int = IMU_SAMPLE_RATE_HZ
    ring_mic_on_demand: bool = False

    bailian_api_host: str = ""
    ring_family: str = ""

    def validate_voice_configuration(self) -> None:
        """Voice configuration must not gate the physical Ring connection."""
        if self.speech_control_mode != "gesture" and self.detector_model is not None and not self.detector_model.is_file():
            raise ValueError(f"检测模型不存在：{self.detector_model}")
        if (self.asr_backend == "streaming_sensevoice" and self.streaming_sensevoice_repo is not None
                and not self.streaming_sensevoice_repo.is_dir()):
            raise ValueError(f"streaming-sensevoice 目录不存在：{self.streaming_sensevoice_repo}")
        if self.asr_backend == "funasr_nano":
            if self.funasr_nano_repo is None:
                raise ValueError("Fun-ASR-Nano 必须配置 Fun-ASR-main 目录")
            if not (self.funasr_nano_repo / "model.py").is_file():
                raise ValueError(f"Fun-ASR 目录中没有 model.py：{self.funasr_nano_repo}")

    def to_namespace(self) -> Namespace:
        if self.audio_source not in {"ring", "microphone"}:
            raise ValueError("未知音频来源")
        if self.speech_control_mode not in {"proximity", "gesture"}:
            raise ValueError("未知语音启停方式")
        backend = self.asr_backend.strip().lower().replace("-", "_")
        model_entry = f"{backend}={self.asr_model}" if self.asr_model else None
        hotwords = normalize_funasr_nano_hotwords(self.funasr_nano_hotwords)
        if backend == "streaming_sensevoice":
            # The QML flow already receives stable streaming text. Flushing
            # that session is much faster than decoding the whole utterance a
            # second time after the detector has ended it.
            asr_options = ["streaming_sensevoice.final_redecode=false"]
        elif backend == "funasr_nano":
            asr_options = ["funasr_nano.final_redecode=false"]
            if hotwords:
                asr_options.append(
                    f"funasr_nano.hotwords={','.join(hotwords)}"
                )
        elif backend in {"volcengine", "bailian"}:
            asr_options = []
            if self.asr_api_key.strip():
                asr_options.append(f"{backend}.api_key={self.asr_api_key.strip()}")
            if backend == "bailian" and self.bailian_api_host.strip():
                asr_options.append(f"bailian.api_host={self.bailian_api_host.strip()}")
        else:
            asr_options = None
        return Namespace(
            command="ring",
            name=self.ring_name,
            selector=self.ring_selector or None,
            device=self.ring_device,
            timeout=self.ring_timeout_s,
            encoding=self.encoding,
            data_dir=self.data_dir,
            model=self.detector_model,
            stage1_threshold=self.stage1_threshold,
            stage2_threshold=self.stage2_threshold,
            stage2_delay=self.stage2_delay_s,
            stage2_active_interval=self.stage2_active_interval_s,
            show_stage1=False,
            asr=[backend],
            asr_model=[model_entry] if model_entry else None,
            asr_device=self.asr_device,
            asr_language=self.asr_language,
            asr_option=asr_options or None,
            sensevoice_repo=None,
            streaming_sensevoice_repo=(
                self.streaming_sensevoice_repo
                if backend == "streaming_sensevoice"
                else None
            ),
            funasr_nano_repo=(
                self.funasr_nano_repo if backend == "funasr_nano" else None
            ),
            asr_pre_roll=self.asr_pre_roll_s,
            asr_end_rejects=self.asr_end_rejects,
            asr_stage1_inactivity=self.asr_stage1_inactivity_s,
            asr_min_duration=self.asr_min_duration_s,
            asr_max_duration=self.asr_max_duration_s,
            asr_end_on_tap=self.asr_end_on_tap or self.speech_control_mode == "gesture",
            asr_start_on_gesture=self.speech_control_mode == "gesture",
            disable_proximic_detector=False,
            direct_asr_session_duration=5.0,
            asr_partial_min_interval=0.0,
            desktop_output=self.desktop_output,
            desktop_output_backend=backend if self.desktop_output else None,
            push_to_talk=self.push_to_talk and self.speech_control_mode != "gesture",
        )


class RecognitionRuntime:
    def __init__(
        self,
        settings: RuntimeSettings,
        *,
        asr_backend_cache: ASRBackendCache | None = None,
    ) -> None:
        self.settings = settings
        self.asr_backend_cache = asr_backend_cache

    def run(
        self,
        disconnect_event: threading.Event,
        recognition_event: threading.Event,
        *,
        cancel_utterance_event: threading.Event | None = None,
        finish_utterance_event: threading.Event | None = None,
        on_update: Callable[[object], None],
        on_state: Callable[[str], None],
        on_connected: Callable[[], None],
        on_disconnected: Callable[[], None],
        on_started: Callable[[], None],
        on_stopping: Callable[[], None] | None = None,
        on_push_to_talk: Callable[[bool], None] | None = None,
        on_session_started: Callable[[int], None] | None = None,
        on_session_ended: Callable[[], None] | None = None,
        on_asr_context: Callable[[int, dict[str, object]], None] | None = None,
        on_raw_audio: Callable[[int, object], None] | None = None,
        on_raw_imu: Callable[[int, object, dict], None] | None = None,
        on_gesture: Callable[[object], None] | None = None,
        on_gesture_detected: Callable[[object], None] | None = None,
        firmware_gesture_epoch: Callable[[], object | None] | None = None,
        on_gesture_health: Callable[[bool], None] | None = None,
        on_battery: Callable[
            [int | None, int | None, int | None], None
        ]
        | None = None,
        ime_context_provider: Callable[[], dict[str, object]] | None = None,
        asr_hotwords_provider: Callable[[], list[str]] | None = None,
        prepare_gesture_start: Callable[[Callable[[bool], None] | None], None] | None = None,
        asr_gain_db_provider: Callable[[], float] | None = None,
        stage1_threshold_provider: Callable[[], float] | None = None,
        gesture_bindings_provider: Callable[[], GestureBindings] | None = None,
        allow_immediate_end_tap: Callable[[], bool] | None = None,
        automatic_routing_provider: Callable[[], bool] | None = None,
        gesture_filter: Callable[[object, bool], bool] | None = None,
        utterance_commands=None,
        audio_settings: LiveAudioSettings | None = None,
        on_ring_source: Callable[[object], None] | None = None,
        recording_observer: Callable[[str, MicRecordingListItem, bytes, bool], None] | None = None,
        recording_known: Callable[[str, MicRecordingListItem], bool] | None = None,
        recording_status: Callable[[str], None] | None = None,
        on_audio_configuring: Callable[[], None] | None = None,
        on_audio_configured: Callable[[object, str], None] | None = None,
        defer_voice: bool = False,
        retry_voice_event: threading.Event | None = None,
        voice_settings_provider: Callable[[], RuntimeSettings] | None = None,
        on_voice_availability: Callable[[str], None] | None = None,
        on_asr_download: Callable[[tuple[int, int] | None], None] | None = None,
        on_voice_start_requested: Callable[[], None] | None = None,
        practice_active: Callable[[], bool] | None = None,
        practice_audio_consumer: Callable[[object, bool], bool] | None = None,
        on_practice_audio_error: Callable[[str], None] | None = None,
    ) -> None:
        is_r1 = self.settings.ring_family == "R1"
        if is_r1:
            self.settings = replace(self.settings, audio_source="microphone",
                                    microphone_device=self.settings.microphone_device or SYSTEM_DEFAULT_MICROPHONE)
        args = self.settings.to_namespace()
        if audio_settings is not None:
            # A live pipeline owns the Windows hold hook so switching back to
            # gesture mode releases Right Alt instead of leaving it consumed.
            args.push_to_talk = False
        gesture_control = self.settings.speech_control_mode == "gesture"
        end_on_gesture = bool(args.asr_end_on_tap)
        selected_backend = self.settings.asr_backend.strip().lower().replace(
            "-", "_"
        )
        asr_context_provider = _asr_context_provider(selected_backend, ime_context_provider, asr_hotwords_provider)
        # Optional dataset IMU collection is independent of firmware gestures.
        imu_hz = self.settings.imu_sample_rate_hz
        imu_buffer = (
            _ImuSampleBuffer(sample_rate_hz=imu_hz)
            if self.settings.collect_imu and on_raw_imu is not None
            else None
        )
        source = RingAudioSource(
            name_keyword=args.name,
            selector=args.selector,
            device=args.device,
            timeout_s=args.timeout,
            cancel_event=disconnect_event,
            encoding=args.encoding,
            data_root=args.data_dir,
            imu_observer=imu_buffer.append if imu_buffer is not None else None,
            battery_observer=on_battery,
            imu_hz=imu_hz,
            **({"recording_observer": recording_observer, "recording_known": recording_known,
                "recording_status": recording_status} if recording_observer is not None and not is_r1 else {}),
            **({"audio_enabled": False} if defer_voice or self.settings.audio_source == "microphone"
               or self.settings.ring_mic_on_demand else {}),
            **({"ring_family": "R1", "pairing_observer": lambda: on_state("请确认系统蓝牙配对")}
               if is_r1 else {}),
        )
        microphone = (
            MicrophoneSource(selection=self.settings.microphone_device)
            if self.settings.audio_source == "microphone" else None
        )
        audio_source = microphone if microphone is not None else source
        gesture_worker = None
        gestures_enabled = threading.Event()
        gesture_error_reported = False
        next_gesture_status_at = 0.0
        detector = None
        controller = None
        watcher_done = threading.Event()
        connection_attempted = threading.Event()
        source_disconnected = threading.Event()
        stopping_reported = False
        stopping_lock = threading.Lock()
        source_close_lock = threading.Lock()
        audio_change_lock = threading.Lock()
        input_pipeline = None

        def report_voice_unavailable(error):
            recognition_event.clear()
            detail = (str(error).strip() or type(error).__name__)[:1000]
            on_state(f"[VOICE_UNAVAILABLE] {detail}")
            if on_voice_availability is not None:
                on_voice_availability(detail)

        def release_voice(error):
            nonlocal controller, detector, microphone
            with audio_change_lock:
                recognition_event.clear()
                old_controller, controller = controller, None
                detector = None
            if input_pipeline is not None:
                input_pipeline.close()
                input_pipeline.controller = input_pipeline.detector = None
            elif microphone is not None:
                microphone.close()
            microphone = None
            if old_controller is not None:
                abort = getattr(old_controller, "abort", None)
                if callable(abort):
                    abort()
                old_controller.close()
            report_voice_unavailable(error)

        def load_voice(*, retry=False):
            nonlocal args, detector, controller, gesture_control, end_on_gesture, asr_context_provider
            try:
                if retry:
                    settings = voice_settings_provider() if voice_settings_provider is not None else self.settings
                    if input_pipeline is not None:
                        configuration = input_pipeline.configuration
                        settings = replace(settings, audio_source=configuration.audio_source,
                                           microphone_device=configuration.microphone_device,
                                           speech_control_mode=configuration.speech_control_mode)
                    self.settings = settings
                mic_unavailable = getattr(source, "microphone_unavailable_reason", "")
                if self.settings.audio_source == "ring" and mic_unavailable:
                    report_voice_unavailable(mic_unavailable)
                    return False
                if not retry:
                    # Heavy model startup can starve BLE callbacks while MIC is streaming.
                    on_state("设备已连接，保持麦克风关闭并加载模型…")
                self.settings.validate_voice_configuration()
                args = self.settings.to_namespace()
                if audio_settings is not None:
                    args.push_to_talk = False
                gesture_control = self.settings.speech_control_mode == "gesture"
                end_on_gesture = bool(args.asr_end_on_tap)
                asr_context_provider = _asr_context_provider(args.asr[0], ime_context_provider, asr_hotwords_provider)
                if gesture_control:
                    on_state("纯手势启停：已跳过近点检测模型")
                    detector = None
                else:
                    on_state("正在加载 ProxiMic 检测模型…")
                    detector = _build_detector(args)
                if disconnect_event.is_set() or source.error is not None:
                    return False
                on_state(f"正在加载语音模型 {args.asr[0]}…")
                controller = _build_session_controller(
                    args, detector, streaming_observer=on_update,
                    desktop_overlay=SilentTranscriptOverlay(), on_state=on_state,
                    on_asr_download=on_asr_download,
                    show_streaming_console=False,
                    push_to_talk_observer=(lambda active: on_push_to_talk(active) if not gesture_control else None)
                        if on_push_to_talk is not None else None,
                    desktop_should_inject=external_window_has_focus,
                    backend_cache=self.asr_backend_cache,
                    raw_audio_observer=publish_raw_utterance if on_raw_audio is not None or on_raw_imu is not None else None,
                    raw_session_start_observer=session_started, session_end_observer=session_ended,
                    asr_context_provider=asr_context_provider, asr_context_observer=on_asr_context,
                )
                return True
            except Exception as exc:
                detector = controller = None
                if not disconnect_event.is_set() and source.error is None:
                    report_voice_unavailable(exc)
                return False

        def current_microphone():
            return input_pipeline.microphone if input_pipeline is not None else microphone

        def session_started(session_id):
            if audio_settings is not None:
                audio_settings.allowed.clear()
            if on_session_started is not None:
                on_session_started(session_id)

        def session_ended():
            # Close eligibility on this producer thread, before the queued GUI
            # state update can run. A final/edit must finish before reconfigure.
            if audio_settings is not None:
                audio_settings.allowed.clear()
            if on_session_ended is not None:
                on_session_ended()

        def publish_raw_utterance(session_id: int, audio_16k: object) -> None:
            audio = np.asarray(audio_16k, dtype=np.float32).reshape(-1)
            duration_ns = int(audio.size * 1_000_000_000 / 16_000)
            controller_start_ns = getattr(
                controller, "audio_start_monotonic_ns", None
            )
            audio_start_ns = int(
                controller_start_ns
                if controller_start_ns is not None
                else time.monotonic_ns() - duration_ns
            )
            audio_end_ns = audio_start_ns + duration_ns
            if on_raw_audio is not None:
                on_raw_audio(session_id, audio_16k)
            if on_raw_imu is None or imu_buffer is None:
                return
            rows, metadata = imu_buffer.slice_for_audio(
                audio_start_monotonic_ns=audio_start_ns,
                audio_end_monotonic_ns=audio_end_ns,
            )
            imu_error = getattr(source, "imu_error", None)
            metadata["collection_error"] = (
                str(imu_error) if imu_error is not None else None
            )
            on_raw_imu(session_id, rows, metadata)

        def close_source_and_report() -> None:
            """Close the physical device once and publish that independently."""
            nonlocal stopping_reported
            # Stop interaction and notify before BLE/model cleanup, which can
            # take seconds. The stop event is also set on unexpected EOF/errors.
            disconnect_event.set()
            recognition_event.clear()
            gestures_enabled.clear()
            with stopping_lock:
                if not stopping_reported:
                    stopping_reported = True
                    if on_stopping is not None:
                        on_stopping()
            with source_close_lock:
                if not source_disconnected.is_set():
                    try:
                        if input_pipeline is not None:
                            input_pipeline.close_microphone()
                        elif microphone is not None:
                            microphone.close()
                    finally:
                        try:
                            source.close()
                        finally:
                            source_disconnected.set()
                            if connection_attempted.is_set():
                                on_disconnected()

        def stop_source_when_requested() -> None:
            while not watcher_done.wait(0.1):
                if disconnect_event.is_set():
                    close_source_and_report()
                    return
                if source.error is not None:
                    on_state(f"设备连接已中断：{source.error}")
                    disconnect_event.set()
                    close_source_and_report()
                    return
                live_microphone = current_microphone()
                if (not is_r1 and controller is not None and live_microphone is not None and live_microphone.error is not None
                        and not (audio_settings is not None and audio_settings.applying)):
                    on_state(f"[AUDIO_INPUT_ERROR] {live_microphone.error}")
                    close_source_and_report()
                    return

        watcher = threading.Thread(
            target=stop_source_when_requested,
            name="ProxiMicDisconnectWatcher",
            daemon=True,
        )
        watcher.start()
        try:
            if disconnect_event.is_set():
                return
            on_state(f"正在连接设备 {self.settings.ring_name}…")
            connection_attempted.set()
            source.connect()
            if disconnect_event.is_set():
                return
            on_connected()

            if disconnect_event.is_set():
                return
            if not defer_voice:
                load_voice()
            if source.error is not None:
                raise RuntimeError(str(source.error)) from source.error
            if disconnect_event.is_set():
                return

            if (on_gesture is not None or on_gesture_detected is not None or end_on_gesture
                    or gesture_filter is not None or audio_settings is not None):
                on_state("正在准备固件手势事件通道…")
                try:
                    from proximic_ring.gestures.firmware_gestures import FirmwareGestureWorker

                    def current_bindings():
                        return gesture_bindings_provider() if gesture_bindings_provider else self.settings.gesture_bindings

                    def can_end_tap_now():
                        if not (end_on_gesture and recognition_event.is_set()
                                and getattr(controller, "accepts_tap_end", False)):
                            return False
                        bindings = current_bindings()
                        return ("tap" in bindings.end
                                and all("double-tap" not in names for names in bindings.as_dict().values())
                                and allow_immediate_end_tap())

                    def dispatch_gesture(event: object) -> None:
                        bindings = current_bindings()
                        name = str(getattr(event, "name", ""))
                        end_only = getattr(event, "end_only", False)
                        live_microphone = current_microphone()
                        gesture_controller = controller
                        accepted = (
                            gestures_enabled.is_set()
                            and not disconnect_event.is_set()
                            and source.error is None
                            and (live_microphone is None or live_microphone.error is None
                                 or (audio_settings is not None and audio_settings.applying))
                        )
                        # Global modes must gate even confirm gestures before
                        # they can prepare/start/end audio on this thread.
                        global_handled = accepted and gesture_filter is not None and not gesture_filter(
                            event, bool(getattr(controller, "gesture_busy", getattr(controller, "active", False)))
                        )
                        on_demand_ring = self.settings.ring_mic_on_demand and audio_source is source
                        is_start_endpoint = (end_on_gesture or on_demand_ring) and bool(name) and name in bindings.confirm
                        is_end_endpoint = (end_on_gesture or on_demand_ring) and bool(name) and name in bindings.end
                        if (end_on_gesture and name and name in bindings.switch_mode
                                and automatic_routing_provider is not None and automatic_routing_provider()):
                            is_end_endpoint = True
                        is_confirm_endpoint = is_start_endpoint or is_end_endpoint
                        confirm_requested = False
                        requested_action = "end"
                        blocked_reason = ""
                        if accepted and not global_handled and is_confirm_endpoint:
                            # Do this before logging or queuing any GUI work.
                            # The audio producer owns END and closes the normal
                            # interaction gate before submitting final ASR.
                            # Order the START reservation with an audio settings claim. Focus
                            # lookup and preparation may wait on Qt while capture must drain.
                            preparations = []
                            with audio_change_lock:
                                can_request = (
                                    controller is not None and controller is gesture_controller
                                    and current_microphone() is live_microphone
                                    and recognition_event.is_set() and not disconnect_event.is_set()
                                    and not (audio_settings is not None and audio_settings.applying)
                                    and not (cancel_utterance_event is not None and cancel_utterance_event.is_set())
                                )
                                if can_request:
                                    if (gesture_control or on_demand_ring) and not end_only:
                                        requested_action = controller.request_gesture_toggle(
                                            preparations.append if prepare_gesture_start else None,
                                            allow_start=is_start_endpoint, allow_end=is_end_endpoint,
                                            **({"explicit": True} if on_demand_ring else {}),
                                        )
                                        confirm_requested = requested_action is not None
                                    else:
                                        confirm_requested = is_end_endpoint and controller.request_tap_end()
                            for complete in preparations:
                                try:
                                    prepare_gesture_start(complete)
                                except Exception:
                                    if complete is not None:
                                        complete(False)
                                    raise
                            if not can_request:
                                blocked_reason = (
                                    "cancellation_pending"
                                    if cancel_utterance_event is not None and cancel_utterance_event.is_set()
                                    else "recognition_gate_closed"
                                )
                                if (controller is None and is_start_endpoint and not end_only
                                        and on_voice_start_requested is not None):
                                    on_voice_start_requested()
                        # Record firmware output before application state gating.
                        received_at = getattr(event, "received_at", None)
                        on_state("[GESTURE_RECOGNIZED] " + json.dumps({
                            "record_id": getattr(event, "record_id", ""),
                            "name": getattr(event, "name", ""),
                            "confidence": getattr(event, "confidence", None),
                            "device_timestamp_ms": getattr(event, "timestamp_ms", None),
                            "forwarded": accepted,
                            "immediate_end": end_only,
                            "received_to_route_ms": (round((time.monotonic() - received_at) * 1000, 1)
                                                     if received_at is not None else None),
                            "reason": (
                                "runtime_stopped" if not accepted else
                                "global_mode_route" if global_handled else
                                f"confirm_{requested_action}_requested" if confirm_requested else
                                blocked_reason if blocked_reason else
                                "no_active_utterance_or_duplicate" if is_confirm_endpoint else
                                "ui_dispatch"
                            ),
                        }, ensure_ascii=False))
                        if confirm_requested:
                            action_label = {"start": "准备本句" if prepare_gesture_start else "开始本句",
                                            "cancel_start": "取消准备", "end": "结束本句"}[requested_action]
                            on_state(f"[手势] {name} → {action_label}")
                        if accepted and not global_handled and not end_only and not is_confirm_endpoint and on_gesture is not None:
                            on_gesture(
                                BoundGestureEvent(event, bindings)
                                if gesture_bindings_provider else event
                            )

                    def publish_gesture(event: object) -> None:
                        # Recognition feedback is a nonblocking Qt mailbox.
                        # Publish before focus/scene IO so a live browser query
                        # cannot delay the already-recognized gesture hint.
                        if on_gesture_detected is not None and not disconnect_event.is_set():
                            try:
                                on_gesture_detected(event)
                            except Exception:
                                pass
                        dispatch_gesture(event)

                    gesture_worker = FirmwareGestureWorker(on_gesture=publish_gesture)
                    if firmware_gesture_epoch is not None:
                        gesture_worker.gesture_epoch = firmware_gesture_epoch
                    if allow_immediate_end_tap is not None:
                        gesture_worker.can_end_tap_immediately = can_end_tap_now
                    gesture_worker.start()
                    source.gesture_observer = gesture_worker.submit_r1 if is_r1 else gesture_worker.submit
                    source.gesture_state_observer = on_gesture_health
                    gestures_enabled.set()
                    on_state('[GESTURE_SOURCE] {"source":"firmware","protocol":"26 06 / 26 07"}')
                    on_state("固件手势事件通道已准备，使用设置中的手势分配")
                except Exception as exc:
                    gestures_enabled.clear()
                    gesture_error_reported = True
                    if gesture_control:
                        raise RuntimeError(f"纯手势模式无法启动：固件事件通道不可用：{exc}") from exc
                    on_state(
                        f"固件手势不可用，确认手势无法结束语音，请用 Esc 取消本句并重连：{exc}"
                        if end_on_gesture else
                        f"固件手势不可用，按键和语音继续工作：{exc}"
                    )
            if disconnect_event.is_set():
                return

            if controller is None:
                # Endpoints have not started yet. Keep MIC off while starting
                # independent firmware gesture/battery traffic on this BLE link.
                source.audio_enabled = False
                on_state("正在启动 Ring 手势…")
            elif self.settings.ring_mic_on_demand and microphone is None:
                on_state("触控测试：Ring 麦克风按需开启，请使用手势或按键开始语音")
            else:
                on_state("模型加载完成，正在启动电脑麦克风与 Ring 手势…" if microphone is not None
                         else "模型加载完成，正在启动并确认实时音频…")
            source.start_stream(buffer_audio=controller is not None and microphone is None
                                and not self.settings.ring_mic_on_demand)
            if on_ring_source is not None and not disconnect_event.is_set():
                on_ring_source(source)
            if disconnect_event.is_set():
                return
            if controller is not None and microphone is not None:
                try:
                    microphone.open()
                    if (not is_r1 and microphone.read(320) is None) or disconnect_event.is_set():
                        return
                except Exception as exc:
                    if not is_r1:
                        on_state(f"[AUDIO_INPUT_ERROR] {exc}")
                        raise
                    release_voice(exc)
                else:
                    on_state(f"音频来源：{microphone.device_name}（电脑麦克风）")
            elif controller is not None:
                on_state("音频来源：Ring 麦克风")
            if audio_settings is not None or controller is None:
                input_pipeline = AudioInputPipeline(
                    source, microphone, detector, controller, self.settings,
                    microphone_factory=MicrophoneSource, detector_factory=_build_detector,
                    on_state=on_state, on_push_to_talk=on_push_to_talk,
                )
                input_pipeline.initialize_controls()
            next_gesture_status_at = time.monotonic() + GESTURE_STATUS_INTERVAL_S
            next_gesture_health_at = 0.0
            last_gesture_health_sent = -float("inf")
            last_gesture_status = ""
            last_gesture_health = None
            recognition_was_enabled = False
            practice_was_active = False
            mic_start_failed = False
            manual_recording = False
            manual_key_consumed = False

            def wants_ring_audio():
                if practice_active is not None and practice_active():
                    return True
                if not recognition_event.is_set():
                    return False
                return (controller.active or controller.gesture_start_pending
                        or (not manual_key_consumed and manual_key_held()))

            def manual_key_held():
                manual = getattr(controller, "manual_active", None)
                return manual is not None and manual()

            def safe_to_change_audio():
                return not bool(getattr(controller, "gesture_busy", getattr(controller, "active", False))) and not (
                    (cancel_utterance_event is not None and cancel_utterance_event.is_set())
                    or (finish_utterance_event is not None and finish_utterance_event.is_set())
                )

            def interrupt_idle_audio_read():
                if self.settings.ring_mic_on_demand and audio_source is source:
                    if ((cancel_utterance_event is not None and cancel_utterance_event.is_set())
                            or not wants_ring_audio()):
                        return True
                return (audio_settings is not None and audio_settings.pending and not audio_settings.applying
                        and audio_settings.allowed.is_set() and safe_to_change_audio())

            def publish_gesture_health():
                nonlocal gesture_error_reported, next_gesture_status_at, next_gesture_health_at
                nonlocal last_gesture_health_sent, last_gesture_status, last_gesture_health
                if gesture_worker is not None and not gesture_error_reported:
                    gesture_error = gesture_worker.error or getattr(source, "gesture_error", None)
                    if gesture_error is not None:
                        gesture_error_reported = True
                        gestures_enabled.clear()
                        if on_gesture_health is not None:
                            on_gesture_health(False)
                        if gesture_control:
                            raise RuntimeError(f"纯手势模式已停止：{gesture_error}") from gesture_error
                        on_state(
                            f"固件手势已停止，确认手势无法结束语音，请用 Esc 取消本句并重连：{gesture_error}"
                            if end_on_gesture else
                            f"固件手势已停止，按键和语音继续工作：{gesture_error}"
                        )
                gesture_now = time.monotonic()
                if gesture_worker is not None and gesture_now >= next_gesture_health_at:
                    stats = gesture_worker.snapshot()
                    diagnostics = getattr(source, "gesture_diagnostics", None)
                    if diagnostics is not None:
                        stats.update(diagnostics())
                    stats["stream_ready"] = bool(getattr(source, "gestures_active", False))
                    stats["status"] = _gesture_health_status(stats, gesture_error_reported)
                    if stats["status"] != last_gesture_status or gesture_now >= next_gesture_status_at:
                        on_state("[GESTURE_STATUS] " + json.dumps(stats, ensure_ascii=False))
                        next_gesture_status_at = gesture_now + GESTURE_STATUS_INTERVAL_S
                    healthy = stats["status"] == "running"
                    # Readiness is independent of the slower diagnostic log. A
                    # idle firmware correctly emits no gesture notifications.
                    if on_gesture_health is not None and (healthy != last_gesture_health
                            or gesture_now - last_gesture_health_sent >= GESTURE_HEALTH_HEARTBEAT_S):
                        on_gesture_health(healthy)
                        last_gesture_health_sent = gesture_now
                    last_gesture_status = stats["status"]
                    last_gesture_health = healthy
                    next_gesture_health_at = gesture_now + GESTURE_HEALTH_INTERVAL_S

            on_started()
            while not disconnect_event.is_set():
                if utterance_commands is not None:
                    with audio_change_lock:
                        utterance_commands.drain(controller,allowed=(controller is not None and recognition_event.is_set()
                            and not (practice_active is not None and practice_active())
                            and source.error is None
                            and not (current_microphone() is not None and current_microphone().error is not None)
                            and not (audio_settings is not None and audio_settings.applying)
                            and not (cancel_utterance_event is not None and cancel_utterance_event.is_set())))
                if input_pipeline is not None and audio_settings is not None:
                    with audio_change_lock:
                        request = audio_settings.claim() if safe_to_change_audio() else None
                    if request is not None:
                        if on_audio_configuring is not None:
                            on_audio_configuring()
                        try:
                            error = input_pipeline.apply(request.configuration, disconnect_event)
                        except Exception as exc:
                            if not is_r1 or source.error is not None:
                                raise
                            release_voice(exc)
                            error = str(exc)
                        if disconnect_event.is_set():
                            break
                        detector = input_pipeline.detector
                        audio_source = input_pipeline.audio_source
                        gesture_control = input_pipeline.configuration.speech_control_mode == "gesture"
                        end_on_gesture = bool(self.settings.asr_end_on_tap or gesture_control)
                        recognition_was_enabled = False
                        mic_start_failed = manual_recording = manual_key_consumed = False
                        if audio_settings.complete(request, success=not error):
                            if on_audio_configured is not None:
                                on_audio_configured(request, error)
                            else:
                                audio_settings.acknowledge(request)
                        continue  # Never process an old-source block after switching.
                if controller is None:
                    publish_gesture_health()
                    if cancel_utterance_event is not None:
                        cancel_utterance_event.clear()
                    if finish_utterance_event is not None:
                        finish_utterance_event.clear()
                    if retry_voice_event is not None and retry_voice_event.is_set():
                        retry_voice_event.clear()
                        if source.audio_enabled:
                            source.set_audio_enabled(False)
                        if load_voice(retry=True) and not disconnect_event.is_set() and source.error is None:
                            try:
                                input_pipeline.attach_voice(controller, detector, self.settings, disconnect_event)
                            except Exception as exc:
                                if disconnect_event.is_set():
                                    break
                                if source.error is not None:
                                    raise
                                release_voice(exc)
                                continue
                            audio_source = input_pipeline.audio_source
                            recognition_was_enabled = False
                            on_state("语音模型已就绪，Ring 连接保持不变")
                            if on_voice_availability is not None:
                                on_voice_availability("")
                        continue
                    if (practice_active is not None and practice_active() and practice_audio_consumer is not None
                            and input_pipeline.configuration.audio_source == "ring"):
                        try:
                            if not source.audio_enabled:
                                source.set_audio_enabled(True)
                            block = source.read_interruptible(
                                320, should_interrupt=lambda: not practice_active() or interrupt_idle_audio_read(),
                            )
                            if block is None:
                                break
                            practice_audio_consumer(block, False)
                        except InterruptedError:
                            pass
                        except (RuntimeError, TimeoutError) as exc:
                            if source.error is not None or on_practice_audio_error is None:
                                raise
                            on_practice_audio_error(str(exc))
                            disconnect_event.wait(.05)
                        continue
                    if source.audio_enabled:
                        source.set_audio_enabled(False)
                    disconnect_event.wait(.05)
                    continue
                on_demand = self.settings.ring_mic_on_demand and audio_source is source
                if on_demand:
                    if not manual_key_held():
                        manual_key_consumed = False
                    if cancel_utterance_event is not None and cancel_utterance_event.is_set():
                        controller.discard_current()
                        controller.cancel_pending()
                        manual_recording = False
                        if detector is not None:
                            detector.reset()
                        cancel_utterance_event.clear()
                        on_state("[ASR] CANCELLED reason=user-request")
                    wants_audio = wants_ring_audio()
                    if not wants_audio:
                        mic_start_failed = False
                        if source.audio_enabled:
                            source.set_audio_enabled(False)
                            on_state("[RING_MIC] idle")
                        if recognition_was_enabled or (not recognition_event.is_set() and controller.gesture_busy):
                            controller.reset()
                            if detector is not None:
                                detector.reset()
                            recognition_was_enabled = False
                        publish_gesture_health()
                        if finish_utterance_event is not None:
                            finish_utterance_event.clear()
                        disconnect_event.wait(.02)
                        continue
                    if mic_start_failed:
                        disconnect_event.wait(.02)
                        continue
                    if not source.audio_enabled:
                        started_at = time.monotonic()
                        try:
                            source.set_audio_enabled(True)
                        except (RuntimeError, TimeoutError) as exc:
                            controller.discard_current()
                            mic_start_failed = True
                            on_state(f"[RING_MIC] 启动失败，请松开按键或重新触发语音：{exc}")
                            continue
                        on_state(f"[RING_MIC] ready first_pcm_ms={(time.monotonic() - started_at) * 1000:.0f}")
                try:
                    interruptible_read = getattr(audio_source, "read_interruptible", None)
                    if callable(interruptible_read):
                        try:
                            block = interruptible_read(320, should_interrupt=interrupt_idle_audio_read)
                        except InterruptedError:
                            continue
                    else:
                        block = audio_source.read(320)
                except Exception as exc:
                    if current_microphone() is not None:
                        if is_r1:
                            release_voice(exc)
                            continue
                        on_state(f"[AUDIO_INPUT_ERROR] {exc}")
                    raise
                if block is None:
                    if is_r1 and current_microphone() is not None and not disconnect_event.is_set():
                        release_voice("电脑麦克风已停止")
                        continue
                    break
                if disconnect_event.is_set():
                    break
                publish_gesture_health()
                block_end_monotonic_ns = int(
                    getattr(audio_source, "last_read_end_monotonic_ns", 0)
                    or time.monotonic_ns()
                )

                if (
                    cancel_utterance_event is not None
                    and cancel_utterance_event.is_set()
                ):
                    discard_current = getattr(controller, "discard_current", None)
                    if callable(discard_current):
                        discard_current()
                    cancel_pending = getattr(controller, "cancel_pending", None)
                    if callable(cancel_pending):
                        cancel_pending()
                    if detector is not None:
                        detector.reset()
                    # Keep confirm gestures gated until the controller's old
                    # tap flags are cleared; otherwise a new START can be lost.
                    cancel_utterance_event.clear()
                    # UI cancellation can race with END closing the gate.
                    # Acknowledge only after retiring all pending ASR work so
                    # the Qt owner can reopen that gate even without a final.
                    on_state("[ASR] CANCELLED reason=user-request")
                    # Keep the user's recognition on/off choice unchanged.
                    # The next block begins with clean detector/session clocks.
                    recognition_was_enabled = recognition_event.is_set()
                    continue

                if finish_utterance_event is not None and finish_utterance_event.is_set():
                    finish_utterance_event.clear()
                    request_end = getattr(controller, "request_user_end", None)
                    if callable(request_end):
                        request_end()
                    else:
                        controller.flush()  # direct-ASR baseline has no tap gate

                # The practice page borrows the same input stream and keeps all
                # audio out of the normal detector, IME and history pipeline.
                if practice_audio_consumer is not None and practice_audio_consumer(
                    block, bool(getattr(controller, "gesture_busy", getattr(controller, "active", False)))
                ):
                    if not practice_was_active:
                        controller.reset()
                        if detector is not None:
                            detector.reset()
                    practice_was_active = True
                    recognition_was_enabled = False
                    continue
                if practice_was_active:
                    # A new confirm can arrive between leaving practice and
                    # this first normal block. Preserve its queued gesture START.
                    if not gesture_control and not on_demand:
                        controller.reset()
                    if detector is not None:
                        detector.reset()
                    practice_was_active = False

                recognition_enabled = recognition_event.is_set() and not (
                    audio_settings is not None and audio_settings.applying
                )
                if not recognition_enabled:
                    if recognition_was_enabled:
                        # Finish the current utterance once, then discard
                        # detector/ASR history captured before the pause.
                        controller.reset()
                        if detector is not None:
                            detector.reset()
                    recognition_was_enabled = False
                    continue

                if not recognition_was_enabled:
                    # Detector and controller sample clocks must restart
                    # together because DetectionEvent uses sample indexes.
                    if detector is not None:
                        detector.reset()
                    # A gesture can be queued between enable and this first
                    # audio block. Gesture sessions have no pre-roll to reset.
                    if not gesture_control and not on_demand:
                        controller.reset()
                recognition_was_enabled = True
                if detector is not None and stage1_threshold_provider is not None:
                    try:
                        live_threshold = float(stage1_threshold_provider())
                        if (
                            np.isfinite(live_threshold)
                            and live_threshold > 0
                            and live_threshold != detector.config.stage1_threshold
                        ):
                            detector.config = detector.config.with_overrides(
                                stage1_threshold=live_threshold
                            )
                    except (TypeError, ValueError):
                        pass
                # ProxiMic evaluates the selected source's untouched waveform. Gain
                # is applied only after detection, so both ASR and the raw
                # utterance observer/history receive the same enhanced audio.
                was_active = bool(getattr(controller, "active", False))
                if on_demand and manual_recording and not manual_key_held():
                    controller.request_user_end()
                starting_by_key = (on_demand and not manual_key_consumed and not was_active and not controller.gesture_busy
                                   and manual_key_held())
                # ACTIVATE is needed only to start. Once listening for tap,
                # skip Stage2 inference entirely, keeping audio and gestures
                # free from reject inference and its CPU/GIL scheduling cost.
                events = (
                    [] if on_demand or gesture_control or (end_on_gesture and was_active)
                    else detector.feed(block)
                )
                for event in events:
                    if isinstance(event, Stage2Event):
                        on_state(format_event(event))
                live_asr_gain_db = self.settings.asr_gain_db
                if asr_gain_db_provider is not None:
                    try:
                        candidate_gain_db = float(asr_gain_db_provider())
                        if np.isfinite(candidate_gain_db):
                            live_asr_gain_db = candidate_gain_db
                    except (TypeError, ValueError):
                        pass
                controller.process(
                    apply_asr_gain(block, live_asr_gain_db),
                    events,
                    block_end_monotonic_ns=block_end_monotonic_ns,
                )
                if on_demand:
                    manual_recording = controller.active and (manual_recording or starting_by_key)
                    manual_key_consumed = manual_key_consumed or (starting_by_key and controller.active)
                if end_on_gesture and was_active and not controller.active:
                    # Reset even if a very fast final/application already
                    # reopened recognition before this loop saw the pause.
                    controller.reset()
                    if detector is not None:
                        detector.reset()
                    recognition_was_enabled = False
                set_continuation_mode = getattr(
                    detector, "set_continuation_mode", None
                )
                if callable(set_continuation_mode):
                    set_continuation_mode(
                        bool(getattr(controller, "active", False))
                    )

            # Ring EOF ends the device session; it must not submit a partial
            # utterance as if the user had performed the confirmation gesture.
        finally:
            if audio_settings is not None:
                audio_settings.close()
            watcher_done.set()
            try:
                close_source_and_report()
            finally:
                if gesture_worker is not None:
                    try:
                        gesture_worker.close()
                        on_state(f"固件手势统计：{gesture_worker.snapshot()}")
                    except Exception as exc:
                        on_state(f"固件手势清理异常：{exc}")
                if watcher is not threading.current_thread():
                    watcher.join(timeout=1.0)
                try:
                    if controller is not None:
                        abort = getattr(controller, "abort", None)
                        if callable(abort):
                            abort()
                        controller.close()
                finally:
                    if input_pipeline is not None:
                        input_pipeline.close()

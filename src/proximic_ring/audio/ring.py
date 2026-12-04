from __future__ import annotations

import asyncio
import ctypes
import errno
import logging
import math
import queue
import sys
import threading
import time
from concurrent.futures import Future
from typing import TYPE_CHECKING, Callable
from pathlib import Path

import numpy as np

from .pcm import decode_pcm16le
from ..ble_runtime import run_ble
from ..platforms.macos.mac_activity import MacActivity
from .base import AudioSource

if TYPE_CHECKING:
    from ring_python_sdk.core.mic_recording import MicRecordingListItem

log = logging.getLogger(__name__)
_STOP = object()

# Stream-monitor defaults.  These are intentionally kept inside ring.py so the
# existing CLI does not need to change.
_WATCHDOG_POLL_S = 0.25
_WATCHDOG_STALL_S = 5.0
_WATCHDOG_CONFIRM_S = 1.0
_INITIAL_PCM_TIMEOUT_S = 3.0
_FRESH_PCM_TIMEOUT_S = 3.0
_R1_UNBIND_TIMEOUT_S = 45.0
_INITIAL_MIC_SETTLE_S = 1.0
# The same connection settling period must precede gesture START as well as
# MIC ON. Keep the legacy constant name for existing callers/tests.
_EARLY_STARTUP_STALL_S = 2.0
_EARLY_STARTUP_MAX_CALLBACKS = 5
_MIC_RECOVERY_PAUSE_S = 0.75
# The Ring MIC control command has no acknowledgement.  A warm model cache can
# otherwise make MIC OFF and the following MIC ON effectively back-to-back,
# before the firmware has finished closing the previous capture.
_MIC_RESTART_PAUSE_S = 0.25
_DEFAULT_IMU_HZ = 50
_DEFAULT_IMU_FRAMES_PER_PACKET = 10
_BATTERY_REFRESH_INTERVAL_S = 60.0
_RECORDING_POLL_S = 20.0
_RECORDING_PAGE_BYTES = 2048
_RECORDING_PAGE_TIMEOUT_S = 2.0
RECORDING_SYNC_MESSAGE = "正在同步戒指录音…"
# Allow several 100 ms live frames to arrive after the flash transfer.
_POST_RECORDING_PCM_GRACE_S = 0.4


def _connection_backend() -> str:
    """Keep SDK BLE reception and Raw2 computation outside the application process."""
    if sys.platform == 'darwin':
        return 'process'
    from ring_python_sdk.touchpad.raw2_model import windows_raw2_enabled
    return 'process' if windows_raw2_enabled() else 'legacy'


class RingAudioSource(AudioSource):
    """Real-time Ringo microphone source backed by ``ring-python-sdk``.

    The SDK handles BLE NUS, MIC packet reassembly, and codec decoding.  Its
    ``on_pcm`` callback exposes decoded 16 kHz / mono / PCM16LE bytes.  This
    adapter converts those bytes to the float32 waveform expected by
    :class:`ProxiMicDetector` and presents the normal blocking ``AudioSource``
    interface to ``runner.py``.

    The SDK also writes the same decoded stream to a WAV file under ``data_root``.
    ProxiMic does *not* read that WAV back; inference uses the callback directly.

    BLE connection and microphone streaming are separate phases.  The customer
    UI connects and validates the selected device before loading detector/ASR
    models, then begins forwarding live audio when those models are ready.  A
    short startup stall gets one controlled MIC restart; a later PCM stall is
    reported without deliberately tearing down a healthy BLE link.  A physical
    disconnect still requires an explicit user reconnect.
    """

    sample_rate: int = 16_000

    def __init__(
        self,
        *,
        name_keyword: str = "Ringo",
        selector: str | None = None,
        device: object | None = None,
        ring_family: str = "",
        pairing_observer: Callable[[], None] | None = None,
        timeout_s: float = 8.0,
        encoding: str = "adpcm",
        data_root: str | Path = "data",
        queue_blocks: int = 256,
        imu_observer: Callable[[dict], None] | None = None,
        imu_sample_observer: Callable[[object], None] | None = None,
        gesture_observer: Callable[[object], None] | None = None,
        gesture_state_observer: Callable[[bool], None] | None = None,
        touchpad_observer: Callable[[object], None] | None = None,
        touchpad_state_observer: Callable[[bool], None] | None = None,
        touchpad_duration_s: float | None = 90.,
        battery_observer: Callable[
            [int | None, int | None, int | None], None
        ]
        | None = None,
        recording_observer: Callable[[str, MicRecordingListItem, bytes, bool], None] | None = None,
        recording_known: Callable[[str, MicRecordingListItem], bool] | None = None,
        recording_status: Callable[[str], None] | None = None,
        imu_hz: int = _DEFAULT_IMU_HZ,
        audio_enabled: bool = True,
        cancel_event: threading.Event | None = None,
    ) -> None:
        encoding = encoding.lower()
        if encoding not in {"pcm", "adpcm", "opus"}:
            raise ValueError("encoding must be one of: pcm, adpcm, opus")
        if timeout_s <= 0:
            raise ValueError("timeout_s must be > 0")
        if queue_blocks <= 0:
            raise ValueError("queue_blocks must be > 0")
        if imu_hz <= 0:
            raise ValueError("imu_hz must be > 0")

        self.name_keyword = name_keyword
        self.selector = selector
        self.device = device
        self.ring_family = ring_family
        self.pairing_observer = pairing_observer
        self.timeout_s = float(timeout_s)
        self.encoding = encoding
        self.data_root = Path(data_root)
        self.walk_observer = None
        self._walk_owns_imu = False
        self._walk_touchpad_starting = False
        self._walk_control = None
        self.imu_observer = imu_observer
        self.imu_sample_observer = imu_sample_observer
        self.gesture_observer = gesture_observer
        self.gesture_state_observer = gesture_state_observer
        if touchpad_observer is not None and (imu_observer is not None or imu_sample_observer is not None):
            raise ValueError("Touchpad and raw IMU observers share one stream; choose one")
        self.touchpad_observer = touchpad_observer
        self.touchpad_state_observer = touchpad_state_observer
        self.touchpad_duration_s = touchpad_duration_s
        self.touchpad_active = False
        self.touchpad_error = None
        self._touchpad_endpoint = None
        self._unbind_lock = threading.Lock()
        self._unbind_request: tuple[str, Future[None]] | None = None
        self._touchpad_requests = set()
        self._touchpad_control_lock = None
        self._touchpad_activities = set()
        self._gesture_activity = MacActivity('Mythlink continuous Ring gesture input')
        self.gestures_active = False
        self.gesture_error = None
        self.battery_observer = battery_observer
        self.recording_observer = recording_observer
        self.recording_known = recording_known
        self.recording_status = recording_status
        self.imu_hz = int(imu_hz)
        self.audio_enabled = bool(audio_enabled)
        self.microphone_unavailable_reason = ""
        self._cancel_event = cancel_event

        self._queue: queue.Queue[object] = queue.Queue(maxsize=queue_blocks)
        self._pending = np.empty(0, dtype=np.float32)
        self._pending_start_monotonic_ns: int | None = None
        self.last_read_end_monotonic_ns: int | None = None
        self._stop = threading.Event()
        self._connected_ready = threading.Event()
        self._start_stream = threading.Event()
        self._buffer_audio = threading.Event()
        self._buffer_audio.set()
        self._watchdog_armed = threading.Event()
        self._fresh_pcm = threading.Event()
        self._pause_stream_requested = threading.Event()
        self._stream_paused = threading.Event()
        self._ready = threading.Event()
        self._resume_finished = threading.Event()
        self._thread: threading.Thread | None = None
        self.firmware_identity: dict = {}
        self._error: BaseException | None = None
        self._resume_error: BaseException | None = None
        self._pcm_generation = object()

        self.capture_path: Path | None = None
        self.pcm_callbacks: int = 0
        self.samples_received: int = 0
        self._last_pcm_monotonic: float | None = None
        self._first_pcm_monotonic: float | None = None
        self._last_frame_seq: int | None = None
        self._sample_square_sum: float = 0.0
        self._near_zero_samples: int = 0
        self._clipped_samples: int = 0
        self._pcm_abs_peak: float = 0.0
        self.imu_samples_received: int = 0
        self.imu_error: BaseException | None = None
        self.imu_stream_error: BaseException | None = None
        self.imu_sample_error: Exception | None = None

    def open(self) -> None:
        self.connect()
        self.start_stream(buffer_audio=True)

    def connect(self) -> None:
        """Connect and validate BLE/NUS without starting microphone audio."""
        if self._cancel_event is not None and self._cancel_event.is_set():
            return
        if self._thread is not None:
            raise RuntimeError("RingAudioSource is already open")

        self.firmware_identity = {}
        self._unbind_request = None
        self.microphone_unavailable_reason = ""
        self._clear_queue()
        self._pending = np.empty(0, dtype=np.float32)
        self._pending_start_monotonic_ns = None
        self.last_read_end_monotonic_ns = None
        self._error = None
        self._resume_error = None
        self._resume_finished.clear()
        self.capture_path = None
        self.pcm_callbacks = 0
        self.samples_received = 0
        self._last_pcm_monotonic = None
        self._first_pcm_monotonic = None
        self._last_frame_seq = None
        self._sample_square_sum = 0.0
        self._near_zero_samples = 0
        self._clipped_samples = 0
        self._pcm_abs_peak = 0.0
        self.imu_samples_received = 0
        self.imu_error = None
        self.imu_stream_error = None
        self.imu_sample_error = None
        self.gestures_active = False
        self.gesture_error = None
        self._stop.clear()
        self._connected_ready.clear()
        self._start_stream.clear()
        self._buffer_audio.clear()
        self._watchdog_armed.clear()
        self._fresh_pcm.clear()
        self._pause_stream_requested.clear()
        self._stream_paused.clear()
        self._touchpad_control_lock = None
        self._ready.clear()

        self._thread = threading.Thread(
            target=self._thread_main,
            name="RingAudioSource",
            daemon=True,
        )
        self._thread.start()

        # Scan + connection may each consume the configured BLE timeout.
        wait_s = 160.0 if self.ring_family == "R1" else max(15.0, self.timeout_s * 2.0 + 5.0)
        if not self._connected_ready.wait(timeout=wait_s):
            self.close()
            raise TimeoutError(
                f"Timed out connecting to the selected Ring after {wait_s:.1f}s"
            )
        if self._error is not None:
            err = self._error
            self.close()
            raise RuntimeError(f"Failed to connect to the selected Ring: {err}") from err

    def start_stream(self, *, buffer_audio: bool = True) -> None:
        """Start Ring endpoints; require PCM only when Ring is the audio input.

        ``buffer_audio=False`` validates the physical stream without filling the
        inference queue while models are still loading. With audio disabled,
        readiness means the gesture endpoints are ready, with MIC kept off.
        """
        if self._thread is None:
            self.connect()
        if self.audio_enabled and self.microphone_unavailable_reason:
            self.close()
            raise RuntimeError(self.microphone_unavailable_reason)
        if buffer_audio and self.audio_enabled:
            self._buffer_audio.set()
        else:
            self._buffer_audio.clear()
        self._start_stream.set()
        endpoint = "Ring microphone audio" if self.audio_enabled else "Ring gesture endpoints"
        wait_s = 15.0 if self.ring_family == "R1" else max(6.0, _INITIAL_PCM_TIMEOUT_S + 2.0)
        if not self._ready.wait(timeout=wait_s):
            self.close()
            raise TimeoutError(
                f"Timed out waiting for {endpoint} after {wait_s:.1f}s"
            )
        if self._error is not None:
            err = self._error
            self.close()
            raise RuntimeError(f"Failed to start {endpoint}: {err}") from err
        if buffer_audio and self.audio_enabled:
            self._watchdog_armed.set()

    def begin_buffering(self) -> None:
        """Resume if paused, require fresh PCM, then arm the watchdog."""
        if self._error is not None:
            raise RuntimeError(f"Ring audio stream failed: {self._error}") from self._error
        if not self.audio_enabled:
            # Generic resume paths must not enable/probe a microphone that the
            # selected input does not use (some rings have no microphone).
            return
        self._clear_queue()
        self._pending = np.empty(0, dtype=np.float32)
        self._pending_start_monotonic_ns = None
        self.last_read_end_monotonic_ns = None
        if self._stream_paused.is_set():
            self._resume_error = None
            self._buffer_audio.set()
            self._ready.clear()
            self._resume_finished.clear()
            self._pause_stream_requested.clear()
            wait_s = max(6.0, _INITIAL_PCM_TIMEOUT_S + 2.0)
            if not self._resume_finished.wait(wait_s):
                self._pause_stream_requested.set()
                raise RuntimeError(
                    "Ring microphone did not restart after model loading; "
                    "the device will be disconnected"
                )
            if self._error is not None:
                raise RuntimeError(
                    f"Ring audio stream failed: {self._error}"
                ) from self._error
            if self._resume_error is not None:
                raise RuntimeError(str(self._resume_error)) from self._resume_error
            if self._stop.is_set():
                raise RuntimeError("Ring 音频切换已取消")
            self._watchdog_armed.set()
            return

        baseline_callbacks = self.pcm_callbacks
        self._buffer_audio.set()
        deadline = time.monotonic() + _FRESH_PCM_TIMEOUT_S
        while self.pcm_callbacks <= baseline_callbacks:
            self._fresh_pcm.clear()
            if self.pcm_callbacks > baseline_callbacks:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not self._fresh_pcm.wait(remaining):
                raise RuntimeError(
                    "Ring microphone audio did not resume after model loading; "
                    "the device will be disconnected"
                )
            if self._error is not None:
                raise RuntimeError(
                    f"Ring audio stream failed: {self._error}"
                ) from self._error
        self._watchdog_armed.set()

    def pause_stream(self) -> None:
        """Stop MIC traffic while keeping BLE/NUS connected."""
        if self._thread is None:
            return
        self._pcm_generation = object()
        self._watchdog_armed.clear()
        self._buffer_audio.clear()
        self._pause_stream_requested.set()
        wait_s = max(5.0, self.timeout_s + 1.0)
        if not self._stream_paused.wait(wait_s):
            if self._error is not None:
                raise RuntimeError(
                    f"Failed to pause Ring microphone: {self._error}"
                ) from self._error
            raise TimeoutError("Timed out pausing Ring microphone before model loading")
        if self._stop.is_set():
            return
        if self._error is not None:
            raise RuntimeError(
                f"Failed to pause Ring microphone: {self._error}"
            ) from self._error

    def set_audio_enabled(self, enabled: bool) -> None:
        """Switch MIC traffic without tearing down BLE, gestures or battery."""
        if not enabled:
            self.pause_stream()
            self.audio_enabled = False
            self._clear_queue()
            self._pending = np.empty(0, dtype=np.float32)
            self._pending_start_monotonic_ns = None
            return
        if self.microphone_unavailable_reason:
            raise RuntimeError(self.microphone_unavailable_reason)
        self.audio_enabled = True
        try:
            self.begin_buffering()
        except Exception:
            self.audio_enabled = False
            self._buffer_audio.clear()
            self._watchdog_armed.clear()
            self._pause_stream_requested.set()
            raise

    @property
    def error(self) -> BaseException | None:
        return self._error

    @property
    def transport_released(self) -> bool:
        """OTA may take ownership only after the BLE coroutine finished cleanup."""
        return self._thread is None or not self._thread.is_alive()

    def request_unbind(self) -> Future[None]:
        """Schedule the R1 binding removal during shutdown of this BLE session."""
        with self._unbind_lock:
            address = self.firmware_identity.get("address")
            if self.ring_family != "R1" or not address or self._touchpad_endpoint is None or self._stop.is_set():
                raise ConnectionError("R1 连接已结束，请重新连接后解绑")
            if self._unbind_request is None:
                self._unbind_request = (address, Future())
            return self._unbind_request[1]

    def close(self) -> None:
        self._pcm_generation = object()
        with self._unbind_lock:
            self._stop.set()
            unbinding = self._unbind_request is not None
        self._resume_finished.set()
        self._start_stream.set()
        self._pause_stream_requested.clear()
        self._stream_paused.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            timeout = max(5.0, self.timeout_s + 2.0)
            thread.join(timeout=timeout + _R1_UNBIND_TIMEOUT_S if unbinding else timeout)
        if thread is None or not thread.is_alive():
            self._thread = None

    def read(self, frames: int) -> np.ndarray | None:
        return self.read_interruptible(frames)

    def read_interruptible(self, frames: int, *, should_interrupt: Callable[[], bool] | None = None) -> np.ndarray | None:
        """Let an idle settings change proceed even while PCM is stalled.

        An interruption preserves pending samples. The caller must decide to
        resume reading or switch capture; it is not an audio EOF/disconnect.
        """
        if frames <= 0:
            raise ValueError("frames must be > 0")

        while self._pending.size < frames:
            if should_interrupt is not None and should_interrupt():
                raise InterruptedError("音频设置等待应用")
            if self._error is not None and self._queue.empty():
                raise RuntimeError(f"Ringo audio stream failed: {self._error}") from self._error

            try:
                item = self._queue.get(timeout=0.25)
            except queue.Empty:
                thread = self._thread
                if thread is not None and not thread.is_alive():
                    if self._error is not None:
                        raise RuntimeError(
                            f"Ringo audio stream failed: {self._error}"
                        ) from self._error
                    if self._pending.size == 0:
                        return None
                    break
                continue

            if item is _STOP:
                if self._error is not None:
                    raise RuntimeError(
                        f"Ringo audio stream failed: {self._error}"
                    ) from self._error
                if self._pending.size == 0:
                    return None
                break

            if isinstance(item, BaseException):
                raise RuntimeError(f"Ringo audio stream failed: {item}") from item

            block_end_monotonic_ns: int | None = None
            if isinstance(item, tuple) and len(item) == 2:
                item, block_end_monotonic_ns = item
            block = np.asarray(item, dtype=np.float32).reshape(-1)
            if block.size:
                if self._pending.size == 0:
                    end_ns = int(block_end_monotonic_ns or time.monotonic_ns())
                    self._pending_start_monotonic_ns = end_ns - int(
                        block.size * 1_000_000_000 / self.sample_rate
                    )
                self._pending = np.concatenate((self._pending, block))

        if self._pending.size == 0:
            return None

        take = min(frames, int(self._pending.size))
        out = self._pending[:take].copy()
        self._pending = self._pending[take:]
        start_ns = self._pending_start_monotonic_ns
        if start_ns is None:
            start_ns = time.monotonic_ns() - int(
                take * 1_000_000_000 / self.sample_rate
            )
        self.last_read_end_monotonic_ns = start_ns + int(
            take * 1_000_000_000 / self.sample_rate
        )
        self._pending_start_monotonic_ns = (
            self.last_read_end_monotonic_ns if self._pending.size else None
        )
        return out

    def _on_pcm(self, frame_seq: int, pcm: bytes) -> None:
        """SDK real-time callback: decoded mono PCM16LE at 16 kHz."""
        try:
            block = decode_pcm16le(pcm)
        except BaseException as exc:
            self._signal_error(exc)
            return

        # A successful BLE connection and MIC ON acknowledgement do not prove
        # that the Ring audio path is usable.  Some firmware/SDK failures leave
        # Bleak reporting ``is_connected`` while no microphone samples arrive.
        # Only a real, non-empty PCM block may mark this source as ready.
        if block.size == 0:
            return

        now = time.monotonic()
        now_ns = time.monotonic_ns()
        self.pcm_callbacks += 1
        self.samples_received += int(block.size)
        self._last_pcm_monotonic = now
        if self._first_pcm_monotonic is None:
            self._first_pcm_monotonic = now
        self._last_frame_seq = int(frame_seq) & 0xFFFF
        absolute = np.abs(block)
        self._sample_square_sum += float(np.dot(block, block))
        self._near_zero_samples += int(np.count_nonzero(absolute < (64.0 / 32768.0)))
        self._clipped_samples += int(np.count_nonzero(absolute >= (32760.0 / 32768.0)))
        self._pcm_abs_peak = max(self._pcm_abs_peak, float(np.max(absolute)))
        self._fresh_pcm.set()
        if self._buffer_audio.is_set():
            try:
                self._queue.put_nowait((block, now_ns))
            except queue.Full:
                self._signal_error(
                    RuntimeError(
                        "Ringo PCM queue overflow: inference is not consuming audio fast enough"
                    )
                )
                return

        # The streaming phase is ready only after a usable audio frame reaches
        # the pipeline.  BLE connection readiness is tracked separately.
        self._ready.set()

    def _on_imu_sample(self, sample: object) -> None:
        """Fan out SDK samples and dataset rows; isolate consumer failures."""
        if self.imu_sample_observer is not None and self.imu_sample_error is None:
            try:
                # This consumer must enqueue, never infer on the BLE thread.
                self.imu_sample_observer(sample)
            except Exception as exc:
                self.imu_sample_error = exc
                print(f"Ring IMU sample consumer disabled: {exc}")
        observer = self.imu_observer
        if observer is None or self.imu_error is not None:
            return
        try:
            accel = tuple(getattr(sample, "accel_ms2"))
            gyro = tuple(getattr(sample, "gyro_dps"))
            raw = getattr(sample, "raw", None)
            row = {
                "host_monotonic_ns": time.monotonic_ns(),
                "device_uptime_ms": float(getattr(sample, "uptime_ms")),
                "sample_index": int(getattr(sample, "sample_index")),
                "packet_seq": int(getattr(sample, "packet_seq")),
                "accel_ms2": [float(value) for value in accel],
                "gyro_dps": [float(value) for value in gyro],
                "raw": [int(value) for value in raw] if raw is not None else None,
            }
            observer(row)
            self.imu_samples_received += 1
        except BaseException as exc:
            # Dataset collection is deliberately a side channel.  A malformed
            # sample or consumer failure must never stop microphone delivery.
            self.imu_error = exc
            print(f"Ring IMU collection disabled for this connection: {exc}")

    def diagnostic_summary(self) -> str:
        """Return lightweight stream/audio evidence suitable for persistent logs."""

        samples = self.samples_received
        duration_s = samples / self.sample_rate
        rms = math.sqrt(self._sample_square_sum / samples) if samples else 0.0
        rms_dbfs = 20.0 * math.log10(max(rms, 1e-12))
        peak_dbfs = 20.0 * math.log10(max(self._pcm_abs_peak, 1e-12))
        near_zero_pct = 100.0 * self._near_zero_samples / samples if samples else 0.0
        clipped_pct = 100.0 * self._clipped_samples / samples if samples else 0.0
        last_pcm_age_s = (
            time.monotonic() - self._last_pcm_monotonic
            if self._last_pcm_monotonic is not None
            else -1.0
        )
        pcm_span_s = (
            self._last_pcm_monotonic - self._first_pcm_monotonic
            if self._last_pcm_monotonic is not None
            and self._first_pcm_monotonic is not None
            else 0.0
        )
        return (
            f"encoding={self.encoding}, callbacks={self.pcm_callbacks}, "
            f"samples={samples}, audio={duration_s:.3f}s, "
            f"pcm_span={pcm_span_s:.3f}s, "
            f"last_frame_seq={self._last_frame_seq}, "
            f"last_pcm_age={last_pcm_age_s:.3f}s, "
            f"rms={rms_dbfs:.1f}dBFS, peak={peak_dbfs:.1f}dBFS, "
            f"near_zero={near_zero_pct:.2f}%, clipped={clipped_pct:.3f}%, "
            f"capture={self.capture_path or 'unavailable'}"
        )

    def _signal_error(self, exc: BaseException) -> None:
        if self._error is None:
            self._error = exc
        self._stop.set()
        self._connected_ready.set()
        self._fresh_pcm.set()
        self._stream_paused.set()
        try:
            self._queue.put_nowait(exc)
        except queue.Full:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._queue.put_nowait(exc)
            except queue.Full:
                pass
        self._ready.set()

    def _clear_queue(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return

    def _thread_main(self) -> None:
        com_initialized = False
        try:
            if sys.platform == "win32":
                # The firmware receiver runs Bleak on its main asyncio thread,
                # which WinRT initializes as MTA.  The desktop app runs BLE on
                # a dedicated worker, so initialize that thread explicitly as
                # MTA before creating any scanner/client/notification objects.
                ole32 = ctypes.windll.ole32
                ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint]
                ole32.CoInitializeEx.restype = ctypes.c_long
                result = int(ole32.CoInitializeEx(None, 0))
                if result not in {0, 1}:  # S_OK / S_FALSE
                    raise OSError(result, "CoInitializeEx(COINIT_MULTITHREADED) failed")
                com_initialized = True
            run_ble(self._run_async())
        except BaseException as exc:
            if self._error is None:
                self._signal_error(exc)
        finally:
            if com_initialized:
                ctypes.windll.ole32.CoUninitialize()
            self._connected_ready.set()
            self._ready.set()
            self._resume_finished.set()
            try:
                self._queue.put_nowait(_STOP)
            except queue.Full:
                pass

    async def _wait_for_new_pcm(self, baseline_callbacks: int, timeout_s: float) -> bool:
        """Wait until at least one PCM callback newer than ``baseline_callbacks`` arrives."""
        deadline = time.monotonic() + timeout_s
        while not self._stop.is_set() and time.monotonic() < deadline:
            if self.pcm_callbacks > baseline_callbacks:
                return True
            await asyncio.sleep(0.05)
        return self.pcm_callbacks > baseline_callbacks

    async def _start_mic_and_wait(self, session, *, timeout_s: float) -> bool:
        """Start the SDK microphone and require an actual PCM callback."""
        baseline_callbacks = self.pcm_callbacks
        generation = self._pcm_generation = object()

        def on_pcm(frame_seq, pcm):
            if generation is self._pcm_generation and not self._stop.is_set():
                self._on_pcm(frame_seq, pcm)

        await session.mic_on(self.encoding, on_pcm=on_pcm)
        if not session.mic_active or session.mic is None:
            return False

        self.capture_path = Path(session.mic.output_path)
        return await self._wait_for_new_pcm(baseline_callbacks, timeout_s)

    async def _print_battery_status(self, session, *, timeout_s: float = 1.5) -> None:
        """Query, publish, and print one fresh Ring battery reading."""
        try:
            from ring_python_sdk.core.battery_status import format_battery

            # Clear the previous reply first so a failed refresh cannot leave a
            # stale percentage visible indefinitely.
            session.battery_pct = None
            session.battery_mv = None
            session.charge_status = None
            await session.query_battery()
            deadline = time.monotonic() + timeout_s
            while (
                not self._stop.is_set()
                and session.battery_pct is None
                and time.monotonic() < deadline
            ):
                await asyncio.sleep(0.05)

            if session.battery_pct is None:
                print("Ring battery: unavailable (no BATTERY STATUS reply)")
                self._publish_battery_status(None, None, None)
                return

            self._publish_battery_status(
                session.battery_pct,
                session.battery_mv,
                session.charge_status,
            )
            text = f"{session.battery_pct}%" if session.battery_mv is None else format_battery(
                battery_pct=session.battery_pct,
                battery_mv=session.battery_mv,
                charge_status=session.charge_status,
            )
            print(f"Ring battery: {text}")
        except Exception as exc:
            print(f"Ring battery query failed: {exc}")
            self._publish_battery_status(None, None, None)

    async def _battery_refresh_loop(self, session) -> None:
        """Refresh battery state at the SDK's low-frequency polling cadence."""
        while not self._stop.is_set():
            await asyncio.sleep(_BATTERY_REFRESH_INTERVAL_S)
            if self._stop.is_set():
                return
            client = getattr(session, "client", None)
            if client is not None and not bool(
                getattr(client, "is_connected", False)
            ):
                return
            await self._print_battery_status(session)

    async def _battery_updates(self, session) -> None:
        """Battery replies must not hold up IMU or audio startup."""
        await self._print_battery_status(session)
        await self._battery_refresh_loop(session)

    async def _recording_sync_loop(self, session, check_live_mic: asyncio.Event) -> None:
        address = session.target_address.lower()
        status = ""

        def publish(message: str) -> None:
            nonlocal status
            if status != message:
                status = message
                if self.recording_status is not None:
                    self.recording_status(message)

        completed = None
        finished = False
        try:
            while not self._stop.is_set():
                try:
                    latest = await session.mic_recording_list(timeout_s=1.0)
                    if latest is not None and latest != completed:
                        if self.recording_known is None or not self.recording_known(address, latest):
                            finished = True  # Polling also finds notes whose FINISHED was missed.
                            publish(RECORDING_SYNC_MESSAGE)
                            await self._sync_recordings(session, address, latest, completed)
                        completed = latest
                    publish("")
                except OSError as exc:
                    if exc.errno == errno.EBUSY:
                        publish("")
                    else:
                        publish("同步录音失败，稍后重试")
                        log.warning("Ringo recording sync failed: %s", exc)
                except Exception as exc:
                    publish("同步录音失败，稍后重试")
                    log.warning("Ringo recording sync failed: %s", exc)
                if finished:
                    check_live_mic.set()
                finished = await session.wait_mic_recording_finished(_RECORDING_POLL_S)
        finally:
            publish("")

    async def _restore_live_mic_after_recording(self, session) -> bool:
        def live_requested():
            return self.audio_enabled and not self._pause_stream_requested.is_set() and not self._stop.is_set()

        baseline = self.pcm_callbacks
        if await self._wait_for_new_pcm(baseline, _POST_RECORDING_PCM_GRACE_S) or not live_requested():
            return True
        # A second button recording may already own the microphone.
        status = await session.mic_recording_status_get(timeout_s=1.0)
        if not live_requested() or self.pcm_callbacks > baseline:
            return True
        if status is None or status.recording:
            return False
        # Flash capture can stop live notifications while the SDK still
        # considers MIC active. Close the old decoder before the next MIC ON.
        if session.mic_active:
            await session.mic_off()
            await asyncio.sleep(_MIC_RESTART_PAUSE_S)
        if not live_requested():
            return True
        restored = await self._start_mic_and_wait(session, timeout_s=_INITIAL_PCM_TIMEOUT_S)
        if restored:
            print("[STREAM] Live PCM resumed after Ringo flash recording")
        return restored

    async def _sync_recordings(self, session, address: str, latest, completed) -> None:
        from ring_python_sdk.core.constants import MIC_ENCODE_ADPCM, MIC_RECORD_FLAG_ADPCM
        from ring_python_sdk.core.mic_recording import MicRecordingListItem, iter_mic_recording_blocks

        # LIST returns only the newest file. Retained recordings have sequential IDs;
        # an ENOENT marks the oldest file still on the ring. Store the head last so
        # knowing that item on reconnect means its earlier recordings were checked.
        previous_id = completed.recording_id if completed is not None else -1
        lower_id = previous_id if previous_id < latest.recording_id else -1
        finished = session.mic_recording_finished_items
        for recording_id in range(latest.recording_id - 1, lower_id, -1):
            try:
                raw = await session.mic_recording_download(
                    recording_id, _RECORDING_PAGE_BYTES, timeout_s=_RECORDING_PAGE_TIMEOUT_S,
                )
            except OSError as exc:
                if exc.errno == errno.ENOENT:
                    break
                raise
            encode = session.mic_recording_last_read_end.encode
            item = finished.get(recording_id)
            if item is None or item.bytes != len(raw) or item.encode != encode:
                # Downloaded frames carry uptime only, which can reset between clips.
                blocks = iter_mic_recording_blocks(raw)
                first = next(blocks, None)
                if first is None:
                    continue
                flags = MIC_RECORD_FLAG_ADPCM if encode == MIC_ENCODE_ADPCM else 0
                item = MicRecordingListItem(
                    recording_id, len(raw), (1 + sum(1 for _ in blocks)) * 100,
                    first.uptime_ms, 0, flags,
                )
            await asyncio.to_thread(self.recording_observer, address, item, raw, False)
            if finished.get(recording_id) is item:
                del finished[recording_id]

        if latest.bytes:
            raw = await session.mic_recording_download(
                latest.recording_id, _RECORDING_PAGE_BYTES,
                expected_bytes=latest.bytes, timeout_s=_RECORDING_PAGE_TIMEOUT_S,
            )
            await asyncio.to_thread(self.recording_observer, address, latest, raw, True)
            if finished.get(latest.recording_id) == latest:
                del finished[latest.recording_id]

    def _publish_battery_status(
        self,
        battery_pct: int | None,
        battery_mv: int | None,
        charge_status: int | None,
    ) -> None:
        """Publish battery state without letting presentation code affect BLE."""
        if self.battery_observer is None:
            return
        try:
            self.battery_observer(battery_pct, battery_mv, charge_status)
        except Exception as exc:
            print(f"Ring battery observer failed: {exc}")

    @staticmethod
    def _sdk_mic_diagnostics(session) -> str:
        """Return low-level SDK MIC counters for stall diagnosis.

        ``on_pcm`` only fires after a full MIC block has been reassembled and
        decoded.  These counters let us distinguish a true BLE/firmware stop
        from a case where MIC fragments still arrive but no complete block can
        be assembled.
        """
        mic = getattr(session, "mic", None)
        if mic is None:
            return "sdk_mic=none"

        stats = getattr(mic, "stats", None)
        packet_count = getattr(stats, "packet_count", -1)
        frame_count = getattr(stats, "frame_count", -1)
        dropped_packets = getattr(stats, "dropped_packet_count", -1)
        dropped_frames = getattr(stats, "dropped_frame_count", -1)

        assembler = getattr(mic, "_assembler", None)
        incomplete = getattr(assembler, "incomplete_notify_packets", -1)
        inflight = getattr(assembler, "inflight_frame_count", -1)
        assembled_frames = getattr(assembler, "completed_frames", -1)
        repeated_seq = getattr(assembler, "repeated_completed_seq_packets", -1)
        last_seq = getattr(assembler, "last_frame_seq", None)
        last_frag_idx = getattr(assembler, "last_frag_idx", None)
        last_frag_count = getattr(assembler, "last_frag_count", None)

        return (
            f"sdk_packets={packet_count}, decoded_blocks={frame_count}, "
            f"incomplete_notifies={incomplete}, inflight_frames={inflight}, "
            f"assembled_frames={assembled_frames}, "
            f"repeated_completed_seq_packets={repeated_seq}, "
            f"last_seq={last_seq}, last_frag={last_frag_idx}/{last_frag_count}, "
            f"dropped_packets={dropped_packets}, dropped_frames={dropped_frames}"
        )

    @staticmethod
    def _is_expected_windows_cancel(exc: BaseException) -> bool:
        """Return whether Bleak/WinRT cancelled pending I/O during teardown."""
        current: BaseException | None = exc
        while current is not None:
            if getattr(current, "winerror", None) in {
                995,
                1223,
                -2147023901,  # HRESULT_FROM_WIN32(ERROR_OPERATION_ABORTED)
                -2147023673,  # HRESULT_FROM_WIN32(ERROR_CANCELLED)
            }:
                return True
            text = str(current).casefold()
            if (
                "i/o operation has been aborted" in text
                or "operation was canceled by the user" in text
                or "operation was cancelled by the user" in text
                or "由于线程退出或应用程序请求" in text
                or "操作已被用户取消" in text
            ):
                return True
            current = current.__cause__ or current.__context__
        return False

    async def _shutdown_session(self, session, unbind_request=None) -> None:
        """Best-effort BLE shutdown that never hides the stream failure."""
        # Release before any fallible observer or BLE cleanup, including a
        # failed START/STOP. Each source/connection owns its own activities.
        self._gesture_activity.close()
        self._end_touchpad_activities()
        if bool(getattr(session, "touchpad_active", False)):
            try:await session.touchpad_off()
            except Exception as exc:print(f"Ring cleanup: touchpad STOP failed: {exc}")
        self.touchpad_active = False
        self.gestures_active = False
        if self.gesture_state_observer is not None:
            self.gesture_state_observer(False)
        if bool(getattr(session, "swipe_active", False)):
            try:
                await session.swipe_off()
            except Exception as exc:
                print(f"Ring cleanup: gesture STOP failed: {exc}")
        if bool(getattr(session, "imu_active", False)):
            try:
                await session.imu_off()
            except Exception as exc:
                print(f"Ring cleanup: IMU OFF failed during shutdown: {exc}")
        if session.mic_active:
            try:
                await session.mic_off()
            except Exception as exc:
                label = (
                    "Windows cancelled pending BLE I/O during shutdown (expected)"
                    if self._is_expected_windows_cancel(exc)
                    else "MIC OFF failed during shutdown"
                )
                print(f"Ring cleanup: {label}: {exc}")
        if unbind_request is not None:
            address, result = unbind_request
            try:
                async with asyncio.timeout(_R1_UNBIND_TIMEOUT_S):
                    await session.unbind(address)
            except Exception as exc:
                result.set_exception(exc)
            else:
                result.set_result(None)
        try:
            await session.disconnect()
        except Exception as exc:
            label = (
                "Windows cancelled pending BLE I/O during disconnect (expected)"
                if self._is_expected_windows_cancel(exc)
                else "disconnect failed"
            )
            print(f"Ring cleanup: {label}: {exc}")

    async def _connect_until_stopped(self, session):
        """Cancel discovery/connect on its BLE loop and await SDK cleanup."""
        def stopped():
            return self._stop.is_set() or (
                self._cancel_event is not None and self._cancel_event.is_set())

        if stopped():
            return None
        if self.device is not None:
            operation = session.connect_device(self.device)
        elif self.selector:
            print(f"Resolving selected Ring inside the BLE runtime loop: {self.selector}")
            operation = session.connect_target(self.selector)
        else:
            operation = session.connect()
        task = asyncio.create_task(operation)
        try:
            while not task.done() and not stopped():
                await asyncio.wait({task}, timeout=.02)
            if stopped():
                if not task.done():
                    task.cancel()
                # Do not cancel twice: the provider may be releasing a client
                # in its CancelledError handler. Keep that cleanup intact.
                await asyncio.gather(task, return_exceptions=True)
                return None
            return await task
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def _run_async(self) -> None:
        try:
            from ring_python_sdk import RingSession
            from ring_python_sdk.core.constants import (
                DEFAULT_CHANNELS,
                DEFAULT_SAMPLE_RATE,
                DEFAULT_SAMPLE_WIDTH_BYTES,
            )
        except ImportError as exc:
            raise RuntimeError(
                'Ringo support requires the bundled SDK dependencies. '
                'Install with: pip install -e ".[ring]"'
            ) from exc

        # Fail loudly if a future SDK changes the audio contract assumed by ProxiMic.
        contract = (
            int(DEFAULT_SAMPLE_RATE),
            int(DEFAULT_CHANNELS),
            int(DEFAULT_SAMPLE_WIDTH_BYTES),
        )
        if contract != (16_000, 1, 2):
            raise RuntimeError(
                "Unexpected ring SDK audio format: "
                f"sample_rate={contract[0]}, channels={contract[1]}, "
                f"sample_width={contract[2]} bytes; expected 16000/mono/PCM16"
            )

        if self.ring_family == "R1":
            try:
                from .r1_session import R1Session
            except ImportError as exc:
                raise RuntimeError("当前构建缺少 R1-PC SDK") from exc
            session = R1Session(on_pairing=self.pairing_observer)
        else:
            session = RingSession(
                name_keyword=self.name_keyword,
                timeout_s=self.timeout_s,
                data_root=self.data_root,
                auto_reconnect=False,
                battery_poll_enabled=False,
                connection_backend=_connection_backend(),
            )
        walk_task = None
        battery_refresh_task: asyncio.Task[None] | None = None
        recording_sync_task: asyncio.Task[None] | None = None
        check_live_mic = asyncio.Event()
        mic_retry_at = None

        try:
            connected = await self._connect_until_stopped(session)
            if connected is None:
                return
            if not connected:
                target = self.selector or self.name_keyword
                raise RuntimeError(f"Ringo device {target!r} not found or connection failed")
            connected_at = time.monotonic()
            transport = getattr(session, '_sdk_transport', None)
            device_info = getattr(session, 'device_info', None)
            info = getattr(transport, 'device_info', None) or device_info
            is_r1 = self.ring_family == "R1" or getattr(device_info, 'hw_rev', None) == 2
            if is_r1 or not getattr(device_info, 'microphone_available', True):
                self.microphone_unavailable_reason = "当前戒指没有可用的麦克风，请选择电脑麦克风"
            self.firmware_identity = {
                'address': getattr(session, 'target_address', ''),
                'version': getattr(info, 'firmware_version', getattr(info, 'fw_version', '')),
                'family': 'R1' if is_r1 else 'Ringo',
            }

            # BLE and the required NUS service are now validated.  Release the
            # connection phase before doing battery queries or starting audio.
            self._touchpad_endpoint = (asyncio.get_running_loop(), session)
            self._connected_ready.set()
            battery_refresh_task = asyncio.create_task(
                self._battery_updates(session),
                name="proximic-ring-battery-refresh",
            )

            while not self._stop.is_set() and not self._start_stream.is_set():
                client = getattr(session, "client", None)
                if client is not None and not bool(getattr(client, "is_connected", False)):
                    raise RuntimeError("Ring BLE connection was lost before audio started")
                await asyncio.sleep(0.05)

            if self._stop.is_set():
                return

            # Service discovery/notify completion is not firmware stream
            # readiness. Previously only MIC waited; gesture START could be
            # sent within 50 ms of connection, while the device was settling.
            while not self._stop.is_set():
                remaining = _INITIAL_MIC_SETTLE_S - (time.monotonic() - connected_at)
                if remaining <= 0:
                    break
                await asyncio.sleep(min(0.05, remaining))
            if self._stop.is_set():
                return

            # Firmware recognition has its own START; it never needs raw IMU.
            await self._start_gestures(session)
            if self._stop.is_set():
                return
            await self._start_touchpad(session)
            await self._start_imu_best_effort(session)
            if self.ring_family != "R1" and sys.platform == "darwin":
                walk_task = asyncio.create_task(self._walk_stream(session))

            if not self.audio_enabled:
                # Start with MIC off, but retain the same loop for a later
                # switch from a computer microphone to Ring audio.
                if self.gesture_error is not None:
                    raise RuntimeError(f"Ring 固件手势启动失败：{self.gesture_error}")
                self._pause_stream_requested.set()
                self._stream_paused.set()
                self._ready.set()
            else:
                started = await self._start_mic_and_wait(
                    session, timeout_s=_INITIAL_PCM_TIMEOUT_S,
                )
                if not started:
                    hint = ""
                    if self.encoding == "opus":
                        hint = " Opus mode needs opuslib and a native libopus runtime; try encoding pcm."
                    raise RuntimeError(
                        "Ring connected, but no microphone audio was received. "
                        f"The device was disconnected; reconnect manually.{hint}"
                    )

            if self.recording_observer is not None and not is_r1 and not self.microphone_unavailable_reason:
                recording_sync_task = asyncio.create_task(
                    self._recording_sync_loop(session, check_live_mic), name="proximic-ringo-recording-sync",
                )

            # Start the stall timer from MIC ON.  If the Ring never sends the
            # first callback, that is treated exactly like a stream stall.
            last_seen_callbacks = self.pcm_callbacks
            last_progress_at = time.monotonic()
            stall_reported = False
            startup_recovery_attempted = False
            while not self._stop.is_set():
                await asyncio.sleep(_WATCHDOG_POLL_S)

                client = getattr(session, "client", None)
                if client is not None and not bool(getattr(client, "is_connected", False)):
                    stream_diag = self.diagnostic_summary()
                    sdk_diag = str(
                        getattr(session, "last_disconnect_diagnostics", "")
                    ).strip() or self._sdk_mic_diagnostics(session)
                    print("[DISCONNECT] STREAM DIAG: " + stream_diag)
                    print("[DISCONNECT] SDK DIAG: " + sdk_diag)
                    raise RuntimeError(
                        "Ring BLE connection was physically lost\n"
                        f"[DIAG] {stream_diag}\n"
                        f"[DIAG] {sdk_diag}"
                    )

                if not self.audio_enabled or self._pause_stream_requested.is_set() or self._stream_paused.is_set():
                    self._watchdog_armed.clear()
                    if session.mic_active:
                        await session.mic_off()
                    mic_stopped_at = time.monotonic()
                    self._stream_paused.set()
                    while (
                        not self._stop.is_set()
                        and (not self.audio_enabled or self._pause_stream_requested.is_set())
                    ):
                        client = getattr(session, "client", None)
                        if client is not None and not bool(getattr(client, "is_connected", False)):
                            raise RuntimeError("Ring BLE connection was physically lost")
                        await asyncio.sleep(0.05)
                    if self._stop.is_set():
                        return

                    remaining_pause = _MIC_RESTART_PAUSE_S - (
                        time.monotonic() - mic_stopped_at
                    )
                    if remaining_pause > 0:
                        await asyncio.sleep(remaining_pause)
                    self._stream_paused.clear()
                    check_live_mic.clear()
                    mic_retry_at = None
                    try:
                        started = await self._start_mic_and_wait(
                            session, timeout_s=_INITIAL_PCM_TIMEOUT_S,
                        )
                        restart_error = None
                    except Exception as exc:
                        started, restart_error = False, exc
                    if not started:
                        # A failed MIC ON is recoverable when switching back
                        # to a computer microphone. Only real BLE failures
                        # tear down this session; tell the caller and stay off.
                        if session.mic_active:
                            await session.mic_off()
                        self._resume_error = restart_error or RuntimeError("Ring 麦克风未返回音频")
                        self._buffer_audio.clear()
                        self._pause_stream_requested.set()
                        self._stream_paused.set()
                        self._ready.set()
                        self._resume_finished.set()
                        continue
                    last_seen_callbacks = self.pcm_callbacks
                    last_progress_at = time.monotonic()
                    self._resume_finished.set()
                    continue

                # Only the stream owner sends MIC commands. A new FINISHED
                # can wake a deferred recovery as soon as the next note ends.
                if check_live_mic.is_set() or (mic_retry_at is not None and time.monotonic() >= mic_retry_at):
                    check_live_mic.clear()
                    try:
                        restored = await self._restore_live_mic_after_recording(session)
                    except Exception as exc:
                        log.warning("Ringo live MIC recovery after flash recording failed: %s", exc)
                        restored = False
                    mic_retry_at = None if restored else time.monotonic() + _RECORDING_POLL_S
                    if restored:
                        last_seen_callbacks = self.pcm_callbacks
                        last_progress_at = time.monotonic()
                        stall_reported = False
                    continue

                callbacks_now = self.pcm_callbacks
                now = time.monotonic()

                # Model construction/import can temporarily monopolize Python
                # execution even though BLE runs on its own thread.  The UI
                # deliberately leaves the watchdog disarmed until models are
                # ready and a fresh post-load PCM callback has been observed.
                if not self._watchdog_armed.is_set():
                    last_seen_callbacks = callbacks_now
                    last_progress_at = now
                    continue

                if callbacks_now > last_seen_callbacks:
                    if stall_reported:
                        print(
                            "[STREAM] PCM callbacks resumed after the temporary stall; "
                            "keeping the existing BLE session"
                        )
                        stall_reported = False
                    last_seen_callbacks = callbacks_now
                    last_progress_at = now
                    continue

                if stall_reported:
                    # Match the proven firmware receiver behavior: a decoded
                    # PCM gap is observable, but it is not a reason to tear down
                    # a still-connected Windows BLE session.  read() remains
                    # blocked until audio resumes or the user disconnects.
                    continue

                stalled_for = now - last_progress_at

                if (
                    mic_retry_at is None
                    and not startup_recovery_attempted
                    and self.pcm_callbacks <= _EARLY_STARTUP_MAX_CALLBACKS
                    and stalled_for >= _EARLY_STARTUP_STALL_S
                ):
                    startup_recovery_attempted = True
                    print(
                        "[STREAM] Audio stopped during MIC startup after "
                        f"{self.pcm_callbacks} callback(s); restarting MIC once "
                        "before the firmware drops BLE"
                    )
                    if session.mic_active:
                        await session.mic_off()
                    await asyncio.sleep(_MIC_RECOVERY_PAUSE_S)
                    recovered = await self._start_mic_and_wait(
                        session,
                        timeout_s=_INITIAL_PCM_TIMEOUT_S,
                    )
                    if recovered:
                        last_seen_callbacks = self.pcm_callbacks
                        last_progress_at = time.monotonic()
                        print(
                            "[STREAM] MIC startup recovery succeeded; "
                            "continuing on the existing BLE connection"
                        )
                        continue
                    print(
                        "[STREAM] MIC startup recovery did not produce audio; "
                        "waiting for the BLE state to settle"
                    )

                if stalled_for < _WATCHDOG_STALL_S:
                    continue

                # Heavy local inference can briefly delay both this coroutine
                # and Bleak's notification callbacks.  Yield once so queued or
                # newly-arriving notifications are handled before declaring a
                # stream stall. Recovery for a completed flash recording is
                # handled separately above.
                await asyncio.sleep(_WATCHDOG_CONFIRM_S)
                callbacks_confirmed = self.pcm_callbacks
                if callbacks_confirmed > last_seen_callbacks:
                    last_seen_callbacks = callbacks_confirmed
                    last_progress_at = time.monotonic()
                    continue

                now = time.monotonic()
                stalled_for = now - last_progress_at

                print(
                    "[WATCHDOG] PCM STREAM STALLED: "
                    f"no new callback for {stalled_for:.1f}s; "
                    f"callbacks={self.pcm_callbacks}, "
                    f"samples={self.samples_received}."
                )
                print(
                    "[WATCHDOG] SDK MIC DIAG: "
                    + self._sdk_mic_diagnostics(session)
                )

                print(
                    "[STREAM] Keeping the BLE session open and waiting for audio "
                    "to resume; disconnect manually if the device does not recover"
                )
                stall_reported = True
        except BaseException as exc:
            # Publish transport/startup failure before SDK shutdown awaits.
            # The runtime watcher can then stop interaction and show the
            # disconnect notice while slow BLE cleanup is still in progress.
            self._signal_error(exc)
            raise
        finally:
            with self._unbind_lock:
                self._touchpad_endpoint = None
                unbind_request = self._unbind_request
            if walk_task is not None:
                walk_task.cancel()
                await asyncio.gather(walk_task, return_exceptions=True)
                session.on_walk_packet = None
                self._walk_owns_imu = False
            requests = list(self._touchpad_requests)
            for task in requests:
                task.cancel()
            if requests:
                await asyncio.gather(*requests, return_exceptions=True)
            if recording_sync_task is not None:
                recording_sync_task.cancel()
                await asyncio.gather(recording_sync_task, return_exceptions=True)
            if battery_refresh_task is not None:
                battery_refresh_task.cancel()
                try:
                    await battery_refresh_task
                except asyncio.CancelledError:
                    pass
            await self._shutdown_session(session, unbind_request)

    async def _start_gestures(self, session) -> None:
        if self.gesture_observer is None:
            return
        start = None
        try:
            self._gesture_activity.start()
            print("[GESTURE_STARTUP] resetting device gesture stream before START")
            start = asyncio.create_task(session.swipe_on(
                on_trigger=self.gesture_observer, print_events=False,
                print_triggers=False, print_profile=False, reset_device=True))
            while not start.done():
                if self._stop.is_set():
                    return
                await asyncio.wait({start}, timeout=0.05)
            if self._stop.is_set():
                return
            await start
            self.gestures_active = True
            if self.gesture_state_observer is not None:
                self.gesture_state_observer(True)
            print("[GESTURE_STARTUP] START sent; firmware output not yet confirmed (26 06 / 26 07)")
        except BaseException as exc:
            self._gesture_activity.close()
            if not isinstance(exc, Exception):
                raise
            self.gesture_error = exc
            self.gestures_active = False
            if self.gesture_state_observer is not None:
                self.gesture_state_observer(False)
            raise RuntimeError(f"Ring 固件手势启动失败：{exc}") from exc
        finally:
            if start is not None:
                if not start.done():
                    start.cancel()
                await asyncio.gather(start, return_exceptions=True)
            if self._stop.is_set():
                self._gesture_activity.close()

    def gesture_diagnostics(self) -> dict:
        """Separate device packet evidence from host START and action routing."""
        endpoint = self._touchpad_endpoint
        processor = getattr(endpoint[1], "swipe", None) if endpoint else None
        stats = getattr(processor, "stats", None)
        packets = int(getattr(stats, "packet_count", 0))
        result = {
            "device_packet_count": packets,
            "device_trigger_count": int(getattr(stats, "trigger_count", 0)),
            "invalid_packet_count": int(getattr(stats, "invalid_packet_count", 0)),
            "callback_error_count": int(getattr(stats, "callback_error_count", 0)),
            "startup_evidence": ("device_packets" if packets else
                                 "start_sent" if self.gestures_active else "not_started"),
        }
        return result

    def _submit_touchpad(self, enabled, options):
        """Return a Future immediately; all SDK calls stay on the owning BLE loop."""
        endpoint = self._touchpad_endpoint
        if endpoint is None or self._stop.is_set():
            result = Future()
            result.set_exception(ConnectionError("Ring 未连接，请在首页连接设备"))
            return result
        loop, session = endpoint

        async def apply():
            task = asyncio.current_task()
            self._touchpad_requests.add(task)
            try:
                if self._stop.is_set() or self._touchpad_endpoint is not endpoint:
                    raise ConnectionError("Ring 连接已结束")
                if enabled:
                    callback = options.pop("on_stopped", None)
                    def stopped(error):
                        self.touchpad_active = False
                        self.touchpad_error = error
                        if callback is not None:
                            callback(error)
                    if session.touchpad_active:
                        raise RuntimeError("触摸板正在运行，请先停止")
                    await self._begin_touchpad(session, **options, on_stopped=stopped)
                    self.touchpad_active = bool(session.touchpad_active)
                    self.touchpad_error = None
                else:
                    try:
                        await session.touchpad_off()
                    finally:
                        # The SDK stopped callback releases only that stream's
                        # scope; a concurrently queued START owns a different one.
                        self.touchpad_active = False
            finally:
                self._touchpad_requests.discard(task)

        async def serialized_apply():
            # Raw2 may wait indefinitely for the first token. RingSession
            # owns its lifecycle lock and lets STOP interrupt a pending START.
            if enabled and options.get('protocol') == 'raw2':
                return await apply()
            if self._touchpad_control_lock is None:
                self._touchpad_control_lock = asyncio.Lock()
            async with self._touchpad_control_lock:
                return await apply()

        coroutine = serialized_apply()
        try:
            return asyncio.run_coroutine_threadsafe(coroutine, loop)
        except RuntimeError:
            coroutine.close()
            result = Future()
            result.set_exception(ConnectionError("Ring 连接已结束"))
            return result

    def connected_raw2_firmware(self) -> bool | None:
        """Whether the connected ring runs a Raw2 touchpad firmware.

        None while not connected through the provider SDK (no verified INFO).
        Reads an immutable INFO snapshot; safe from the UI thread.
        """
        endpoint = self._touchpad_endpoint
        if endpoint and self.ring_family == 'R1':
            return True
        transport = getattr(endpoint[1], '_sdk_transport', None) if endpoint else None
        info = getattr(transport, 'device_info', None)
        if info is None:
            return None
        from ring_python_sdk.touchpad.raw2_model import raw2_firmware
        return raw2_firmware(info)

    def start_touchpad(self, **options):
        """Start touchpad dynamically on the existing connection; never block UI."""
        return self._submit_touchpad(True, options)

    def stop_touchpad(self):
        return self._submit_touchpad(False, {})

    def _end_touchpad_activities(self):
        for activity in tuple(self._touchpad_activities):
            activity.close()
        self._touchpad_activities.clear()

    async def _begin_touchpad(self, session, *, on_stopped, **options):
        # Touchpad and microphone streams share BLE but own separate lifetimes.
        activity = MacActivity('Mythlink touchpad trajectory input', latency_critical=True)
        self._touchpad_activities.add(activity)
        activity.start()
        released = False
        def release():
            nonlocal released
            if released:
                return
            released = True
            activity.close()
            self._touchpad_activities.discard(activity)
        def stopped(error):
            release()
            if on_stopped is not None:
                on_stopped(error)
        try:
            self._walk_touchpad_starting = True
            if self._walk_control is not None:
                async with self._walk_control:
                    if self._walk_owns_imu:
                        await session.imu_off()
                        self._walk_owns_imu = False
            await session.touchpad_on(**options, on_stopped=stopped)
        except BaseException:
            release()
            raise
        finally:
            self._walk_touchpad_starting = False

    async def _start_touchpad(self, session) -> None:
        """Opt-in typed events on the existing BLE loop; no OS mouse injection."""
        if self.touchpad_observer is None:
            return
        def stopped(error):
            self.touchpad_active = False
            self.touchpad_error = error
            if self.touchpad_state_observer is not None:
                self.touchpad_state_observer(False)
        try:
            await self._begin_touchpad(session, on_event=self.touchpad_observer,
                                       on_stopped=stopped, duration_s=self.touchpad_duration_s)
            self.touchpad_active = True
            self.touchpad_error = None
            if self.touchpad_state_observer is not None:
                self.touchpad_state_observer(True)
        except Exception as exc:
            stopped(exc)
            raise RuntimeError(f"Ring touchpad startup failed: {exc}") from exc

    async def _walk_stream(self, session):
        # The existing BLE loop owns all START/STOP commands, including touchpad takeovers.
        self._walk_control = asyncio.Lock()
        while not self._stop.is_set():
            try:
                async with self._walk_control:
                    observer = self.walk_observer
                    session.on_walk_packet = observer
                    if observer is None and self._walk_owns_imu:
                        await session.imu_off()
                        self._walk_owns_imu = False
                    elif (observer and not session.imu_active and not session.touchpad_active
                          and not session.quaternion_active and not self._walk_touchpad_starting):
                        # Use six-axis mode so Ringo8F56 keeps reporting firmware gestures.
                        await session.imu_on(gyro_hz=200, accel_hz=200, accel_fs=16,
                                             frames_per_packet=10, lp=False, record=False)
                        self._walk_owns_imu = True
            except Exception as error:
                print(f"Walk IMU unavailable: {error}")
                await asyncio.sleep(3)
            await asyncio.sleep(0.25)

    async def _start_imu_best_effort(self, session) -> None:
        """Start the shared IMU stream, but never fail the audio session."""
        if self.imu_observer is None and self.imu_sample_observer is None:
            return
        imu_on = getattr(session, "imu_on", None)
        if not callable(imu_on):
            self.imu_error = RuntimeError("Ring SDK does not expose imu_on")
            self.imu_stream_error = self.imu_error
            print(f"Ring IMU unavailable: {self.imu_error}")
            return
        try:
            await imu_on(
                gyro_hz=self.imu_hz,
                accel_hz=self.imu_hz,
                frames_per_packet=_DEFAULT_IMU_FRAMES_PER_PACKET,
                on_sample=self._on_imu_sample,
            )
            print(
                "Ring IMU collection enabled: "
                f"{self.imu_hz} Hz, {_DEFAULT_IMU_FRAMES_PER_PACKET} frames/packet"
            )
        except BaseException as exc:
            self.imu_error = exc
            self.imu_stream_error = exc
            print(f"Ring IMU unavailable; microphone audio will continue: {exc}")

"""Sensor start/stop controls (MIC/IMU/PPG/Swipe/Button/R2W/LED/BLE test)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from ring_python_sdk.audio import AudioProcessor
from ring_python_sdk.audio.opus_codec import OpusUnavailableError
from ring_python_sdk.ble import (
    send_ble_test_start,
    send_ble_test_stop,
    send_imu_start,
    send_imu_stop,
    send_imu_calibration_get,
    send_imu_calibration_run,
    send_led_blink,
    send_led_mode,
    send_led_set,
    send_mic_control,
    send_mic_record_list,
    send_mic_record_read,
    send_mic_record_start,
    send_mic_record_status_get,
    send_mic_record_stop,
    send_ppg_start,
    send_ppg_stop,
    send_swipe_start,
    send_swipe_stop,
    send_wear_calibrate,
    send_wear_calibration_get,
    send_health_start,
    send_health_stop,
    send_health_status_get,
    send_health_read,
    send_health_list,
)
from ring_python_sdk.ble_test.processor import BleTestProcessor
from ring_python_sdk.button.processor import ButtonProcessor
from ring_python_sdk.session.control import serialized_control, wait_control_reply
from ring_python_sdk.core.constants import (
    DEFAULT_BLE_TEST_DURATION_S,
    DEFAULT_BLE_TEST_PACKET_COUNT,
    DEFAULT_BLE_TEST_PAYLOAD_SIZE,
    DEFAULT_BLE_TEST_PPS,
    DEFAULT_BUTTON_OUTPUT,
    DEFAULT_IMU_ACCEL_FS_G,
    DEFAULT_IMU_ACCEL_HZ,
    DEFAULT_IMU_FRAMES_PER_PACKET,
    DEFAULT_IMU_GYRO_FS_DPS,
    DEFAULT_IMU_GYRO_HZ,
    DEFAULT_IMU_OUTPUT,
    DEFAULT_LED_BLINK_MS,
    DEFAULT_LED_BLINK_PERIOD_MS,
    DEFAULT_LED_BREATHE_PERIOD_MS,
    DEFAULT_LED_BRIGHTNESS,
    DEFAULT_OUTPUT,
    DEFAULT_PPG_OUTPUT,
    DEFAULT_PPG_RAW_OUTPUT,
    DEFAULT_RAISE_TO_WAKE_OUTPUT,
    DEFAULT_SWIPE_OUTPUT,
    DEFAULT_WEAR_OUTPUT,
    IMU_ENCODE_RAW,
    IMU_ENCODE_TOKEN,
    MIC_RECORD_ID_LATEST,
    imu_encode_name,
    LED_MODE_BLINK,
    LED_MODE_BREATHE,
    LED_MODE_ON,
    LED_MODE_PULSE,
)
from ring_python_sdk.core.mic_recording import (
    MicRecordingDownloadError,
    iter_mic_recording_blocks,
)
from ring_python_sdk.imu import ImuProcessor
from ring_python_sdk.imu.processor import ImuSample
from ring_python_sdk.plots import create_imu_plot
from ring_python_sdk.ppg.processor import PpgProcessor, PpgSample
from ring_python_sdk.raise_to_wake.processor import RaiseToWakeProcessor
from ring_python_sdk.session.types import MIC_ENCODE, PPG_MODE
from ring_python_sdk.swipe.processor import SwipeProcessor
from ring_python_sdk.swipe.events import SwipeResult
from ring_python_sdk.public_protocol import quaternion_start_command


_SWIPE_RESET_SETTLE_S = 0.25


class SensorsMixin:
    async def mic_on(
        self,
        encode_name: str = "adpcm",
        *,
        hardware_gain_db: float | None = None,
        software_gain_db: float | None = None,
        on_pcm: Callable[[int, bytes], None] | None = None,
    ) -> None:
        assert self.client is not None
        if self.mic_active:
            print("mic already on")
            return
        encode = MIC_ENCODE.get(encode_name.lower())
        if encode is None:
            print("mic encode: pcm | adpcm | opus")
            return
        path = self._seg_path("mic", DEFAULT_OUTPUT)
        try:
            self.mic = AudioProcessor(
                path,
                print_frames=self.print_flags.mic,
                live_plot=self.audio_plot if self.audio_plot_enabled else None,
                encoding=encode_name.lower(),
                on_pcm=on_pcm,
            )
        except OpusUnavailableError as exc:
            print(str(exc))
            return
        # Notifications can arrive before the START write returns.
        self.mic_active = True
        try:
            await send_mic_control(
                self.client,
                self.rx_uuid,
                on=True,
                encode=encode,
                hardware_gain_db=hardware_gain_db,
                software_gain_db=software_gain_db,
            )
        except BaseException:
            self.mic_active = False
            if self.mic is not None:
                self.mic.close()
                self.mic = None
            # START may have reached the device before cancellation/failure.
            try:
                await send_mic_control(self.client, self.rx_uuid, on=False)
            except Exception:
                pass
            raise
        print(f"mic capturing -> {path}")

    async def mic_off(self) -> None:
        assert self.client is not None
        if not self.mic_active:
            print("mic already off")
            return
        self.mic_active = False
        try:
            await send_mic_control(self.client, self.rx_uuid, on=False)
        finally:
            processor, self.mic = self.mic, None
            if processor is not None:
                processor.close()
                self.saved_paths.append(processor.output_path)
                print(f"mic saved: {processor.output_path}")

    async def quaternion_on(self, *, on_frame, sample_rate_hz=200, frames_per_packet=10):
        """Subscribe to public SDK quaternion frames; independent of gestures.

        Shares the IMU stream with raw capture, so the two modes are exclusive.
        Callback runs on the BLE loop and must return promptly.
        """
        command = quaternion_start_command(sample_rate_hz, frames_per_packet)
        if not callable(on_frame):
            raise TypeError("on_frame must be callable")
        if self.imu_active or self._imu_starting or self._imu_stopping or self.quaternion_active or self.touchpad_active:
            raise RuntimeError("Stop the current IMU/quaternion/touchpad stream first")
        if self.client is None or not self.client.is_connected:
            raise RuntimeError("Ring is not connected")
        self.quaternion_rate_hz = sample_rate_hz
        self.quaternion_callback = on_frame
        self.quaternion_active = True
        try:
            await self.client.write_gatt_char(self.rx_uuid, command, response=False)
            await asyncio.sleep(.05)
        except BaseException:
            try:
                await self.quaternion_off()
            except Exception:
                pass
            raise

    async def quaternion_off(self):
        if not self.quaternion_active:
            return
        self.quaternion_active = False
        self.quaternion_callback = None
        self._imu_stopping = True
        try:
            if self.client is not None and self.client.is_connected:
                await self.client.write_gatt_char(self.rx_uuid, b"\x21\x01", response=False)
                await asyncio.sleep(.05)
        finally:
            self._imu_stopping = False

    @serialized_control
    async def mic_recording_status_get(self, *, timeout_s: float | None = None):
        assert self.client is not None
        self._mic_record_status_event.clear()
        await send_mic_record_status_get(self.client, self.rx_uuid)
        try:
            await wait_control_reply(
                self, self._mic_record_status_event,
                self.timeout_s if timeout_s is None else timeout_s,
            )
        except TimeoutError:
            return None
        return self.mic_recording_status

    @serialized_control
    async def _mic_recording_control(self, *, start: bool):
        assert self.client is not None
        self._mic_record_status_event.clear()
        if start:
            await send_mic_record_start(self.client, self.rx_uuid)
        else:
            await send_mic_record_stop(self.client, self.rx_uuid)
        try:
            await wait_control_reply(
                self, self._mic_record_status_event, self.timeout_s
            )
        except TimeoutError:
            pass
        return self.mic_recording_status

    async def mic_recording_start(self):
        """Start the same flash recording used by button double-click."""
        return await self._mic_recording_control(start=True)

    async def mic_recording_stop(self):
        """Stop the active flash recording and finalize it."""
        return await self._mic_recording_control(start=False)

    async def wait_mic_recording_finished(self, timeout_s: float) -> bool:
        """Return True on a persisted recording notification, False on poll timeout."""
        try:
            await asyncio.wait_for(self._mic_record_finished_event.wait(), timeout_s)
        except TimeoutError:
            return False
        self._mic_record_finished_event.clear()
        return True

    @serialized_control
    async def mic_recording_list(self, *, timeout_s: float | None = None):
        assert self.client is not None
        self._mic_record_list_event.clear()
        self.mic_recording_latest_id = None
        self.mic_recording_latest_info = None
        await send_mic_record_list(self.client, self.rx_uuid)
        try:
            await wait_control_reply(
                self, self._mic_record_list_event,
                self.timeout_s if timeout_s is None else timeout_s,
            )
        except TimeoutError:
            pass
        return self.mic_recording_latest_info

    @serialized_control
    async def mic_recording_read(
        self,
        recording_id: int = MIC_RECORD_ID_LATEST,
        offset: int = 0,
        max_len: int = 0,
        *,
        timeout_s: float | None = None,
    ):
        assert self.client is not None
        self._mic_record_read_event.clear()
        self._mic_record_read_buf = bytearray()
        self._mic_record_read_off = offset
        self._mic_record_read_next_off = offset
        self._mic_record_read_error = None
        self.mic_recording_last_data = None
        self.mic_recording_last_read_end = None
        await send_mic_record_read(
            self.client, self.rx_uuid, recording_id, offset, max_len
        )
        try:
            await wait_control_reply(
                self, self._mic_record_read_event,
                self.timeout_s if timeout_s is None else timeout_s,
            )
        except TimeoutError as exc:
            raise MicRecordingDownloadError(
                f"MIC recording READ at offset {offset} timed out without READ_END"
            ) from exc
        if self._mic_record_read_error is not None:
            raise MicRecordingDownloadError(self._mic_record_read_error)
        end = self.mic_recording_last_read_end
        if end is None or (not end.err_code and end.next_offset != self._mic_record_read_next_off):
            raise MicRecordingDownloadError("MIC recording READ_END offset mismatch")
        return self.mic_recording_last_data, end

    async def mic_recording_download(
        self,
        recording_id: int = MIC_RECORD_ID_LATEST,
        max_len: int = 0,
        *,
        expected_bytes: int | None = None,
        timeout_s: float | None = None,
    ) -> bytes:
        """Download one complete recording, rejecting gaps and truncation."""
        if expected_bytes is not None and expected_bytes < 0:
            raise ValueError("expected_bytes must be non-negative")
        offset = 0
        buf = bytearray()
        resolved_id = recording_id
        encode = None
        while True:
            data, end = await self.mic_recording_read(
                resolved_id, offset, max_len, timeout_s=timeout_s,
            )
            if end.err_code:
                raise OSError(-end.err_code, "MIC recording upload failed")
            if end.encode not in (1, 2) or (encode is not None and end.encode != encode):
                raise MicRecordingDownloadError("MIC recording codec changed or is unsupported")
            if (resolved_id != MIC_RECORD_ID_LATEST and end.recording_id != resolved_id) or (
                data is not None and data.recording_id != end.recording_id
            ):
                raise MicRecordingDownloadError("MIC recording ID changed during download")
            if data is not None:
                buf.extend(data.payload)
            if expected_bytes is not None and len(buf) > expected_bytes:
                raise MicRecordingDownloadError("MIC recording exceeds the expected length")
            if end.next_offset <= offset and not end.done:
                raise MicRecordingDownloadError("MIC recording page made no progress")
            resolved_id = end.recording_id
            encode = end.encode
            offset = end.next_offset
            if end.done:
                break
        raw = bytes(buf)
        if len(raw) != offset:
            raise MicRecordingDownloadError("MIC recording download length mismatch")
        if expected_bytes is not None and len(raw) != expected_bytes:
            raise MicRecordingDownloadError(
                f"downloaded {len(raw)} bytes, expected {expected_bytes}"
            )
        try:
            for _ in iter_mic_recording_blocks(raw):
                pass
        except ValueError as exc:
            raise MicRecordingDownloadError(str(exc)) from exc
        return raw

    # --- imu ---
    async def imu_on(
        self,
        gyro_hz: int = DEFAULT_IMU_GYRO_HZ,
        accel_hz: int = DEFAULT_IMU_ACCEL_HZ,
        gyro_fs: int = DEFAULT_IMU_GYRO_FS_DPS,
        accel_fs: int = DEFAULT_IMU_ACCEL_FS_G,
        frames_per_packet: int = DEFAULT_IMU_FRAMES_PER_PACKET,
        encode_mode: int = IMU_ENCODE_RAW,
        lp: bool = False,
        *,
        record: bool = True,
        on_sample: Callable[[ImuSample], None] | None = None,
    ) -> None:
        assert self.client is not None
        if self._imu_starting or self._imu_stopping:
            raise RuntimeError("IMU mode is starting/stopping; wait before switching")
        if self.imu_active:
            print("imu already on")
            return
        if self.quaternion_active or self.touchpad_active:
            raise RuntimeError("Stop quaternion/touchpad capture before starting raw IMU")
        if lp and encode_mode != IMU_ENCODE_RAW:
            raise ValueError("IMU LP mode only supports encode_mode=raw")
        path = self._seg_path("imu", DEFAULT_IMU_OUTPUT) if record else None
        encode_name = imu_encode_name(encode_mode)
        if self.imu_plot_enabled and self.imu_plot is None:
            self.imu_plot = create_imu_plot(
                window_seconds=self.imu_plot_window,
                expected_hz=max(gyro_hz, accel_hz),
            )
            self.imu_plot.setup()
        elif self.imu_plot is not None:
            self.imu_plot.set_expected_hz(max(gyro_hz, accel_hz))
        self.imu = ImuProcessor(
            path,
            None,
            print_samples=self.print_flags.imu,
            gyro_fs_dps=gyro_fs,
            accel_fs_g=accel_fs,
            gyro_hz=gyro_hz,
            accel_hz=accel_hz,
            frames_per_packet=frames_per_packet,
            live_plot=self.imu_plot if self.imu_plot_enabled else None,
            imu_chip=self.imu_chip,
            encode_mode=encode_name,
            lp=lp,
            on_sample=on_sample,
        )
        self._imu_starting = True
        try:
            await send_imu_start(
                self.client,
                self.rx_uuid,
                gyro_hz,
                accel_hz,
                gyro_fs,
                accel_fs,
                frames_per_packet,
                encode_mode,
                lp=lp,
            )
            self.imu_active = True
        finally:
            self._imu_starting = False
        mode_tag = f"{encode_name}+lp" if lp else encode_name
        print(f"imu capturing ({mode_tag})" + (f" -> {path}" if path is not None else ""))

    async def imu_off(self) -> None:
        assert self.client is not None
        if not self.imu_active:
            print("imu already off")
            return
        await send_imu_stop(self.client, self.rx_uuid)
        if self.imu is not None:
            self.imu.close()
            if self.imu.csv_path is not None:
                self.saved_paths.append(self.imu.csv_path)
                print(f"imu saved: {self.imu.csv_path}")
            self.imu = None
        self.imu_active = False

    async def imu_calibration(self) -> None:
        assert self.client is not None
        await send_imu_calibration_get(self.client, self.rx_uuid)

    async def imu_calibrate(self) -> None:
        assert self.client is not None
        await send_imu_calibration_run(self.client, self.rx_uuid)

    # --- ppg ---
    async def ppg_on(
        self,
        mode_name: str = "hrs",
        *,
        send_raw: bool = False,
        on_sample: Callable[[PpgSample], None] | None = None,
    ) -> None:
        assert self.client is not None
        mode = PPG_MODE.get(mode_name.lower())
        if mode is None:
            print("ppg mode: hrs | spo2 | wear")
            return
        mode_label = {0: "hrs", 1: "spo2", 2: "wear"}[mode]
        # Wear already streams IR via WEAR_PACKET; send_raw only applies to HRS/SpO2.
        want_raw = bool(send_raw) and mode != 2
        if self.ppg_active:
            if self.ppg_mode == mode_label and self.ppg_send_raw == want_raw:
                print(f"ppg already on ({mode_label}{' raw' if want_raw else ''})")
                return
            await self.ppg_off()
        default = DEFAULT_WEAR_OUTPUT if mode == 2 else DEFAULT_PPG_OUTPUT
        path = self._seg_path("ppg", default)
        raw_path = (
            self._seg_path("ppg_raw", DEFAULT_PPG_RAW_OUTPUT) if want_raw else None
        )
        # ppg on implies printing vitals (hr / spo2 / wear) to TUI Log.
        self.print_flags.ppg = True
        self.ppg = PpgProcessor(
            path,
            print_samples=True,
            wear_csv_path=path if mode == 2 else None,
            raw_csv_path=raw_path,
            mode=mode_label,
            log=self.emit_live,
            on_sample=on_sample,
        )
        await send_ppg_start(self.client, self.rx_uuid, mode, send_raw=want_raw)
        self.ppg_active = True
        self.ppg_mode = mode_label
        self.ppg_send_raw = want_raw
        suffix = " raw" if want_raw else ""
        print(f"ppg capturing ({mode_label}{suffix}) -> {path}")

    async def ppg_off(self) -> None:
        assert self.client is not None
        if not self.ppg_active:
            print("ppg already off")
            return
        await send_ppg_stop(self.client, self.rx_uuid)
        if self.ppg is not None:
            self.ppg.close()
            self.saved_paths.append(self.ppg.csv_path)
            print(f"ppg saved: {self.ppg.csv_path}")
            self.ppg = None
        self.ppg_active = False
        self.ppg_mode = ""
        self.ppg_send_raw = False

    async def ppg_calibrate(self) -> None:
        assert self.client is not None
        await send_wear_calibrate(self.client, self.rx_uuid)

    async def ppg_calibration(self) -> None:
        assert self.client is not None
        await send_wear_calibration_get(self.client, self.rx_uuid)

    def emit_live(self, line: str) -> None:
        """Queue a line for TUI Log (BLE notify path; not stdout)."""
        self.live_logs.append(line)

    def drain_live_logs(self) -> list[str]:
        """Pop all pending live log lines (oldest first)."""
        out: list[str] = []
        while self.live_logs:
            out.append(self.live_logs.popleft())
        return out

    # --- swipe / button ---
    async def swipe_on(
        self,
        *,
        on_event: Callable[[SwipeResult], None] | None = None,
        on_trigger: Callable[[SwipeResult], None] | None = None,
        print_events: bool = False,
        print_triggers: bool = True,
        print_profile: bool = True,
        reset_device: bool = False,
    ) -> None:
        """Receive firmware classifications and triggers (legacy and V2).

        No host IMU model is run. Callbacks execute synchronously on the BLE
        notification path; enqueue expensive work. An already-active capture
        keeps its callbacks until swipe_off() is called. Logging flags only
        control SDK log lines, never callback delivery or CSV recording.

        reset_device clears an unknown device-side stream before a new host
        capture. A new RingSession's swipe_active=False does not prove that the
        firmware stopped after the previous host exited or detached from BLE.
        STOP/START have no firmware acknowledgement; output is separate evidence.
        """
        assert self.client is not None
        if self.swipe_active:
            print("swipe already on")
            return
        if reset_device:
            # Force the wire STOP even though this new host has no local stream.
            # No processor/callback exists yet, so pending old events are ignored.
            await send_swipe_stop(self.client, self.rx_uuid)
            await asyncio.sleep(_SWIPE_RESET_SETTLE_S)
            if not self.client.is_connected:
                raise ConnectionError("Ring disconnected during gesture reset")
        path = self._seg_path("swipe", DEFAULT_SWIPE_OUTPUT)
        self.print_flags.swipe = bool(print_events)
        self.swipe = SwipeProcessor(
            path, print_events=print_events, log=self.emit_live,
            on_event=on_event, on_trigger=on_trigger,
            print_triggers=print_triggers, print_profile=print_profile,
        )
        # Firmware can notify before the START write completes.
        self.swipe_active = True
        try:
            await send_swipe_start(self.client, self.rx_uuid)
        except BaseException:
            if self.swipe is not None:
                self.swipe.close()
                self.swipe = None
            self.swipe_active = False
            raise
        print(f"swipe capturing -> {path}")

    async def swipe_off(self) -> None:
        assert self.client is not None
        if not self.swipe_active:
            print("swipe already off")
            return
        try:
            await send_swipe_stop(self.client, self.rx_uuid)
        finally:
            if self.swipe is not None:
                self.swipe.close()
                self.saved_paths.append(self.swipe.csv_path)
                print(f"swipe saved: {self.swipe.csv_path}")
                self.swipe = None
            self.swipe_active = False

    async def _ensure_button_capture(self) -> None:
        """Button is always-on in firmware; start host capture whenever linked."""
        if self.button_active:
            return
        path = self._seg_path("button", DEFAULT_BUTTON_OUTPUT)
        self.print_flags.button = True
        self.button = ButtonProcessor(
            path, print_events=True, log=self.emit_live
        )
        self.button_active = True
        print(f"button capturing -> {path}")

    async def button_off(self) -> None:
        """Stop host capture (cleanup / disconnect only; no user command)."""
        if not self.button_active:
            return
        if self.button is not None:
            self.button.close()
            self.saved_paths.append(self.button.csv_path)
            print(f"button saved: {self.button.csv_path}")
            self.button = None
        self.button_active = False

    async def _ensure_raise_to_wake_capture(self) -> None:
        """R2W is always-on in ICM45686 firmware; capture whenever linked."""
        if self.raise_to_wake_active:
            return
        path = self._seg_path(
            "raise_to_wake", DEFAULT_RAISE_TO_WAKE_OUTPUT
        )
        self.raise_to_wake = RaiseToWakeProcessor(path, log=self.emit_live)
        self.raise_to_wake_active = True
        print(f"r2w capturing -> {path}")

    async def raise_to_wake_off(self) -> None:
        """Stop host capture during disconnect; firmware remains always-on."""
        if not self.raise_to_wake_active:
            return
        if self.raise_to_wake is not None:
            self.raise_to_wake.close()
            self.saved_paths.append(self.raise_to_wake.csv_path)
            print(f"r2w saved: {self.raise_to_wake.csv_path}")
            self.raise_to_wake = None
        self.raise_to_wake_active = False

    async def led_on(self, brightness: int = DEFAULT_LED_BRIGHTNESS) -> None:
        assert self.client is not None
        if brightness >= DEFAULT_LED_BRIGHTNESS:
            await send_led_set(self.client, self.rx_uuid, True)
        else:
            await send_led_mode(
                self.client,
                self.rx_uuid,
                LED_MODE_ON,
                brightness,
                0,
            )

    async def led_off(self) -> None:
        assert self.client is not None
        await send_led_set(self.client, self.rx_uuid, False)

    async def led_blink(self, ms: int = DEFAULT_LED_BLINK_MS) -> None:
        assert self.client is not None
        await send_led_blink(self.client, self.rx_uuid, ms)

    async def led_mode(
        self,
        mode: int,
        brightness: int = DEFAULT_LED_BRIGHTNESS,
        period_ms: int = 0,
    ) -> None:
        assert self.client is not None
        await send_led_mode(self.client, self.rx_uuid, mode, brightness, period_ms)

    async def led_breathe(
        self,
        period_ms: int = DEFAULT_LED_BREATHE_PERIOD_MS,
        brightness: int = DEFAULT_LED_BRIGHTNESS,
    ) -> None:
        await self.led_mode(LED_MODE_BREATHE, brightness, period_ms)

    async def led_blink_mode(
        self,
        period_ms: int = DEFAULT_LED_BLINK_PERIOD_MS,
        brightness: int = DEFAULT_LED_BRIGHTNESS,
    ) -> None:
        await self.led_mode(LED_MODE_BLINK, brightness, period_ms)

    async def led_pulse(
        self,
        ms: int = DEFAULT_LED_BLINK_MS,
        brightness: int = DEFAULT_LED_BRIGHTNESS,
    ) -> None:
        await self.led_mode(LED_MODE_PULSE, brightness, ms)

    # --- ble test ---
    async def bletest_on(
        self,
        payload: int = DEFAULT_BLE_TEST_PAYLOAD_SIZE,
        pps: int = DEFAULT_BLE_TEST_PPS,
        duration_s: int = DEFAULT_BLE_TEST_DURATION_S,
        packet_count: int = DEFAULT_BLE_TEST_PACKET_COUNT,
    ) -> None:
        assert self.client is not None
        if self.ble_test_active:
            print("bletest already on")
            return
        self.ble_test = BleTestProcessor()
        self.ble_test.mark_session_start()
        await send_ble_test_start(
            self.client, self.rx_uuid, payload, pps, duration_s, packet_count
        )
        self.ble_test_active = True

    async def bletest_off(self) -> None:
        assert self.client is not None
        if not self.ble_test_active:
            print("bletest already off")
            return
        await send_ble_test_stop(self.client, self.rx_uuid)
        if self.ble_test is not None:
            self.ble_test.mark_session_end()
            print(self.ble_test.format_summary())
            self.ble_test = None
        self.ble_test_active = False

    # --- health ---
    async def health_on(self) -> None:
        assert self.client is not None
        await send_health_start(self.client, self.rx_uuid)

    async def health_off(self) -> None:
        assert self.client is not None
        await send_health_stop(self.client, self.rx_uuid)

    async def health_status_get(self) -> None:
        assert self.client is not None
        await send_health_status_get(self.client, self.rx_uuid)

    @serialized_control
    async def health_read(
        self, session_id: int = 0, offset: int = 0, max_len: int = 0
    ):
        assert self.client is not None
        self._health_read_event.clear()
        self._health_read_buf = bytearray()
        self._health_read_off = offset
        self.health_last_data = None
        self.health_last_read_end = None
        await send_health_read(
            self.client, self.rx_uuid, session_id, offset, max_len
        )
        try:
            await wait_control_reply(
                self, self._health_read_event, self.timeout_s
            )
        except TimeoutError:
            pass
        return self.health_last_data, self.health_last_read_end

    @serialized_control
    async def health_list(self):
        assert self.client is not None
        self._health_list_event.clear()
        self.health_sessions = []
        await send_health_list(self.client, self.rx_uuid)
        try:
            await wait_control_reply(
                self, self._health_list_event, self.timeout_s
            )
        except TimeoutError:
            pass
        return list(self.health_sessions)

    async def health_download(self, session_id: int = 0, max_len: int = 0):
        from ring_python_sdk.core.health import parse_health_records

        offset = 0
        buf = bytearray()
        while True:
            data, end = await self.health_read(session_id, offset, max_len)
            if data is not None and data.payload:
                buf.extend(data.payload)
            if end is None:
                break
            offset = end.next_offset
            if end.done:
                break
        records = parse_health_records(bytes(buf))
        self.health_records = records
        return records

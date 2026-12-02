"""Production preprocessing for the laboratory 01-5s TorchScript classifier."""
from collections import deque
import struct

import numpy as np
import torch

RATE_HZ = 50


class WalkingWindow:
    """The firmware stamps the last frame. Never score across a missing packet."""
    def __init__(self, model):
        self.model = model
        self.window_samples = 5 * RATE_HZ
        self.frames = deque(maxlen=self.window_samples)
        self.times = deque()
        self.previous = None
        self.pending = None
        self.samples = 0
        self.rate = None
        # Windowed-sinc low-pass at 20 Hz before decimating 200 Hz by four.
        offsets = np.arange(-20, 21)
        kernel = np.sinc(2 * 20 / 200 * offsets) * np.hamming(len(offsets))
        self.kernel = kernel / kernel.sum()
        self.filter_history = deque(maxlen=len(kernel))
        self.filter_phase = 0

    def append(self, frames):
        if self.rate == RATE_HZ:
            self.frames.extend(frames)
            return
        for frame in frames:
            self.filter_history.append(frame)
            self.filter_phase = (self.filter_phase + 1) % 4
            if not self.filter_phase and len(self.filter_history) == len(self.kernel):
                sample = self.kernel @ np.asarray(self.filter_history)
                self.frames.append(np.clip(np.rint(sample), -32768, 32767).astype(np.int16).tolist())

    def push(self, packet, received_ms=None):
        if len(packet) < 9 or packet[:2] != b"\x21\x02" or not packet[4] or len(packet) - 9 not in (6 * packet[4], 12 * packet[4]):
            return None
        _, _, seq, count, uptime = struct.unpack_from("<BBHBI", packet)
        if self.previous == (seq, uptime):
            return None
        frame_format = "<hhh" if len(packet) == 9 + count * 6 else "<hhh6x"
        frames = list(struct.iter_unpack(frame_format, packet[9:]))
        observed_rate = None
        if self.previous is not None:
            last_seq, last_time = self.previous
            delta = (uptime - last_time) % (1 << 32)
            if (seq - last_seq) % 65536 == 1:
                # Device uptime avoids confusing bursty BLE delivery with a rate change.
                for rate in (RATE_HZ, 200):
                    expected = count * 1000 / rate
                    if abs(delta - expected) <= max(2, expected * 0.12):
                        observed_rate = rate
                        break
        self.previous = (seq, uptime)
        self.samples += count
        if observed_rate is None or observed_rate != self.rate:
            self.frames.clear()
            self.filter_history.clear()
            self.filter_phase = 0
            self.times.clear()
            if observed_rate and self.pending is not None:
                prev_uptime, prev_frames, prev_received = self.pending
                self.times.append((prev_uptime, self.samples - count, prev_received))
                self.rate = observed_rate
                self.append(prev_frames)
        self.rate = observed_rate
        if observed_rate:
            self.append(frames)
            self.pending = None
        else:
            self.pending = uptime, frames, received_ms
        self.times.append((uptime, self.samples, received_ms))
        while len(self.times) > 1 and (uptime - self.times[0][0]) % (1 << 32) > 2000:
            self.times.popleft()
        span = (uptime - self.times[0][0]) % (1 << 32)
        hz = round(1000 * (self.samples - self.times[0][1]) / span, 1) if span else None
        score = None
        if len(self.frames) >= self.window_samples:
            with torch.inference_mode():
                raw = torch.tensor(list(self.frames), dtype=torch.int16).unsqueeze(0)
                score = self.model(raw).item()
        end_ms = None
        if score is not None and received_ms is not None:
            # Map the final device tick onto the RSSI clock using the least delayed
            # packet in the recent span. Account for FIR group delay and decimator phase.
            packet_end = min(rx + (uptime - tick) % (1 << 32) for tick, _, rx in self.times if rx is not None)
            delay_samples = len(self.kernel) // 2 + self.filter_phase if self.rate == 200 else 0
            end_ms = round(packet_end - delay_samples * 1000 / (hz or self.rate))
        return score, end_ms

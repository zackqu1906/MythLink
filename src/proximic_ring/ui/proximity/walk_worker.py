"""Keep BLE callbacks and Qt free of model loading and inference."""
import logging
from pathlib import Path
import queue
import threading
import time


class WalkWorker:
    def __init__(self, deliver):
        self.deliver = deliver
        self.packets = queue.Queue(maxsize=64)
        self.stopped = threading.Event()
        threading.Thread(target=self._run, name="walk-5s", daemon=True).start()

    def submit(self, packet, ms):
        if not self.stopped.is_set():
            try:
                self.packets.put_nowait((packet, ms))
            except queue.Full:
                pass  # A sequence gap invalidates the next window.

    def close(self):
        self.stopped.set()

    def _run(self):
        try:
            from .walking import WalkingWindow, torch
            model_path = Path(__file__).resolve().parents[2] / "assets" / "walk-5s.model"
            window = WalkingWindow(torch.jit.load(str(model_path), map_location="cpu").eval())
            while not self.stopped.is_set():
                try:
                    packet, ms = self.packets.get(timeout=0.25)
                except queue.Empty:
                    continue
                if time.monotonic_ns() // 1_000_000 - ms > 1500:
                    continue
                result = window.push(packet, ms)
                if result is not None and not self.stopped.is_set():
                    self.deliver(self, ms, *result)
        except Exception:
            logging.getLogger(__name__).exception("5s walking model failed")
            self.deliver(self, 0, None, None)

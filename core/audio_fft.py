"""Real-time WASAPI loopback audio FFT spectrum analyzer for the Monitor-2 Fake Hub."""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List


class AudioSpectrumMonitor:
    """Lazily captures system output audio via WASAPI loopback and computes 16 FFT bands."""

    def __init__(self, num_bands: int = 16, idle_timeout: float = 6.0):
        self.num_bands = num_bands
        self.idle_timeout = idle_timeout
        self._lock = threading.Lock()
        self._bands: List[float] = [0.0] * num_bands
        self._bass: float = 0.0
        self._level: float = 0.0
        self._active: bool = False
        self._last_request: float = 0.0
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()

    def get_spectrum(self) -> Dict[str, Any]:
        """Returns latest 16-band spectrum and wakes the analyzer if needed."""
        self._last_request = time.monotonic()
        self._ensure_running()
        with self._lock:
            return {
                "bands": [round(v, 3) for v in self._bands],
                "bass": round(self._bass, 3),
                "level": round(self._level, 3),
                "active": self._active,
            }

    def _ensure_running(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)

    def _run_loop(self) -> None:
        try:
            import numpy as np
            import pyaudiowpatch as pyaudio
        except Exception:
            with self._lock:
                self._active = False
            return

        p = None
        stream = None
        try:
            p = pyaudio.PyAudio()
            while not self._stop_event.is_set():
                if time.monotonic() - self._last_request > self.idle_timeout:
                    break

                try:
                    default_speakers = p.get_default_wasapi_loopback()
                    if not default_speakers:
                        time.sleep(0.5)
                        continue

                    rate = int(default_speakers["defaultSampleRate"])
                    channels = max(1, int(default_speakers["maxInputChannels"]))
                    chunk = 1024

                    stream = p.open(
                        format=pyaudio.paInt16,
                        channels=channels,
                        rate=rate,
                        frames_per_buffer=chunk,
                        input=True,
                        input_device_index=default_speakers["index"],
                    )
                    with self._lock:
                        self._active = True

                    window = np.hanning(chunk)
                    freqs = np.fft.rfftfreq(chunk, d=1.0 / rate)
                    band_edges = np.geomspace(45.0, min(14000.0, rate * 0.45), self.num_bands + 1)
                    band_masks = [
                        (freqs >= band_edges[i]) & (freqs < band_edges[i + 1])
                        for i in range(self.num_bands)
                    ]

                    while not self._stop_event.is_set():
                        if time.monotonic() - self._last_request > self.idle_timeout:
                            break
                        raw = stream.read(chunk, exception_on_overflow=False)
                        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                        if channels > 1:
                            samples = samples.reshape(-1, channels).mean(axis=1)
                        if len(samples) != chunk:
                            continue

                        spectrum = np.abs(np.fft.rfft(samples * window))
                        new_bands: List[float] = []
                        for i, mask in enumerate(band_masks):
                            val = float(np.mean(spectrum[mask])) if np.any(mask) else 0.0
                            # Gentle log scaling + frequency tilt compensation
                            scaled = float(np.log1p(val * (1.8 + i * 0.35)) / 3.4)
                            new_bands.append(max(0.0, min(1.0, scaled)))

                        bass = float(sum(new_bands[:3]) / 3.0)
                        level = float(sum(new_bands) / max(1, len(new_bands)))

                        with self._lock:
                            for i in range(self.num_bands):
                                prev = self._bands[i]
                                target = new_bands[i]
                                alpha = 0.55 if target > prev else 0.22
                                self._bands[i] = prev + (target - prev) * alpha
                            self._bass = self._bass + (bass - self._bass) * (0.5 if bass > self._bass else 0.18)
                            self._level = self._level + (level - self._level) * (0.5 if level > self._level else 0.18)
                            self._active = True

                except Exception:
                    with self._lock:
                        self._active = False
                        self._bands = [0.0] * self.num_bands
                        self._bass = 0.0
                        self._level = 0.0
                    time.sleep(0.5)
                finally:
                    if stream is not None:
                        try:
                            stream.stop_stream()
                            stream.close()
                        except Exception:
                            pass
                        stream = None
        finally:
            with self._lock:
                self._active = False
            if p is not None:
                try:
                    p.terminate()
                except Exception:
                    pass

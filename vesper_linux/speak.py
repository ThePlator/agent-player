"""Speech out: ElevenLabs (streamed as it arrives), then Deepgram Aura, then espeak-ng on this laptop."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request

from .config import VOICES

RATE = 24000


def clean(text: str) -> str:
    """What a voice should say: no markdown bullets, code marks or links."""
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"^\s*[-*•]\s+", "", text, flags=re.M)
    text = re.sub(r"[*_#>]+", "", text)
    return re.sub(r"\s+", " ", text).strip()[:1200]


class Speaker:
    def __init__(self, keys: dict, settings):
        self.keys = keys
        self.settings = settings
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()

    def engines(self) -> list[str]:
        out = []
        if self.keys.get("ELEVENLABS_API_KEY"):
            out.append("elevenlabs")
        if self.keys.get("DEEPGRAM_API_KEY"):
            out.append("deepgram")
        if shutil.which("espeak-ng") or shutil.which("spd-say"):
            out.append("local")
        return out

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            if self._proc and self._proc.poll() is None:
                self._proc.terminate()

    def speak(self, text: str) -> None:
        """Blocks until the speech ends or stop() is called."""
        text = clean(text)
        if not text:
            return
        self._stop.clear()
        for engine in self.engines():
            if self._stop.is_set():
                return
            try:
                if engine == "elevenlabs":
                    voice = VOICES.get(self.settings["voice"], next(iter(VOICES.values())))
                    for model in ("eleven_v4_turbo", "eleven_flash_v2_5"):  # one retry on the older model
                        try:
                            return self._stream(urllib.request.Request(
                                f"https://api.elevenlabs.io/v1/text-to-speech/{voice}/stream?output_format=pcm_{RATE}",
                                data=json.dumps({"text": text, "model_id": model, "language_code": "hi"}).encode(),
                                headers={"xi-api-key": self.keys["ELEVENLABS_API_KEY"], "Content-Type": "application/json"}))
                        except urllib.error.HTTPError:
                            continue
                    continue
                if engine == "deepgram":
                    return self._stream(urllib.request.Request(
                        f"https://api.deepgram.com/v1/speak?model=aura-2-thalia-en&encoding=linear16&sample_rate={RATE}&container=none",
                        data=json.dumps({"text": text}).encode(),
                        headers={"Authorization": "Token " + self.keys["DEEPGRAM_API_KEY"], "Content-Type": "application/json"}))
                return self._local(text)
            except Exception:  # network, HTTP or audio device trouble: try the next voice
                continue

    def _stream(self, req: urllib.request.Request) -> None:
        try:
            import sounddevice as sd
        except OSError as e:
            raise RuntimeError("no PortAudio") from e
        with urllib.request.urlopen(req, timeout=15) as r:
            with sd.RawOutputStream(samplerate=RATE, channels=1, dtype="int16") as out:
                carry = b""
                while not self._stop.is_set():
                    chunk = r.read(4800)
                    if not chunk:
                        break
                    chunk = carry + chunk
                    cut = len(chunk) - len(chunk) % 2  # whole 16-bit samples only
                    carry = chunk[cut:]
                    out.write(chunk[:cut])
                if self._stop.is_set():
                    out.abort()

    def _local(self, text: str) -> None:
        cmd = ["espeak-ng", "-v", "en-us", "-s", "165", text] if shutil.which("espeak-ng") else ["spd-say", "-w", text]
        with self._lock:
            self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._proc.wait()

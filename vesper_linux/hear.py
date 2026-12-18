"""Speech in: the microphone, then Deepgram Nova-3 (with a key) or Whisper on this laptop (offline).

One call to listen() hears one question. It ends when you stop talking, when you press the
talk key again, or after 30 seconds.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from typing import Callable
from urllib.parse import urlencode

RATE = 16000
BLOCK = RATE // 10  # 100 ms
MAX_SECONDS = 30
NO_SPEECH_SECONDS = 8


class HearError(Exception):
    pass


def whisper_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


class Microphone:
    """16 kHz mono int16 blocks into a queue, plus a 0..1 level for the orb."""

    def __init__(self, on_level: Callable[[float], None] | None = None):
        self.q: queue.Queue[bytes] = queue.Queue()
        self.on_level = on_level
        self.stream = None

    def __enter__(self):
        try:
            import numpy as np
            import sounddevice as sd
        except OSError as e:  # PortAudio missing
            raise HearError("The microphone needs PortAudio: sudo apt install libportaudio2") from e

        def callback(data, frames, t, status):
            chunk = bytes(data)
            self.q.put(chunk)
            if self.on_level:
                pcm = np.frombuffer(chunk, dtype=np.int16).astype(np.float32)
                rms = float(np.sqrt(np.mean(pcm * pcm))) if pcm.size else 0.0
                self.on_level(min(1.0, rms / 6000))

        try:
            self.stream = sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=BLOCK, callback=callback)
            self.stream.start()
        except Exception as e:  # PortAudioError has no stable import path
            raise HearError(f"I couldn't open the microphone: {e}") from e
        return self

    def __exit__(self, *exc):
        if self.stream:
            self.stream.stop()
            self.stream.close()
        if self.on_level:
            self.on_level(0.0)


class Hearing:
    def __init__(self, keys: dict, settings, on_level=None, on_partial=None):
        self.keys = keys
        self.settings = settings
        self.on_level = on_level
        self.on_partial = on_partial or (lambda text: None)
        self._whisper = None

    def engine(self) -> str | None:
        if self.keys.get("DEEPGRAM_API_KEY"):
            return "deepgram"
        if whisper_available():
            return "whisper"
        return None

    def listen(self, stop: threading.Event) -> str:
        engine = self.engine()
        if engine == "deepgram":
            return self._deepgram(stop)
        if engine == "whisper":
            return self._whisper_listen(stop)
        raise HearError("To talk, add DEEPGRAM_API_KEY to .env, or install offline speech: .venv/bin/pip install faster-whisper. You can still type: right-click the orb.")

    # ---- Deepgram: streaming, ends on its own end-of-utterance signal ----
    def _deepgram(self, stop: threading.Event) -> str:
        from websockets.exceptions import WebSocketException
        from websockets.sync.client import connect

        opts = [("model", "nova-3"), ("language", self.settings["stt_language"]), ("interim_results", "true"),
                ("endpointing", "500"), ("utterance_end_ms", "1000"), ("smart_format", "true"),
                ("encoding", "linear16"), ("sample_rate", str(RATE)), ("channels", "1")]
        url = "wss://api.deepgram.com/v1/listen?" + urlencode(opts)
        finals: list[str] = []
        done = threading.Event()
        try:
            ws = connect(url, additional_headers={"Authorization": "Token " + self.keys["DEEPGRAM_API_KEY"]}, open_timeout=8)
        except (OSError, WebSocketException, TimeoutError) as e:
            raise HearError(f"I couldn't reach Deepgram: {e}") from e
        with ws, Microphone(self.on_level) as mic:
            def send():
                stopped_at = None
                while not done.is_set():
                    try:
                        ws.send(mic.q.get(timeout=0.1))
                    except queue.Empty:
                        pass
                    except (OSError, WebSocketException):
                        return
                    if stop.is_set() and stopped_at is None:
                        stopped_at = time.monotonic()
                        try:
                            ws.send(json.dumps({"type": "Finalize"}))
                        except (OSError, WebSocketException):
                            return
                try:
                    ws.send(json.dumps({"type": "CloseStream"}))
                except (OSError, WebSocketException):
                    pass

            sender = threading.Thread(target=send, daemon=True)
            sender.start()
            started = time.monotonic()
            stopped_at = None
            try:
                while True:
                    now = time.monotonic()
                    if stop.is_set():
                        stopped_at = stopped_at or now
                        if now - stopped_at > 1.5:  # waited for the last words after Finalize
                            break
                    if now - started > MAX_SECONDS or (not finals and now - started > NO_SPEECH_SECONDS):
                        break
                    try:
                        raw = ws.recv(timeout=0.2)
                    except TimeoutError:
                        continue
                    msg = json.loads(raw)
                    if msg.get("type") == "UtteranceEnd" and finals:
                        break
                    if msg.get("type") != "Results":
                        continue
                    alt = ((msg.get("channel") or {}).get("alternatives") or [{}])[0]
                    text = (alt.get("transcript") or "").strip()
                    if msg.get("is_final") and text:
                        finals.append(text)
                    self.on_partial(" ".join(finals + ([] if msg.get("is_final") or not text else [text])))
                    if msg.get("speech_final") and finals:
                        break
            except (OSError, WebSocketException, ValueError):
                pass
            finally:
                done.set()
                sender.join(timeout=1)
        return " ".join(finals).strip()

    # ---- Whisper: record until a pause, then transcribe on this laptop ----
    def _whisper_listen(self, stop: threading.Event) -> str:
        import numpy as np

        frames: list[bytes] = []
        floor = None
        speaking = False
        quiet = 0.0
        started = time.monotonic()
        with Microphone(self.on_level) as mic:
            while not stop.is_set():
                if time.monotonic() - started > MAX_SECONDS:
                    break
                try:
                    chunk = mic.q.get(timeout=0.2)
                except queue.Empty:
                    continue
                frames.append(chunk)
                pcm = np.frombuffer(chunk, dtype=np.int16).astype(np.float32)
                rms = float(np.sqrt(np.mean(pcm * pcm))) if pcm.size else 0.0
                if len(frames) <= 3:  # the first 300 ms set the room's noise floor
                    floor = max(floor or 0.0, rms)
                    continue
                if rms > max(400.0, (floor or 0.0) * 3):
                    speaking, quiet = True, 0.0
                elif speaking:
                    quiet += len(pcm) / RATE
                    if quiet >= 0.9:
                        break
                elif time.monotonic() - started > NO_SPEECH_SECONDS:
                    return ""
        if not frames:
            return ""
        self.on_partial("…")
        audio = np.frombuffer(b"".join(frames), dtype=np.int16).astype(np.float32) / 32768.0
        return self.transcribe(audio)

    def transcribe(self, audio) -> str:
        from faster_whisper import WhisperModel

        if self._whisper is None:
            self._whisper = WhisperModel(self.settings["whisper_model"], device="cpu", compute_type="int8")
        segments, _ = self._whisper.transcribe(audio, beam_size=1, vad_filter=True)
        return " ".join(s.text.strip() for s in segments).strip()

"""Speech in: the microphone, then Deepgram Nova-3 or ElevenLabs Scribe (with a key), or Whisper on this laptop (offline).

Deepgram and ElevenLabs stream while you talk, show your words as you say them, and decide on their side
when you have finished, so a natural pause mid-sentence doesn't cut you off.

One call to listen() hears one question. It ends when you stop talking, when you press the
talk key again, or after 30 seconds.
"""

from __future__ import annotations

import base64
import io
import json
import queue
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from typing import Callable
from urllib.parse import urlencode

RATE = 16000
BLOCK = RATE // 10  # 100 ms
MAX_SECONDS = 30
NO_SPEECH_SECONDS = 8
FOLLOW_UP_SECONDS = 6  # a follow-up in a conversation: how long to wait for you to start
END_OF_TURN = "1.5"  # seconds of silence that end what you're saying; shorter cuts off natural pauses in Hinglish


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
        if self.keys.get("ELEVENLABS_API_KEY"):
            return "elevenlabs"
        if whisper_available():
            return "whisper"
        return None

    def listen(self, stop: threading.Event, follow_up: bool = False) -> str:
        """`follow_up`: listening for the next thing in a conversation, so give up sooner if you stay quiet."""
        engine = self.engine()
        wait = FOLLOW_UP_SECONDS if follow_up else NO_SPEECH_SECONDS
        if engine == "deepgram":
            return self._deepgram(stop, wait)
        if engine == "elevenlabs":
            try:
                return self._elevenlabs(stop, wait)
            except HearError:
                if stop.is_set():
                    return ""
                # The live connection failed: record until a pause and transcribe it in one go.
        if engine in ("elevenlabs", "whisper"):
            audio = self._record(stop)
            if not audio:
                return ""
            self.on_partial("…")
            return self._scribe(audio) if engine == "elevenlabs" else self.transcribe(audio)
        raise HearError("To talk, add DEEPGRAM_API_KEY or ELEVENLABS_API_KEY to .env, or install offline speech: .venv/bin/pip install faster-whisper. You can still type: right-click the orb.")

    # ---- Deepgram: streaming, ends on its own end-of-utterance signal ----
    def _deepgram(self, stop: threading.Event, wait: float = NO_SPEECH_SECONDS) -> str:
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
                    if now - started > MAX_SECONDS or (not finals and now - started > wait):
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

    # ---- ElevenLabs: live words while you talk, then the whole recording once more for accuracy ----
    def _elevenlabs(self, stop: threading.Event, wait: float) -> str:
        from websockets.exceptions import WebSocketException
        from websockets.sync.client import connect

        opts = {"model_id": "scribe_v2_realtime", "audio_format": f"pcm_{RATE}", "commit_strategy": "vad",
                "vad_silence_threshold_secs": END_OF_TURN}
        try:
            ws = connect("wss://api.elevenlabs.io/v1/speech-to-text/realtime?" + urlencode(opts),
                         additional_headers={"xi-api-key": self.keys["ELEVENLABS_API_KEY"]}, open_timeout=6)
        except (OSError, WebSocketException, TimeoutError) as e:
            raise HearError(f"I couldn't reach ElevenLabs: {e}") from e
        frames: list[bytes] = []
        committed: list[str] = []
        partial = ""
        done = threading.Event()

        def chunk(audio: bytes, commit: bool = False) -> str:
            return json.dumps({"message_type": "input_audio_chunk", "audio_base_64": base64.b64encode(audio).decode(),
                               "commit": commit, "sample_rate": RATE})

        with ws, Microphone(self.on_level) as mic:
            def send():
                committed_by_key = False
                while not done.is_set():
                    try:
                        audio = mic.q.get(timeout=0.1)
                    except queue.Empty:
                        audio = b""
                    try:
                        if audio:
                            frames.append(audio)
                            ws.send(chunk(audio))
                        if stop.is_set() and not committed_by_key:  # talk key pressed again: finish now
                            committed_by_key = True
                            ws.send(chunk(b"\0\0" * (RATE // 10), commit=True))
                    except (OSError, WebSocketException):
                        return

            sender = threading.Thread(target=send, daemon=True)
            sender.start()
            started = time.monotonic()
            stopped_at = None
            try:
                while True:
                    now = time.monotonic()
                    if stop.is_set():
                        stopped_at = stopped_at or now
                        if now - stopped_at > 2.0 or not (partial or committed):
                            break
                    if now - started > MAX_SECONDS or (not partial and not committed and now - started > wait):
                        break
                    try:
                        msg = json.loads(ws.recv(timeout=0.2))
                    except TimeoutError:
                        continue
                    kind = msg.get("message_type")
                    text = (msg.get("text") or "").strip()
                    if kind == "partial_transcript" and text:
                        partial = text
                        self.on_partial(" ".join(committed + [partial]))
                    elif kind == "committed_transcript":
                        if text:
                            committed.append(text)
                            self.on_partial(" ".join(committed))
                        if committed:
                            break  # you paused long enough: that's the end of what you said
                    elif kind in ("auth_error", "quota_exceeded", "rate_limited", "resource_exhausted"):
                        raise HearError(f"ElevenLabs: {msg.get('error') or kind}")
            except (OSError, WebSocketException, ValueError):
                pass
            finally:
                done.set()
                sender.join(timeout=1)
        heard = " ".join(committed or ([partial] if partial else [])).strip()
        if not heard:
            return ""
        try:  # the whole recording once more: the batch model gets numbers and names right more often
            return self._scribe(b"".join(frames), timeout=2.5) or heard
        except HearError:
            return heard

    # ---- ElevenLabs Scribe (fallback) and Whisper: record until a pause, then transcribe ----
    def _record(self, stop: threading.Event) -> bytes:
        """16 kHz int16 audio up to the first pause after speech; empty if nobody spoke."""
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
                # The room's noise floor is its quietest moment: speaking right after the click mustn't raise it.
                floor = rms if floor is None else min(floor, rms)
                if len(frames) <= 3:
                    continue
                if rms > max(400.0, (floor or 0.0) * 3):
                    speaking, quiet = True, 0.0
                elif speaking:
                    quiet += len(pcm) / RATE
                    if quiet >= float(END_OF_TURN):
                        break
                elif time.monotonic() - started > NO_SPEECH_SECONDS:
                    return b""
        return b"".join(frames)

    def _scribe(self, pcm: bytes, timeout: float = 20) -> str:
        """ElevenLabs Scribe; it detects the language itself, which suits Hinglish."""
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(pcm)
        boundary = uuid.uuid4().hex
        last = None
        for model in ("scribe_v2", "scribe_v1"):  # one retry on the older model
            body = (f'--{boundary}\r\nContent-Disposition: form-data; name="model_id"\r\n\r\n{model}\r\n'
                    f'--{boundary}\r\nContent-Disposition: form-data; name="tag_audio_events"\r\n\r\nfalse\r\n'
                    f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\n'
                    f"Content-Type: audio/wav\r\n\r\n").encode() + buf.getvalue() + f"\r\n--{boundary}--\r\n".encode()
            req = urllib.request.Request("https://api.elevenlabs.io/v1/speech-to-text", data=body, headers={
                "xi-api-key": self.keys["ELEVENLABS_API_KEY"], "Content-Type": f"multipart/form-data; boundary={boundary}"})
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    return (json.loads(r.read()).get("text") or "").strip()
            except urllib.error.HTTPError as e:
                last = e
                continue
            except (OSError, ValueError) as e:
                raise HearError(f"I couldn't reach ElevenLabs: {e}") from e
        raise HearError(f"ElevenLabs couldn't transcribe that: {last}")

    def transcribe(self, pcm: bytes) -> str:
        import numpy as np
        from faster_whisper import WhisperModel

        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0

        if self._whisper is None:
            self._whisper = WhisperModel(self.settings["whisper_model"], device="cpu", compute_type="int8")
        segments, _ = self._whisper.transcribe(audio, beam_size=1, vad_filter=True)
        return " ".join(s.text.strip() for s in segments).strip()

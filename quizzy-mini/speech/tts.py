"""Text-to-speech engines. Each one has speak(text) (blocks until done) and stop().

  OpenAITTS      OpenAI gpt-4o-mini-tts game-show voice (openai_api.py), played by a player below
  MacSayTTS      macOS `say`; can route to the Reachy Mini speaker with audio_device="Reachy"
  ReachyMiniTTS  synthesizes with `say`, plays through the Reachy Mini SDK (mini.media)
  Pyttsx3TTS     Windows / Linux voice (pip install pyttsx3)
  PrintTTS       prints the line, so the operator can read it out if all audio fails
  FallbackTTS    tries the OpenAI voice, falls back to a local one line by line

Players: SoundDevicePlayer (any speaker, by name) and ReachyMiniPlayer (robot speaker via SDK).

make_tts() builds the chain from config.py. speakable() rewrites math symbols so the
voice reads "4 × 3 = 12" as "4 times 3 equals 12".
"""

from __future__ import annotations

import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import wave
from pathlib import Path
from typing import Protocol

log = logging.getLogger(__name__)


class TTSEngine(Protocol):
    def speak(self, text: str) -> None: ...
    def stop(self) -> None: ...


_SYMBOLS = [
    (r"(?<=\d)\s*[×xX*]\s*(?=\d)", " times "),
    (r"×", " times "),
    (r"÷", " divided by "),
    (r"(?<=\d)\s*/\s*(?=\d)", " over "),
    (r"(?<=\d):(?=\d)", " to "),                  # 3:5, but not "Step 1: 18 ..."
    (r"=", " equals "),
    (r"−", " minus "),
    (r"(?<=\d)\s*\+\s*(?=\d)", " plus "),
    (r"(?<=\d)\s*-\s*(?=\d)", " minus "),
    (r"%", " percent"),
    (r"→", " then "),
    (r"\$\s*(\d[\d,]*(?:\.\d+)?)", r"\1 dollars"),
]


def speakable(text: str) -> str:
    for pattern, replacement in _SYMBOLS:
        text = re.sub(pattern, replacement, text)
    return " ".join(text.split())


def apply_output_gain(samples):
    """Apply the existing fixed gain to sound effects."""
    import numpy as np

    import config

    gain = getattr(config, "TTS_OUTPUT_GAIN", 1.0)
    if gain == 1.0:
        return samples
    return np.clip(np.asarray(samples, dtype=np.float32) * gain, -1.0, 1.0)


def _speech_gain(audio, rate: int):
    import numpy as np

    import config

    if not len(audio):
        return None

    # Compare 20 ms blocks so silence between words does not lower the measured speech level.
    block = max(1, rate // 50)
    power = np.square(audio.reshape(len(audio), -1)).mean(axis=1)
    starts = np.arange(0, len(audio), block)
    block_power = np.add.reduceat(power, starts) / np.minimum(block, len(audio) - starts)
    active = block_power[block_power >= max(0.01**2, block_power.max() * 0.2**2)]
    if not len(active):
        return None
    return np.float32(min(8.0, config.TTS_TARGET_RMS / np.sqrt(active.mean())))


def _apply_speech_gain(audio, gain):
    import numpy as np

    if gain is None:
        return audio
    leveled = audio * gain
    peak = np.abs(leveled)
    knee, limit = 0.82, 0.98
    above_knee = peak > knee
    leveled[above_knee] = np.copysign(
        knee + (limit - knee) * np.tanh((peak[above_knee] - knee) / (limit - knee)),
        leveled[above_knee],
    )
    return leveled


def level_speech(samples, rate: int):
    """Match the level of spoken parts across lines while preserving pauses and soft peaks."""
    import numpy as np

    audio = np.asarray(samples, dtype=np.float32)
    return _apply_speech_gain(audio, _speech_gain(audio, rate))


def _level_stream(chunks, rate):
    # Keep one gain for the utterance so streaming does not make each syllable swell.
    gain = None
    for audio in chunks:
        if gain is None:
            gain = _speech_gain(audio, rate)
        yield _apply_speech_gain(audio, gain)


def set_robot_volume(mini, volume: int | None = None) -> bool:
    """Best-effort: set Reachy Mini's own hardware speaker volume (0-100) via the daemon's
    local REST API. Call once at startup to set hardware volume. Never raises; returns False (and
    logs) if the daemon is an older build without the /volume route, or isn't reachable.
    """
    import config

    if volume is None:
        volume = getattr(config, "ROBOT_OUTPUT_VOLUME", 100)
    host = getattr(mini, "host", "localhost") or "localhost"
    port = getattr(mini, "port", 8000)
    try:
        import requests

        response = requests.post(
            f"http://{host}:{port}/api/volume/set", json={"volume": int(volume)}, timeout=3
        )
        response.raise_for_status()
        log.info("Reachy Mini speaker volume set to %s", volume)
        return True
    except Exception as error:  # old daemon build, no network lib, robot offline, etc.
        log.warning("Could not set Reachy Mini's hardware volume (%s); use the robot app instead", error)
        return False


class SoundDevicePlayer:
    """Plays float32 audio on a sounddevice output (None = default, or a name substring like "Reachy")."""

    def __init__(self, device: int | str | None = None) -> None:
        import sounddevice as sd

        from .stt import find_device

        self._sd = sd
        self.device = find_device(device, kind="output") if device is not None else None
        self.rate = int(sd.query_devices(self.device, "output")["default_samplerate"])
        self._stop = threading.Event()

    def play(self, samples, rate: int) -> None:
        from .stt import resample

        self._stop.clear()
        audio = level_speech(resample(samples, rate, self.rate), self.rate)
        block = max(1, self.rate // 20)
        with self._sd.OutputStream(device=self.device, samplerate=self.rate, channels=1, dtype="float32") as stream:
            for start in range(0, len(audio), block):
                if self._stop.is_set():
                    return
                stream.write(audio[start:start + block].reshape(-1, 1))

    def play_stream(self, chunks, rate: int) -> None:
        from .stt import resample

        self._stop.clear()
        with self._sd.OutputStream(device=self.device, samplerate=self.rate, channels=1, dtype="float32") as stream:
            for audio in _level_stream(chunks, rate):
                if self._stop.is_set():
                    break
                stream.write(resample(audio, rate, self.rate).reshape(-1, 1))

    def stop(self) -> None:
        self._stop.set()


class ReachyMiniPlayer:
    """Plays float32 audio through the robot speaker (`mini` is a connected ReachyMini)."""

    def __init__(self, mini) -> None:
        self.media = mini.media
        self._stop = threading.Event()
        self._started = False

    def play(self, samples, rate: int, *, speech: bool = True,
             wait: bool = True, ready_timeout: float = 8) -> None:
        from .stt import resample

        self._stop.clear()
        if len(samples) == 0:
            return
        out_rate = self.media.get_output_audio_samplerate()
        if out_rate and out_rate > 0 and out_rate != rate:
            samples, rate = resample(samples, rate, out_rate), out_rate
        samples = level_speech(samples, rate) if speech else apply_output_gain(samples)
        if not self._ensure_ready(ready_timeout if wait else 0):
            return
        self.media.push_audio_sample(samples)
        if wait:
            self._stop.wait(len(samples) / rate + 0.15)

    def _ensure_ready(self, timeout):
        if not self._started:
            self.media.start_playing()
            self._started = True
        if getattr(getattr(self.media, "backend", None), "value", None) == "webrtc":
            deadline = time.monotonic() + timeout
            while getattr(self.media.audio, "_appsrc", None) is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError("Reachy Mini WebRTC speaker did not become ready")
                if self._stop.wait(min(0.05, remaining)):
                    return False
        return True

    def play_stream(self, chunks, rate: int) -> None:
        from .stt import resample

        self._stop.clear()
        out_rate = self.media.get_output_audio_samplerate() or rate
        if out_rate <= 0:
            out_rate = rate
        queued_until = time.monotonic()
        sent = False
        for audio in _level_stream(chunks, rate):
            if self._stop.is_set():
                return
            if not sent and not self._ensure_ready(3.0):
                return
            # Keep the robot fed without queueing the entire line ahead of possible interruption.
            if self._stop.wait(max(0, queued_until - time.monotonic() - 0.30)):
                return
            audio = resample(audio, rate, out_rate)
            self.media.push_audio_sample(audio)
            queued_until = max(queued_until, time.monotonic()) + len(audio) / out_rate
            sent = True
        if sent:
            self._stop.wait(max(0, queued_until - time.monotonic()) + 0.15)

    def play_countdown_tone(self) -> None:
        import numpy as np

        rate = 16000
        length = int(rate * 0.085)
        samples = np.arange(length)
        envelope = np.minimum(1.0, np.minimum(samples, length - 1 - samples) / (rate * 0.005))
        tone = 0.25 * np.sin(samples * (2 * np.pi * 880 / rate)) * envelope
        self.play(tone.astype(np.float32), rate, speech=False, ready_timeout=0)

    def play_ding_ding_ding(self) -> None:
        """Three quick bell-like chimes -- a sound effect, not a spoken line, for when a buzz
        window times out with nobody answering (replaces saying the words "ding ding ding")."""
        import numpy as np

        rate = 16000
        tone_len = int(rate * 0.12)
        gap_len = int(rate * 0.08)
        fade = int(rate * 0.01)
        chunks = []
        for i, freq in enumerate((1568.0, 1760.0, 1976.0)):  # G6, A6, B6: a bright little chime
            samples = np.arange(tone_len)
            envelope = np.ones(tone_len)
            envelope[:fade] = np.linspace(0, 1, fade)
            envelope[-fade:] = np.linspace(1, 0, fade)
            chunks.append(0.35 * np.sin(samples * (2 * np.pi * freq / rate)) * envelope)
            if i < 2:
                chunks.append(np.zeros(gap_len))
        sfx = np.concatenate(chunks).astype(np.float32)
        self.play(sfx, rate, speech=False, ready_timeout=0)

    def play_buzzer(self) -> None:
        """A single harsh buzzer tone -- played when the game's time runs out (not spoken)."""
        import numpy as np

        rate = 16000
        length = int(rate * 1.0)
        samples = np.arange(length)
        fade = int(rate * 0.02)
        envelope = np.ones(length)
        envelope[:fade] = np.linspace(0, 1, fade)
        envelope[-fade:] = np.linspace(1, 0, fade)
        # two close, low, detuned tones beat against each other for a harsher buzz than a pure sine
        buzz = np.sin(samples * (2 * np.pi * 180 / rate)) + np.sin(samples * (2 * np.pi * 185 / rate))
        sfx = (0.5 * buzz * envelope * 0.5).astype(np.float32)
        self.play(sfx, rate, speech=False, ready_timeout=0)

    def stop(self) -> None:
        self._stop.set()
        if self._started:
            try:
                self.media.clear_player()
            except Exception:  # older SDKs: nothing queued to clear
                pass


class FallbackTTS:
    """Speak with `primary` (the OpenAI voice); if it fails, say the same line with `fallback`."""

    def __init__(self, primary, fallback) -> None:
        self.primary, self.fallback = primary, fallback
        self._current = None

    def prepare(self, text: str) -> None:
        prepare = getattr(self.primary, "prepare", None)
        if prepare is not None:
            prepare(text)

    def speak(self, text: str) -> None:
        if getattr(self.primary, "available", True):
            try:
                self._current = self.primary
                self.primary.speak(text)
                return
            except Exception as error:   # timeout, network, HTTP error: use the local voice for this line
                log.info("Cloud voice unavailable (%s); using the local voice", error)
        self._current = self.fallback
        self.fallback.speak(text)

    def stop(self) -> None:
        for engine in (self.primary, self.fallback):
            try:
                engine.stop()
            except Exception:
                pass


class PrintTTS:
    """Prints instead of speaking. seconds_per_word > 0 simulates speaking time."""

    def __init__(self, seconds_per_word: float = 0.0, prefix: str = "[Quizzy] ") -> None:
        self.seconds_per_word = seconds_per_word
        self.prefix = prefix
        self.spoken: list[str] = []
        self._stop = threading.Event()

    def speak(self, text: str) -> None:
        self._stop.clear()
        self.spoken.append(text)
        print(f"{self.prefix}{text}", flush=True)
        if self.seconds_per_word:
            self._stop.wait(self.seconds_per_word * len(text.split()))

    def stop(self) -> None:
        self._stop.set()


class MacSayTTS:
    """macOS built-in voices. audio_device is an output device name prefix, e.g. "Reachy"."""

    def __init__(self, voice: str | None = "Samantha", rate: int = 165, audio_device: str | None = None) -> None:
        if not shutil.which("say"):
            raise RuntimeError("`say` not found: MacSayTTS needs macOS")
        self.voice, self.rate, self.audio_device = voice, rate, audio_device
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()

    def command(self) -> list[str]:
        cmd = ["say", "-r", str(self.rate), "-f", "-"]
        if self.voice:
            cmd += ["-v", self.voice]
        if self.audio_device:
            cmd += ["-a", self.audio_device]
        return cmd

    def speak(self, text: str) -> None:
        with self._lock:
            self._proc = subprocess.Popen(self.command(), stdin=subprocess.PIPE, stderr=subprocess.PIPE)
            proc = self._proc
        try:
            _, err = proc.communicate(text.encode("utf-8"))
            if proc.returncode not in (0, -15) and err:   # -15: stopped by us
                log.warning("say failed: %s", err.decode(errors="replace").strip())
        finally:
            with self._lock:
                self._proc = None

    def stop(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                self._proc.terminate()


class ReachyMiniTTS:
    """Speaks through the robot's own speaker using the Reachy Mini SDK.

    `mini` is a connected reachy_mini.ReachyMini (share it with vision and motion).
    Synthesis uses macOS `say` to a 16 kHz WAV, then the samples are pushed to mini.media.
    """

    SAMPLE_RATE = 16000

    def __init__(self, mini, voice: str | None = "Samantha", rate: int = 165) -> None:
        if not shutil.which("say"):
            raise RuntimeError("ReachyMiniTTS synthesizes with macOS `say`; use MacSayTTS(audio_device=...) elsewhere")
        self.player = ReachyMiniPlayer(mini)
        self.voice, self.rate = voice, rate

    def _synthesize(self, text: str):
        import numpy as np

        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            cmd = ["say", "-r", str(self.rate), "-o", path, "--file-format=WAVE",
                   f"--data-format=LEI16@{self.SAMPLE_RATE}", "-f", "-"]
            if self.voice:
                cmd += ["-v", self.voice]
            subprocess.run(cmd, input=text.encode("utf-8"), check=True, capture_output=True)
            with wave.open(path, "rb") as wav:
                frames = wav.readframes(wav.getnframes())
                rate = wav.getframerate()
            samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
            return samples, rate
        finally:
            os.remove(path)

    def speak(self, text: str) -> None:
        samples, rate = self._synthesize(text)
        self.player.play(samples, rate)

    def stop(self) -> None:
        self.player.stop()


class PiperReachyTTS:
    """Synthesize speech offline and send it through the robot's audio stream."""

    def __init__(self, mini) -> None:
        from piper import PiperVoice, SynthesisConfig

        model = Path(sys.prefix) / "quizzy-voices" / "en_US-lessac-low.onnx"
        self._voice = PiperVoice.load(model)
        from config import TTS_PIPER_LENGTH_SCALE

        self._synthesis_config = SynthesisConfig(length_scale=TTS_PIPER_LENGTH_SCALE)
        self._player = ReachyMiniPlayer(mini)

    def speak(self, text: str) -> None:
        import numpy as np

        chunks = list(self._voice.synthesize(text, syn_config=self._synthesis_config))
        if chunks:
            samples = np.concatenate([chunk.audio_float_array for chunk in chunks])
            self._player.play(samples, chunks[0].sample_rate)

    def stop(self) -> None:
        self._player.stop()


class Pyttsx3TTS:
    """Cross-platform fallback. The engine lives on the thread that first speaks."""

    def __init__(self, rate: int = 165, voice: str | None = None) -> None:
        import pyttsx3  # noqa: F401  (fail early if missing)

        self.rate, self.voice = rate, voice
        self._engine = None

    def speak(self, text: str) -> None:
        import pyttsx3

        if self._engine is None:
            self._engine = pyttsx3.init()
            self._engine.setProperty("rate", self.rate)
            if self.voice:
                self._engine.setProperty("voice", self.voice)
        self._engine.say(text)
        self._engine.runAndWait()

    def stop(self) -> None:
        if self._engine is not None:
            self._engine.stop()


def make_local_tts(kind: str = "auto", *, voice: str | None = None, rate: int = 165,
                   device: str | None = None, mini=None) -> TTSEngine:
    """An offline voice: `say` (macOS, robot speaker if `mini`), pyttsx3, or print."""
    kind = (kind or "auto").lower()
    is_mac = platform.system() == "Darwin" and shutil.which("say") is not None
    if kind == "auto" and mini is not None and device is None and platform.system() == "Windows":
        try:
            engine = PiperReachyTTS(mini)
        except (ImportError, OSError) as error:
            log.info("Offline robot voice unavailable (%s); trying Windows speaker", error)
        else:
            log.info("Offline Piper voice routed to the Reachy Mini speaker")
            return engine
    try:
        if kind == "reachy" or (kind == "auto" and mini is not None and is_mac and device is None):
            return ReachyMiniTTS(mini, voice=voice, rate=rate)
        if kind in ("say", "auto") and is_mac:
            return MacSayTTS(voice=voice, rate=rate, audio_device=device)
        if kind in ("pyttsx3", "auto"):
            return Pyttsx3TTS(rate=rate)
    except Exception as error:  # missing package, no robot, not a Mac
        log.warning("Local voice %r unavailable (%s); printing lines instead", kind, error)
    if kind not in ("print", "auto"):
        log.warning("Unknown or unavailable local voice %r; printing lines instead", kind)
    return PrintTTS()


def make_tts(kind: str = "openai", *, voice: str | None = None, rate: int = 165, device: str | None = None,
             mini=None, fallback: str = "auto", openai_model: str = "gpt-4o-mini-tts",
             openai_voice: str = "coral", openai_speed: float = 1.0,
             instructions: str | None = None, timeout: float = 6.0) -> TTSEngine:
    """Build the voice from config.TTS_ENGINE.

    "openai": the cloud voice with a local voice as fallback (the default).
    "say" / "reachy" / "pyttsx3" / "print" / "auto": local voices only.
    """
    kind = (kind or "openai").lower()
    local = make_local_tts(fallback if kind == "openai" else kind, voice=voice, rate=rate, device=device, mini=mini)
    if kind != "openai":
        return local
    from .openai_api import HOST_INSTRUCTIONS, OpenAIClient, OpenAITTS

    client = OpenAIClient()
    if not client.configured:
        log.warning("OPENAI_API_KEY not set (see .env.example); using the local voice")
        return local
    try:
        player = ReachyMiniPlayer(mini) if mini is not None and device is None else SoundDevicePlayer(device)
    except Exception as error:   # sounddevice missing or no such speaker
        log.warning("Cannot play cloud audio (%s); using the local voice", error)
        return local
    cloud = OpenAITTS(player, client, model=openai_model, voice=openai_voice, speed=openai_speed,
                      instructions=instructions if instructions is not None else HOST_INSTRUCTIONS, timeout=timeout)
    return FallbackTTS(cloud, local)


def time_to_say(text: str, rate_wpm: int = 165) -> float:
    """Rough speaking time in seconds, for planning timers."""
    return 60.0 * len(text.split()) / max(rate_wpm, 1)


__all__ = ["TTSEngine", "PrintTTS", "MacSayTTS", "ReachyMiniTTS", "Pyttsx3TTS", "FallbackTTS", "SoundDevicePlayer",
           "ReachyMiniPlayer", "make_tts", "make_local_tts", "speakable", "time_to_say",
           "apply_output_gain", "set_robot_volume"]


"""100% local speech engine: faster-whisper STT (CPU int8) + Piper TTS -> 16kHz mono int16 PCM."""

from __future__ import annotations

import array
import asyncio
import io
import logging
import shutil
import subprocess
import sys
import tempfile
import threading
import wave
from pathlib import Path
from typing import Any, Awaitable, Callable

from .adpcm import pcm_bytes_to_samples, samples_to_pcm_bytes
from .config import DaemonConfig

logger = logging.getLogger(__name__)

WHISPER_INITIAL_PROMPT = (
    "Marvin, buddy mode, interactive mode, status, battery, timer, joke, coin, dice, "
    "volume, mute, unmute, cyber, pixel, orb, auto rotate, Antigravity."
)


def resample_pcm16(pcm_bytes: bytes, src_rate: int, dst_rate: int) -> bytes:
    """Band-limited resampler for mono little-endian int16 PCM (``src_rate`` -> ``dst_rate``).

    Uses FFmpeg's ``libswresample`` polyphase filter via PyAV (``av.AudioResampler``) when
    available for zero-aliasing speech quality, falls back to a band-limited numpy FFT
    resampler with smooth Nyquist rolloff, and finally a pure-Python stdlib fallback.
    """
    if not pcm_bytes or src_rate == dst_rate:
        return pcm_bytes
    if src_rate <= 0 or dst_rate <= 0:
        raise ValueError(f"Sample rates must be positive, got {src_rate} -> {dst_rate}")

    src_count = len(pcm_bytes) // 2
    if src_count == 0:
        return b""
    dst_count = max(1, int(round(src_count * dst_rate / src_rate)))

    # Tier 1: PyAV / FFmpeg libswresample polyphase Kaiser-windowed sinc resampler
    if src_count >= 16:
        try:
            import av  # type: ignore[import-not-found]
            import numpy as np  # type: ignore[import-not-found]

            src_arr = np.frombuffer(pcm_bytes, dtype="<i2").copy()
            frame = av.AudioFrame.from_ndarray(
                src_arr.reshape(1, -1), format="s16", layout="mono"
            )
            frame.sample_rate = int(src_rate)
            resampler = av.AudioResampler(
                format="s16", layout="mono", rate=int(dst_rate)
            )
            out_frames = list(resampler.resample(frame)) + list(resampler.resample(None))
            if out_frames:
                chunks = [
                    np.asarray(f.to_ndarray(), dtype="<i2").reshape(-1)
                    for f in out_frames
                ]
                merged = np.concatenate(chunks)
                if merged.size > 0:
                    return merged.astype("<i2", copy=False).tobytes()
        except Exception:
            pass

    # Tier 2: Band-limited numpy FFT resampler with gentle Nyquist rolloff (anti-aliased)
    try:
        import numpy as np  # type: ignore[import-not-found]

        src_arr = np.frombuffer(pcm_bytes, dtype="<i2").astype(np.float64)
        if src_count == 1:
            dst_arr = np.full(dst_count, src_arr[0], dtype=np.float64)
        elif src_count < 8 or dst_count < 8:
            src_x = np.linspace(0.0, float(src_count - 1), num=src_count, dtype=np.float64)
            dst_x = np.linspace(0.0, float(src_count - 1), num=dst_count, dtype=np.float64)
            dst_arr = np.interp(dst_x, src_x, src_arr)
        else:
            spec = np.fft.rfft(src_arr)
            dst_bins = dst_count // 2 + 1
            out_spec = np.zeros(dst_bins, dtype=np.complex128)
            copy_bins = min(spec.size, dst_bins)
            out_spec[:copy_bins] = spec[:copy_bins]
            # Smooth 5% raised-cosine transition near cutoff when downsampling to avoid ringing
            if dst_rate < src_rate and copy_bins > 20:
                taper = max(4, copy_bins // 20)
                window = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, taper)))
                out_spec[copy_bins - taper : copy_bins] *= window
            dst_arr = np.fft.irfft(out_spec, n=dst_count) * (dst_count / src_count)
        clipped = np.clip(np.rint(dst_arr), -32768, 32767).astype("<i2")
        return clipped.tobytes()
    except ImportError:
        pass

    # Tier 3: Pure-Python fallback linear interpolation
    src_samples = pcm_bytes_to_samples(pcm_bytes)
    dst_samples = array.array("h", [0] * dst_count)
    if src_count == 1:
        val = src_samples[0]
        for i in range(dst_count):
            dst_samples[i] = val
    else:
        scale = (src_count - 1) / max(1, dst_count - 1)
        last_idx = src_count - 1
        for i in range(dst_count):
            pos = i * scale
            lo = int(pos)
            hi = lo + 1 if lo < last_idx else last_idx
            frac = pos - lo
            interp = src_samples[lo] * (1.0 - frac) + src_samples[hi] * frac
            sample = int(round(interp))
            if sample > 32767:
                sample = 32767
            elif sample < -32768:
                sample = -32768
            dst_samples[i] = sample
    return samples_to_pcm_bytes(dst_samples)


def condition_tts_pcm16(
    pcm_bytes: bytes,
    *,
    sample_rate: int = 16000,
    target_peak: float = 0.78,
    fade_ms: float = 5.0,
) -> bytes:
    """Remove DC offset, apply clean headroom normalization, and add gentle edge fades.

    Prevents full-scale Piper peaks (32767) from clipping tiny device speakers (M5StickS3/CoreS3)
    and eliminates start/stop I2S clicks. Always returns an even sample count for ADPCM framing.
    """
    if not pcm_bytes:
        return b""
    clamped_peak = min(0.95, max(0.1, float(target_peak)))
    target_amp = clamped_peak * 32767.0
    fade_samples = max(0, int(round(sample_rate * max(0.0, fade_ms) / 1000.0)))

    try:
        import numpy as np  # type: ignore[import-not-found]

        arr = np.frombuffer(pcm_bytes, dtype="<i2").astype(np.float32)
        if arr.size == 0:
            return b""
        if arr.size % 2 != 0:
            arr = np.concatenate([arr, np.zeros(1, dtype=np.float32)])

        # Remove DC bias
        arr -= float(np.mean(arr))

        # Normalize peak with headroom (limit upward gain to 1.5x so quiet noise isn't amplified)
        peak = float(np.max(np.abs(arr)))
        if peak > 1.0:
            gain = target_amp / peak if peak > target_amp else min(target_amp / peak, 1.5)
            arr *= gain

        # Smooth fade-in and fade-out
        fade = min(fade_samples, arr.size // 4)
        if fade > 1:
            ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
            arr[:fade] *= ramp
            arr[-fade:] *= ramp[::-1]

        return np.clip(np.rint(arr), -32768, 32767).astype("<i2").tobytes()
    except ImportError:
        pass

    samples = list(pcm_bytes_to_samples(pcm_bytes))
    if not samples:
        return b""
    if len(samples) % 2 != 0:
        samples.append(0)
    mean_val = sum(samples) / len(samples)
    centered = [s - mean_val for s in samples]
    peak = max((abs(s) for s in centered), default=0.0)
    gain = 1.0
    if peak > 1.0:
        gain = target_amp / peak if peak > target_amp else min(target_amp / peak, 1.5)
    scaled = [s * gain for s in centered]
    fade = min(fade_samples, len(scaled) // 4)
    if fade > 1:
        denom = float(fade - 1)
        for i in range(fade):
            w = i / denom
            scaled[i] *= w
            scaled[-1 - i] *= w
    out = [max(-32768, min(32767, int(round(s)))) for s in scaled]
    return samples_to_pcm_bytes(out)


def wav_bytes_to_pcm16(wav_bytes: bytes) -> tuple[bytes, int]:
    """Extract mono 16-bit little-endian PCM bytes and sample rate from a WAV byte stream."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sample_rate = wf.getframerate()
        frames = wf.readframes(wf.getnframes())

    if sampwidth != 2:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes (expected 2)")

    if channels == 1:
        return frames, sample_rate

    # Downmix multi-channel int16 PCM to mono
    samples = pcm_bytes_to_samples(frames)
    mono = array.array("h")
    for i in range(0, len(samples), channels):
        acc = sum(samples[i : i + channels])
        mono.append(int(acc / channels))
    return samples_to_pcm_bytes(mono), sample_rate


def pcm16_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
    """Wrap mono int16 little-endian PCM bytes in a standard WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


class SpeechEngine:
    """Lazy-loaded local Whisper STT + Piper TTS engine."""

    def __init__(
        self,
        config: DaemonConfig,
        *,
        stt_override: Callable[[bytes, int], Awaitable[str] | str] | None = None,
        tts_override: Callable[[str], Awaitable[bytes] | bytes] | None = None,
    ) -> None:
        self._config = config
        self._stt_override = stt_override
        self._tts_override = tts_override
        self._whisper_model: Any = None
        self._piper_voice: Any = None
        self._piper_sample_rate: int = 22050
        self._warned_missing_voice: bool = False
        self._model_lock = threading.Lock()

    def reload_voice(self) -> None:
        """Clear cached Piper TTS voice so the next synthesize() loads the newly configured voice."""
        with self._model_lock:
            self._piper_voice = None
            self._warned_missing_voice = False

    def reload_whisper(self) -> None:
        """Clear cached Whisper STT model so the next transcribe() loads the newly configured model."""
        with self._model_lock:
            self._whisper_model = None

    def _length_scale(self) -> float:
        rate = max(0.5, min(2.0, float(self._config.speech_rate)))
        return 1.0 / rate

    # ------------------------------------------------------------------
    # STT (faster-whisper on CPU int8)
    # ------------------------------------------------------------------

    def _get_whisper_model(self) -> Any:
        with self._model_lock:
            if self._whisper_model is None:
                try:
                    from faster_whisper import WhisperModel  # type: ignore[import-not-found]
                except ImportError as exc:
                    raise RuntimeError(
                        "faster-whisper is not installed. Run scripts/setup_daemon.sh to install STT dependencies."
                    ) from exc
                logger.info(
                    "Loading faster-whisper model=%s device=%s compute_type=%s",
                    self._config.whisper_model,
                    self._config.whisper_device,
                    self._config.whisper_compute_type,
                )
                self._whisper_model = WhisperModel(
                    self._config.whisper_model,
                    device=self._config.whisper_device,
                    compute_type=self._config.whisper_compute_type,
                )
            return self._whisper_model

    def _transcribe_sync(self, pcm_bytes: bytes, sample_rate: int) -> str:
        if not pcm_bytes:
            return ""
        if sample_rate != 16000:
            pcm_bytes = resample_pcm16(pcm_bytes, sample_rate, 16000)

        model = self._get_whisper_model()
        audio_input: Any
        tmp_path: str | None = None
        try:
            try:
                import numpy as np  # type: ignore[import-not-found]

                audio_input = np.frombuffer(pcm_bytes, dtype="<i2").astype(np.float32) / 32768.0
            except ImportError:
                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                    tf.write(pcm16_to_wav_bytes(pcm_bytes, 16000))
                    tmp_path = tf.name
                audio_input = tmp_path

            segments, _info = model.transcribe(
                audio_input,
                language=self._config.whisper_language or None,
                beam_size=self._config.whisper_beam_size,
                vad_filter=True,
                initial_prompt=WHISPER_INITIAL_PROMPT,
                condition_on_previous_text=False,
            )
            text = " ".join(seg.text.strip() for seg in segments if seg.text and seg.text.strip())
            if not text:
                # Retry once without Silero VAD when the clip contains audible energy so
                # brief/soft single-word replies ("yes", "go", "stop") are not filtered out.
                samples = pcm_bytes_to_samples(pcm_bytes)
                rms = (sum(float(s) * float(s) for s in samples) / max(1, len(samples))) ** 0.5
                if rms >= 250.0:
                    segments2, _info2 = model.transcribe(
                        audio_input,
                        language=self._config.whisper_language or None,
                        beam_size=self._config.whisper_beam_size,
                        vad_filter=False,
                        initial_prompt=WHISPER_INITIAL_PROMPT,
                        condition_on_previous_text=False,
                    )
                    text = " ".join(
                        seg.text.strip() for seg in segments2 if seg.text and seg.text.strip()
                    )
            return text.strip()
        finally:
            if tmp_path is not None:
                Path(tmp_path).unlink(missing_ok=True)

    async def transcribe(self, pcm_bytes: bytes, sample_rate: int = 16000) -> str:
        """Transcribe 16kHz mono int16 PCM bytes to text."""
        if not pcm_bytes:
            return ""
        if self._stt_override is not None:
            res = self._stt_override(pcm_bytes, sample_rate)
            return await res if asyncio.iscoroutine(res) else str(res)
        return await asyncio.to_thread(self._transcribe_sync, pcm_bytes, sample_rate)

    # ------------------------------------------------------------------
    # TTS (piper-tts Python API with piper CLI fallback)
    # ------------------------------------------------------------------

    def _load_piper_voice(self, model_path: Path) -> Any | None:
        with self._model_lock:
            if self._piper_voice is not None:
                return self._piper_voice
            try:
                from piper_tts.voice import PiperVoice  # type: ignore[import-not-found]
            except ImportError:
                try:
                    from piper.voice import PiperVoice  # type: ignore[import-not-found]
                except ImportError:
                    return None

            logger.info("Loading Piper TTS voice from %s", model_path)
            voice = PiperVoice.load(str(model_path))
            self._piper_voice = voice
            cfg = getattr(voice, "config", None)
            sr = getattr(cfg, "sample_rate", None)
            if isinstance(sr, int) and sr > 0:
                self._piper_sample_rate = sr
            return voice

    def _build_piper_syn_config(self, length_scale: float) -> Any | None:
        try:
            from piper_tts.config import SynthesisConfig  # type: ignore[import-not-found]
        except ImportError:
            try:
                from piper.config import SynthesisConfig  # type: ignore[import-not-found]
            except ImportError:
                return None
        return SynthesisConfig(length_scale=length_scale)

    def _synthesize_with_python_piper(self, voice: Any, text: str) -> tuple[bytes, int]:
        length_scale = self._length_scale()

        # piper-tts 1.2.x raw stream API
        if hasattr(voice, "synthesize_stream_raw"):
            try:
                chunks = list(voice.synthesize_stream_raw(text, length_scale=length_scale))
            except TypeError:
                chunks = list(voice.synthesize_stream_raw(text))
            return b"".join(chunks), self._piper_sample_rate

        # piper-tts 1.3+ / 1.9+ API: synthesize(text, syn_config=...) yields AudioChunk objects
        if hasattr(voice, "synthesize_wav"):
            syn_cfg = self._build_piper_syn_config(length_scale)
            raw_chunks: list[bytes] = []
            sr = self._piper_sample_rate
            synth_iter = (
                voice.synthesize(text, syn_config=syn_cfg)
                if syn_cfg is not None
                else voice.synthesize(text)
            )
            for chunk in synth_iter:
                if hasattr(chunk, "audio_int16_bytes"):
                    raw_chunks.append(bytes(chunk.audio_int16_bytes))
                elif isinstance(chunk, (bytes, bytearray)):
                    raw_chunks.append(bytes(chunk))
                chunk_sr = getattr(chunk, "sample_rate", None)
                if isinstance(chunk_sr, int) and chunk_sr > 0:
                    sr = chunk_sr
            if raw_chunks:
                return b"".join(raw_chunks), sr
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                if syn_cfg is not None:
                    voice.synthesize_wav(text, wf, syn_config=syn_cfg)
                else:
                    voice.synthesize_wav(text, wf)
            return wav_bytes_to_pcm16(buf.getvalue())

        # Legacy piper-tts API: synthesize(text, wav_file)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            try:
                voice.synthesize(text, wf, length_scale=length_scale)
            except TypeError:
                voice.synthesize(text, wf)
        return wav_bytes_to_pcm16(buf.getvalue())

    def _synthesize_with_cli_piper(self, model_path: Path, text: str) -> tuple[bytes, int]:
        piper_bin = shutil.which(self._config.piper_cli_bin)
        if piper_bin is None:
            # Check sibling bin directory of current Python executable (e.g. .venv/bin/piper)
            candidate = Path(sys.executable).parent / self._config.piper_cli_bin
            if candidate.is_file():
                piper_bin = str(candidate)
        if piper_bin is None:
            raise RuntimeError(
                "Neither Python 'piper-tts' nor the 'piper' CLI binary is available."
            )

        cmd = [piper_bin, "--model", str(model_path), "--output_file", "-"]
        length_scale = self._length_scale()
        if abs(length_scale - 1.0) > 1e-4:
            cmd.extend(["--length_scale", f"{length_scale:.4f}"])

        proc = subprocess.run(
            cmd,
            input=text.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=30,
        )
        if proc.returncode != 0 or not proc.stdout:
            stderr_msg = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"piper CLI failed (rc={proc.returncode}): {stderr_msg}")
        return wav_bytes_to_pcm16(proc.stdout)

    def _synthesize_sync(self, text: str) -> bytes:
        clean_text = " ".join(text.split()).strip()
        if not clean_text or not self._config.tts_enabled:
            return b""

        model_path = self._config.resolve_piper_model_path()
        if model_path is None:
            if not self._warned_missing_voice:
                self._warned_missing_voice = True
                logger.warning(
                    "Piper voice model %r not found in %s. "
                    "TTS will be skipped until you download a voice (run scripts/setup_daemon.sh).",
                    self._config.piper_voice,
                    self._config.piper_voices_dir,
                )
            return b""

        try:
            voice = self._load_piper_voice(model_path)
            if voice is not None:
                pcm_bytes, src_rate = self._synthesize_with_python_piper(voice, clean_text)
            else:
                pcm_bytes, src_rate = self._synthesize_with_cli_piper(model_path, clean_text)
        except Exception as exc:
            logger.warning("Local Piper TTS synthesis unavailable (%s); continuing without audio.", exc)
            return b""

        if not pcm_bytes:
            return b""
        resampled = resample_pcm16(pcm_bytes, src_rate, self._config.sample_rate)
        return condition_tts_pcm16(
            resampled,
            sample_rate=self._config.sample_rate,
            target_peak=self._config.tts_target_peak,
        )

    async def synthesize(self, text: str) -> bytes:
        """Synthesize ``text`` to 16kHz mono int16 PCM bytes (empty bytes on graceful fallback)."""
        if not text or not text.strip() or not self._config.tts_enabled:
            return b""
        if self._tts_override is not None:
            res = self._tts_override(text)
            return await res if asyncio.iscoroutine(res) else bytes(res)
        return await asyncio.to_thread(self._synthesize_sync, text)

"""Synthetic 8-bit PCM only. No model downloads or native Windows locks."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

import transcriber as t

# Load before patch.dict restores sys.modules between decoder tests.
try:
    import numpy
except ImportError:
    numpy = None


def tone(seconds=2, level=1):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setparams((1, 1, 8000, 0, "NONE", ""))
        wav.writeframes(bytes([128 + level, 128 - level]) * (4000 * seconds))
    return buf.getvalue()


def duration(path):
    with wave.open(str(path)) as wav:
        return wav.getnframes() / wav.getframerate()


def decode(path, start, length, **kwargs):
    with wave.open(str(path)) as wav:
        wav.setpos(round(start * 8000))
        return wav.readframes(round(length * 8000))


def cue(text, start=0, end=2):
    return SimpleNamespace(text=text, start=start, end=end,
                           avg_logprob=-.1, no_speech_prob=.01)


class Tape(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        self.root = Path(use(tempfile.TemporaryDirectory())).resolve()
        self.audio = self.root / "side.wav"
        self.audio.write_bytes(tone())
        self.out = self.root / "draft"
        for name in ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt"):
            (self.root / name).write_bytes(b"fake")
        self.args = ["--audio", str(self.audio), "--output", str(self.out)]
        self.log = use(contextlib.redirect_stdout(io.StringIO()))
        use(patch.dict(os.environ))
        use(patch.object(t, "MODEL", self.root))
        use(patch.object(t, "lower_priority", return_value=None))
        use(patch.object(t, "approved", side_effect=lambda raw, **kw: Path(raw)))
        for name in ("job_lock", "recording_lock"):
            use(patch.object(t, name, side_effect=contextlib.nullcontext))
        use(patch.object(t, "probe", side_effect=duration))
        use(patch.object(t, "read_audio", side_effect=decode))
        engine = SimpleNamespace(transcribe=lambda pcm, **kw: (iter(self.words(pcm)), None))
        fake = SimpleNamespace(WhisperModel=lambda *a, **kw: engine)
        use(patch.dict(sys.modules, {"faster_whisper": fake}))

    def words(self, pcm):
        return [cue({129: "café", 130: "other"}[pcm[0]])]

    def read(self, name):
        return json.loads((self.out / name).read_text(encoding="utf-8"))

    def run_job(self, *extra):
        t.main(self.args + ["--run", *extra])

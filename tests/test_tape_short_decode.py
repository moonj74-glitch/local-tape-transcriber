from types import SimpleNamespace
from unittest.mock import patch
from tape_fixture import Tape, cue, numpy, t

real_reader = t.read_audio


class ShortDecode(Tape):
    def test_missing_last_150ms_without_a_listening_flag(self):
        if numpy is None:
            self.skipTest("Decoder requires numpy")
        self.words = lambda pcm: [cue("café", 0, len(pcm) / 16000)]
        result = SimpleNamespace(returncode=0, stdout=numpy.full(29600, .1, "<f4").tobytes())
        t.read_audio.side_effect = real_reader
        with patch.object(t.subprocess, "run", return_value=result):
            try:
                self.run_job()
            except ValueError:
                return
        self.assertTrue(self.read("listening-review.json")["flags"],
                        "1.85 seconds decoded for a 2 second job, no warning")

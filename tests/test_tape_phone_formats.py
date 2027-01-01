"""Real FFmpeg files. Claude Code PC seat, 2027-01-01."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tape_fixture import numpy, t

FFMPEG = Path(t.FFBIN) / 'ffmpeg.exe'


@unittest.skipUnless(numpy and FFMPEG.exists(), 'needs numpy and FFmpeg')
class PhoneFormats(unittest.TestCase):
    def test_every_section_of_a_whole_recording_is_read(self):
        for name, rate in (('a.m4a', 44100), ('a.m4a', 48000), ('a.m4a', 8000), ('a.wma', 44100), ('a.mp3', 44100), ('a.wav', 44100)):
            with self.subTest(name=name, rate=rate), tempfile.TemporaryDirectory() as folder:
                audio = Path(folder) / name
                subprocess.run([str(FFMPEG), '-v', 'error', '-nostdin', '-f', 'lavfi', '-i',
                                f'anoisesrc=d=21.313:r={rate}:a=0.3:seed=3,lowpass=1500', '-ac', '2', str(audio)], check=True)
                duration = t.probe(audio)
                raw = subprocess.run([str(FFMPEG), '-v', 'error', '-nostdin', '-i', str(audio), '-ac', '1', '-ar', '16000',
                                      '-f', 'f32le', '-'], capture_output=True, check=True).stdout
                whole = numpy.frombuffer(raw, '<f4')
                for start, seconds in ((0, 10), (8.5, 10), (15, duration - 15), (0, duration)):
                    got = t.read_audio(audio, start, seconds)
                    self.assertLessEqual(seconds * 16000 - len(got), 1600 if name.endswith('wma') else 1)
                    if name.endswith('wma'):
                        continue  # a jump into WMA lands 0.09 s late, as it always did
                    first = round(start * 16000)   # the right moment, not only the right length
                    self.assertGreater(numpy.corrcoef(got[800:80000], whole[first + 800:first + 80000])[0, 1], .95)

    def test_a_gap_inside_a_wma_is_still_refused(self):
        # Found by GPT, 2027-01-01.
        short = SimpleNamespace(returncode=0, stdout=numpy.full(15200, .1, '<f4').tobytes())
        with patch.object(t.subprocess, 'run', return_value=short), patch.object(t, 'probe', return_value=10.0):
            with self.assertRaisesRegex(ValueError, 'Incomplete'):
                t.read_audio(Path('a.wma'), 2.0, 1.0)
            self.assertEqual(len(t.read_audio(Path('a.wma'), 9.0, 1.0)), 15200)


if __name__ == '__main__':
    unittest.main()

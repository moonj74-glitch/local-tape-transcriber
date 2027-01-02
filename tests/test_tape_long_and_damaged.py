"""A long tape stays quick, and one damaged spot does not refuse the whole tape. Made-up sound only."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import transcriber as t


@unittest.skipUnless((t.FFBIN / 'ffmpeg.exe').is_file(), 'requires FFmpeg')
class LongAndDamaged(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tape = Path(folder.name) / 'tape.mp3'
        subprocess.run([str(t.FFBIN / 'ffmpeg.exe'), '-v', 'error', '-f', 'lavfi', '-i', 'sine=f=440:r=22050:d=60',
                        '-b:a', '64k', str(self.tape)], check=True)

    def test_a_late_piece_is_not_decoded_from_the_first_moment(self):
        t.probe(self.tape)
        calls, run = [], subprocess.run
        with patch.object(t.subprocess, 'run', side_effect=lambda cmd, **k: calls.append(cmd) or run(cmd, **k)):
            self.assertEqual(len(t.read_audio(self.tape, 50, 5)), 80000)
        self.assertEqual(len(calls), 1)
        self.assertLess(calls[0].index('-ss'), calls[0].index('-i'))

    def test_a_damaged_spot_stops_only_its_own_piece(self):
        data = bytearray(self.tape.read_bytes())
        middle = len(data) // 2
        data[middle:middle + 300] = bytes(range(256)) + bytes(44)
        self.tape.write_bytes(data)
        self.assertAlmostEqual(t.probe(self.tape), 60, delta=.5)
        self.assertEqual(len(t.read_audio(self.tape, 10, 10)), 160000)
        with self.assertRaises(ValueError):
            t.read_audio(self.tape, 25, 10)


if __name__ == '__main__':
    unittest.main()

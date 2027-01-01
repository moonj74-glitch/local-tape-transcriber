"""Invented sound only. Real FFmpeg decoding; no speech model or downloads."""
import shutil
import subprocess
import wave
from unittest.mock import patch

from tape_fixture import Tape, cue, numpy as np, t


probe, read_audio, run = t.probe, t.read_audio, subprocess.run


class InstallReview(Tape):
    def setUp(self):
        super().setUp()
        if np is None:
            self.skipTest("requires NumPy")
        tools = {}
        for name in ("ffmpeg", "ffprobe"):
            exe = t.FFBIN / (name + ".exe")
            tools[name] = str(exe) if exe.is_file() else shutil.which(name)
            if not tools[name]:
                self.skipTest("requires FFmpeg and FFprobe")
        self.ffmpeg = tools["ffmpeg"]

        def native(cmd, **kw):
            tool = "ffprobe" if "-show_entries" in cmd else "ffmpeg"
            return run([tools[tool], *cmd[1:]], **kw)

        self.enterContext(patch.object(t.subprocess, "run", side_effect=native))
        t.probe.side_effect = probe
        t.read_audio.side_effect = read_audio

    def sound(self, path, graph, *options):
        run([self.ffmpeg, "-v", "error", "-f", "lavfi", "-i", graph,
             *options, str(path)], check=True)

    def check_end(self, path, seconds):
        # Independently verify the generated length by decoding to EOF, not by
        # asking for the container's estimated duration a second time.
        raw = run([self.ffmpeg, "-v", "quiet", "-i", str(path), "-ar", "16000",
                   "-ac", "1", "-f", "f32le", "-"], capture_output=True, check=True).stdout
        self.assertAlmostEqual(len(raw) / 64000, seconds, delta=.2)
        self.args[1] = str(path)
        self.out = self.root / (path.name + "-job")
        self.args[3] = str(self.out)
        self.words = lambda pcm: [cue(str(i), i, i + 1) for i in range(len(pcm) // 16000)]
        try:
            self.run_job()
        except ValueError:
            return  # refusing uncertain coverage is safe
        self.assertEqual(t.main(self.args + ["--check"]), "complete")
        end = self.read("job.json")["end"]
        self.assertGreaterEqual(end, seconds - .2, f"whole job stopped at {end}s of {seconds}s")

    def test_variable_bitrate_does_not_cut_off_the_tail(self):
        graph = ("anoisesrc=r=16000:d=6:seed=1[a];sine=r=16000:d=225:f=440[b];"
                 "sine=r=16000:d=9:f=880[c];[a][b][c]concat=n=3:v=0:a=1")
        for ext, opts in (("mp3", ["-q:a", "2", "-write_xing", "0"]), ("aac", [])):
            with self.subTest(format=ext):
                path = self.root / ("side." + ext)
                self.sound(path, graph, *opts)
                self.check_end(path, 240)

    def test_chained_ogg_keeps_both_links(self):
        # Ogg chaining joins complete logical streams, each with its own clock.
        a, b, joined = [self.root / (n + ".ogg") for n in ("a", "b", "joined")]
        self.sound(a, "sine=r=48000:d=5:f=500")
        self.sound(b, "sine=r=48000:d=8:f=1000")
        joined.write_bytes(a.read_bytes() + b.read_bytes())
        self.check_end(joined, 13)

    def test_same_source_second_matches_after_seek(self):
        # A capture clock stalls for three seconds. A one-second 900 Hz marker
        # has timestamp 9s, surrounded by 400 Hz. Compare two reads of 9..10.
        path = self.root / "capture.mkv"
        self.sound(path, "sine=f=400:r=16000:d=12[a];sine=f=900:r=16000:d=1[b];"
                   "sine=f=400:r=16000:d=7[c];[a][b][c]concat=n=3:v=0:a=1",
                   "-af", r"asetpts=PTS-3/TB*gte(T\,5)", "-c:a", "pcm_s16le")
        try:
            whole = t.read_audio(path, 0, t.probe(path))[9*16000:10*16000]
            seek = t.read_audio(path, 8, 4)[16000:32000]
        except ValueError:
            return
        peaks = [int(np.argmax(abs(np.fft.rfft(x)))) for x in (whole, seek)]
        self.assertEqual(peaks[0], peaks[1], "same source second contains different sounds")

    def test_common_hum_masks_opposite_polarity_loss(self):
        # Both channels carry a loud 700 Hz marker in opposite polarity plus
        # quiet common hum. The mono result is never digitally silent.
        x = np.arange(64000) * (2 * np.pi / 16000)
        marker = np.rint(12000 * np.sin(700*x))
        hum = np.rint(100 * np.sin(60*x))
        right = marker.copy()
        right[16000:48000] *= -1
        with wave.open(str(self.audio), "wb") as wav:
            wav.setparams((2, 2, 16000, 0, "NONE", ""))
            wav.writeframes(np.column_stack((hum + marker, hum + right)).astype("<i2").tobytes())

        def detect(pcm):
            for i, block in enumerate(np.split(pcm, 4)):
                if np.argmax(abs(np.fft.rfft(block))) == 700:
                    yield cue(f"marker{i}", i, i + 1)

        self.words = detect
        try:
            self.run_job()
        except ValueError:
            return
        flags = self.read("listening-review.json")["flags"]
        if not any(f["start"] < 3 and f["end"] > 1 for f in flags):
            words = [s["text"] for s in self.read("section-00001.json")["segments"]]
            self.assertEqual(words, ["marker0", "marker1", "marker2", "marker3"])

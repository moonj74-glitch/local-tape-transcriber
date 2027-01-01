"""Perplexity Computer | GPT-6.3 Astra. Generated PCM and fake recognition only."""
import json
import shutil
import subprocess
import wave
from unittest.mock import patch

import batch
import draft_checks as dc
from tape_fixture import Tape, cue, decode, numpy, t, tone


probe, reader, run = t.probe, t.read_audio, subprocess.run


class TapeRoundTwo(Tape):
    def test_folder_switch_during_decode(self):
        # Two folders contain different recordings with the same filename.
        live, spare, parked = [self.root / n for n in ("live", "spare", "parked")]
        live.mkdir()
        spare.mkdir()
        self.audio.rename(live / "side.wav")
        (spare / "side.wav").write_bytes(tone(level=2))
        self.args[1] = str(live / "side.wav")

        def switch(*args, **kwargs):
            live.rename(parked)
            spare.rename(live)
            try:
                return decode(*args, **kwargs)
            finally:
                live.rename(spare)
                parked.rename(live)

        t.read_audio.side_effect = switch
        try:
            self.run_job()
        except ValueError:
            return
        self.assertEqual(t.main(self.args + ["--check"]), "complete")
        self.assertNotIn("other", (self.out / "transcript.txt").read_text())

    def test_resume_pre_repair_wrong_tape_section(self):
        # Main saved the section BEFORE reporting a source change. Reproduce
        # that interrupted v3 folder with A's manifest and B's decoded words.
        with patch.object(t, "read_audio", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.run_job()
        meta = self.read("job.json")
        b = self.root / "b.wav"
        b.write_bytes(tone(level=2))
        word = self.words(decode(b, 0, 2))[0]
        segment = dict(start=0, end=2.0, text=word.text, avg_logprob=-.1,
                       no_speech_probability=.01)
        part = dict(index=0, start=0, end=2.0, segments=[segment])
        dc.atomic_new(self.out / "section-00001.json", json.dumps(dc.seal(part, meta)))
        try:
            self.run_job("--resume")
        except ValueError:
            return
        self.assertNotIn("other", (self.out / "transcript.txt").read_text())
        self.assertEqual(t.main(self.args + ["--check"]), "complete")

    def test_reversed_cue_silently_dropped(self):
        self.words = lambda pcm: [cue("zib", 0, .5), cue("vop", 1.5, .6), cue("lom", 1.5, 2)]
        try:
            self.run_job()
        except ValueError:
            return
        self.assertTrue(self.read("listening-review.json")["flags"] or
                        "vop" in (self.out / "transcript.txt").read_text())

    def test_words_inside_digital_silence(self):
        # An audible first second must not vouch for the silent second.
        with wave.open(str(self.audio), "wb") as f:
            f.setparams((1, 1, 8000, 0, "NONE", ""))
            f.writeframes(bytes([129, 127]) * 4000 + bytes([128]) * 8000)
        self.words = lambda pcm: [cue("zib", 0, 1), cue("vop", 1, 2)]
        self.run_job()
        self.assertTrue(self.read("listening-review.json")["flags"] or
                        "vop" not in (self.out / "transcript.txt").read_text())

    def test_batch_preview_pairs_old_digest_with_new_duration(self):
        jobs = self.root / "jobs.json"
        jobs.write_text(json.dumps([dict(audio=str(self.audio), output=str(self.out))]))
        original = batch.load_list

        def loaded(*args):
            result = original(*args)
            self.audio.write_bytes(tone(seconds=3, level=2))
            return result

        with patch.object(batch, "load_list", side_effect=loaded):
            try:
                batch.main(["--manifest", str(jobs), "--json"])
            except ValueError:
                return
        job = json.loads(self.log.getvalue())["jobs"][0]
        self.assertEqual(job["preflight"]["end_seconds"], 3)
        self.assertEqual(job["sha256"], t.sha256(self.audio))

    def old_job(self, version):
        # Recreate ordinary older files from a clean synthetic job.
        self.run_job()
        meta, part = self.read("job.json"), self.read("section-00001.json")
        self.out = self.root / "old"
        self.out.mkdir()
        self.args[3] = str(self.out)
        meta.update(version=version)
        for key in ("audio_filter", "sparse_span_review"):
            meta.pop(key)
        if version == 1:
            for key in ("threads", "vad", "beam_size", "assets"):
                meta.pop(key)
        part.pop("section_digest")
        part.pop("job_digest")
        if version == 2:
            dc.seal(part, meta)
        dc.atomic_new(self.out / "job.json", json.dumps(meta))
        dc.atomic_new(self.out / "section-00001.json", json.dumps(part))
        return meta, dc.final_data(t.render, part["segments"], meta)

    def test_v2_partial_final_cannot_resume(self):
        _, files = self.old_job(2)
        # Disk filled after the first intact final file. All sections are sealed.
        dc.atomic_new(self.out / "transcript.txt", files["transcript.txt"])
        with patch.object(t, "read_audio", side_effect=AssertionError("redecoded")):
            self.run_job("--resume")
        self.assertEqual(t.main(self.args + ["--check"]), "complete")

    def test_v1_read_only_check_of_finished_job(self):
        meta, files = self.old_job(1)
        dc.finalize(self.out, meta, files)
        self.log.seek(0)
        self.log.truncate()
        # Inspection only, never reuse unbound sections or claim verified text.
        t.main(self.args + ["--check"])
        report = json.loads(self.log.getvalue())
        self.assertTrue(report["legacy"])
        self.assertFalse(report["verified_transcript"])

    def media(self):
        if numpy is None or not all(shutil.which(n) for n in ("ffprobe", "ffmpeg")):
            self.skipTest("Needs existing FFmpeg, FFprobe and NumPy")

        def native(cmd, **kwargs):
            cmd[0] = shutil.which("ffprobe" if "-show_entries" in cmd else "ffmpeg")
            return run(cmd, **kwargs)

        t.probe.side_effect = probe
        t.read_audio.side_effect = reader
        self.words = lambda pcm: [cue("zib", 0, 1)]
        return patch.object(t.subprocess, "run", side_effect=native)

    def test_opus_final_section_can_finish(self):
        with self.media():
            self.args[1] = str(self.audio.with_suffix(".opus"))
            run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                 "sine=frequency=500:duration=122", self.args[1]], check=True)
            try:
                self.run_job()
            except ValueError:
                self.assertTrue((self.out / "section-00001.json").exists())
                self.run_job("--resume")
            self.assertEqual(t.main(self.args + ["--check"]), "complete")

    def test_opposite_channels_erase_second_half(self):
        # One stereo stream. Both sides remain audible; only their sum goes quiet.
        with self.media():
            with wave.open(str(self.audio), "wb") as f:
                f.setparams((2, 2, 16000, 0, "NONE", ""))
                x = numpy.tile([8000, -8000, -8000, 8000], 4000)
                for right in (x, -x):
                    f.writeframes(numpy.column_stack((x, right)).astype("<i2").tobytes())
            self.words = lambda pcm: [cue("zib", 0, 1)] + (
                [cue("vop", 1, 2)] if pcm[16000:].any() else [])
            try:
                self.run_job()
            except ValueError:
                return
            self.assertTrue(self.read("listening-review.json")["flags"] or
                            "vop" in (self.out / "transcript.txt").read_text())

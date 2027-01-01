from tape_fixture import Tape, duration, t, tone


class ProbeSwap(Tape):
    def test_whole_tape_must_not_use_previous_files_duration(self):
        def replace_after_probe(path):
            seconds = duration(path)
            path.write_bytes(tone(12))
            return seconds

        t.probe.side_effect = replace_after_probe
        try:
            self.run_job()
        except ValueError:
            self.assertFalse((self.out / "finalized.json").exists())
            return
        job = self.read("job.json")
        self.assertEqual(job["audio_sha256"], t.sha256(self.audio))
        self.assertEqual(job["end"], duration(self.audio))

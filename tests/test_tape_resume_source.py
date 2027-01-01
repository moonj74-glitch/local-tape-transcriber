from tape_fixture import Tape, decode, t, tone


class ResumeSource(Tape):
    def test_rejected_source_change_must_not_survive_resume(self):
        original = self.audio.read_bytes()

        def replacement(*args, **kw):
            self.audio.write_bytes(tone(level=2))  # external change after hashing
            return decode(*args, **kw)

        t.read_audio.side_effect = replacement
        with self.assertRaisesRegex(ValueError, "source changed"):
            self.run_job()
        self.audio.write_bytes(original)
        t.read_audio.side_effect = decode
        try:
            self.run_job("--resume")
        except ValueError:
            self.assertFalse((self.out / "finalized.json").exists())
            return
        self.assertEqual(t.main(self.args + ["--check"]), "complete")
        self.assertEqual(self.read("transcript.json")["segments"][0]["text"], "café")

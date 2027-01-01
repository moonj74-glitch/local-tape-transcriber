from tape_fixture import Tape, cue, tone


class SilentCue(Tape):
    def test_confident_words_on_digital_silence_need_a_warning(self):
        self.audio.write_bytes(tone(level=0))

        def hallucination(pcm):
            self.assertEqual(set(pcm), {128})
            return [cue("hello")]

        self.words = hallucination
        self.run_job()
        self.assertTrue(self.read("listening-review.json")["flags"] or
                        not self.read("transcript.json")["segments"],
                        "Words on exact silence were retained without a listening flag")

from tape_fixture import Tape, cue


class BadTime(Tape):
    def test_nonfinite_start_must_not_become_time_zero(self):
        self.words = lambda pcm: [cue("café", float("nan"), 1)]
        try:
            self.run_job()
        except ValueError:
            return
        self.assertTrue(self.read("listening-review.json")["flags"] or
                        not self.read("transcript.json")["segments"],
                        "Invalid model start silently became 0.000 seconds")

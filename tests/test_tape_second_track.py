import json
from types import SimpleNamespace
from unittest.mock import patch
from tape_fixture import Tape, cue, numpy, t

probe = t.probe
reader = t.read_audio


class SecondTrack(Tape):
    def test_second_audio_track_omitted_without_notice(self):
        if numpy is None:
            self.skipTest("Decoder requires numpy")
        self.audio = self.audio.with_suffix(".mkv")
        self.audio.write_bytes(b"synthetic two-track container")
        self.args[1] = str(self.audio)
        tracks = [dict(codec_type="audio", duration=n) for n in (2, 12)]
        data = dict(format=dict(duration=12), streams=tracks)
        maps = []

        def media(command, **kwargs):
            if "-show_entries" in command:
                return SimpleNamespace(returncode=0, stdout=json.dumps(data))
            maps.append(command[command.index("-map") + 1])
            return SimpleNamespace(returncode=0, stdout=numpy.full(32000, .1, "<f4").tobytes())

        self.words = lambda pcm: [cue("first")]
        t.probe.side_effect = probe
        t.read_audio.side_effect = reader
        with patch.object(t.subprocess, "run", side_effect=media):
            try:
                self.run_job()
            except ValueError:
                return
        notices = self.log.getvalue().replace(str(self.out), "") + str(self.read("listening-review.json"))
        if maps == ["0:a:0"]:
            self.assertRegex(notices.lower(), "track|stream", "Only first track decoded")

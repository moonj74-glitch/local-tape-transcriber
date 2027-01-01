import json
import batch
from tape_fixture import Tape, tone


class DuplicateSelection(Tape):
    def test_duplicate_audio_key_silently_loses_first_tape(self):
        second = self.root / "second.wav"
        second.write_bytes(tone(level=2))
        manifest = self.root / "list.json"
        first, last, out = map(lambda p: json.dumps(str(p)), (self.audio, second, self.out))
        manifest.write_text(f'[{{"audio":{first},"audio":{last},"output":{out}}}]')
        with self.assertRaises(ValueError, msg="Ambiguous selection accepted"):
            batch.main(["--manifest", str(manifest), "--run"])

import json
from tape_fixture import Tape, t, tone


class LegacyMix(Tape):
    def test_unbound_legacy_section_from_same_named_tape(self):
        self.run_job()
        meta = self.read("job.json")
        other = self.root / "other"
        other.mkdir()
        audio = other / self.audio.name
        audio.write_bytes(tone(level=2))
        legacy = {k: meta[k] for k in ("start", "end", "chunk_seconds",
                                      "overlap_seconds", "model", "model_sha256")}
        legacy.update(version=1, audio=str(audio), audio_sha256=t.sha256(audio))
        folder = other / "draft"
        folder.mkdir()
        (folder / "job.json").write_text(json.dumps(legacy))
        section = self.read("section-00001.json")
        unbound = {k: section[k] for k in ("index", "start", "end", "segments")}
        (folder / "section-00001.json").write_text(json.dumps(unbound))
        args = ["--audio", str(audio), "--output", str(folder)]
        try:
            t.main(args + ["--run", "--resume"])
        except ValueError:
            return
        self.assertEqual(t.main(args + ["--check"]), "complete")
        self.assertNotIn("café", (folder / "transcript.txt").read_text(encoding="utf-8"))

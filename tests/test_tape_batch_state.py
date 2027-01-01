import json
import batch
from tape_fixture import Tape, t


class BatchState(Tape):
    def test_completed_job_still_reported_as_new(self):
        manifest = self.root / "list.json"
        manifest.write_text(json.dumps([dict(audio=str(self.audio), output=str(self.out))]))
        batch.main(["--manifest", str(manifest), "--json", "--run"])
        output = self.log.getvalue()
        report = json.loads(output[output.rindex("\n{"):])
        self.assertEqual(t.main(self.args + ["--check"]), "complete")
        self.assertEqual(report["jobs"][0]["state"], "complete")

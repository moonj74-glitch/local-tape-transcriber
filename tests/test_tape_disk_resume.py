import errno
from unittest.mock import patch
from tape_fixture import Tape, t


class DiskResume(Tape):
    def test_full_disk_at_manifest_strands_job(self):
        with patch.object(t.os, "fsync", side_effect=OSError(errno.ENOSPC, "disk full")):
            with self.assertRaises(OSError):
                self.run_job()
        self.assertFalse((self.out / "finalized.json").exists())
        try:
            self.run_job()
        except (FileExistsError, ValueError):
            try:
                self.run_job("--resume")
            except (FileNotFoundError, ValueError) as exc:
                self.assertFalse((self.out / "job.json").exists())
                self.fail(f"New run blocked; resume missing job.json: {exc}")

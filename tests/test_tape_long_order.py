from pathlib import Path
from unittest.mock import patch
import draft_checks as dc
from tape_fixture import Tape


class LongOrder(Tape):
    def test_six_digit_section_rejected_as_gap(self):
        # Simulate only the directory listing, not 139 days of audio.
        meta = dict(start=0, end=120 * 100000, chunk_seconds=120)
        names = (self.out / f"section-{n:05d}.json" for n in range(1, 100001))
        class FirstRead(Exception):
            pass
        with patch.object(Path, "glob", return_value=names), patch.object(
                dc, "read", side_effect=FirstRead):
            try:
                dc.coverage(self.out, meta)
            except FirstRead:
                return
            except ValueError as exc:
                self.fail(f"Consecutive 1..100000 rejected before first read: {exc}")

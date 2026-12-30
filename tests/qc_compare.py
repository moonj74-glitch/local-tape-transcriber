r"""Offline QC: score a draft transcript against human-checked reference text.

Local only. No API, no network, no queue changes. Usage:

    .venv\Scripts\python.exe tests\qc_compare.py --draft <job folder> --reference <checked.txt> [--json]

The draft is read from <job folder>\transcript.json (segments); the reference is plain
hand-checked text. Prints word error rate and counts; --json prints a machine-readable report.
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import transcriber as t
from tests.synthetic_bench import word_distance


def score(draft_segments: list[dict], reference_text: str) -> dict:
    expected = re.findall(r"[a-z0-9']+", reference_text.lower())
    observed = re.findall(r"[a-z0-9']+", " ".join(s.get("text", "") for s in draft_segments).lower())
    errors = word_distance(expected, observed)
    return {
        "reference_words": len(expected),
        "draft_words": len(observed),
        "word_errors": errors,
        "wer": round(errors / len(expected), 4) if expected else None,
        "note": "WER vs human-checked text; machine drafts are unverified by design.",
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--draft", required=True, help="job folder containing transcript.json")
    p.add_argument("--reference", required=True, help="human-checked plain-text reference")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    a = p.parse_args(argv)
    job = t.approved(a.draft, exists=True, folder=True)
    ref = t.approved(a.reference, exists=True)
    report = json.loads((job / "transcript.json").read_text(encoding="utf-8"))
    result = score(report.get("segments", []), ref.read_text(encoding="utf-8"))
    if a.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"WER {result['wer']:.4f}  ({result['word_errors']} errors / {result['reference_words']} reference words, "
              f"{result['draft_words']} draft words)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.qc_compare import score


class QcTests(unittest.TestCase):
    def test_perfect_and_noisy_scores(self):
        ref = "the quick brown fox jumps over the lazy dog"
        perfect = score([{"text": "The quick brown fox jumps over the lazy dog"}], ref)
        self.assertEqual(perfect["word_errors"], 0)
        self.assertEqual(perfect["wer"], 0.0)
        noisy = score([{"text": "the quick brown fox jumps over the lazy cat"}], ref)
        self.assertEqual(noisy["word_errors"], 1)
        self.assertEqual(noisy["wer"], round(1 / 9, 4))

    def test_empty_reference_gives_none_wer(self):
        r = score([{"text": "hello"}], "   ")
        self.assertIsNone(r["wer"])
        self.assertEqual(r["reference_words"], 0)


if __name__ == "__main__":
    unittest.main()

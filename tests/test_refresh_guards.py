"""Guards that stop a stub/partial RBI page from being proposed as an RBI change (see 30 Nov 2026)."""
import sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import refresh  # noqa: E402

PAD = '<input type="hidden" name="__VIEWSTATE" value="' + "A" * 60_000 + '" />'
FULL = "<html><title>Official Website of Reserve Bank of India</title>" + PAD + "<p>" + ("KYC paragraph text. " * 4000) + "</p></html>"
STUB = "<html><title>Official Website of Reserve Bank of India</title>" + PAD + "<p>Directions, 2025 (Updated as on November 27, 2026) PDF</p></html>"


class Guards(unittest.TestCase):
    def test_stub_passes_size_check_but_has_little_text(self):
        self.assertGreater(len(STUB), 50_000)  # this is why the old size check let it through
        self.assertLess(len(refresh.visible_text(STUB)), refresh.MIN_TEXT_RATIO * len(refresh.visible_text(FULL)))

    def test_real_page_text_kept(self):
        self.assertGreaterEqual(len(refresh.visible_text(FULL)), refresh.MIN_TEXT_RATIO * len(refresh.visible_text(FULL)))

    def test_paragraph_loss_detected(self):
        self.assertEqual(refresh.shrunk({"md-commercial-banks-2025": 115, "md-nbfc-2025": 103},
                                        {"md-commercial-banks-2025": 1, "md-nbfc-2025": 103}),
                         ["md-commercial-banks-2025: 115 -> 1 paragraphs"])

    def test_normal_amendment_not_flagged(self):
        self.assertEqual(refresh.shrunk({"md-commercial-banks-2025": 115}, {"md-commercial-banks-2025": 112}), [])

    def test_current_corpus_counts_load(self):
        self.assertGreater(refresh.chunk_counts().get("md-commercial-banks-2025", 0), 100)


if __name__ == "__main__":
    unittest.main()

import unittest


class DownloadPaperTests(unittest.TestCase):
    def setUp(self):
        from paper_downloader import downloader as downloader_module

        self.downloader_module = downloader_module
        self._orig_simple = downloader_module.download_with_simple_heuristics
        self._orig_browser = downloader_module.download_with_browser

    def tearDown(self):
        self.downloader_module.download_with_simple_heuristics = self._orig_simple
        self.downloader_module.download_with_browser = self._orig_browser

    def test_combines_errors_when_both_fail(self):
        from paper_downloader.downloader import DownloadResult, download_paper

        self.downloader_module.download_with_simple_heuristics = lambda *a, **k: DownloadResult(
            ok=False, error="simple failed", source_url="https://example.test/source"
        )
        self.downloader_module.download_with_browser = lambda *a, **k: DownloadResult(
            ok=False, error="browser failed", source_url="https://example.test/source"
        )

        result = download_paper(url="https://example.test/source", out_dir="papers", use_simple_heuristics=True)
        self.assertFalse(result.ok)
        self.assertIn("Heuristics failed (simple failed)", result.error)
        self.assertIn("browser fallback failed (browser failed)", result.error)

    def test_returns_browser_when_heuristics_fail_but_browser_ok(self):
        from paper_downloader.downloader import DownloadResult, download_paper

        self.downloader_module.download_with_simple_heuristics = lambda *a, **k: DownloadResult(
            ok=False, error="simple failed"
        )
        self.downloader_module.download_with_browser = lambda *a, **k: DownloadResult(
            ok=True, path="papers/paper.pdf", method="browser"
        )

        result = download_paper(url="https://example.test/source", out_dir="papers", use_simple_heuristics=True)
        self.assertTrue(result.ok)
        self.assertEqual(result.method, "browser")

    def test_skip_simple_uses_browser_only(self):
        from paper_downloader.downloader import DownloadResult, download_paper

        def simple(*_a, **_k):
            raise AssertionError("simple heuristics should not be called")

        self.downloader_module.download_with_simple_heuristics = simple
        self.downloader_module.download_with_browser = lambda *a, **k: DownloadResult(
            ok=False, error="browser failed"
        )

        result = download_paper(url="https://example.test/source", out_dir="papers", use_simple_heuristics=False)
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "browser failed")


if __name__ == "__main__":
    unittest.main()


"""fetcher のキャッシュ利用・取得・再試行のテスト（ネットワークなし）。"""

import hashlib
import logging
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ipa_bundler.errors import FetchError
from ipa_bundler.fetcher import Fetcher

LOGGER = logging.getLogger("test")
URL = "https://example.test/sample.pdf"


def cache_path(cache_dir: Path) -> Path:
    key = hashlib.sha256(URL.encode("utf-8")).hexdigest()[:16]
    return cache_dir / "pdf" / f"{key}.pdf"


class _Response:
    def __init__(self, status_code=200, content=b"PDFDATA"):
        self.status_code = status_code
        self.content = content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _Session:
    """指定した応答/例外を順に返すだけの偽セッション。"""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def get(self, url, timeout=None):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def make_fetcher(cache_dir: Path, session) -> Fetcher:
    fetcher = Fetcher(cache_dir, 0.0, False, LOGGER)
    fetcher.session = session
    return fetcher


class FetcherCacheTests(unittest.TestCase):
    def test_cache_hit_does_not_use_network(self):
        with tempfile.TemporaryDirectory() as td:
            cache_dir = Path(td)
            dest = cache_path(cache_dir)
            dest.parent.mkdir(parents=True)
            dest.write_bytes(b"CACHED")

            session = _Session([_Response(content=b"NEW")])
            fetcher = make_fetcher(cache_dir, session)

            self.assertEqual(fetcher.get(URL, "pdf", ".pdf"), dest)
            self.assertEqual(dest.read_bytes(), b"CACHED")
            self.assertEqual(session.calls, 0)

    def test_cache_miss_downloads_and_stores(self):
        with tempfile.TemporaryDirectory() as td:
            cache_dir = Path(td)
            session = _Session([_Response(content=b"DOWNLOADED")])
            fetcher = make_fetcher(cache_dir, session)

            dest = fetcher.get(URL, "pdf", ".pdf")

            self.assertEqual(dest.read_bytes(), b"DOWNLOADED")
            self.assertEqual(session.calls, 1)

    def test_404_is_not_retried(self):
        with tempfile.TemporaryDirectory() as td:
            cache_dir = Path(td)
            session = _Session([_Response(status_code=404)])
            fetcher = make_fetcher(cache_dir, session)

            with self.assertRaises(FetchError):
                fetcher.get(URL, "pdf", ".pdf")
            self.assertEqual(session.calls, 1)
            self.assertFalse(cache_path(cache_dir).exists())

    def test_transient_failure_is_retried(self):
        with tempfile.TemporaryDirectory() as td:
            cache_dir = Path(td)
            session = _Session(
                [ConnectionError("boom"), _Response(content=b"OK")]
            )
            fetcher = make_fetcher(cache_dir, session)

            with mock.patch("time.sleep", return_value=None):
                dest = fetcher.get(URL, "pdf", ".pdf")

            self.assertEqual(dest.read_bytes(), b"OK")
            self.assertEqual(session.calls, 2)


if __name__ == "__main__":
    unittest.main()

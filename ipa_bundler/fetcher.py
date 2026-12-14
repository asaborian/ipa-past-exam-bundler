#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""IPA公式サイトからファイルを取得するキャッシュ付きクライアント。"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

import requests

from .errors import FetchError


@dataclass
class Fetcher:
    """ローカルキャッシュ付きの控えめな HTTP 取得クライアント。"""

    cache_dir: Path
    delay: float
    force: bool
    logger: logging.Logger
    timeout: int = 60
    retries: int = 3
    _last_request: float = field(default=0.0, repr=False)

    def __post_init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "ipa-past-exam-bundler/0.1 (personal study prototype)",
                "Accept-Language": "ja,en;q=0.8",
            }
        )

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request
        if elapsed < self.delay:
            time.sleep(self.delay - elapsed)
        self._last_request = time.monotonic()

    def get(self, url: str, subdir: str, ext: str) -> Path:
        """URLをキャッシュから返す。無ければ間隔を空けて取得しキャッシュする。"""
        # 保存ファイル名は URL のハッシュ（人が読む名前ではない）
        key = sha256(url.encode("utf-8")).hexdigest()[:16]
        dest = self.cache_dir / subdir / f"{key}{ext}"
        if dest.exists() and not self.force:
            self.logger.info("キャッシュ利用: %s", dest.name)
            return dest

        self.cache_dir.joinpath(subdir).mkdir(parents=True, exist_ok=True)
        last_error: Exception | None = None
        for attempt in range(1, self.retries + 1):
            self._throttle()
            try:
                self.logger.info("GET %s (試行 %d/%d)", url, attempt, self.retries)
                resp = self.session.get(url, timeout=self.timeout)
                if resp.status_code == 404:
                    raise FetchError("404 Not Found") from None
                resp.raise_for_status()
                tmp = dest.with_suffix(dest.suffix + ".tmp")
                tmp.write_bytes(resp.content)
                os.replace(tmp, dest)
                return dest
            except Exception as exc:  # noqa: BLE001 - 再試行して最終的に例外へ
                last_error = exc
                self.logger.warning("取得失敗 (%s): %s", url, exc)
                if isinstance(exc, FetchError) and "404" in str(exc):
                    break  # 存在しないURLは再試行しない
                if attempt < self.retries:
                    time.sleep(min(2 ** attempt, 8))

        raise FetchError(f"{url} の取得に失敗: {last_error}")

"""IPA公式サイトからファイル（HTMLやPDF）を取得する部品。

主な仕事は2つです。

1. **キャッシュ**: 同じURLを2回頼まれたら、2回目はファイルを取りに行かず、
   保存しておいたファイルの場所を返します。再実行が速くなります。
2. **控えめな取得**: 連続してリクエストしないよう間隔を空け、一時的な失敗では
   何度か再試行します。相手のサーバーに負荷をかけないためです。

キャッシュ先は `cache_dir` の下で、種類ごとにフォルダが分かれます
（例: `cache/html/`, `cache/pdf/`）。
"""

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
    """ローカルキャッシュ付きの控えめな HTTP 取得クライアント。

    Attributes:
        cache_dir: キャッシュを保存するフォルダ（既定は `cache/`）。
        delay: リクエストとリクエストの間の最小間隔（秒）。
        force: `True` のときキャッシュを使わず、毎回取りに行きます
               （`--force` オプションに相当します。HTML/PDFのみに効きます）。
        logger: 経過を記録するロガー（画面と `run.log` に出力されます）。
        timeout: 1回の取得で待つ最大時間（秒）。
        retries: 失敗時の再試行回数。
        _last_request: 最後にリクエストした時刻（単調時計の値）。
                       間隔を測るためだけに使い、表示には出しません。
    """

    cache_dir: Path
    delay: float
    force: bool
    logger: logging.Logger
    timeout: int = 60
    retries: int = 3
    _last_request: float = field(default=0.0, repr=False)

    def __post_init__(self) -> None:
        # Session は「同じ相手への連続したお願いをまとめて扱う窓口」です。
        # User-Agent は「このプログラムからのアクセスです」という自己紹介で、
        # 個人用の学習ツールであることを正直に伝えています。
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "ipa-past-exam-bundler/0.1 (personal study prototype)",
                "Accept-Language": "ja,en;q=0.8",
            }
        )

    def _throttle(self) -> None:
        """前のリクエストから `delay` 秒空くまで待つ（相手への配慮）。

        `time.monotonic()` は壁時計ではなく「止まらない経過時間」を測る時計です。
        途中で時刻を合わせ直されても、間隔の計算が狂いません。
        """
        elapsed = time.monotonic() - self._last_request
        if elapsed < self.delay:
            time.sleep(self.delay - elapsed)
        self._last_request = time.monotonic()

    def get(self, url: str, subdir: str, ext: str) -> Path:
        """URLに対応するローカルファイルのパスを返す。

        キャッシュに同名ファイルがあればそれを返し、無ければダウンロードして
        保存します。ファイル名はURLをハッシュ化した短い文字列なので、
        人が読むための名前ではありません。

        Args:
            url: 取得したいURL。
            subdir: キャッシュのフォルダ名（例: `"html"` / `"pdf"`）。
            ext: 拡張子（例: `".html"` / `".pdf"`）。

        Returns:
            保存先ファイルの `Path`（キャッシュヒット時も同じ）。

        Raises:
            FetchError: 404 の場合、または再試行しても取得できなかった場合。
        """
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
                # いきなり本名で保存せず、一時ファイルに書いてから名前を付け替えます。
                # 途中で止まっても「半分だけダウンロードした壊れたファイル」が
                # キャッシュに残るのを防ぐためです。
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

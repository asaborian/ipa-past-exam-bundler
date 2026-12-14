"""画像PDFを画像にし、ローカルOCR（tesseract）でページごとの文字を取り出す部品。

処理の流れ:

1. PDFの各ページをPNG画像に描く（「レンダリング」）… `_render_pages`
2. その画像を `tesseract` に読ませる … `_read_ocr_text`
3. 結果をキャッシュファイル（JSON）に保存し、次回は再利用する

OCR は文字を間違えることがあります。
そのため、このファイルは「文字を取り出す」ことだけに専念し、
「どのページが対象の問か」の判断は `locator.py` に任せています。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from pypdf import PdfReader

# OCR で読む言語。日本語を指定しています。
OCR_LANGS = "jpn"

# DPIを含まない旧キャッシュ形式を引き継ぐ際の既定DPI。
# 旧形式のファイルはDPIなしで保存されていたため、
# 既定の110 DPIで作られたものとして扱います。
_LEGACY_CACHE_DPI = 110


def tesseract_command() -> str | None:
    """実行する tesseract のパスを返す（環境変数で上書き可能）。

    環境変数 `TESSERACT_CMD` があればそれを優先し、
    無ければ PATH の中から `tesseract` を探します（見つからなければ `None`）。
    """
    return os.environ.get("TESSERACT_CMD") or shutil.which("tesseract")


def _render_pages(
    pdf_path: Path, indices: list[int], dest: Path, dpi: int, logger: logging.Logger
) -> None:
    """指定したページだけを PNG 画像にする（レンダリングする）。

    まず Pythonライブラリの `pypdfium2` を試し、使えなければ外部コマンドの
    `pdftoppm`（poppler の部品）に切り替えます。

    `scale=dpi / 72` は「PDFの72pt（=1インチ）を、何ドット（ピクセル）の画像にするか」
    という換算です。`dpi=110` なら横に約110ピクセルで1インチを表す画像になります。
    """
    try:
        import pypdfium2 as pdfium

        doc = pdfium.PdfDocument(str(pdf_path))
        for i in indices:
            doc[i].render(scale=dpi / 72).to_pil().save(dest / f"p-{i + 1:04d}.png")
        return
    except ImportError:
        logger.info("pypdfium2 が無いため pdftoppm を使用します")
    except Exception as exc:  # noqa: BLE001
        logger.warning("pypdfium2 での描画に失敗 (%s)、pdftoppm を試します", exc)

    pdftoppm = shutil.which("pdftoppm")
    if not pdftoppm:
        raise RuntimeError("ページ描画ツールがありません (pypdfium2 または pdftoppm)")
    for i in indices:
        prefix = dest / f"p-{i + 1:04d}"
        subprocess.run(
            [
                pdftoppm,
                "-f",
                str(i + 1),
                "-l",
                str(i + 1),
                "-r",
                str(dpi),
                "-png",
                "-singlefile",
                str(pdf_path),
                str(prefix),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )


def _read_ocr_text(img: Path, logger: logging.Logger) -> str:
    """PNG画像1枚を tesseract に読ませ、文字（テキスト）を返す。

    `--psm 6` は「ページ全体を1つの文章の塊として読む」モードです。
    問題文のページのように、文章が上から順に並ぶ配置を想定しています。

    Raises:
        RuntimeError: tesseract が無い、または読取りに失敗した場合。
    """
    cmd = tesseract_command()
    if not cmd:
        raise RuntimeError("tesseract が見つかりません (TESSERACT_CMD を指定可能)")
    result = subprocess.run(
        [cmd, str(img), "stdout", "-l", OCR_LANGS, "--psm", "6"],
        capture_output=True,
        text=True,
        timeout=300,
        env=os.environ.copy(),
    )
    if result.returncode != 0:
        raise RuntimeError(f"tesseract 失敗: {result.stderr.strip()[:200]}")
    return result.stdout


def _ocr_rendered_pages(
    images: list[Path], logger: logging.Logger, workers: int
) -> list[str]:
    """レンダリング済みページ画像をOCRする。

    `workers > 1` のときは複数のページを並行して読みます（速くなります）。
    ただし結果の順番は、入力画像の順番と同じに保ちます
    （「3ページ目のテキスト」がずれることがありません）。
    `workers == 1` のときは順番に1ページずつ読みます。
    """
    if workers > 1 and len(images) > 1:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            return list(
                executor.map(lambda img: _read_ocr_text(img, logger), images)
            )
    return [_read_ocr_text(img, logger) for img in images]


def ocr_page_texts(
    pdf_path: Path,
    cache_dir: Path,
    dpi: int,
    logger: logging.Logger,
    workers: int = 1,
    stop_after: Callable[[int, str], bool] | None = None,
) -> list[str]:
    """ページごとの OCR テキストを返す（PDFの中身のハッシュとDPIでキャッシュ）。

    返すリストの添字（0始まり）がページ番号に対応し、各要素がそのページの
    テキストです。まだOCRしていないページは空文字 `""` になります。

    キャッシュの仕組み:

    - ファイル名は「PDFの中身から作ったハッシュ + DPI」です。
      同じ中身のPDFなら、ファイル名が元と違っても同じキャッシュを使えます。
    - ページをまとめて（バッチで）処理し、1バッチ終わるごとに途中結果を保存します。
      途中で止めても、次回は続きから再開できます。
    - `stop_after` を渡すと、OCRしたページに対して順に評価し、
      `True` が返った時点で早期終了します（残りのページは空文字）。
      順番に続きが必要になったら、次回に残りをOCRします。
      「対象の問と次の問が見つかれば打ち切る」という高速化のために使います。

    Args:
        pdf_path: OCRするPDFのパス。
        cache_dir: キャッシュの保存先（既定は `cache/ocr/`）。
        dpi: 画像化するときの解像度。
        logger: 経過を記録するロガー。
        workers: 並行してOCRするページ数。
        stop_after: 早期終了の判断関数 `(ページ番号, テキスト) -> bool`。
                    `None` なら全ページをOCRします。
    """
    digest = sha256(pdf_path.read_bytes()).hexdigest()[:16]
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{digest}_d{dpi}.json"
    source_file = cache_file
    if not source_file.exists() and dpi == _LEGACY_CACHE_DPI:
        # 旧形式（DPIなし）のキャッシュは既定DPIで作成されたものとして引き継ぐ
        source_file = cache_dir / f"{digest}.json"
    data: dict[str, str] = {}
    if source_file.exists():
        try:
            data = json.loads(source_file.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("OCRキャッシュ破損、再生成します: %s", exc)
            data = {}

    total = len(PdfReader(str(pdf_path)).pages)
    missing = [i for i in range(total) if str(i) not in data]
    if missing:
        logger.info("OCR: %d ページを処理 (dpi=%d)", len(missing), dpi)
    processed = False
    pending = missing
    batch_size = max(4, workers * 2)
    while pending:
        batch = pending[:batch_size]
        pending = pending[len(batch) :]
        with tempfile.TemporaryDirectory() as td:
            temp = Path(td)
            _render_pages(pdf_path, batch, temp, dpi, logger)
            images = [temp / f"p-{i + 1:04d}.png" for i in batch]
            for i, text in zip(batch, _ocr_rendered_pages(images, logger, workers)):
                data[str(i)] = text
        processed = True
        # 途中結果を保存し、早期終了しても次回続きから再開できるようにする
        cache_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        if stop_after is not None and any(
            stop_after(i, data[str(i)]) for i in batch
        ):
            break
    if processed:
        logger.info("OCRキャッシュ保存: %s", cache_file.name)
    else:
        logger.info("OCRキャッシュ利用: %s", source_file.name)
    return [data.get(str(i), "") for i in range(total)]

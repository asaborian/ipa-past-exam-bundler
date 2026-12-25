#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cleanly rebuild output/stories/by-chapter/第N章_章タイトル.md from individual stories."""

from __future__ import annotations

import argparse
import csv
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def demote_headings(markdown: str) -> str:
    """Shift Markdown headings down by one level outside fenced code blocks."""
    in_code = False
    out: list[str] = []
    for line in markdown.strip().splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            out.append(line)
        elif not in_code and re.match(r"^#{1,5} ", line):
            out.append("#" + line)
        else:
            out.append(line)
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="output/stories/ の個別ストーリーから章まとめファイルをクリーンに再生成する"
    )
    parser.add_argument(
        "--chapter",
        type=int,
        default=None,
        help="特定の章番号だけ再生成 (例: 3)。省略時は全章。",
    )
    parser.add_argument(
        "--stories-dir",
        type=Path,
        default=ROOT / "output" / "stories",
        help="個別ストーリーのディレクトリ (既定: output/stories)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=ROOT / "output" / "stories" / "by-chapter",
        help="章まとめファイルの出力先 (既定: output/stories/by-chapter)",
    )
    args = parser.parse_args()

    chapters: dict[str, tuple[str, list[int]]] = {}
    with (ROOT / "input.csv").open(encoding="utf-8-sig") as f:
        for idx, row in enumerate(csv.DictReader(f), 1):
            ch = row["章"].strip()
            ch_title = row["章タイトル"].strip()
            if ch not in chapters:
                chapters[ch] = (ch_title, [])
            chapters[ch][1].append(idx)

    story_by_num: dict[int, Path] = {}
    for p in sorted(args.stories_dir.glob("[0-9][0-9][0-9]_*.md")):
        m = re.match(r"^(\d{3})_", p.name)
        if m:
            story_by_num[int(m.group(1))] = p

    args.out_dir.mkdir(parents=True, exist_ok=True)
    for ch, (ch_title, row_nums) in chapters.items():
        if args.chapter is not None and ch != f"第{args.chapter}章":
            continue

        selected = [story_by_num[n] for n in row_nums if n in story_by_num]
        parts = [
            f"# {ch} {ch_title}",
            "",
            f"収録されている物語は全{len(selected)}件です。",
        ]
        for p in selected:
            raw = p.read_text(encoding="utf-8")
            parts.append("")
            parts.append(demote_headings(raw))

        safe_title = re.sub(r'[\\/:*?"<>|]', "_", ch_title)
        out_path = args.out_dir / f"{ch}_{safe_title}.md"
        content = "\n".join(parts) + "\n"
        out_path.write_text(content, encoding="utf-8")
        print(
            f"{out_path.name}: {len(selected)}/{len(row_nums)} stories, "
            f"{len(content.encode('utf-8'))} bytes, {len(content)} chars"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""エントリポイント（プログラムの入口）。

このファイル自体はほとんど何もしません。
`ipa_bundler.cli.main` を呼び出して、以降の処理をそちらに任せます。

使い方:
    python3 -m pip install -r requirements.txt
    python3 bundler.py --input input.csv --selection selection.json

最初に読むなら README.md を、上級者向けの詳細は docs/DETAILS.md を見てください。
"""

from ipa_bundler.cli import main

if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""エントリポイント: IPA公式の過去問を学習用PDFへ再構成する。

使い方:
    python3 -m pip install -r requirements.txt
    python3 bundler.py --input input.csv --selection selection.json

詳細は README.md を参照。
"""

from ipa_bundler.cli import main

if __name__ == "__main__":
    raise SystemExit(main())

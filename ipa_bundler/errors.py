#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""このツールで使う例外型。"""


class SkipRecord(Exception):
    """対象外レコード（ログ・一覧には残すが取得しない）。"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class FetchError(Exception):
    """取得失敗。"""

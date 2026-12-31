"""記事データベースの読み取りと、抽出記事シートへの書き込み。

記事データベースは読むだけ。抽出記事シートは実行のたびに中身を作り直す。
"""
from typing import Dict, List

import gspread

from app.repositories.base import ARTICLE_COLUMNS, LEGACY_ARTICLE_LAYOUTS
from app.repositories.sheets_client import SheetsSetupError

# content_type は記事データベースの列(content の隣)をそのまま引き継ぐ
EXTRACT_COLUMNS = ARTICLE_COLUMNS + ["matched_keywords", "extracted_at"]
# 以前このシステムが出力した見出し。この見出しのシートは作り直してよい
ALL_LEGACY_EXTRACT = [
    layout + ["matched_keywords", "extracted_at"] + tail
    for layout in LEGACY_ARTICLE_LAYOUTS
    for tail in ([], ["content_type"])
]
LEGACY_EXTRACT_COLUMNS = ALL_LEGACY_EXTRACT[0]  # 最初の形(AI判定の頃の関連記事シートなどに使う)


def read_articles(worksheet: gspread.Worksheet) -> List[Dict[str, str]]:
    """記事データベースの全行を {列名: 値} で返す。空行は除く。"""
    rows = worksheet.get_all_values()
    if not rows or not any(rows[0]):
        return []
    header = [cell.strip() for cell in rows[0][: len(ARTICLE_COLUMNS)]]
    if header != ARTICLE_COLUMNS:
        raise SheetsSetupError(
            "記事データベースの1行目が想定と違います。想定: {} / 実際: {}".format(ARTICLE_COLUMNS, header)
        )
    articles = []
    for row in rows[1:]:
        if not any(cell.strip() for cell in row):
            continue
        cells = list(row) + [""] * (len(ARTICLE_COLUMNS) - len(row))
        articles.append(dict(zip(ARTICLE_COLUMNS, cells)))
    return articles


def read_extracted(worksheet: gspread.Worksheet) -> List[Dict[str, str]]:
    """抽出記事シートの全行を {列名: 値} で返す。空行は除く。"""
    rows = worksheet.get_all_values()
    if not rows or not any(rows[0]):
        return []
    header = [cell.strip() for cell in rows[0][: len(EXTRACT_COLUMNS)]]
    if header != EXTRACT_COLUMNS:
        raise SheetsSetupError(
            "抽出記事シートの1行目が想定と違います。想定: {} / 実際: {}".format(EXTRACT_COLUMNS, header)
        )
    result = []
    for row in rows[1:]:
        if any(cell.strip() for cell in row):
            cells = list(row) + [""] * (len(EXTRACT_COLUMNS) - len(row))
            result.append(dict(zip(EXTRACT_COLUMNS, cells)))
    return result


class SheetsExtractedRepository:
    """システムが毎回作り直す出力シート。columns を変えれば他の出力シートにも使える。"""

    def __init__(self, worksheet: gspread.Worksheet, columns: List[str] = None, label: str = "抽出記事",
                 legacy_columns: List[List[str]] = None):
        self._worksheet = worksheet
        self._columns = list(columns or EXTRACT_COLUMNS)
        self._label = label
        # 以前このシステム自身が出力していた見出し。この見出しのシートは作り直してよい
        self._legacy = [list(c) for c in (legacy_columns or [])]

    def replace_all(self, rows: List[List[str]]) -> None:
        """見出し + rows で中身を置き換える。見出しが違うシートには書き込まない。"""
        current = self._worksheet.get_all_values()
        if current and any(current[0]):
            header = [cell.strip() for cell in current[0][: len(self._columns)]]
            full_header = [cell.strip() for cell in current[0] if cell.strip()]
            if full_header in self._legacy:
                # 列の並びが変わるので、古い列が残らないよう一度すべて消してから書く
                self._worksheet.clear()
                current = []
            elif header != self._columns:
                raise SheetsSetupError(
                    "{}シートの1行目が想定と違うため、書き込みを中止しました。想定: {} / 実際: {}".format(
                        self._label, self._columns, header
                    )
                )
        values = [self._columns] + rows
        shortage = len(values) - self._worksheet.row_count
        if shortage > 0:
            self._worksheet.add_rows(shortage)
        # RAW: 先頭が = や + の文字列を数式として解釈させない
        self._worksheet.update(values=values, range_name="A1", value_input_option="RAW")
        if len(current) > len(values):
            # 前回より件数が減った分の古い行を消す
            self._worksheet.batch_clear(["A{}:{}".format(len(values) + 1, len(current))])

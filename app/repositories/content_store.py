"""記事データベースの content 列を、本文が空の行に限って埋める。

書き込むのは対象行の content 列と updated_at 列のセル、および content_type 列だけ。ほかの列・行には触れない。
content_type 列は content の隣の列(ARTICLE_COLUMNS で決まった位置)。
書き込む直前に読み直し、URLが一致し content が取得時のまま(空、または以前の「(PDF) URL」だけ)の行だけを更新する
(手作業の変更を上書きしない)。
"""
from typing import Dict, List, Sequence, Tuple

import gspread
from gspread.utils import rowcol_to_a1

from app.content.fetcher import content_type_of
from app.content.pipeline import ContentUpdate
from app.repositories.base import ARTICLE_COLUMNS
from app.repositories.sheets_client import SheetsSetupError

URL_COL = ARTICLE_COLUMNS.index("url")
CONTENT_COL = ARTICLE_COLUMNS.index("content")
UPDATED_COL = ARTICLE_COLUMNS.index("updated_at")
TYPE_COL = ARTICLE_COLUMNS.index("content_type")


def read_rows(worksheet: gspread.Worksheet) -> List[Tuple[int, Dict[str, str]]]:
    """(シートの行番号, 記事) の並びを返す。空行は除く。見出しが想定と違えば止まる。"""
    rows = worksheet.get_all_values()
    if not rows or not any(rows[0]):
        return []
    header = [cell.strip() for cell in rows[0][: len(ARTICLE_COLUMNS)]]
    if header != ARTICLE_COLUMNS:
        raise SheetsSetupError(
            "記事データベースの1行目が想定と違います。想定: {} / 実際: {}".format(ARTICLE_COLUMNS, header)
        )
    result = []
    for number, row in enumerate(rows[1:], start=2):
        if any(cell.strip() for cell in row):
            cells = list(row) + [""] * (len(ARTICLE_COLUMNS) - len(row))
            result.append((number, dict(zip(ARTICLE_COLUMNS, cells))))
    return result


def safe_updates(
    current_rows: Sequence[Sequence[str]], updates: Sequence[ContentUpdate]
) -> Tuple[List[ContentUpdate], List[ContentUpdate]]:
    """書き込んでよい更新と、見送る更新(行がずれた、すでに本文が入った)に分ける。"""
    ok, skipped = [], []
    for update in updates:
        index = update.row - 1
        row = list(current_rows[index]) if 0 <= index < len(current_rows) else []
        row += [""] * (len(ARTICLE_COLUMNS) - len(row))
        if row[URL_COL].strip() == update.url and row[CONTENT_COL].strip() == update.previous.strip():
            ok.append(update)
        else:
            skipped.append(update)
    return ok, skipped


def type_updates(rows: Sequence[Sequence[str]], column: int, contents: Dict[int, str]) -> List[Tuple[int, str]]:
    """content_type が今の content と食い違う行の (行番号, 正しい値)。contents は今回書き込む本文(行番号→本文)。"""
    result = []
    for number, row in enumerate(rows[1:], start=2):
        if not any(str(cell).strip() for cell in row[: len(ARTICLE_COLUMNS)]):
            continue
        content = contents.get(number, row[CONTENT_COL] if len(row) > CONTENT_COL else "")
        expected = content_type_of(content)
        current = row[column].strip() if column < len(row) else ""
        if current != expected:
            result.append((number, expected))
    return result


def write_contents(
    worksheet: gspread.Worksheet, updates: Sequence[ContentUpdate], updated_at: str
) -> Tuple[List[ContentUpdate], List[ContentUpdate], int]:
    """本文と content_type を書き込み、(書き込んだ更新, 見送った更新, content_type を直した行数) を返す。"""
    rows = worksheet.get_all_values()
    ok, skipped = safe_updates(rows, updates)
    data = []
    for update in ok:
        data.append({"range": rowcol_to_a1(update.row, CONTENT_COL + 1), "values": [[update.content]]})
        data.append({"range": rowcol_to_a1(update.row, UPDATED_COL + 1), "values": [[updated_at]]})
    fixes = type_updates(rows, TYPE_COL, {u.row: u.content for u in ok})
    for number, value in fixes:
        data.append({"range": rowcol_to_a1(number, TYPE_COL + 1), "values": [[value]]})
    if data:
        worksheet.batch_update(data, value_input_option="RAW")
    return ok, skipped, len(fixes)

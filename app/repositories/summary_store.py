"""【役割】AIの結果(要約・カテゴリ・非関連の印)を、マスター(記事データベース)と「抽出記事」シートに反映する。

- マスター: 結果の保存場所。抽出記事を作り直しても、ここから引き継がれる。
- 抽出記事: 見るための一覧。次の抽出を待たずに結果が見えるよう、同じ値を書く。非関連の記事の行は外す。

書き込むのは article_category / ai_summary / updated_at のセルだけ。人が直した値は上書きしない。
"""
from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

import gspread
from gspread.utils import rowcol_to_a1

from app.repositories.base import ARTICLE_COLUMNS, CATEGORY_COLUMN, SUMMARY_COLUMN
from app.repositories.extracted_store import EXTRACT_COLUMNS, SheetsExtractedRepository, read_extracted

URL_COL = ARTICLE_COLUMNS.index("url")
CATEGORY_COL = ARTICLE_COLUMNS.index(CATEGORY_COLUMN)
SUMMARY_COL = ARTICLE_COLUMNS.index(SUMMARY_COLUMN)
UPDATED_COL = ARTICLE_COLUMNS.index("updated_at")


@dataclass
class SummaryUpdate:
    """【役割】1記事分の書き込み内容。"""
    url: str
    category: str
    summary: str = ""            # 空なら要約は書かない(カテゴリだけの付け直し)
    previous_category: str = ""  # 付け直しのとき、元のカテゴリ。今もこの値の行だけを書き換える
    previous_summary: str = ""   # 要約を書き換えるとき、元の要約。今もこの値の行だけを書き換える


def plan_cells(rows: Sequence[Sequence[str]], updates: Sequence[SummaryUpdate],
               updated_at: str) -> Tuple[List[Dict], List[str]]:
    """【役割】書き込むセルを決める。(セルの一覧, 書き込む記事のURL) を返す。

    書き込む直前の内容で判断するので、AIの処理中に人が入力した値や、行のずれがあっても壊さない。
    """
    by_url = {u.url: u for u in updates}
    cells: List[Dict] = []
    written: List[str] = []
    for number, raw in enumerate(rows[1:], start=2):
        row = list(raw) + [""] * (len(ARTICLE_COLUMNS) - len(raw))
        update = by_url.get(row[URL_COL].strip())
        if update is None:
            continue
        changes: List[Tuple[int, str]] = []
        # カテゴリ: 新規なら空のときだけ、付け直しなら元のカテゴリのままのときだけ書く
        if row[CATEGORY_COL].strip() == update.previous_category and row[CATEGORY_COL].strip() != update.category:
            changes.append((CATEGORY_COL, update.category))
        # 要約: 新規なら空のときだけ、書き換えなら元の要約のままのときだけ書く
        if update.summary and row[SUMMARY_COL].strip() == update.previous_summary.strip():
            changes.append((SUMMARY_COL, update.summary))
        if changes:
            changes.append((UPDATED_COL, updated_at))
            cells += [{"range": rowcol_to_a1(number, col + 1), "values": [[value]]} for col, value in changes]
            written.append(update.url)
    return cells, written


def write_summaries(worksheet: gspread.Worksheet, updates: Sequence[SummaryUpdate], updated_at: str) -> int:
    """【役割】1つのシートに結果を書き込み、書き込んだ記事の数を返す。"""
    cells, written = plan_cells(worksheet.get_all_values(), updates, updated_at)
    if cells:
        # RAW: 先頭が = や + の文章を数式として解釈させない
        worksheet.batch_update(cells, value_input_option="RAW")
    return len(written)


def remove_from_extracted(worksheet: gspread.Worksheet, urls: Sequence[str]) -> int:
    """【役割】非関連の記事を「抽出記事」シートから外し、外した件数を返す。マスターの記事は消さない。"""
    remove = set(urls)
    articles = read_extracted(worksheet)
    kept = [a for a in articles if a["url"].strip() not in remove]
    if len(kept) < len(articles):
        SheetsExtractedRepository(worksheet).replace_all([[a[c] for c in EXTRACT_COLUMNS] for a in kept])
    return len(articles) - len(kept)

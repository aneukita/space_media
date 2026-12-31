"""キーワード設定(Google Sheets)。読むだけで、書き込みはしない。"""
from typing import List

import gspread

from app.repositories.sheets_client import SheetsSetupError

KEYWORD_COLUMNS = ["id", "keyword", "flag"]


class SheetsKeywordRepository:
    def __init__(self, worksheet: gspread.Worksheet):
        self._worksheet = worksheet

    def list_active_keywords(self) -> List[str]:
        """flag が TRUE で keyword が空でない行のキーワードを、上から順に返す(重複は除く)。"""
        rows = self._worksheet.get_all_values()
        header = [cell.strip() for cell in rows[0][: len(KEYWORD_COLUMNS)]] if rows else []
        if header != KEYWORD_COLUMNS:
            raise SheetsSetupError(
                "キーワード設定の1行目が想定と違います。想定: {} / 実際: {}".format(KEYWORD_COLUMNS, header)
            )
        keywords: List[str] = []
        for row in rows[1:]:
            cells = list(row) + [""] * (len(KEYWORD_COLUMNS) - len(row))
            keyword, flag = cells[1].strip(), cells[2].strip().upper()
            if keyword and flag == "TRUE" and keyword not in keywords:
                keywords.append(keyword)
        return keywords

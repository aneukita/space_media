"""【役割】data_source の「記事カテゴリ」シートから、分類先のカテゴリ一覧を読む(読むだけで書き込まない)。

実行のたびに読むので、カテゴリを増やすときはシートに行を足すだけでよい。
"""
from dataclasses import dataclass
from typing import List

import gspread

from app.repositories.sheets_client import SheetsSetupError

CATEGORY_COLUMNS = ["id", "category", "flag", "description"]


@dataclass
class Category:
    """【役割】カテゴリ1つ分。description はAIが選ぶときの判断材料になる。"""
    name: str
    description: str = ""


class SheetsCategoryRepository:
    def __init__(self, worksheet: gspread.Worksheet):
        self._worksheet = worksheet

    def list_active_categories(self) -> List[Category]:
        """【役割】flag が TRUE のカテゴリだけを、重複を除いて返す。"""
        rows = self._worksheet.get_all_values()
        header = [cell.strip() for cell in rows[0][:3]] if rows else []
        if header != CATEGORY_COLUMNS[:3]:
            raise SheetsSetupError("記事カテゴリシートの1行目が想定と違います。想定: {} / 実際: {}".format(
                CATEGORY_COLUMNS, header))
        categories: List[Category] = []
        for row in rows[1:]:
            cells = list(row) + [""] * (len(CATEGORY_COLUMNS) - len(row))
            name, flag, description = cells[1].strip(), cells[2].strip().upper(), cells[3].strip()
            if name and flag == "TRUE" and name not in [c.name for c in categories]:
                categories.append(Category(name, description))
        return categories

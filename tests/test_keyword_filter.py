"""キーワード抽出のテスト。Google Sheetsには接続せず、ワークシートは代役を使う。"""
import pytest

from app.extract import build_rows
from app.filter.keyword_filter import filter_articles
from app.repositories.base import ARTICLE_COLUMNS
from app.repositories.extracted_store import EXTRACT_COLUMNS, SheetsExtractedRepository, read_articles
from app.repositories.keyword_store import SheetsKeywordRepository
from app.repositories.sheets_client import SheetsSetupError


def article(url, title="", summary="", **kwargs):
    data = {column: "" for column in ARTICLE_COLUMNS}
    data.update(url=url, title=title, introduciton=summary, **kwargs)
    return data


class FakeWorksheet:
    def __init__(self, rows, row_count=100):
        self.rows = [list(r) for r in rows]
        self.row_count = row_count
        self.cleared = []

    def get_all_values(self):
        return [list(r) for r in self.rows]

    def add_rows(self, count):
        self.row_count += count

    def update(self, values, range_name, **kwargs):
        assert range_name == "A1"
        for i, row in enumerate(values):
            if i < len(self.rows):
                self.rows[i] = list(row)
            else:
                self.rows.append(list(row))

    def batch_clear(self, ranges):
        self.cleared.extend(ranges)
        start = int(ranges[0][1:].split(":")[0])
        self.rows = self.rows[: start - 1]


ARTICLES = [
    article("https://a/1", "H3ロケット打上げ", "種子島から"),
    article("https://a/2", "採用説明会のお知らせ", ""),
    article("https://a/3", "", "国際宇宙ステーションでの実験"),
    article("https://a/4", "ＮＡＳＡの発表", None),
    article("https://a/1", "H3ロケット打上げ(重複)", ""),
]


def test_or_match_on_title_and_summary():
    results = filter_articles(ARTICLES, ["ロケット", "宇宙"])
    assert [(a["url"], m) for a, m in results] == [
        ("https://a/1", ["ロケット"]),
        ("https://a/3", ["宇宙"]),
    ]


def test_content_is_searched_but_category_is_not():
    rows = [
        article("https://b/1", "お知らせ", "", content="小型衛星の運用を開始"),
        article("https://b/2", "お知らせ", "", category="宇宙メディア", source_name="宇宙ニュース"),
    ]
    assert [(a["url"], m) for a, m in filter_articles(rows, ["衛星", "宇宙"])] == [("https://b/1", ["衛星"])]


def test_case_and_width_insensitive():
    results = filter_articles(ARTICLES, ["nasa", "Ｈ３"])
    assert [a["url"] for a, _ in results] == ["https://a/1", "https://a/4"]


def test_no_keywords_returns_all_without_duplicates():
    results = filter_articles(ARTICLES, ["", "  "])
    assert [a["url"] for a, m in results] == ["https://a/1", "https://a/2", "https://a/3", "https://a/4"]
    assert all(m == [] for _, m in results)


def test_empty_fields_do_not_fail():
    assert filter_articles([article("https://a/9", None, None)], ["宇宙"]) == []


def test_keyword_repository_reads_only_active_rows():
    sheet = FakeWorksheet([
        ["id", "keyword", "flag", "notes"],
        ["1", "宇宙", "TRUE", ""],
        ["2", "ロケット", "FALSE", ""],
        ["3", "", "TRUE", ""],
        ["4", " 衛星 ", "true"],
        ["5", "宇宙", "TRUE", "重複"],
        ["6", "火星"],
    ])
    assert SheetsKeywordRepository(sheet).list_active_keywords() == ["宇宙", "衛星"]


def test_keyword_repository_rejects_unexpected_header():
    with pytest.raises(SheetsSetupError):
        SheetsKeywordRepository(FakeWorksheet([["No.", "キーワード", "有効"]])).list_active_keywords()


def test_read_articles_skips_blank_rows():
    sheet = FakeWorksheet([ARTICLE_COLUMNS, ["JAXA_000001", "1", "JAXA", "", "題"], [""] * 3])
    rows = read_articles(sheet)
    assert len(rows) == 1 and rows[0]["title"] == "題" and rows[0]["url"] == ""


def test_replace_all_overwrites_and_clears_leftover_rows():
    old = [EXTRACT_COLUMNS] + [["old"] * len(EXTRACT_COLUMNS) for _ in range(3)]
    sheet = FakeWorksheet(old)
    rows = build_rows(filter_articles(ARTICLES, ["ロケット"]))
    SheetsExtractedRepository(sheet).replace_all(rows)
    assert sheet.rows[0] == EXTRACT_COLUMNS
    assert len(sheet.rows) == 2
    assert sheet.rows[1][ARTICLE_COLUMNS.index("url")] == "https://a/1"
    assert sheet.rows[1][len(ARTICLE_COLUMNS)] == "ロケット"


def test_replace_all_grows_sheet_when_needed():
    sheet = FakeWorksheet([], row_count=2)
    rows = build_rows(filter_articles(ARTICLES, []))
    SheetsExtractedRepository(sheet).replace_all(rows)
    assert sheet.row_count >= 5 and len(sheet.rows) == 5


def test_replace_all_refuses_sheet_with_other_header():
    sheet = FakeWorksheet([["メモ", "大事なデータ"]])
    with pytest.raises(SheetsSetupError):
        SheetsExtractedRepository(sheet).replace_all([])
    assert sheet.rows == [["メモ", "大事なデータ"]]

"""本文取得のテスト。ネットワークにもGoogle Sheetsにも接続しない。"""
import logging

from app.content.fetcher import (
    TYPE_BODY, TYPE_EMPTY, TYPE_FAILED, TYPE_PAYWALL, TYPE_PDF, TYPE_YOUTUBE,
    build_content, content_type_of, find_pdf_links, is_youtube,
)
from app.content.pipeline import ContentUpdate, collect_contents
from app.extract import build_rows
from app.http_client import FetchError, HttpResponse
from app.repositories.base import ARTICLE_COLUMNS
from app.repositories.content_store import CONTENT_COL, TYPE_COL, UPDATED_COL, read_rows, safe_updates, write_contents
from app.repositories.extracted_store import EXTRACT_COLUMNS, LEGACY_EXTRACT_COLUMNS, SheetsExtractedRepository

LOG = logging.getLogger("test")
BODY = "宇宙航空研究開発機構は、ロケットの打上げを下記のとおり実施します。" * 5


def page(body_html, extra=""):
    return (
        "<html><head><title>t</title></head><body>"
        "<header><a href='/ir/plan.pdf'>中期経営計画(PDF)</a></header>"
        "<nav class='gnav'><a href='/menu.pdf'>menu</a></nav>"
        "<article><h1>見出し</h1><p>{}</p>{}</article>"
        "<footer><a href='/footer.pdf'>f</a></footer></body></html>"
    ).format(body_html, extra)


def test_content_type_from_mark():
    assert content_type_of("") == TYPE_EMPTY
    assert content_type_of("本文です") == TYPE_BODY
    assert content_type_of("(PDF) https://a/x.pdf\n本文") == TYPE_PDF
    assert content_type_of("(YouTube) https://youtu.be/x") == TYPE_YOUTUBE
    assert content_type_of("(有料記事)\n本文") == TYPE_PAYWALL


def test_is_youtube():
    assert is_youtube("https://www.youtube.com/live/abc")
    assert is_youtube("https://youtu.be/abc")
    assert not is_youtube("https://www.jaxa.jp/press/x.html")


def test_pdf_links_only_from_article_part():
    html = page(BODY, "<p>添付資料：<a href='./files/a.pdf'>計画書</a></p>")
    assert find_pdf_links(html, "https://www.jaxa.jp/press/2026/12/x.html") == [
        "https://www.jaxa.jp/press/2026/12/files/a.pdf"
    ]


def test_build_content_body():
    content, kind = build_content(page(BODY), "https://a/x.html")
    assert kind == TYPE_BODY and "ロケットの打上げ" in content and "menu" not in content


def test_build_content_pdf_mark_first():
    html = page(BODY, "<p>添付資料：<a href='/files/a.pdf'>計画書</a></p>")
    content, kind = build_content(html, "https://a/press/x.html")
    assert kind == TYPE_PDF
    assert content.startswith("(PDF) 見出し")  # 印の後ろは本文。URLは最後
    assert content.endswith("\nhttps://a/files/a.pdf")
    assert "ロケットの打上げ" in content


def test_pdf_content_keeps_url_when_body_is_long():
    from app.content.fetcher import pdf_content
    content = pdf_content("あ" * 500, ["https://a/x.pdf"], max_chars=100)
    assert len(content) <= 100 and content.endswith("\nhttps://a/x.pdf") and content.startswith("(PDF) あ")


def test_build_content_paywall():
    content, kind = build_content(page(BODY, "<p>この記事は有料記事です。残り1234文字（全文2000文字）</p>"), "https://a/x")
    assert kind == TYPE_PAYWALL and content.startswith("(有料記事) 見出し")


def test_build_content_failed_when_no_body():
    content, kind = build_content("<html><body><nav>menu</nav></body></html>", "https://a/x")
    assert content is None and kind == TYPE_FAILED


def html_response(url, html, status=200):
    return HttpResponse(url, status, html.encode("utf-8"), {"content-type": "text/html; charset=utf-8"}, "utf-8")


def test_collect_contents_only_empty_rows_and_youtube_without_request():
    requested = []

    def get(url):
        requested.append(url)
        if url.endswith("fail"):
            raise FetchError("timeout")
        return html_response(url, page(BODY))

    rows = [
        (2, {"article_id": "A1", "url": "https://a/has", "content": "既にある本文"}),
        (3, {"article_id": "A2", "url": "https://a/new", "content": ""}),
        (5, {"article_id": "A3", "url": "https://www.youtube.com/live/x", "content": ""}),
        (6, {"article_id": "A4", "url": "https://a/fail", "content": ""}),
    ]
    updates, stats = collect_contents(rows, get, LOG)
    assert requested == ["https://a/new", "https://a/fail"]
    assert [(u.row, u.content_type) for u in updates] == [(3, TYPE_BODY), (5, TYPE_YOUTUBE)]
    assert updates[1].content == "(YouTube) https://www.youtube.com/live/x"
    assert stats.targets == 3 and stats.by_type[TYPE_FAILED] == 1


def test_collect_contents_limit():
    rows = [(i + 2, {"url": "https://www.youtube.com/live/{}".format(i), "content": ""}) for i in range(5)]
    updates, stats = collect_contents(rows, lambda u: None, LOG, limit=2)
    assert len(updates) == 2 and stats.skipped_by_limit == 3


class CellSheet:
    def __init__(self, rows):
        self.rows = [list(r) for r in rows]

    col_count = 26

    def get_all_values(self):
        return [list(r) for r in self.rows]

    def add_cols(self, n):
        self.col_count += n

    def batch_update(self, data, **kwargs):
        from gspread.utils import a1_to_rowcol
        for item in data:
            r, c = a1_to_rowcol(item["range"])
            row = self.rows[r - 1]
            row += [""] * (c - len(row))
            row[c - 1] = item["values"][0][0]


def db_row(url, content=""):
    row = [""] * len(ARTICLE_COLUMNS)
    row[ARTICLE_COLUMNS.index("url")] = url
    row[CONTENT_COL] = content
    row[UPDATED_COL] = "old"
    return row + ["=COUNTIF(x)"]  # 利用者の関数列(右端)は触らない


def test_read_rows_keeps_sheet_row_numbers():
    sheet = CellSheet([ARTICLE_COLUMNS, db_row("https://a/1"), [""] * 3, db_row("https://a/2")])
    assert [n for n, _ in read_rows(sheet)] == [2, 4]


def test_write_contents_only_empty_matching_rows():
    sheet = CellSheet([ARTICLE_COLUMNS, db_row("https://a/1"), db_row("https://a/2"), db_row("https://a/3", "人が書いた")])
    updates = [
        ContentUpdate(2, "https://a/1", "本文1", TYPE_BODY),
        ContentUpdate(3, "https://a/other", "本文2", TYPE_BODY),   # 行がずれた
        ContentUpdate(4, "https://a/3", "本文3", TYPE_BODY),       # すでに本文あり
    ]
    written, skipped, fixed = write_contents(sheet, updates, "2026-12-31 10:00:00")
    assert [u.row for u in written] == [2] and len(skipped) == 2
    assert sheet.rows[1][CONTENT_COL] == "本文1" and sheet.rows[1][UPDATED_COL] == "2026-12-31 10:00:00"
    assert sheet.rows[1][len(ARTICLE_COLUMNS)] == "=COUNTIF(x)"
    assert sheet.rows[2][CONTENT_COL] == "" and sheet.rows[2][UPDATED_COL] == "old"
    assert sheet.rows[3][CONTENT_COL] == "人が書いた"
    # content_type は content の隣の列
    assert TYPE_COL == CONTENT_COL + 1 and ARTICLE_COLUMNS[TYPE_COL] == "content_type"
    assert [r[TYPE_COL] for r in sheet.rows[1:]] == ["本文", "", "本文"] and fixed == 2


def test_content_type_column_reused_and_only_changed_cells_written():
    r1 = db_row("https://a/1", "(PDF) 本文\nhttps://a/x.pdf")
    r1[TYPE_COL] = "PDF"
    r2 = db_row("https://a/2", "(有料記事) 本文")
    r2[TYPE_COL] = "本文"
    sheet = CellSheet([ARTICLE_COLUMNS, r1, r2])
    _, _, fixed = write_contents(sheet, [], "t")
    assert fixed == 1 and sheet.rows[1][TYPE_COL] == "PDF" and sheet.rows[2][TYPE_COL] == "有料記事"
    assert sheet.rows[1][UPDATED_COL] == "old"  # content_type だけ直したときは updated_at を変えない


def test_safe_updates_out_of_range():
    ok, skipped = safe_updates([ARTICLE_COLUMNS], [ContentUpdate(9, "https://a/1", "x", TYPE_BODY)])
    assert ok == [] and len(skipped) == 1


def test_extract_rows_have_content_type():
    article = dict(zip(ARTICLE_COLUMNS, [""] * len(ARTICLE_COLUMNS)), content="(PDF) https://a/x.pdf\n本文")
    row = build_rows([(article, ["JAXA"])])[0]
    assert len(row) == len(EXTRACT_COLUMNS) and row[EXTRACT_COLUMNS.index("content_type")] == TYPE_PDF


def test_extract_sheet_with_old_header_is_rebuilt():
    from tests.test_keyword_filter import FakeWorksheet

    class Clearable(FakeWorksheet):
        def clear(self):
            self.rows = []

    sheet = Clearable([LEGACY_EXTRACT_COLUMNS, ["old"] * len(LEGACY_EXTRACT_COLUMNS)])
    SheetsExtractedRepository(sheet, legacy_columns=[LEGACY_EXTRACT_COLUMNS]).replace_all([])
    assert sheet.rows == [EXTRACT_COLUMNS]


def pdf_response(url, data=b"%PDF-1.4 dummy"):
    return HttpResponse(url, 200, data, {"content-type": "application/pdf"}, None)


def test_url_only_pdf_rows_are_targeted_and_get_text(monkeypatch):
    import app.content.pipeline as pipeline
    monkeypatch.setattr(pipeline, "pdf_text", lambda data, n: "株式会社リクルートは調査結果を発表しました。")
    url = "https://r/x_01.pdf"
    rows = [
        (2, {"url": url, "title": "調査2026", "content": "(PDF) " + url}),          # 以前の形式 → 取り直す
        (3, {"url": "https://a/y", "content": "(PDF) 本文あり\nhttps://a/y.pdf"}),  # 文章あり → 対象外
    ]
    updates, stats = collect_contents(rows, lambda u: pdf_response(u), LOG)
    assert stats.targets == 1 and len(updates) == 1
    assert updates[0].content == "(PDF) 株式会社リクルートは調査結果を発表しました。\n" + url
    assert updates[0].previous == "(PDF) " + url


def test_pdf_without_text_uses_title(monkeypatch):
    import app.content.pipeline as pipeline
    monkeypatch.setattr(pipeline, "pdf_text", lambda data, n: "")
    url = "https://r/x.pdf"
    updates, _ = collect_contents([(2, {"url": url, "title": "調査2026", "content": ""})], lambda u: pdf_response(u), LOG)
    assert updates[0].content == "(PDF) 調査2026\n" + url


def test_pdf_text_handles_broken_pdf():
    from app.content.fetcher import pdf_text
    assert pdf_text(b"not a pdf", 100) == ""


def test_url_only_pdf_overwritten_only_if_unchanged():
    url = "https://r/x.pdf"
    old = "(PDF) " + url
    sheet = CellSheet([ARTICLE_COLUMNS, db_row(url, old), db_row(url + "2", "人が直した")])
    updates = [ContentUpdate(2, url, "(PDF) 文\n" + url, TYPE_PDF, old),
               ContentUpdate(3, url + "2", "(PDF) 文", TYPE_PDF, "(PDF) " + url + "2")]
    written, skipped, _ = write_contents(sheet, updates, "t")
    assert len(written) == 1 and len(skipped) == 1
    assert sheet.rows[1][CONTENT_COL] == "(PDF) 文\n" + url and sheet.rows[2][CONTENT_COL] == "人が直した"

"""要約とカテゴリ分類のテスト。APIにもGoogle Sheetsにも接続しない。"""
import json
import logging
import sys
import time
from types import SimpleNamespace

import pytest

import app.summarize as summarize
from app.ai.summarizer import (
    CONTENT_MAX_CHARS, AiResult, FatalApiError, SummarizeError, ask_claude, build_message, has_text, parse_response,
)
from app.config import Config
from app.repositories.base import ARTICLE_COLUMNS, LEGACY_ARTICLE_LAYOUTS, is_unrelated
from app.repositories.category_store import Category, SheetsCategoryRepository
from app.repositories.extracted_store import ALL_LEGACY_EXTRACT
from app.repositories.sheets_client import SheetsSetupError
from app.repositories.summary_store import (
    CATEGORY_COL, SUMMARY_COL, UPDATED_COL, SummaryUpdate, remove_from_extracted, write_summaries,
)
from tests.test_content import CellSheet

LOG = logging.getLogger("test")
CATS = [Category("ロケット・宇宙輸送", "ロケットの開発"), Category("その他")]


def response(data, stop="end_turn"):
    return SimpleNamespace(stop_reason=stop, model="m", content=[SimpleNamespace(type="text", text=json.dumps(data))],
                           usage=SimpleNamespace(input_tokens=10, output_tokens=5))


def row(url, category="", summary=""):
    cells = [""] * len(ARTICLE_COLUMNS)
    cells[ARTICLE_COLUMNS.index("url")] = url
    cells[CATEGORY_COL], cells[SUMMARY_COL], cells[UPDATED_COL] = category, summary, "old"
    return cells + ["=COUNTIF(x)"]


# --- AIに渡す内容 ---
def test_message_uses_content_and_cuts_long_text():
    text = build_message({"title": "H3", "content": "あ" * (CONTENT_MAX_CHARS + 50)}, CATS)
    assert "タイトル: H3" in text and "ロケットの開発" in text and text.count("あ") == CONTENT_MAX_CHARS


def test_youtube_uses_intro_and_is_skipped_without_it():
    article = {"title": "会見", "content": "(YouTube) https://youtu.be/x", "introduciton": "記者会見を配信します"}
    assert has_text(article) and "記者会見を配信します" in build_message(article, CATS)
    assert not has_text(dict(article, introduciton=""))


# --- AIの返答の確認 ---
def test_parse_response():
    result = parse_response(response({"related": True, "reason": "", "summary": "一文目。\n二文目。", "category": "その他"}), CATS, True)
    assert (result.summary, result.category, result.input_tokens) == ("一文目。 二文目。", "その他", 10)


@pytest.mark.parametrize("bad", [
    response({"summary": "a", "category": "一覧にない"}), response({"summary": " ", "category": "その他"}),
    response({"summary": "a", "category": "その他"}, "max_tokens"), response({}, "refusal"),
])
def test_parse_response_rejects_bad_answers(bad):
    with pytest.raises(SummarizeError):
        parse_response(bad, CATS, True)


def test_ask_claude_asks_both_or_category_only():
    calls = []
    client = SimpleNamespace(messages=SimpleNamespace(
        create=lambda **kw: calls.append(kw) or response({"summary": "要約", "category": "その他"})))
    ask_claude(client, "m", {"title": "t", "content": "c"}, CATS)
    assert ask_claude(client, "m", {"title": "t", "content": "c"}, CATS, with_summary=False).summary == ""
    required = [c["output_config"]["format"]["schema"]["required"] for c in calls]
    assert required == [["evidence", "related", "reason", "summary", "category"], ["category"]]


def test_unrelated_answer_becomes_mark_with_reason():
    result = parse_response(response({"related": False, "reason": "住宅調査の記事", "summary": "", "category": "その他"}), CATS, True)
    assert (result.related, result.category, result.summary) == (False, "", "非関連：住宅調査の記事")


def test_keyword_far_into_long_text_is_shown_to_ai():
    article = {"title": "t", "content": "あ" * 6000 + "NASAの探査機" + "い" * 3000, "matched_keywords": "NASA, 宇宙"}
    text = build_message(article, CATS)
    assert "省略した部分" in text and "nasaの探査機" in text and len(text) < CONTENT_MAX_CHARS + 700
    assert "省略した部分" not in build_message(dict(article, matched_keywords="宇宙"), CATS)


# --- 対象の選び方 ---
def test_select_targets():
    articles = [{"url": "1", "ai_summary": "済", "article_category": "その他"},
                {"url": "2", "ai_summary": "", "article_category": ""}]
    assert [a["url"] for a in summarize.select_targets(articles)] == ["2"]
    assert [a["url"] for a in summarize.select_targets(articles, "その他")] == ["1"]


def test_categories_added_to_sheet_are_used():
    rows = [["id", "category", "flag", "description"], ["1", "宇宙ごみ", "TRUE", "除去"], ["2", "使わない", "FALSE", ""]]
    assert SheetsCategoryRepository(CellSheet(rows)).list_active_categories() == [Category("宇宙ごみ", "除去")]
    with pytest.raises(SheetsSetupError):
        SheetsCategoryRepository(CellSheet([["x"]])).list_active_categories()


# --- シートへの書き込み ---
def test_write_only_empty_cells_and_keep_human_edits():
    sheet = CellSheet([ARTICLE_COLUMNS, row("u1"), row("u2", "人が決めた"), row("u3", "その他", "人の要約"), row("u4")])
    updates = [SummaryUpdate(u, "ロケット・宇宙輸送", "AI要約") for u in ("u1", "u2", "u3")]
    assert write_summaries(sheet, updates, "now") == 2
    got = [(r[CATEGORY_COL], r[SUMMARY_COL], r[UPDATED_COL], r[-1]) for r in sheet.rows[1:]]
    assert got == [("ロケット・宇宙輸送", "AI要約", "now", "=COUNTIF(x)"), ("人が決めた", "AI要約", "now", "=COUNTIF(x)"),
                   ("その他", "人の要約", "old", "=COUNTIF(x)"), ("", "", "old", "=COUNTIF(x)")]


def test_reclassify_changes_category_only_if_unchanged():
    sheet = CellSheet([ARTICLE_COLUMNS, row("u1", "その他", "要約"), row("u2", "人が直した", "要約"), row("u3", "その他", "要約")])
    updates = [SummaryUpdate("u1", "宇宙ごみ", "", "その他"), SummaryUpdate("u2", "宇宙ごみ", "", "その他"),
               SummaryUpdate("u3", "その他", "", "その他")]
    assert write_summaries(sheet, updates, "now") == 1
    assert [r[CATEGORY_COL] for r in sheet.rows[1:]] == ["宇宙ごみ", "人が直した", "その他"]
    assert {r[SUMMARY_COL] for r in sheet.rows[1:]} == {"要約"}


def test_unrelated_row_is_removed_from_extracted_only():
    from app.repositories.extracted_store import EXTRACT_COLUMNS
    from tests.test_keyword_filter import FakeWorksheet
    sheet = FakeWorksheet([EXTRACT_COLUMNS] + [row(u)[:-1] + ["宇宙", "t"] for u in ("u1", "u2", "u3")])
    assert remove_from_extracted(sheet, ["u2"]) == 1
    assert [r[ARTICLE_COLUMNS.index("url")] for r in sheet.rows[1:]] == ["u1", "u3"]
    assert remove_from_extracted(sheet, []) == 0


def test_existing_summary_replaced_only_if_unchanged():
    sheet = CellSheet([ARTICLE_COLUMNS, row("u1", "その他", "AI要約"), row("u2", "その他", "人が直した")])
    updates = [SummaryUpdate(u, "", "非関連：x", "その他", "AI要約") for u in ("u1", "u2")]
    write_summaries(sheet, updates, "now")
    assert [r[SUMMARY_COL] for r in sheet.rows[1:]] == ["非関連：x", "人が直した"]


def test_unrelated_mark_is_recognized():
    assert is_unrelated({"ai_summary": "非関連：住宅調査"}) and not is_unrelated({"ai_summary": "要約"})
    assert summarize.select_targets([{"ai_summary": "非関連：x"}]) == []


# --- 全体の流れ ---
def test_process_saves_in_batches_and_continues_after_one_failure():
    saved = []

    def ask(article):
        if article["article_id"] == "3":
            raise SummarizeError("x")
        return AiResult("その他", "s", "m", 10, 5)

    stats = summarize.process([{"article_id": str(i)} for i in range(45)], ask, lambda r: saved.append(len(r)), LOG)
    assert saved == [20, 20, 4] and stats == {"done": 44, "unrelated": 0, "failed": 1, "input_tokens": 440, "output_tokens": 220}


def test_process_stops_on_fatal_error_but_keeps_finished_results():
    calls, saved = [], []

    def ask(article):
        calls.append(article)
        if len(calls) > 5:
            raise FatalApiError("残高不足")
        return AiResult("その他", "s")

    with pytest.raises(FatalApiError):
        summarize.process([{"article_id": str(i)} for i in range(200)], ask, saved.extend, LOG)
    assert len(saved) == 5 and len(calls) < 200


def test_process_stops_sending_when_saving_fails():
    calls = []

    def ask(article):
        calls.append(article)
        time.sleep(0.002)
        return AiResult("その他", "s")

    def save(results):
        raise RuntimeError("シートに書けない")

    with pytest.raises(RuntimeError):
        summarize.process([{"article_id": str(i)} for i in range(300)], ask, save, LOG)
    assert len(calls) < 100


def test_reclassify_is_disabled_by_default(monkeypatch):
    assert Config().reclassify_enabled is False
    monkeypatch.setattr(sys, "argv", ["x", "--reclassify", "その他"])
    monkeypatch.setattr(summarize, "load_config", Config)
    monkeypatch.setattr(summarize, "setup_logger", lambda d: LOG)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy")
    assert summarize.main() == 1  # シートにもAIにも接続せずに止まる


def test_previous_layout_is_known():
    old = [c for c in ARTICLE_COLUMNS if c not in ("article_category", "ai_summary")]
    assert old in LEGACY_ARTICLE_LAYOUTS and old + ["matched_keywords", "extracted_at"] in ALL_LEGACY_EXTRACT

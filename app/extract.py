"""キーワード抽出の実行入口。記事の取得は行わず、既存の記事データベースだけを対象にする。

    python -m app.extract            抽出記事シートを作り直す
    python -m app.extract --dry-run  件数をログに出すだけで、どのシートにも書き込まない
"""
import argparse
import sys
from typing import Dict, List, Sequence, Tuple

from app.config import load_config
from app.content.fetcher import content_type_of
from app.filter.keyword_filter import filter_articles
from app.logger.logger import setup_logger
from app.models import format_datetime, now_jst
from app.repositories.base import ARTICLE_COLUMNS, is_unrelated


def _value(article: Dict[str, str], column: str) -> str:
    if column == "content_type":  # 本文取得の前に抽出した場合などは、content から決める
        return article.get(column, "") or content_type_of(article.get("content", ""))
    return article.get(column, "")


def build_rows(results: Sequence[Tuple[Dict[str, str], List[str]]]) -> List[List[str]]:
    """抽出結果を、抽出記事シートの1行分の並びに変換する。"""
    extracted_at = format_datetime(now_jst())
    return [
        [_value(article, column) for column in ARTICLE_COLUMNS] + [", ".join(matched), extracted_at]
        for article, matched in results
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="宇宙情報メディア キーワード抽出")
    parser.add_argument("--dry-run", action="store_true", help="シートに書き込まずに件数だけ確認する")
    args = parser.parse_args()

    config = load_config()
    logger = setup_logger(config.log_dir)
    # Sheets関連はここで読み込む(テストではGoogleのライブラリを必要としない)
    import gspread

    from app.repositories.extracted_store import (
        ALL_LEGACY_EXTRACT, EXTRACT_COLUMNS, SheetsExtractedRepository, read_articles,
    )
    from app.repositories.keyword_store import SheetsKeywordRepository
    from app.repositories.sheets_client import SheetsSetupError, _load_credentials

    logger.info("Extraction started")
    try:
        if not config.source_sheet_id or not config.article_sheet_id:
            raise SheetsSetupError(".env にスプレッドシートIDが設定されていません")
        client = gspread.authorize(_load_credentials(config.oauth_client_file, config.token_file))
        keywords = SheetsKeywordRepository(
            client.open_by_key(config.source_sheet_id).worksheet(config.keyword_worksheet)
        ).list_active_keywords()
        article_book = client.open_by_key(config.article_sheet_id)
        article_sheet = (
            article_book.worksheet(config.article_worksheet) if config.article_worksheet else article_book.sheet1
        )
        articles = read_articles(article_sheet)
    except Exception as exc:
        logger.error("抽出の準備に失敗しました: %s: %s", type(exc).__name__, exc)
        return 1

    if keywords:
        logger.info("Keywords: %d (%s)", len(keywords), ", ".join(keywords))
    else:
        logger.info("Keywords: 0 (有効なキーワードがないため、すべての記事を抽出します)")
    results = filter_articles(articles, keywords)
    logger.info("Articles: %d", len(articles))
    # AIが非関連と判別した記事は、キーワードに一致しても抽出記事に戻さない
    matched_count = len(results)
    results = [(article, matched) for article, matched in results if not is_unrelated(article)]
    logger.info("Extracted: %d (AIの判別で非関連のため除外 %d)", len(results), matched_count - len(results))
    rows = build_rows(results)

    if args.dry_run:
        logger.info("dry-run: シートには書き込みません")
        for row in rows[:10]:
            logger.info("dry-run 抽出: %s %s [%s]", row[0], row[4], row[-2])
        logger.info("Extraction finished")
        return 0

    try:
        try:
            worksheet = article_book.worksheet(config.extract_worksheet)
        except gspread.WorksheetNotFound:
            worksheet = article_book.add_worksheet(
                config.extract_worksheet, rows=max(len(rows) + 10, 100), cols=len(EXTRACT_COLUMNS)
            )
            logger.info("シート「%s」を作成しました", config.extract_worksheet)
        SheetsExtractedRepository(worksheet, legacy_columns=ALL_LEGACY_EXTRACT).replace_all(rows)
    except Exception as exc:
        logger.error("抽出記事シートへの書き込みに失敗しました: %s: %s", type(exc).__name__, exc)
        return 1
    logger.info("Saved: %d", len(rows))
    logger.info("Extraction finished")
    return 0


if __name__ == "__main__":
    sys.exit(main())

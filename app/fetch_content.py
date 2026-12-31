"""本文取得の実行入口。記事データベースのうち content が空の記事について、記事ページから本文を取り出す。

AIは使わない。収集(app.main)の後、キーワード抽出(app.extract)の前に実行する。

    python -m app.fetch_content             本文を取得して記事データベースに書き込む
    python -m app.fetch_content --dry-run   取得はするが、シートには書き込まない
    python -m app.fetch_content --limit 5   取得する件数の上限(試し打ち用)

content の先頭の印: (PDF) 本文…PDFのURL / (YouTube) 動画のURL / (有料記事) 本文…。
content_type 列(本文 / PDF / YouTube / 有料記事)も、記事データベースの全行について書き込む。取得に失敗した記事は空のまま残し、次回取り直す。
"""
import argparse
import sys

from app.config import load_config
from app.content.pipeline import collect_contents
from app.http_client import HttpClient
from app.logger.logger import setup_logger
from app.models import format_datetime, now_jst


def main() -> int:
    parser = argparse.ArgumentParser(description="宇宙情報メディア 本文取得")
    parser.add_argument("--dry-run", action="store_true", help="シートに書き込まずに結果だけ確認する")
    parser.add_argument("--limit", type=int, default=None, help="取得する件数の上限")
    args = parser.parse_args()

    config = load_config()
    logger = setup_logger(config.log_dir)
    import gspread

    from app.repositories.content_store import read_rows, write_contents
    from app.repositories.sheets_client import SheetsSetupError, _load_credentials

    logger.info("Content fetch started")
    try:
        if not config.article_sheet_id:
            raise SheetsSetupError(".env に記事データベースのスプレッドシートIDが設定されていません")
        client = gspread.authorize(_load_credentials(config.oauth_client_file, config.token_file))
        book = client.open_by_key(config.article_sheet_id)
        sheet = book.worksheet(config.article_worksheet) if config.article_worksheet else book.sheet1
        rows = read_rows(sheet)
    except Exception as exc:
        logger.error("本文取得の準備に失敗しました: %s: %s", type(exc).__name__, exc)
        return 1

    http = HttpClient(config.user_agent, config.http_timeout, config.http_retries, config.request_interval)
    updates, stats = collect_contents(rows, http.get, logger, args.limit)
    logger.info("Articles: %d / Targets: %d (上限で見送り %d)", len(rows), stats.targets, stats.skipped_by_limit)
    logger.info("By type: %s", ", ".join("{} {}".format(k, v) for k, v in sorted(stats.by_type.items())) or "-")

    if args.dry_run:
        logger.info("dry-run: シートには書き込みません")
        logger.info("Content fetch finished")
        return 0
    try:
        written, skipped, type_fixed = write_contents(sheet, updates, format_datetime(now_jst()))
    except Exception as exc:
        logger.error("記事データベースへの書き込みに失敗しました: %s: %s", type(exc).__name__, exc)
        return 1
    for update in skipped:
        logger.warning("書き込みを見送りました(行がずれたか、すでに本文があります): 行%d %s", update.row, update.url)
    logger.info("Saved: 本文 %d 件 (見送り %d 件) / content_type %d 行", len(written), len(skipped), type_fixed)
    logger.info("Content fetch finished")
    return 0


if __name__ == "__main__":
    sys.exit(main())

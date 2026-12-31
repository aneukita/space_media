"""【役割】AIによる判別・分類・要約の実行入口。「抽出記事」のうち、まだ処理していない記事をAIに送る。

    関連   → カテゴリと要約を、マスターと抽出記事に保存する
    非関連 → マスターの ai_summary に「非関連：理由」と書き、抽出記事からその行を外す

キーワード抽出(app.extract)の後に実行する。AI(Claude API)の費用がかかる。

    python -m app.summarize                      要約とカテゴリを作り、シートに保存する
    python -m app.summarize --dry-run --limit 5  5件だけ試す(シートには書き込まないが、費用はかかる)
    python -m app.summarize --reclassify その他   「その他」の記事だけカテゴリを付け直す(普段は無効)

--reclassify は .env に RECLASSIFY_ENABLED=TRUE と書いたときだけ動く。要約は変えない。
"""
import argparse
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Dict, List, Optional

from app.config import load_config
from app.logger.logger import setup_logger
from app.models import format_datetime, now_jst
from app.repositories.base import CATEGORY_COLUMN, SUMMARY_COLUMN

# 【役割】同時にAIへ送る件数。1件ずつより速く終わり、APIの回数制限にもかかりにくい数にする
WORKERS = 4
# 【役割】この件数ごとに保存する。途中で止まっても、費用を払った結果を失わないようにする
SAVE_EVERY = 20


def select_targets(articles: List[Dict[str, str]], reclassify: Optional[str] = None) -> List[Dict[str, str]]:
    """【役割】AIに送る記事を選ぶ。

    通常: ai_summary が空の記事だけ。要約済みや非関連の記事は送らない(同じ記事を何度も送らず、費用を抑える)。
    付け直し: 指定されたカテゴリに今入っている記事だけ。
    """
    if reclassify:
        return [a for a in articles if a.get(CATEGORY_COLUMN, "").strip() == reclassify]
    return [a for a in articles if not a.get(SUMMARY_COLUMN, "").strip()]


def process(targets: List[Dict[str, str]], ask: Callable, save: Callable, logger) -> Dict[str, int]:
    """【役割】記事を同時に数件ずつAIに送り、結果を一定の件数ごとに保存する。件数とトークン数を返す。

    ask(article) はAIの答えを返す関数、save([(article, 答え), ...]) は保存する関数。
    """
    from app.ai.summarizer import FatalApiError, SummarizeError

    stats = {"done": 0, "unrelated": 0, "failed": 0, "input_tokens": 0, "output_tokens": 0}
    pending = []
    fatal = None
    # 中止の合図。立った後は、残りの記事をAIに送らずに飛ばす
    stop = threading.Event()

    def ask_unless_stopped(article):
        """【役割】中止の合図がなければAIに送る。キーや残高の問題が起きたら、中止の合図を立てる。"""
        if stop.is_set():
            return None
        try:
            return ask(article)
        except FatalApiError:
            stop.set()
            raise

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(ask_unless_stopped, article): article for article in targets}
        try:
            for future in as_completed(futures):
                article = futures[future]
                try:
                    result = future.result()
                except FatalApiError as exc:
                    fatal = fatal or exc  # ここまでに終わった結果は、下で保存してから止める
                    continue
                except SummarizeError as exc:
                    stats["failed"] += 1
                    logger.warning("失敗(次回やり直します): %s %s", article.get("article_id", ""), exc)
                    continue
                if result is None:  # 中止の後で飛ばした記事
                    continue
                stats["done"] += 1
                stats["unrelated"] += 0 if result.related else 1
                stats["input_tokens"] += result.input_tokens
                stats["output_tokens"] += result.output_tokens
                pending.append((article, result))
                if len(pending) >= SAVE_EVERY:
                    save(pending)
                    pending = []
        except BaseException:
            # 保存の失敗や Ctrl+C。残りの記事をAIに送って費用だけかかるのを防ぐ
            stop.set()
            raise
    if pending:
        save(pending)
    if fatal:
        raise fatal
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="宇宙情報メディア 要約とカテゴリ分類")
    parser.add_argument("--dry-run", action="store_true", help="結果を表示するだけで、シートに書き込まない")
    parser.add_argument("--limit", type=int, default=None, help="AIに送る件数の上限")
    parser.add_argument("--reclassify", metavar="カテゴリ名", default=None,
                        help="指定したカテゴリの記事だけ、カテゴリを付け直す(RECLASSIFY_ENABLED=TRUE のときだけ)")
    args = parser.parse_args()

    config = load_config()
    logger = setup_logger(config.log_dir)

    # --- 実行してよいかの確認(ここで止まれば、AIにもシートにも接続しない) ---
    if args.reclassify is not None:
        if not config.reclassify_enabled:
            logger.error("--reclassify は無効です。使うときは .env に RECLASSIFY_ENABLED=TRUE と書いてください")
            return 1
        if not args.reclassify.strip():
            logger.error("--reclassify にはカテゴリ名を指定してください(例: --reclassify その他)")
            return 1
    if not os.environ.get("ANTHROPIC_API_KEY"):
        logger.error(".env に ANTHROPIC_API_KEY が設定されていません")
        return 1

    import anthropic
    import gspread

    from app.ai.summarizer import FatalApiError, ask_claude, has_text
    from app.repositories.category_store import SheetsCategoryRepository
    from app.repositories.extracted_store import read_articles, read_extracted
    from app.repositories.sheets_client import SheetsSetupError, _load_credentials
    from app.repositories.summary_store import SummaryUpdate, remove_from_extracted, write_summaries

    # --- シートを読む: カテゴリ一覧、マスター、抽出記事 ---
    reclassify = args.reclassify.strip() if args.reclassify else None
    logger.info("Summarize started (model=%s)", config.ai_model)
    try:
        client = gspread.authorize(_load_credentials(config.oauth_client_file, config.token_file))
        categories = SheetsCategoryRepository(
            client.open_by_key(config.source_sheet_id).worksheet(config.category_worksheet)
        ).list_active_categories()
        if not categories:
            raise SheetsSetupError("記事カテゴリシートに有効なカテゴリ(flag=TRUE)がありません")
        book = client.open_by_key(config.article_sheet_id)
        master = book.worksheet(config.article_worksheet) if config.article_worksheet else book.sheet1
        extracted = book.worksheet(config.extract_worksheet)
        # URL → 一致したキーワード。AIが「どの言葉で選ばれた記事か」を知るために渡す
        matched = {a["url"].strip(): a["matched_keywords"] for a in read_extracted(extracted)}
        # 対象は抽出記事に載っている記事。要約済みかどうかは、保存場所であるマスターの値で判断する
        articles = [dict(a, matched_keywords=matched[a["url"].strip()])
                    for a in read_articles(master) if a["url"].strip() in matched]
    except Exception as exc:
        logger.error("準備に失敗しました: %s: %s", type(exc).__name__, exc)
        return 1

    # --- 対象を決める ---
    candidates = select_targets(articles, reclassify)
    targets = [a for a in candidates if has_text(a)]
    for article in candidates:
        if not has_text(article):
            logger.info("文章がないため見送り: %s %s", article["article_id"], article["title"][:40])
    if args.limit is not None:
        targets = targets[: max(args.limit, 0)]
    logger.info("Categories: %d / Extracted: %d / Targets: %d", len(categories), len(articles), len(targets))

    # --- AIに送り、結果を保存する ---
    ai = anthropic.Anthropic()

    def ask(article):
        return ask_claude(ai, config.ai_model, article, categories, with_summary=reclassify is None)

    def save(results):
        for article, result in results:
            before = "{} → ".format(reclassify) if reclassify else ""
            logger.info("%s %s [%s%s] %s", article["article_id"], article["title"][:30],
                        before, result.category, result.summary)
        if args.dry_run:
            return
        updates = [SummaryUpdate(a["url"].strip(), r.category, r.summary, reclassify or "") for a, r in results]
        now = format_datetime(now_jst())
        # 保存場所であるマスターを先に書く(抽出記事の書き込みに失敗しても、結果は残る)
        saved = write_summaries(master, updates, now)
        write_summaries(extracted, updates, now)
        removed = remove_from_extracted(extracted, [a["url"].strip() for a, r in results if not r.related])
        if removed:
            logger.info("非関連のため抽出記事から外しました: %d", removed)
        logger.info("Saved: %d", saved)

    try:
        stats = process(targets, ask, save, logger)
    except FatalApiError as exc:
        logger.error("AIを呼び出せないため中止しました(ここまでの結果は保存済み): %s", exc)
        return 1
    except Exception as exc:
        logger.error("保存に失敗しました: %s: %s", type(exc).__name__, exc)
        return 1
    if args.dry_run:
        logger.info("dry-run: シートには書き込みません")
    logger.info("Done: %d (うち非関連 %d) / Failed: %d / Tokens: 入力 %d, 出力 %d",
                stats["done"], stats["unrelated"], stats["failed"], stats["input_tokens"], stats["output_tokens"])
    logger.info("Summarize finished")
    return 0


if __name__ == "__main__":
    sys.exit(main())

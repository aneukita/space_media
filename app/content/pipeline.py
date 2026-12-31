"""本文取得の流れ。Sheetsに依存しない(記事は dict、HTTPは get(url) を持つ物を受け取る)。"""
import logging
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from app.content.fetcher import (
    MARK_PDF, TYPE_FAILED, TYPE_PDF, build_content, is_pdf_url, is_youtube, pdf_content, pdf_text,
    youtube_content,
)
from app.http_client import FetchError

MAX_CONTENT_CHARS = 20000  # Google Sheetsの1セルの上限(5万文字)より十分小さく


@dataclass
class ContentUpdate:
    row: int          # 記事データベースの行番号(1始まり。1行目は見出し)
    url: str
    content: str
    content_type: str
    previous: str = ""  # 書き換える前の content(空でない行を書き換えるときだけ使う)


@dataclass
class FetchStats:
    targets: int = 0
    skipped_by_limit: int = 0
    by_type: Dict[str, int] = field(default_factory=dict)

    def count(self, content_type: str) -> None:
        self.by_type[content_type] = self.by_type.get(content_type, 0) + 1


def is_url_only_pdf(content: str) -> bool:
    """以前の形式「(PDF) URL」だけで文章がない content。"""
    text = (content or "").strip()
    return text.startswith(MARK_PDF + " http") and "\n" not in text and " " not in text[len(MARK_PDF) + 1:]


def needs_content(article: Dict[str, str]) -> bool:
    if not (article.get("url") or "").strip():
        return False
    content = article.get("content") or ""
    return not content.strip() or is_url_only_pdf(content)


def fetch_pdf(url: str, title: str, get: Callable) -> ContentUpdate:
    """記事のURLそのものがPDFのとき。文字を抜き出せなければ、タイトルを文章の代わりにする。"""
    response = get(url)
    text = ""
    if response.status == 200 and (response.content[:5] == b"%PDF-" or "pdf" in response.content_type):
        text = pdf_text(response.content, MAX_CONTENT_CHARS)
    return ContentUpdate(0, url, pdf_content(text or title, [url], MAX_CONTENT_CHARS), TYPE_PDF)


def fetch_one(url: str, get: Callable, title: str = "") -> Optional[ContentUpdate]:
    """1件分の (content, content_type) を決める。取れなければ content=None 相当として TYPE_FAILED を返す。"""
    if is_youtube(url):
        return ContentUpdate(0, url, youtube_content(url), "YouTube")
    if is_pdf_url(url):
        return fetch_pdf(url, title, get)
    response = get(url)
    if response.status != 200 or "html" not in response.content_type:
        return ContentUpdate(0, url, "", TYPE_FAILED)
    content, content_type = build_content(response.text, response.url, MAX_CONTENT_CHARS)
    if content is None:
        return ContentUpdate(0, url, "", TYPE_FAILED)
    return ContentUpdate(0, url, content, content_type)


def collect_contents(
    articles: Sequence[Tuple[int, Dict[str, str]]],
    get: Callable,
    logger: logging.Logger,
    limit: Optional[int] = None,
) -> Tuple[List[ContentUpdate], FetchStats]:
    """content が空の記事について本文を取得する。articles は (シートの行番号, 記事) の並び。"""
    stats = FetchStats()
    updates: List[ContentUpdate] = []
    for row, article in articles:
        if not needs_content(article):
            continue
        if limit is not None and stats.targets >= limit:
            stats.skipped_by_limit += 1
            continue
        stats.targets += 1
        url = article["url"].strip()
        try:
            result = fetch_one(url, get, (article.get("title") or "").strip())
        except FetchError as exc:
            result = ContentUpdate(0, url, "", TYPE_FAILED)
            logger.warning("取得失敗: %s %s (%s)", article.get("article_id", ""), url, exc)
        stats.count(result.content_type)
        logger.info("本文: %s %s → %s %d文字", article.get("article_id", ""),
                    (article.get("title") or "")[:40], result.content_type, len(result.content))
        if result.content:
            result.row = row
            result.previous = article.get("content") or ""
            updates.append(result)
    return updates, stats

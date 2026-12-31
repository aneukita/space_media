"""キーワードによる記事の絞り込み。Sheetsには依存しない。

- 検索対象は記事の文章が入る列(title / introduciton / content)。
  category(例:「宇宙メディア」)や url、日付などの管理用の列は対象外。
  含めると、情報源のカテゴリ名だけで全記事が一致してしまうため。
- 有効なキーワードのどれか1つでも含めば一致(OR検索)。
- 大文字・小文字、全角・半角の違いは同じ文字として扱う(NFKC正規化 + casefold)。
- 有効なキーワードが1つもないときは、すべての記事を対象にする。
"""
import unicodedata
from typing import Dict, List, Optional, Sequence, Tuple

from app.repositories.base import INTRO_COLUMN

SEARCH_FIELDS = ("title", INTRO_COLUMN, "content")


def normalize_text(value: Optional[str]) -> str:
    return unicodedata.normalize("NFKC", value or "").casefold()


def match_keywords(article: Dict[str, str], keywords: Sequence[str]) -> List[str]:
    """記事に含まれるキーワードを、設定の順に返す。"""
    text = "\n".join(normalize_text(article.get(field)) for field in SEARCH_FIELDS)
    matched = []
    for keyword in keywords:
        needle = normalize_text(keyword).strip()
        if needle and needle in text:
            matched.append(keyword)
    return matched


def filter_articles(
    articles: Sequence[Dict[str, str]], keywords: Sequence[str]
) -> List[Tuple[Dict[str, str], List[str]]]:
    """一致した記事と、一致したキーワードの組を返す。同じURLの記事は最初の1件だけ残す。"""
    keywords = [k.strip() for k in keywords if k and k.strip()]
    results = []
    seen = set()
    for article in articles:
        key = (article.get("url") or "").strip() or (article.get("article_id") or "").strip()
        if key and key in seen:
            continue
        matched = match_keywords(article, keywords) if keywords else []
        if keywords and not matched:
            continue
        if key:
            seen.add(key)
        results.append((article, matched))
    return results

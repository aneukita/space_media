"""データ保存の抽象。Collector / Normalizer はこのインターフェースだけに依存する。

将来 MySQL / PostgreSQL へ移行するときは、この2クラスを実装した
Repository を追加して main.py の組み立て部分を差し替える。
"""
from abc import ABC, abstractmethod
from typing import Dict, List, Set

from app.models import Article, Source, SourceResult, format_datetime, now_jst

SOURCE_COLUMNS = [
    "id", "source_name", "category", "url", "flag",
    "feed_url", "fetch_method", "error_flag", "notes",
]
# 記事の短い紹介文(本文の冒頭など、機械的に作る)の列名。AIの要約と区別するため summary から改名した
INTRO_COLUMN = "introduciton"
# 【役割】AI(app.summarize)が作る列の名前。収集の時点では空
CATEGORY_COLUMN = "article_category"
SUMMARY_COLUMN = "ai_summary"
AI_COLUMNS = [CATEGORY_COLUMN, SUMMARY_COLUMN]
# 【役割】AIが「宇宙と関係ない」と判別した記事の印。ai_summary に「非関連：理由」の形で書く
UNRELATED_MARK = "非関連"


def is_unrelated(article: Dict[str, str]) -> bool:
    """【役割】マスターで非関連とされた記事かを確かめる。抽出記事に戻さないために使う。"""
    return (article.get(SUMMARY_COLUMN) or "").strip().startswith(UNRELATED_MARK)


ARTICLE_COLUMNS = [
    "article_id", "source_id", "source_name", "category", "title", "url", "published_at",
    "collected_at", INTRO_COLUMN, "content", "content_type", CATEGORY_COLUMN, SUMMARY_COLUMN,
    "status", "created_at", "updated_at",
]
# 列名と Article の属性名が違うもの(列名 → 属性名)。content_type は保存時に content から決める
ARTICLE_FIELDS = {INTRO_COLUMN: "summary"}
# 以前の列の並び(以前このシステムが出力したシートの見出しを見分けるために使う)
_NO_AI = [c for c in ARTICLE_COLUMNS if c not in AI_COLUMNS]
_NO_TYPE = [c for c in _NO_AI if c != "content_type"]
LEGACY_ARTICLE_LAYOUTS = [
    ["summary" if c == INTRO_COLUMN else c for c in _NO_TYPE],  # summary の名前、content_type なし
    _NO_TYPE,                                                    # content_type なし
    _NO_AI,                                                      # AIの列(カテゴリ・要約)なし
]


class SourceRepository(ABC):
    @abstractmethod
    def list_sources(self) -> List[Source]:
        """情報源マスターの全行を返す。"""

    @abstractmethod
    def save_result(self, source: Source, result: SourceResult) -> None:
        """feed_url / fetch_method / error_flag / notes だけを書き戻す。人が入力する列は変更しない。"""


class ArticleRepository(ABC):
    @abstractmethod
    def existing_urls(self) -> Set[str]:
        """保存済み記事のURL(正規化済み)の集合。"""

    @abstractmethod
    def add_articles(self, articles: List[Article]) -> None:
        """記事を追記する。article_id / created_at / updated_at はここで設定する。"""


def assign_ids(articles: List[Article], last_sequences: Dict[str, int]) -> None:
    """article_id を {source_name}_{6桁連番} で採番する。last_sequences は情報源ごとの最終番号。"""
    now = format_datetime(now_jst())
    for article in articles:
        sequence = last_sequences.get(article.source_name, 0) + 1
        last_sequences[article.source_name] = sequence
        article.article_id = "{}_{:06d}".format(article.source_name, sequence)
        article.created_at = article.created_at or now
        article.updated_at = now

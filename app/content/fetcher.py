"""記事ページから本文を取り出し、content に入れる文字列と種類(content_type)を決める。

AIは使わない。HTTPやSheetsにも依存しない(HTMLを受け取って文字列を返すだけ)。

content の先頭の印で種類を表す。content_type はこの印から決める。
    (PDF) ページの本文…      … 添付PDFがある記事。PDFは読み込まず、ページの本文の後ろにPDFのURLを書く
    (PDF) PDFの文字…         … 記事のURLそのものがPDFの記事。Pythonで文字だけ抜き出し(AIは使わない)、後ろにURLを書く。
                               文字が取れない(画像だけのPDFなど)ときは、タイトルの後ろにURLを書く
    (YouTube) https://...    … 動画。ページは開かず、URLだけを書く
    (有料記事) 本文…         … 有料・会員限定の記事。無料で読める部分の本文
印と本文は同じ行に続けて書く(セルを折り返さずに表示しても、印の後ろに本文の冒頭が見えるように)。
"""
import io
import re
from typing import List, Optional, Tuple
from urllib.parse import urljoin, urlsplit

import trafilatura
from lxml import etree
from lxml import html as lxml_html

TYPE_BODY = "本文"
TYPE_PDF = "PDF"
TYPE_YOUTUBE = "YouTube"
TYPE_PAYWALL = "有料記事"
TYPE_FAILED = "取得失敗"
TYPE_EMPTY = ""  # 本文がまだ無い(取得前)

MARK_PDF = "(PDF)"
MARK_YOUTUBE = "(YouTube)"
MARK_PAYWALL = "(有料記事)"

YOUTUBE_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be")

# 有料・会員限定を示す表示。メニューの「有料会員登録」などに反応しないよう、記事に付く言い回しに絞る
PAYWALL_PATTERNS = [
    r"この記事は有料記事です",
    r"会員限定(?:記事|有料記事)",
    r"残り\s*[0-9０-９,，]+\s*文字\s*[（(]全文",
    r"続きを読むには.{0,20}(?:ログイン|会員|登録|購読)",
    r"この記事の続きは.{0,20}(?:会員|有料)",
]

MIN_BODY_CHARS = 30  # これより短い抽出結果は本文が取れなかったとみなす

def is_youtube(url: str) -> bool:
    return urlsplit(url).netloc.lower() in YOUTUBE_HOSTS


def is_pdf_url(url: str) -> bool:
    return urlsplit(url).path.lower().endswith(".pdf")


def content_type_of(content: str) -> str:
    """content の先頭の印から種類を返す。"""
    text = (content or "").lstrip()
    if not text:
        return TYPE_EMPTY
    if text.startswith(MARK_YOUTUBE):
        return TYPE_YOUTUBE
    if text.startswith(MARK_PDF):
        return TYPE_PDF
    if text.startswith(MARK_PAYWALL):
        return TYPE_PAYWALL
    return TYPE_BODY


def youtube_content(url: str) -> str:
    return "{} {}".format(MARK_YOUTUBE, url)


def pdf_content(body: str, pdf_urls: List[str], max_chars: int) -> str:
    """(PDF) 本文 … のあとにPDFのURLを並べる。長すぎる本文は、URLが消えないよう本文の側を切る。"""
    tail = "\n".join(pdf_urls)
    room = max(0, max_chars - len(MARK_PDF) - len(tail) - 2)
    body = (body or "").strip()[:room]
    return "{} {}\n{}".format(MARK_PDF, body, tail) if body else "{} {}".format(MARK_PDF, tail)


def pdf_text(data: bytes, max_chars: int) -> str:
    """PDFのバイト列から文字だけを取り出す(先頭のページから max_chars 文字まで)。取れなければ空文字。"""
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        parts, total = [], 0
        for page in reader.pages:
            text = page.extract_text() or ""
            parts.append(text)
            total += len(text)
            if total >= max_chars:
                break
    except Exception:  # 壊れたPDF・暗号化されたPDFなど。本文なしとして扱う
        return ""
    text = "\n".join(parts)
    text = re.sub(r"[ \t\u3000]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()[:max_chars]


def paywall_content(body: str, max_chars: int) -> str:
    return "{} {}".format(MARK_PAYWALL, (body or "").strip())[:max_chars]


# メニュー・ヘッダー・フッターなど、記事以外の部分(サイト共通のPDFへのリンクが多い)
_NON_ARTICLE_TAGS = ("header", "footer", "nav", "aside", "script", "style", "noscript", "form")
_NON_ARTICLE_WORDS = re.compile(
    r"(?:^|[-_ ])(?:header|footer|nav|navi|navigation|gnav|globalnav|menu|sidebar|side|breadcrumb|pankuzu|"
    r"topicpath|banner|ranking|related|recommend|sns|share)(?:$|[-_ ])",
    re.IGNORECASE,
)


def find_pdf_links(html: str, page_url: str) -> List[str]:
    """記事部分にあるPDFへのリンクを、出てきた順・重複なしで返す。メニュー等の中のリンクは除く。"""
    try:
        tree = lxml_html.fromstring(html or "<html></html>")
    except (ValueError, etree.ParserError):
        return []
    for element in list(tree.iter()):
        if not isinstance(element.tag, str) or element.getparent() is None:
            continue
        marker = " ".join([element.get("id") or "", element.get("class") or "", element.get("role") or ""])
        if element.tag.lower() in _NON_ARTICLE_TAGS or _NON_ARTICLE_WORDS.search(marker):
            element.getparent().remove(element)
    links: List[str] = []
    for anchor in tree.iter("a"):
        href = (anchor.get("href") or "").strip()
        if not href:
            continue
        absolute = urljoin(page_url, href)
        if is_pdf_url(absolute) and absolute not in links:
            links.append(absolute)
    return links


def strip_links(markdown: str) -> str:
    """[文字](URL) を 文字 に戻し、画像の記法を消す。"""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", markdown or "")
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)  # 残ったHTMLタグ(<sup> など)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)  # 見出しの記号
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def is_paywalled(html: str) -> bool:
    # HTMLコメント(<!-- 有料記事判別 --> など、無料記事にも入っている)は見ない
    text = re.sub(r"<!--.*?-->", "", html or "", flags=re.S)
    return any(re.search(pattern, text) for pattern in PAYWALL_PATTERNS)


def build_content(html: str, page_url: str, max_chars: int = 20000) -> Tuple[Optional[str], str]:
    """記事ページのHTMLから (content, content_type) を返す。本文が取れなければ (None, 取得失敗)。"""
    markdown = trafilatura.extract(
        html, url=page_url, output_format="markdown", include_links=True,
        include_comments=False, include_tables=True, favor_precision=True,
    ) or ""
    pdfs = find_pdf_links(html, page_url)
    body = strip_links(markdown)
    if len(body) < MIN_BODY_CHARS and not pdfs:
        return None, TYPE_FAILED
    if pdfs:
        return pdf_content(body, pdfs, max_chars), TYPE_PDF
    if is_paywalled(html):
        return paywall_content(body, max_chars), TYPE_PAYWALL
    return body[:max_chars], TYPE_BODY

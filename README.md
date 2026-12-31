test

# 宇宙情報メディア 情報収集システム (Step1)

Googleスプレッドシートの情報源マスターを読み、各情報源の取得方法(RSS / API / WEB)を機械的に判定して記事を集め、記事データベース(Googleスプレッドシート)へ保存します。LLMは使いません。

## セットアップ

Python 3.10 以上が必要です。

```bash
py -3.10 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

`.env.example` を `.env` にコピーし、スプレッドシートIDを設定します。

## Google接続の準備(初回のみ)

1. [Google Cloud Console](https://console.cloud.google.com/) に、シートを共有済みのGoogleアカウントでログインし、プロジェクトを作成する。
2. 「APIとサービス」→「ライブラリ」で **Google Sheets API** を有効にする。
3. 「APIとサービス」→「OAuth同意画面」を設定する。ユーザーの種類は「外部」、テストユーザーに自分のGmailアドレスを追加する。
4. 「認証情報」→「認証情報を作成」→「OAuthクライアントID」→ 種類は **デスクトップアプリ**。
5. JSONをダウンロードし、`credentials/oauth_client.json` という名前で保存する。
6. 初回実行時にブラウザが開くので、自分でログインして許可する。`credentials/token.json` が作られ、以降は自動で接続される。

`credentials/` と `.env` はgit管理外です。同意画面が「テスト」状態のままだとトークンは7日で失効するため、失効したら `credentials/token.json` を削除して再実行してください。

## 実行

```bash
.venv\Scripts\python.exe -m app.main --dry-run
```

`--dry-run` は情報源マスターを読むだけで、どちらのシートにも書き込みません。判定結果と取得件数をログで確認できます。

```bash
.venv\Scripts\python.exe -m app.main
```

ログは画面と `logs/collector_YYYYMMDD.log` に出ます。

## 情報源マスターの列

| 列 | 項目 | 入力 | 内容 |
|---|---|---|---|
| A | id | 人 | 情報源ID |
| B | source_name | 人 | 情報源名 |
| C | category | 人 | カテゴリ |
| D | url | 人 | 情報源そのもののURL(例: `https://www.jaxa.jp/`) |
| E | flag | 人 | `TRUE` の行だけを処理する |
| F | feed_url | システム | フィード / APIのURL |
| G | fetch_method | システム | `RSS` / `API` / `WEB` |
| H | error_flag | システム | `FALSE` = 成功、`TRUE` = 失敗 |
| I | notes | システム | 補足、エラー内容、最終取得の件数 |

- 情報源の追加は、A〜E列を1行入力するだけです。
- システムはF〜I列にしか書き込みません。
- `fetch_method` が空の行は、実行のたびに判定します。判定をやり直したいときは `fetch_method` を空にします。

## 判定ルール

1. **RSS**: url自体がフィード、HTMLの `<link rel="alternate">`、フィードらしいリンク、定番パス(`/feed`、`/rss.xml` など)を順に確認する。取得してパースでき、エントリが1件以上あれば採用。
   そこで見つからなければ、urlのページからリンクされた同一サイトのページを1階層だけ(最大 `RSS_CRAWL_MAX_PAGES` ページ)調べ、そこにあるフィードへのリンクを同じ方法で検証する。見つかったフィードが1つだけなら採用し、異なるフィードが複数あれば、どれを使うか決められないので判定不能とする。
2. **API**: WordPress REST API(`rel="https://api.w.org/"` の宣言)とJSON Feedだけを対象に、実際に取得して確認する。
3. **WEB**: urlのページから「日付とリンクが1対1で対応する項目」を3件以上抽出できれば採用。
4. どれも確認できない、または有無を確かめられない(タイムアウトなど)場合は、`error_flag = TRUE` として `notes` に理由を書く。推測はしない。

リンク先ページの探索は判定時(`fetch_method` が空のとき)だけ行います。リンクの多いサイトでは1〜2分かかります。

## 本文の取得

RSSに本文が入っていない記事(JAXA・東京ガスなど)やWEB取得の記事は、content が空のまま保存されます。本文取得は、記事データベースのうち **content が空の記事だけ** について記事ページを開き、本文を取り出して content に書き込みます。AIは使いません(費用はかかりません)。収集の後、キーワード抽出の前に実行します。

```bash
.venv\Scripts\python.exe -m app.fetch_content --dry-run --limit 5
.venv\Scripts\python.exe -m app.fetch_content
```

| 記事の種類 | content に入る内容 | content_type |
|---|---|---|
| 通常の記事 | 記事ページから取り出した本文(メニューや広告は除く。`trafilatura` を使用) | `本文` |
| 添付PDFがある記事 | `(PDF) ページの本文…` の後ろにPDFのURL。添付PDFは読み込まない | `PDF` |
| 記事のURLそのものがPDF | `(PDF) PDFの文字…` の後ろにURL。文字はPythonで抜き出す(`pypdf`、AIは使わない)。文字が取れなければタイトルを入れる | `PDF` |
| YouTube | `(YouTube) 動画のURL`(ページは開かない) | `YouTube` |
| 有料・会員限定の記事 | `(有料記事) 本文…`(無料で読める部分) | `有料記事` |
| 取得に失敗した記事 | 空のまま。次回の実行で取り直す | (空) |

- 以前の形式で `(PDF) URL` だけになっている記事も、対象にして文章を入れ直す。
- 書き込むのは、対象行の `content` と `updated_at` のセルだけ。ほかの列・行(利用者が足した関数の列を含む)には触れない。
- 書き込む直前に読み直し、URLが一致し content がまだ空の行だけを更新する。
- 取得の間隔と robots.txt の扱いは、収集と同じ。
- `content_type` は記事データベース(マスター)の content の隣の列(K列)。content の先頭の印から決め、全行分を書き込む。収集で追加した記事にも入る。抽出記事にも同じ位置で引き継がれる。

## キーワード抽出

記事データベースから、キーワードに一致した記事だけを「抽出記事」シートに書き出します。記事の取得は行わないので、キーワードを変えたら抽出だけを何度でも再実行できます。

```bash
.venv\Scripts\python.exe -m app.extract --dry-run
.venv\Scripts\python.exe -m app.extract
```

- **キーワード設定**: 情報源マスターと同じスプレッドシートの `keywords` シート(列: `id` / `keyword` / `flag` / `notes`)。`flag` が `TRUE` の行だけを使う。行の追加・変更・削除は自由。
- **検索対象**: 記事の文章が入る `title` / `introduciton` / `content`。キーワードのどれか1つでも含めば抽出する(OR検索)。`category` や `url`、日付などの管理用の列は対象外(カテゴリ名「宇宙メディア」だけで全記事が一致してしまうため)。
- 大文字・小文字、全角・半角の違いは同じ文字として扱う。
- 有効なキーワードが1つもないときは、すべての記事を抽出する。
- 同じURLの記事は1件にまとめる。
- **抽出記事**: 記事データベースと同じスプレッドシートの `抽出記事` シート。なければ作成する。列は記事データベースの16列(content_type、カテゴリ、要約を含む)に `matched_keywords`(一致したキーワード)と `extracted_at`(抽出日時)を加えたもの。
- 抽出記事シートは実行のたびに中身を作り直すため、手で書き込んだ内容は消える。1行目が想定と違うシートには書き込まずに止まる。
- 記事データベースとキーワード設定は読むだけで、変更しない。
- シート名は `.env` の `KEYWORD_WORKSHEET` / `EXTRACT_WORKSHEET` で変えられる(省略時は `keywords` / `抽出記事`)。

## 判別・分類・要約(AI)

「抽出記事」のうち、まだ処理していない記事をClaudeに渡し、1回の呼び出しで3つの仕事をさせます。**AIを使うのはこの処理だけ**で、費用がかかります。

```text
キーワード抽出 → AI(1回の呼び出しで3つの役割)
                   役割1 宇宙と関係があるか
                      ├ 関連   → 役割2 カテゴリ + 役割3 要約 を保存
                      └ 非関連 → マスターの ai_summary に「非関連：理由」
                                 「抽出記事」からその行を外す
```

- **判別の基準**: 宇宙について説明・紹介する文章が1か所でもあれば関連(宇宙を扱う映画などの内容紹介も含む)。人名・施設名・作品名などの名前だけ、別の意味や例えだけなら非関連。基準の文章は `app/ai/summarizer.py` の `SUMMARY_PROMPT` にある。
- 非関連の記事もマスターには残る。次のキーワード抽出でも「抽出記事」に戻らない。戻したいときは、マスターの `ai_summary` を自分で書いた要約に直すか、空にして(AIがもう一度判別する)、キーワード抽出を実行する。

**準備(初回のみ)**: [Claude Console](https://platform.claude.com/) でAPIキーを発行し、`.env` に `ANTHROPIC_API_KEY=発行したキー` を書く(`.env` はgit管理外)。

```bash
.venv\Scripts\python.exe -m app.summarize --dry-run --limit 5
.venv\Scripts\python.exe -m app.summarize
```

- **AIに渡すもの**: `source_name`、`title`、`content`(先頭4000字)、一致したキーワード、カテゴリ一覧。4000字より後ろにキーワードがあるときは、その前後も渡す。YouTubeは本文がないので `introduciton` を渡す。どちらも空の記事は、作り話を防ぐためAIに送らず見送る(要約もカテゴリも空のまま)。
- **カテゴリ**: 情報源マスターと同じスプレッドシートの「記事カテゴリ」シート(`id` / `category` / `flag` / `description`)を毎回読む。行を足せばカテゴリを増やせる。`description` はAIへの説明になる。
- **保存先**: 記事データベース(マスター)の `article_category` と `ai_summary`。「抽出記事」にも同じ値を書く。手で直すときはマスターを直す(抽出記事は作り直されるため)。
- 要約がある記事はAIに送らない。人が入れた値は上書きしない。作り直したいときは、マスターの `ai_summary` と `article_category` を空にして再実行する。
- `--dry-run` はシートに書き込まないが、AIの費用はかかる。
- モデルは `.env` の `AI_MODEL` で変えられる。

### カテゴリの付け直し(普段は無効)

カテゴリを増やした後、「その他」に入っている記事だけを分類し直す機能です。要約は変えません。

1. `.env` に `RECLASSIFY_ENABLED=TRUE` と書く。
2. `python -m app.summarize --reclassify その他 --dry-run` で変更内容を確認する。
3. `--dry-run` を外して実行し、終わったら `FALSE` に戻す。

手で「その他」に直した記事も対象になるので、必ず手順2で確認する。

## 処理の流れ

```text
情報収集 (app.main) → 本文取得 (app.fetch_content) → キーワード抽出 (app.extract) → 判別・分類・要約 (app.summarize)
   記事データベース       記事データベースの空の content   抽出記事(関連性の判断)        マスターと抽出記事の2列
```

AIを使うのは最後の判別・分類・要約だけです。

## テスト

```bash
.venv\Scripts\python.exe -m pytest -q
```

ネットワークとGoogle Sheetsには接続しません。

## 構成

```text
app/
├── main.py            実行入口と全体の流れ
├── fetch_content.py   本文取得の実行入口
├── content/           記事ページからの本文の取り出し(Sheetsに依存しない)
├── extract.py         キーワード抽出の実行入口
├── filter/            キーワード照合(Sheetsに依存しない)
├── summarize.py       判別・分類・要約の実行入口
├── ai/                Claudeへの指示文と呼び出し(Sheetsに依存しない)
├── config.py          .env の読み込み
├── models.py          Source / Article などのデータ構造
├── http_client.py     HTTP取得(リトライ、間隔、robots.txt)
├── detector/          RSS → API → WEB の判定
├── collectors/        取得方法ごとの記事取得
├── normalizer/        記事とURLの正規化
├── repositories/      保存先。base.py が抽象、Sheets版とメモリ版が実装
└── logger/
```

将来RDBへ移行するときは、`repositories/base.py` の2つのクラスを実装したRepositoryを追加し、`main.py` の組み立て部分を差し替えます。

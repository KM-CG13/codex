# ゴールデンデータセット運用

ゴールデンデータセットは、同じ保存HTML・設定に対して、抽出結果から生成される
`findings.json`と`site-summary.json`が意図せず変化していないことを検証します。
外部サイトへ再アクセスしないため、CIで実行してもクロール負荷やIP BANは発生しません。

## ケースの構造

```text
golden/cases/example/
  case.json
  intake.json
  input/
    site-context.json
    snapshots.jsonl
    snapshots/<sha256>.html.gz
  expected/
    findings.json
    site-summary.json
```

チェック時は保存HTMLを現在の抽出器で再抽出し、現在のルールで診断します。したがって、
HTML抽出ライブラリ、正規化処理、ルール、集計処理のいずれかが変化した場合に差分が出ます。
取得日時、実行時間、HTML帳票、PDFは決定論的な比較対象に含めません。

`intake.json`は秘密情報・個人情報signalの受け入れ検査結果です。検出値や値由来hashは
含みません。詳細は[受け入れ検査](intake-safety.md)を参照してください。

## ケース作成

まず通常の`scan`または`analyze-html`で解析ディレクトリを作り、人が内容を確認します。
確認した解析をケースとして保存します。

```powershell
.\.venv\Scripts\llmo-audit golden-create .\output\example `
  .\golden\cases\example `
  --case-id example `
  --title "Example site" `
  --source-kind private `
  --site-type corporate `
  --rendering ssr `
  --regression-targets metadata,canonical,structured_data `
  --notes "2026-07の基準確認用"
```

`permitted`を指定する場合は、`--permission-reference`で確認可能な承認IDが必須です。
`synthetic`または`permitted`の入力から受け入れ検査blockerが見つかると作成は停止します。

`--source-kind`は次のいずれかです。

- `synthetic`: 自作フィクスチャで、リポジトリへ配布可能
- `permitted`: 保存・再配布の許可を確認済み
- `private`: 社内・顧客限定。公開リポジトリへ追加しない

公開ページであっても、HTML本文の再配布が自動的に許可されるとは限りません。実サイトの
ケースは利用規約、著作権、個人情報、契約上の保存範囲を確認し、迷う場合は`private`として
アクセス制限された別ストレージで管理します。

ケースにはカバレッジ管理用として次の情報も保存されます。

- サイト種別: `corporate`、`ecommerce`、`media`、`faq`、`local_business`、`saas`
- レンダリング: `static`、`ssr`、`csr`、`hybrid`
- 取得ページ規模
- 言語
- 構造化データ状態
- そのケースで保護する回帰項目

取得ページ規模、言語、構造化データ状態は、指定を省略すると解析データから推定されます。
業種やレンダリング方式はHTMLだけでは確定できないため、ケース作成者が指定します。

## 回帰チェック

コーパス全体を検証します。

```powershell
.\.venv\Scripts\llmo-audit golden-check .\golden
```

差分をファイルへ保存する場合:

```powershell
.\.venv\Scripts\llmo-audit golden-check .\golden `
  --diff-output .\artifacts\golden.diff
```

1ケースでも不一致、期待ファイルの改変、欠損があると終了コード`1`になります。CIでは
通常のテストとは別にこのコマンドを実行します。

## 意図した変更の承認

差分をレビューし、仕様変更として妥当な場合だけ、対象ケースを1件ずつ承認します。

```powershell
.\.venv\Scripts\llmo-audit golden-approve .\golden\cases\example
```

この操作は期待JSON、期待値hash、承認時のengine/rulesetバージョンを更新します。
コーパス全体を暗黙に一括更新するコマンドは用意していません。承認後に再度
`golden-check`を実行し、コードレビューではルール変更と期待差分を一緒に確認します。

## 10〜20サイトへ拡張する際の選定軸

単純に有名サイトを集めるのではなく、少なくとも次の軸が重なるように選定します。

- 静的HTML、SSR、CSR主体
- コーポレート、EC、メディア、FAQ、ローカルビジネス
- 小規模、中規模、多数ページ
- 日本語、英語、多言語
- JSON-LD、microdata、構造化データなし、壊れた構造化データ
- canonical、noindex、redirect、ページネーション、重複タイトル

各ケースには「何の退行を検出するためのケースか」を`--notes`に残します。サイト数だけを
増やさず、診断項目と実装パターンのカバレッジを表で管理するのが有効です。

リポジトリには12ケースを目安にした
[`golden/corpus-policy.json`](../golden/corpus-policy.json)があります。現在の充足状況は
MarkdownとJSONで出力できます。

```powershell
.\.venv\Scripts\llmo-audit golden-report .\golden `
  --policy .\golden\corpus-policy.json `
  --output .\artifacts\golden-coverage.md `
  --json-output .\artifacts\golden-coverage.json
```

`--fail-on-gap`を付けると、ケース数または分類別最低件数に不足がある場合に終了コード`1`
になります。収集中は計画表として使い、目標を満たした後にCIの品質ゲートへ切り替えます。

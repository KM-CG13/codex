# LLMO Audit

LLMO Auditは、Webページがクロール可能か、内容を抽出可能か、適切に構造化されているか、
検索システムやAIシステムが理解しやすいかを評価する、決定論的なWebサイト診断コアです。

解析処理を意図的に次の工程へ分離しています。

1. ページsnapshotの取得と保存
2. snapshotからの正規化された事実の抽出
3. バージョン管理されたルールによる評価
4. サイト単位の指標集計
5. 同じ事実に基づく、対象読者別レポートの生成

AIによるセマンティック補助と外部AI検索での可視性観測は、独立した任意レイヤーです。
再現可能な静的技術診断では、これらを必須としません。

## 現在のv0.4対応範囲

- robots.txtとsitemap探索を含む同一サイト内クロール
- content-addressed方式で圧縮保存するHTML snapshot
- HTML、メタデータ、リンク、canonical、robots directive、構造化データの抽出
- 根拠を保持する、ページ単位・サイト単位のバージョン付きルール
- 不透明な総合点を使わないカテゴリ別スコアと重大ブロッカー
- 決定論的なJSON出力
- 同じFindingから生成する技術者向け／営業・意思決定者向けHTMLレポート
- ネットワークを使用しないローカルHTML解析
- 任意のJavaScriptレンダリング診断
- provider非依存のAIセマンティック補助

## インストール

Python 3.12以降が必要です。

```powershell
py -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
```

ブラウザレンダリングとセマンティック補助は任意機能です。決定論的な静的解析コアでは
必要ありません。

## 基本的な使い方

### 保存済みHTMLを1ページ解析する

```powershell
.\.venv\Scripts\llmo-audit analyze-html .\page.html `
  --url https://example.com/page `
  --output .\output
```

レポートは既定で日本語です。英語で生成する場合は`--locale en`を指定します。

```powershell
.\.venv\Scripts\llmo-audit analyze-html .\page.html `
  --url https://example.com/page `
  --output .\output `
  --locale en
```

### 公開サイトをクロールして解析する

```powershell
.\.venv\Scripts\llmo-audit scan https://example.com `
  --max-pages 100 `
  --concurrency 1 `
  --output .\output
```

`--concurrency`の既定値は`1`です。値を増やした場合も、完了したresponseは安定したURL順で
処理します。`--crawl-delay`によるホスト単位のrequest開始間隔も維持されます。

前回の解析結果を指定すると、条件付きrequestを利用できます。変更されていないページは
保存済みの抽出結果を再利用し、サイト横断ルールのみ再計算します。

```powershell
.\.venv\Scripts\llmo-audit scan https://example.com `
  --previous .\output\previous `
  --output .\output\current
```

### 基本出力

```text
output/
  manifest.json
  site-context.json
  snapshots.jsonl
  pages.jsonl
  findings.json
  site-summary.json
  snapshots/
  report-engineer.html
  report-sales.html
```

`snapshots/`以下のファイルとmanifestは、実行時のmetadataです。正規の診断結果は
`findings.json`です。同じ抽出入力、engine version、ruleset version、解析設定に対して、
Findingの順序とIDは安定します。

### 保存済み結果を再解析する

ネットワークへ接続せず、保存済みの抽出結果へ新しいrulesetを適用できます。

```powershell
.\.venv\Scripts\llmo-audit reanalyze .\output --locale ja
```

レポート言語を変更しても、`findings.json`、Finding ID、スコアは変わりません。

## JSON Schema

外部連携やレポート層で利用するJSON Schema契約を出力できます。

```powershell
.\.venv\Scripts\llmo-audit export-schema --output .\schemas
```

Schemaの互換性と移行規則は
[docs/schema-migrations.md](docs/schema-migrations.md)を参照してください。

## PDF出力

インストール済みのChromeまたはEdgeを利用して、静的HTMLレポートを印刷用PDFへ変換します。
レンダリング診断レポートが2種類とも存在する場合は、それらもPDF化します。

```powershell
.\.venv\Scripts\llmo-audit export-pdf .\output
```

PDFは既定で`output/pdf/`へ出力されます。browser実行ファイルを自動検出できない場合は、
`--browser`でパスを指定してください。

## ゴールデンデータセット

元サイトへ再アクセスせず、レビュー済みのゴールデンケースを作成・再生できます。

```powershell
.\.venv\Scripts\llmo-audit golden-intake .\output\example `
  --output .\artifacts\example-intake.md

.\.venv\Scripts\llmo-audit golden-create .\output\example `
  .\golden\cases\example `
  --case-id example `
  --title "Example site" `
  --source-kind private

.\.venv\Scripts\llmo-audit golden-check .\golden
```

rulesetの変更が意図したものである場合は、unified diffを確認してから
`golden-approve`で対象ケースを明示的に更新します。出典、再配布、CI、コーパス選定の
方針は[docs/golden-datasets.md](docs/golden-datasets.md)を参照してください。

受け入れ検査は、secretやsessionに関するsignalを含むケースの共有を遮断します。
検出した値や、その値から派生したhashは保存しません。検査範囲と制約は
[docs/intake-safety.md](docs/intake-safety.md)を参照してください。

推奨する10〜20サイトの選定matrixに対するコーパスの充足状況を確認できます。

```powershell
.\.venv\Scripts\llmo-audit golden-report .\golden `
  --policy .\golden\corpus-policy.json `
  --output .\artifacts\golden-coverage.md `
  --json-output .\artifacts\golden-coverage.json
```

リポジトリには、バイト単位で再生成できる12件の合成ゴールデンケースが含まれています。
空の比較用ディレクトリへ再生成するには、次のコマンドを実行します。

```powershell
.\.venv\Scripts\python scripts\generate_synthetic_corpus.py `
  --output .\.tmp\regenerated-cases
```

リポジトリ全体の品質ゲートは、次のコマンドで実行できます。

```powershell
.\.venv\Scripts\python scripts\verify_repository.py
```

## ローカル複数ページ解析

再帰的に保存された静的サイトを、ネットワークへ接続せず解析できます。

```powershell
.\.venv\Scripts\llmo-audit analyze-directory .\saved-site `
  --base-url https://example.com/ `
  --output .\output\saved-site
```

HTTP status、redirect、response charset、robots.txt、sitemap所属を含む保存済みscenarioには、
`analyze-bundle`を使用します。manifest形式は
[docs/local-inputs.md](docs/local-inputs.md)を参照してください。

## 性能ベンチマーク

通常の回帰テストから分離した、101ページの性能・決定論ベンチマークを実行できます。

```powershell
.\.venv\Scripts\llmo-audit benchmark-local `
  --policy .\benchmarks\smoke-policy.json `
  --output .\.tmp\benchmark-local-101.json
```

指標の意味と比較方法は[benchmarks/README.md](benchmarks/README.md)を参照してください。

## JavaScriptレンダリング診断

静的解析後、選定されたページのJavaScript実行後DOMを任意で取得できます。

```powershell
.\.venv\Scripts\python -m pip install -e ".[render]"
.\.venv\Scripts\python -m playwright install chromium
.\.venv\Scripts\llmo-audit render-analysis .\output\example --max-pages 10
```

レンダリングsnapshotと、生HTML・レンダリング後DOMの差分は独立した成果物として保存され、
静的Findingやスコアを変更しません。対象ページは、静的Findingとテンプレート多様性から
決定論的に選定します。同じ差分JSONから、技術者向けと営業・意思決定者向けのHTML
レポートを生成します。

出力の意味、`unknown`の扱い、browser分離の方針は
[docs/rendering.md](docs/rendering.md)を参照してください。

## AIセマンティック補助

決定論的かつprovider非依存のセマンティック分類requestを出力できます。

```powershell
.\.venv\Scripts\llmo-audit semantic-export .\output\example
```

任意のAI responseとレビュー済み手動overrideを用意した後、入力hashを検証して統合します。
この処理は静的Findingやスコアを変更しません。

```powershell
.\.venv\Scripts\llmo-audit semantic-apply .\output\example `
  --response .\semantic-response.json `
  --overrides .\semantic-overrides.json
```

両方の任意ファイルを省略すると、APIを使用しない明示的な`fallback`結果を生成します。
JSON契約、手動値の優先規則、privacy境界、再利用方法は
[docs/semantic-assistance.md](docs/semantic-assistance.md)を参照してください。

## 判定ステータスの意味

- `fail`: ルール違反を根拠に基づいて確認できた
- `warning`: 改善候補、またはheuristic上の懸念がある
- `unknown`: 判定に必要な根拠が不足している
- `not_applicable`: そのページにはルールを適用しない
- `error`: ルール評価処理自体が失敗した

取得失敗を、ページ品質の不合格へ暗黙的に変換することはありません。

## 開発

```powershell
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\ruff check .
.\.venv\Scripts\ruff format --check .
```

`tests/fixtures/`以下の回帰fixtureと、再生可能なゴールデンケースを、抽出処理・ルール挙動の
主要な契約として扱います。

完了済みmilestoneと、ベンチマーク・外部AI検索観測・製品化の計画は
[docs/roadmap.md](docs/roadmap.md)を参照してください。

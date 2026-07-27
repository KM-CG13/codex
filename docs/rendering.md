# レンダリング診断

レンダリング診断は、通常の静的解析を実行した後に必要なページだけをChromiumで開き、
JavaScript実行後のDOMを生HTMLと比較する任意レイヤーです。静的解析の
`findings.json`、`site-summary.json`、スコアは変更しません。

## セットアップ

Playwright本体と対応するChromiumを、静的解析とは別の任意依存として導入します。

```powershell
.\.venv\Scripts\python -m pip install -e ".[render]"
.\.venv\Scripts\python -m playwright install chromium
```

まず通常の解析を行い、その出力ディレクトリを指定します。

```powershell
.\.venv\Scripts\llmo-audit scan https://example.com `
  --max-pages 100 `
  --output .\output\example

.\.venv\Scripts\llmo-audit render-analysis .\output\example `
  --max-pages 10 `
  --settle-milliseconds 1000 `
  --max-requests 1000
```

ブラウザ層のページ上限は100、既定値は10です。通常の静的解析でページを絞り込んでから
利用することを想定しています。

## 出力

```text
output/example/
  render-manifest.json
  render-selection.json
  rendered-snapshots.jsonl
  rendered-pages.jsonl
  render-differences.json
  report-render-engineer.html
  report-render-sales.html
  rendered-snapshots/
    <sha256>.html.gz
```

`render-selection.json`には、静的Findingから導出した選定理由、実行優先度、抽出済み
構造から作ったテンプレートsignatureを保存します。AIによる選定は行いません。
優先度はブラウザの実行順を決める値で、ページ品質を表すスコアではありません。

主な選定signalは次のとおりです。

| 優先度 | 静的signal |
|---:|---|
| 100 | 主要本文を取得できない、または判定不能 |
| 90 | 抽出処理に警告・エラーがある |
| 85 | titleがない |
| 75 | H1がない |
| 70 | 主要本文が短い |
| 65 | 構造化データが壊れている |
| 60 | 構造化データがない |
| 30 | 開始ページを基準として観測 |

同じテンプレートから複数ページを選ぶたびに選定上のペナルティを適用し、重大な
静的signalを優先しながら標本の偏りを抑えます。上限に余裕がある場合は、Findingが
ないテンプレートも代表ページとして選びます。

`render-differences.json`には、本文文字数、正規化本文hash、タイトル、見出し、リンク、
構造化データの差分を記録します。`rendered_more`はレンダリング後に本文が増えた状態、
`rendered_less`は減った状態です。

`report-render-engineer.html`はURLごとのhash・文字数・リンク・構造化データ差分と
判定保留理由を表示します。`report-render-sales.html`は、差分なし・描画後変化・
判定保留の件数と追加確認ページを、同じ`render-differences.json`から要約します。
`--locale en`を指定すると両帳票を英語で生成できます。

consent wall、読み込み中要素、無限スクロールのsignalを検出したページは、内容差分が
取得できても`unknown`として扱います。これは「品質が悪い」という判定ではなく、
固定待機時間で完全なDOMを取得できたと断定しないための状態です。

## 再現性と安全上の境界

ライブサイトのJavaScript、広告、時刻表示、A/Bテストなどにより、ブラウザ取得結果
そのものは変化し得ます。そのため取得時刻やブラウザ版をmanifestへ保存し、取得した
DOMをcontent-addressed snapshotとして固定します。同じ保存DOMと同じengineでの
再比較は決定論的に行えます。

全HTTP(S) subrequestは公開アドレスか検査し、総request予算を超えた通信は遮断します。
遮断が結果の完全性に影響し得る場合は`unknown`になります。ただしブラウザ実行は
静的HTTP取得より攻撃面が広いため、信頼できないサイトを扱う本番環境では、専用
コンテナ、ネットワークegress制御、短命なbrowser profileを併用してください。

通常の`export-pdf`は、レンダリングHTML帳票が2種類とも存在する場合、それらもPDFへ
変換します。片方だけ存在する不完全な状態ではエラーにして欠落を明示します。

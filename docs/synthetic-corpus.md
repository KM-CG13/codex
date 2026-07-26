# 合成ゴールデンコーパス

外部サイトの権利・機密性に依存せず、抽出器と静的ルールの回帰を継続的に検出するため、
再配布可能な合成ケースを`golden/cases/`へ保存しています。

## 初期ケース

| case ID | 主な目的 | 言語 | 描画分類 |
|---|---|---|---|
| `healthy-ja-saas` | 正常なArticle、canonical、JSON-LD、Open Graph | ja | static |
| `noindex-broken-jsonld` | noindex、本文なし、titleなし、壊れたJSON-LD | 未指定 | csr |
| `csr-storefront-shell` | 初期HTMLに商品本文がないCSR shell | en | csr |
| `faq-jsonld-en` | FAQ本文とFAQPage JSON-LD | en | ssr |
| `product-microdata-ja` | Product・Offer microdata | ja | ssr |
| `canonical-conflict-ja` | 複数canonical、別host canonical、複数H1 | ja | static |
| `article-missing-author-en` | Articleの著者・公開日不足 | en | hybrid |

各ケースには次が含まれます。

- gzip圧縮した元HTML snapshot
- 抽出・診断設定
- 値非保持型の受け入れ検査結果
- レビュー済み`findings.json`と`site-summary.json`
- ケースの目的とカバレッジ分類

## 再生成

生成元は`tests/fixtures/`、定義は`scripts/generate_synthetic_corpus.py`です。出力先は
存在しないか空である必要があります。

```powershell
.\.venv\Scripts\python scripts\generate_synthetic_corpus.py `
  --output .\.tmp\regenerated-cases
```

テストでは、再生成した全ファイルがコミット済みコーパスとバイト単位で一致することを
確認します。固定取得時刻、content-addressed snapshot、gzipの固定mtimeにより再生成性を
維持します。

## 現在の不足

初期コーパスは`7 / 12`ケースです。単一ページを意図的に小さく始めているため、次の領域は
未充足としてレポートに残ります。

- 複数ページの小・中・大規模capture
- 重複title・description・本文
- 内部リンク、孤立ページ、broken link
- redirect chain
- robots.txtとsitemap
- 文字コード差異

これらは単一HTMLへ形だけ追加せず、次段階のローカル複数ページ入力で、site-level診断を
実際に発生させるケースとして追加します。

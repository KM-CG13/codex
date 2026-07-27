# 合成ゴールデンコーパス

外部サイトの権利・機密性に依存せず、抽出器と静的ルールの回帰を継続的に検出するため、
再配布可能な合成ケースを`golden/cases/`へ保存しています。

## コーパスケース

| case ID | 主な目的 | 言語 | 描画分類 |
|---|---|---|---|
| `healthy-ja-saas` | 正常なArticle、canonical、JSON-LD、Open Graph | ja | static |
| `noindex-broken-jsonld` | noindex、本文なし、titleなし、壊れたJSON-LD | 未指定 | csr |
| `csr-storefront-shell` | 初期HTMLに商品本文がないCSR shell | en | csr |
| `faq-jsonld-en` | FAQ本文とFAQPage JSON-LD | en | ssr |
| `product-microdata-ja` | Product・Offer microdata | ja | ssr |
| `canonical-conflict-ja` | 複数canonical、別host canonical、複数H1 | ja | static |
| `article-missing-author-en` | Articleの著者・公開日不足 | en | hybrid |
| `site-signals-small-ja` | 重複、broken link、孤立、redirect、robots、sitemap | ja | static |
| `media-authority-small-ja` | 複数記事の著者・公開日、孤立、sitemap | ja | ssr |
| `encoding-redirect-small-ja` | Shift_JIS、redirect chain、robots | ja | hybrid |
| `topic-cluster-medium-ja` | 21ページのリンク、重複、孤立、sitemap | ja | static |
| `article-network-medium-ja` | 21記事の権威性、文字コード、redirect、壊れたJSON-LD | ja | ssr |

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

現在は単一ページ7件、小規模bundle 3件、中規模bundle 2件の合計12件です。
`golden/corpus-policy.json`の最低条件をすべて満たしています。101ページ以上の大規模入力は
常時実行するゴールデンコーパスへ含めず、実行時間とmemoryを測る性能試験として分離します。

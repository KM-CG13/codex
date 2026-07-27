# ローカル複数ページ入力

外部サイトへアクセスせず、保存済みHTMLをサイト単位で解析する方法は二つあります。

## ディレクトリ自動読込

単純な静的サイトでは、ルートに`index.html`を置き、HTMLを再帰的に読み込みます。

```text
saved-site/
  index.html
  about.html
  guides/
    index.html
```

```powershell
.\.venv\Scripts\llmo-audit analyze-directory .\saved-site `
  --base-url https://example.com/ `
  --output .\output\saved-site
```

URLマッピングは次のとおりです。

| ファイル | URL |
|---|---|
| `index.html` | `https://example.com/` |
| `about.html` | `https://example.com/about` |
| `guides/index.html` | `https://example.com/guides/` |

同じURLへ対応するファイルが複数ある場合は停止します。解析出力が次回の入力へ混入しない
よう、`--output`は読込対象ディレクトリの外に置く必要があります。

このモードは全ページをHTTP 200、UTF-8 HTMLとして扱います。status、redirect、文字コード、
robots.txt、sitemapを再現する場合はbundle manifestを使います。

## Bundle manifest

`analyze-bundle`は、各HTMLファイルと公開URL、HTTP情報をJSONで対応付けます。

```json
{
  "schema_version": "1.0",
  "start_url": "https://example.com/",
  "robots_url": "https://example.com/robots.txt",
  "robots_file": "robots.txt",
  "sitemap_urls": [
    "https://example.com/",
    "https://example.com/final"
  ],
  "pages": [
    {
      "file": "index.html",
      "requested_url": "https://example.com/"
    },
    {
      "file": "final.html",
      "requested_url": "https://example.com/old",
      "final_url": "https://example.com/final",
      "headers": {
        "content-type": "text/html; charset=Shift_JIS"
      },
      "redirect_history": [
        {
          "url": "https://example.com/old",
          "status_code": 301,
          "location": "https://example.com/middle"
        },
        {
          "url": "https://example.com/middle",
          "status_code": 302,
          "location": "https://example.com/final"
        }
      ]
    },
    {
      "file": "missing.html",
      "requested_url": "https://example.com/missing",
      "status_code": 404
    }
  ]
}
```

```powershell
.\.venv\Scripts\llmo-audit analyze-bundle .\saved-site\bundle.json `
  --output .\output\bundle
```

manifestと同じディレクトリを基準に`file`と`robots_file`を解決します。上位ディレクトリへ
抜けるpathは拒否されます。ページ数、1レスポンスのbytes上限、URL scopeは通常解析と同じ
`AuditConfig`で検証されます。

対応項目:

- pageごとのrequested URL、final URL、status
- Content-Typeとcharsetを含むresponse header
- redirect history
- robots.txt本文またはローカルファイル
- sitemap掲載URL
- fetch error
- subdomainを含める場合の`--include-subdomains`

相対URLも`start_url`を基準に指定できます。最終的なページ順序とsnapshot順序はURLで
固定されるため、manifestの配列順を変えても診断JSONの順序は変わりません。

## JSON Schema

bundle形式のJSON Schemaは通常の出力schemaと一緒に生成できます。

```powershell
.\.venv\Scripts\llmo-audit export-schema --output .\schemas
```

生成物は`local-bundle.schema.json`です。

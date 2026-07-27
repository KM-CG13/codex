# 出力スキーマと互換性

LLMO AuditのJSON出力は、解析コアとUI、帳票、外部連携の間の契約です。
`manifest.json`の`schema_version`で契約の版を識別します。

## スキーマの取得

```powershell
llmo-audit export-schema --output .\schemas
```

生成される`schema-index.json`は、解析出力の各ファイルと対応するJSON Schemaを
示します。JSONLファイルについては、ファイル全体ではなく1行分のレコードスキーマを
提供します。

## バージョン規則

スキーマ版は`MAJOR.MINOR`形式です。

- `MINOR`: 既存フィールドの意味を変えず、任意フィールドや新しいenum値を追加
- `MAJOR`: 必須フィールドの追加、削除、型変更、既存フィールドの意味変更

解析ルールの変更は`ruleset_version`、実装変更は`engine_version`で管理し、
JSON構造が変わらない限り`schema_version`は変更しません。

`local-bundle.schema.json`は解析出力ではなく、保存済み複数ページを読み込む入力契約です。
`schema-index.json`の`inputs`から参照できます。

性能計測の入力条件と結果は`benchmark-policy.schema.json`および
`benchmark-report.schema.json`で公開します。

任意のブラウザ診断で追加される成果物は`optional_artifacts`に分離し、
`render-manifest.schema.json`、`rendered-snapshot-record.schema.json`、
`render-differences.schema.json`、`render-selection.schema.json`で公開します。
これらが存在しない静的解析結果も完全な解析結果です。

AIセマンティック補助のprovider非依存契約は、`semantic-request.schema.json`、
`semantic-response.schema.json`、`semantic-overrides.schema.json`、
`semantic-result.schema.json`で公開します。セマンティック成果物は静的Findingや
score schemaから参照せず、独立した任意成果物として扱います。

## 移行方針

1. 読み込み側は、同じMAJOR版の未知フィールドを無視できるようにします。
2. enum値を網羅的なswitchだけで処理せず、未知値のフォールバックを用意します。
3. MAJOR版を更新する場合は、旧版から新版への純粋な変換処理とfixtureを追加します。
4. 元の解析出力を上書きせず、移行先ディレクトリへ新しいmanifestとともに保存します。
5. Finding IDは判定根拠が同じ限り維持し、ID生成規則の変更はMAJOR更新として扱います。

## 再現性

同じengine、ruleset、schema、設定、抽出済み入力に対して、
`findings.json`と`site-summary.json`はバイト単位で一致する必要があります。
日時を含む`manifest.json`は、この比較対象には含めません。

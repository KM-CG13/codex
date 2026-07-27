# AIセマンティック補助

セマンティック補助は、ページのトピック候補、検索意図候補、エンティティ候補を
静的診断とは別に管理する任意レイヤーです。AI出力はFinding、Finding ID、
カテゴリスコア、レーダーチャートを変更しません。

コアは特定のAI APIを直接呼びません。provider非依存のJSONを介して、API課金、
利用規約、データ送信先、モデル更新を静的解析から分離します。

## 処理の流れ

```text
site-context.json
  ↓ semantic-export
semantic-request.json
  ↓ 任意のAI providerで分類
semantic-response.json
  ＋ semantic-overrides.json（任意）
  ↓ semantic-apply
semantic-result.json
```

### 1. 固定requestの生成

```powershell
.\.venv\Scripts\llmo-audit semantic-export .\output\example `
  --max-pages 100 `
  --max-text-characters 4000
```

URL、元HTMLのhash、正規化本文hash、言語、title、description、見出し、主要本文を
ページ単位の入力にします。本文は既定で4,000文字までに制限します。

各ページの`input_sha256`とrequest全体の`request_sha256`を保存します。requestには
固定の`prompt_contract_version`とinstructionsも含まれるため、同じ解析入力と設定
からは同じrequestが生成されます。

requestには実際のページ本文が含まれます。外部APIへ送信する前に、契約、機密情報、
個人情報、データ保持条件を確認してください。

### 2. AI response

外部処理は、公開Schemaに従う`semantic-response.json`を作成します。

```json
{
  "schema_version": "1.0",
  "request_sha256": "<semantic-request.jsonのhash>",
  "provider": "example-provider",
  "model": "example-model-1",
  "prompt_version": "page-classification-v1",
  "temperature": 0,
  "generated_at": "2026-07-27T00:00:00Z",
  "provider_request_id": "optional-request-id",
  "pages": [
    {
      "url": "https://example.com/guide",
      "input_sha256": "<ページ別hash>",
      "topics": ["LLMO監査"],
      "search_intents": ["LLMO監査方法を調べる"],
      "entities": [
        {
          "name": "LLMO Audit",
          "entity_type": "Software",
          "confidence": 0.9
        }
      ]
    }
  ]
}
```

モデル名、provider、プロンプト版、温度、生成日時、provider request ID、AI出力を
そのまま記録します。request hashまたはページ別input hashが異なるresponseは
取り込みません。

### 3. 人手による固定値

`semantic-overrides.json`では、ページごとに上書きするフィールドだけを指定します。

```json
{
  "schema_version": "1.0",
  "revision": "content-review-1",
  "pages": [
    {
      "url": "https://example.com/guide",
      "topics": ["レビュー済みトピック"],
      "note": "コンテンツ責任者が確認"
    }
  ]
}
```

上の例ではtopicsだけを手動値に置き換え、AIの検索意図・エンティティ候補は維持します。
空配列を指定すると、そのフィールドを「候補なし」として明示的に固定できます。

### 4. 統合

```powershell
.\.venv\Scripts\llmo-audit semantic-apply .\output\example `
  --response .\semantic-response.json `
  --overrides .\semantic-overrides.json
```

結果は`semantic-result.json`へ保存します。ページの`source`は次のいずれかです。

- `ai`: AI候補のみ
- `manual`: 手動値のみ
- `ai_with_manual`: AI候補の一部を手動値で上書き
- `fallback`: AI候補も手動値もない

APIを使わない場合も実行できます。

```powershell
.\.venv\Scripts\llmo-audit semantic-apply .\output\example
```

この場合、全ページを`fallback`として空の候補を出力します。静的診断成果物は
上書きされず、完全に利用可能なままです。

## 再利用と更新

保存したresponseやoverrideを再利用する場合、現在の`site-context.json`からrequestを
再生成してhashを照合します。本文、title、見出し、抽出設定、prompt contractなどが
変わった古いresponseは拒否します。

AIモデルを更新して再実行しても、結果は`semantic-*` namespaceだけで管理します。
静的ルールの変更は従来どおりruleset versionとゴールデン検証で管理します。

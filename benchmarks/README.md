# Local performance benchmark

`smoke-policy.json`は、101ページのローカル合成サイトを2回解析し、次を確認します。

- `findings.json`と`site-summary.json`が2回とも同じhashになる
- median解析時間が広いsmoke上限内に収まる
- peak memoryと成果物サイズが暴走しない

```powershell
.\.venv\Scripts\llmo-audit benchmark-local `
  --policy .\benchmarks\smoke-policy.json `
  --output .\.tmp\benchmark-local-101.json
```

時間値はhardware、OS、Python、background processの影響を受けます。smoke上限は高速性の
保証ではなく、桁違いの退行を検出するためのものです。継続的な速度比較では、同じrunner、
同じPython、同じ依存関係lockを使い、保存したJSONのmedianを時系列で比較します。

101ページ以上をゴールデンコーパスへ含めないのは、通常の機能回帰と性能退行を分離する
ためです。ゴールデンは診断内容のバイト一致、benchmarkは資源使用量と大規模入力での
決定論を担当します。

policyとreportのJSON Schemaは`export-schema`で生成される
`benchmark-policy.schema.json`と`benchmark-report.schema.json`です。

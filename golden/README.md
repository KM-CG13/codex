# Golden corpus

このディレクトリには、公開リポジトリへ保存・再配布できることを確認した
ゴールデンケースだけを配置します。

- `corpus-policy.json`: 推奨するケース数と分類別の最低カバレッジ
- `cases/`: 再配布可能な合成ゴールデンケース12件

顧客サイトや再配布条件が不明なHTMLは、ここへ追加せず、アクセス制限された
リポジトリ外の保存場所で`private`ケースとして管理してください。

ケース作成前には`golden-intake`を実行します。`golden-create`でも同じ検査が強制され、
`synthetic`と`permitted`にblockerが含まれる場合は作成できません。

```powershell
.\.venv\Scripts\llmo-audit golden-report .\golden `
  --policy .\golden\corpus-policy.json `
  --output .\artifacts\golden-coverage.md `
  --json-output .\artifacts\golden-coverage.json
```

不足がある場合にCIを失敗させる段階では、`--fail-on-gap`を追加します。ケース収集中は
不足を可視化する計画レポートとして利用し、ケースが揃ってから品質ゲートへ切り替えます。

合成ケースの目的と再生成方法は
[`docs/synthetic-corpus.md`](../docs/synthetic-corpus.md)を参照してください。

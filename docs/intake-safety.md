# ゴールデンケース受け入れ検査

実サイトの保存HTMLには、公開ページであってもCookie、token、入力済みフォーム値、
問い合わせ先などが含まれる可能性があります。`golden-intake`は、ケースへ保存する前に
既知の危険信号をネットワークアクセスなしで検査します。

```powershell
.\.venv\Scripts\llmo-audit golden-intake .\output\example `
  --output .\artifacts\example-intake.md `
  --json-output .\artifacts\example-intake.json `
  --fail-on-warning
```

## 検査対象

`blocker`として扱う代表例:

- 秘密鍵、AWS access key、JWT、一般的なAPI key・token・password代入
- `Set-Cookie`、認証ヘッダー
- URLのuserinfo、token・session・passwordなどのquery値
- hidden inputやmeta要素に埋め込まれたCSRF・認証token
- 入力済みpassword、メール・電話・住所などのフォーム値
- Luhn検査を通る決済カード番号候補

`warning`として人による確認を要求する代表例:

- メールアドレス、電話番号
- password入力欄
- メール、電話、住所、氏名、生年月日などを扱うフォーム

レポートには検出値も、検出値から作成したhashも保存しません。URLはuserinfoを除き、
query全体を`<redacted>`へ置き換えます。検出コード、重要度、安全化したURL、件数だけを
記録します。

## ケース作成時のゲート

`synthetic`と`permitted`では、blockerが1件でもあると`golden-create`が失敗します。
検出を無視するオプションはありません。元HTMLを安全な合成データへ置き換えるか、
ケース対象から除外してください。

`permitted`では、許諾内容そのものではなく、確認可能なチケット・契約・承認IDを
`--permission-reference`で記録します。

```powershell
.\.venv\Scripts\llmo-audit golden-create .\output\example `
  .\golden\cases\example `
  --case-id example `
  --title "Example site" `
  --source-kind permitted `
  --permission-reference LEGAL-2026-0042
```

`private`はblockerがあっても作成できますが、`intake.json`には`blocked`として残ります。
アクセス制限された保存先、暗号化、保持期限、削除手順を別途適用してください。

## 保存後の再検査

`golden-check`は次の整合性も確認します。

- gzip展開後HTMLのSHA-256とサイズ
- 保存された`intake.json`のSHA-256
- 現在の受け入れ検査結果と、レビュー済み`intake.json`の一致

検査ルール追加により差分が出た場合は、値を含まない差分を人が確認します。妥当であれば
診断期待値とは別のコマンドで承認します。

```powershell
.\.venv\Scripts\llmo-audit golden-intake-approve .\golden\cases\example
```

公開可能ケースに新しいblockerが見つかった場合、この承認コマンドも失敗します。

## 限界

この機能は既知patternを検出する安全網であり、DLP製品や法務確認の代替ではありません。
自由文中の氏名・住所、画像内情報、独自形式の顧客ID、暗号化・難読化されたtokenなどは
見逃す可能性があります。

- ログイン後ページや管理画面を収集対象にしない
- 顧客データを含む環境ではなく、公開環境または合成環境を使う
- 人によるHTMLと受け入れレポートの確認を残す
- privateコーパスにはアクセス制御と削除期限を設定する

以上を受け入れ条件として併用してください。

# opencode 無料モデル収集ツール

最新の opencode 無料モデル・トークン上限を決定的に収集し、前回スナップショットとの差分とレポートを生成します。ベンチマークは手動対応表（`benchmarks.json`）経由でのみ取り込みます。

## 使い方

```sh
cd tools/free-models
python3 collect.py            # ライブ取得して out/ に出力
python3 collect.py --self-test  # 判定ロジックの自己テスト
python3 collect.py --input /path/to/model-list.json  # オフライン実行（前回スナップショットは読み込まないため、差分は全件「追加」と表示される）
```

出力先は `out/` です（`latest.json`、`snapshot-<日時>.json`、`report.md`）。`out/` は gitignore 済みのため、生成物はコミットされません。

## エージェント化

`agents/free-models.md` がエージェント定義です。エージェントの役割はスクリプト実行と差分の解釈・推奨に限定し、収集そのものはさせません。

定期実行する場合は、automation（自動実行）に「opencode-setting リポジトリ直下で `python3 tools/free-models/collect.py` を実行し、差分があれば `tools/free-models/out/report.md` の差分節を要約して残す」と登録します。

## 判定ルールと注意点

- 無料判定: 価格データが空でなく、全ティアの `input` / `output` / `cache.read` / `cache.write` がすべて 0 のモデルだけを無料とします。
- 対象: 既定で `providerID == "opencode"` のみに絞ります（`--provider` で変更可能）。
- 上限: `limit.context`（入力＋出力の合計）と `limit.output`（1回の応答の生成上限）の2軸を収集します。
- アカウント単位の上限は `experimental.usage.limits` が `null` の場合は取得不可として記録します。
- `model.list` のレスポンスには `settings.apiKey` が含まれるため、スクリプトはホワイトリスト方式でフィールドを絞ってから保存します。レスポンス全体は保存しません。
- 設定ファイル（`opencode.json`）のカスタムモデルは「対象外・参考」としてモデルIDと表示名だけを列挙します。`options` やキーは出力しません。
- ベンチマーク値には出典・指標・日付・確信度を必須とし、対応表にないモデルは推測で埋めません。

## 未確定事項

- ベンチマーク外部ソースの選定（API有無・利用規約を確認してから登録します）。
- 定期実行の頻度と、スナップショットの保持期間。
- opencode のバージョンアップに伴う `model.list` スキーマ変更への追随。

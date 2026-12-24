---
name: bicep-what-if-analysis
description: >-
  Azure Bicep / ARM what-if の実行と結果分析を支援する。
  「適用前の差分を確認」「what-if を実行」「what-if 結果を分析」で使用する。
  azd の複数 layer と Deployment Stacks に対応する。
---

# Bicep What-If Analysis

what-if の結果を使い、リソースごとに予定される操作とプロパティ差分を説明する。what-if は予測であり、適用結果や適用の許可を示さない。

## 依頼に応じた操作

| 依頼 | 実施内容 |
|---|---|
| what-if を実行する | 対象環境と layer を確認し、このスキルの分析器を実行する。Azureに問い合わせるが、対象リソースの適用や削除はしない |
| 提供済みの what-if 結果を分析する | 提供された結果と必要な Bicep を読む。分析器を実行せず、Azure照会やファイル編集をしない |
| グレーな差分の原因を調べる | ユーザーが明示的に依頼した場合だけ、[追加調査ガイド](references/follow-up-investigation.md)に従う |
| ノイズパターンを編集する | ユーザーが明示的に依頼した場合だけ、[パターン管理ガイド](references/pattern-guide.md)に従う |

## what-if の実行

リポジトリルートで実行する。Stacks 設定がある場合、分析器は `az stack-whatif sub create` を使い、通常の ARM what-if や `azd provision --preview` に切り替えない。Stack what-if 結果は Azure に1時間保持される。

azd の対象環境を選び、subscription と location を確認する。複数 layer があるプロジェクトでは対象を `--layer` で明示する。結果や診断には機微情報が含まれ得るため、標準出力と標準エラーをアクセス制限したファイルに保存する。認証情報や接続文字列の実値は報告に含めない。対象を識別するリソース ID は報告に使える。

以下の例はリポジトリ内の `tmp/` を使う。委譲する場合は、Azure 実行とファイル保存を担当するエージェントが、その操作を許可されているか先に確認する。保存を禁止されている担当には繰り返し保存を指示せず、操作が許可されている実行担当が保存し、分析担当にはファイルの参照先と結果 ID を渡す。実行できる担当がいない場合は、実際の制約、未実施の操作と必要な対応を報告する。権限の拒否を別の担当や保存先で回避しない。

調査に必要な間は保存ファイルを保持する。報告本文に必要な差分、診断と結果 ID が揃っていることを確認してから、今回作成した不要なファイルだけを削除する。報告本文と結果 ID は削除後も参照できる形で残す。

```bash
azd env select "<environment>"
```

分析器は `azd` と `az` を子プロセスとして呼ぶ。Copilot のサンドボックス内では、子プロセスによる `~/.azd` や `~/.azure` へのアクセスは拒否される。次の例の先頭にある `azd env get-values` または `az account show` は、必要なアクセスの承認や許可を同じコマンド内で得るための呼び出しなので、省略や別コマンドへの分割をしない。

```bash
set -eu
umask 077
azd env get-values >/dev/null
mkdir -p tmp
output_dir="$(mktemp -d tmp/what-if.XXXXXXXX)"
printf '一時結果: %s\n' "$output_dir"
uv run --no-project "${PWD}/.github/skills/bicep-what-if-analysis/scripts/what_if_analyzer.py" \
  --layer base --format json >"$output_dir/analysis.json" 2>"$output_dir/analyzer.log"
```

対象の layer に応じて `base` を `sli` などへ置き換える。`--help` と `--list-layers` はローカル情報だけを表示し、Azureへ問い合わせない。
Stacks 設定があるプロジェクトでは、layer 数にかかわらず `--layer` を指定する。省略時に別の layer や通常の ARM what-if へ切り替えない。

非 azd プロジェクトでは template、subscription、location を明示する。`DOTNET_BUNDLE_EXTRACT_BASE_DIR` は、Bicep CLI の展開先をサンドボックス内で書き込める場所にする。

```bash
set -eu
umask 077
az account show --subscription <subscription-id> --output none
mkdir -p tmp
output_dir="$(mktemp -d tmp/what-if.XXXXXXXX)"
export DOTNET_BUNDLE_EXTRACT_BASE_DIR="${PWD}/${output_dir}/dotnet"
printf '一時結果: %s\n' "$output_dir"
uv run --no-project "${PWD}/.github/skills/bicep-what-if-analysis/scripts/what_if_analyzer.py" \
  --no-azd --subscription <subscription-id> \
  --location japaneast --template infra/main.bicep -p environment dev \
  --format json >"$output_dir/analysis.json" 2>"$output_dir/analyzer.log"
```

## 報告の範囲

既定では、what-if の結果を読み、差分と未確定事項を下記の形式で示して終える。グレーな差分を解消しようとしない。原因の調査、ID の再計算、readOnly の確認、Azure の追加照会、Bicep やパターンの変更は、ユーザーが明示的に依頼した場合だけ行い、調査は [追加調査ガイド](references/follow-up-investigation.md) に従う。報告には修正案、対応案、次の作業の提案を含めない。

what-if は予測であり、適用可否は判定しない。noise pattern、`pending`、`noise_confirmed`、Bicep 検索結果は安全性や適用可否の結論に使わない。適用前に確認する項目は [deployment guide](../../../docs/deployment.md#bicep-の適用前差分確認) を参照する。

## 結果の読み方

出力先頭の操作件数、Delete の予測確度、Stack 診断を確認する。その後 Create、Modify、Delete、Detach、Unsupported の対象リソースと、プロパティ差分を含む NoChange や Ignore の対象リソースを確認する。Modify の各差分は、リソース名、プロパティパス、変更前値、変更後値を示す。Modify が多い場合も先頭 N 件の抜粋で打ち切らず、分析器 JSON の `modifySummary` を確認して全 Modify リソースを把握する。特に、プロパティの `Delete` 差分を含む Modify と、ネットワーク、権限、セキュリティに関わるプロパティ差分（サブネットの `networkSecurityGroup` 紐付け削除など）は全件を省略せず報告に含める。Stack の管理状態や deny 設定の変更は、リソースプロパティと分けて記載する。

Stack what-if では、分析器 JSON の `stack.resultId` を報告に含める。同じ結果は `az stack-whatif sub show --id <resultId> --with-property-changes true --no-pretty-print --output json` で取得でき、保持期間は1時間である。取得する場合も標準出力と標準エラーをアクセス制限したファイルに保存する。`resultId` を取得できない場合や保持期間が過ぎた場合は、その旨と確認できない詳細を報告する。件数や診断が一致しても、別の結果を同じ結果として扱わない。分析器を再実行すると別の what-if が作成され、結果が異なる場合がある。

Stack what-if に `ShortCircuitedResourceId` がある場合、ARM は実行時参照を含むリソース ID を解決できず、確定差分のない管理対象を `potential Delete` として報告することがある。この結果だけでは、テンプレートからリソースが外れたことも、適用時に削除されることも示さない。診断と `potential Delete` の対象を、Azure の予測のまま未確定事項に記載する。

同じリソース ID に Modify と Delete が返った場合は、両方を別の予測として記載し、一方が他方を打ち消すと解釈しない。

Azure が返した `NoEffect` は Azure の評価として、readOnly などのパターン一致はローカル分類候補として記載し、両者を混同しない。どちらも変更前後の値を示し、分類だけを理由に差分を省略しない。

`bicepSearch.status` の `singleMatch` と `multipleMatches` は文字列検索の候補であり、実効値を確定しない。`noMatch` は検索範囲に候補がないこと、`notSearched` は検索できなかったことを示す。いずれも「Bicep で管理されていない」と断定しない。

他リソースのプロパティに現れる差分や生 JSON の `resourceConfigurationChanges.delta` を含む詳細な解釈が必要な場合は、[詳細解釈ガイド](references/interpretation-guide.md)に従う。

Stack の失敗状態、エラーまたは error 診断と `resourceChanges` の両方を受け取った場合、分析器は差分と診断を出力して非ゼロで終了する。失敗終了でも出力済みの差分を捨てず、診断を報告する。

提供された結果だけでは変更前後の値や対象リソースを確認できない場合、推測で補わず、未確定事項に記載する。分析依頼だけを受けた場合は、what-if を再実行しない。

## 報告の形式

最終報告は次の5つの見出しをこの順で、この文言のまま使う。これ以外の `##` 見出しや、報告全体の `#` 見出しを追加しない。該当がない節には「なし」と書く。機微値は含めない。

```markdown
## 概要

- 対象: <Stack 名、layer、scope など分かる範囲>
- 操作件数: Create <n>、Modify <n>、Delete <n>（うち potential <n>）、Detach <n>、NoChange <n>、Ignore <n>、Unsupported <n>
- 適用可否: 判定しない

## Stack 診断

- <level> <code>: <message の要旨>（対象: <リソースまたは Stack>）

## 差分

### <操作>: <リソース名>（<リソース型>）

- 確度: <Azure の確度>
- 管理状態: <変更前> → <変更後>
- `<プロパティパス>`: <変更前値> → <変更後値>（Azure の評価: <あれば>、ローカル分類候補: <あれば>）
- Bicep 検索: <status と候補>（参考情報）

## 未確定事項

- <対象>: <何が確定していないか>。理由: <確認できない理由>。確定に必要な情報: <情報>

## 結果の参照

- resultId: `<resultId>`（保持期間1時間）
- 再取得: `az stack-whatif sub show --id <resultId> --with-property-changes true --no-pretty-print --output json`
```

`## 差分` では Create、Modify、Delete、Detach、Unsupported の順にリソースごとの `###` を置き、プロパティ差分を含む NoChange や Ignore のリソースも `## 差分` に含める。`<dynamic>` や同名リソースなど、名前と型だけで対象を一意に識別できない場合は、`resourceId`（未解決の ID 式を含む）または識別可能な部分を併記する。項目に該当しない行は省く。プロパティ差分のない NoChange と Ignore のリソースは件数だけを示す。差分を省略した場合は、省略件数と再取得の方法を同じ節に書く。`## 未確定事項` には `potential Delete`、`Unsupported`、Azure が確定しなかった差分、ローカル分類候補だけが根拠の差分を記載し、対応方法ではなく確定に必要な情報を書く。Stack what-if でない場合は `## 結果の参照` に結果ファイルの参照先を書く。

## オプション

| オプション | 説明 |
|---|---|
| `-f, --format` | `text` または `json` |
| `-t, --template` | Bicep template |
| `-l, --location` | Azure region |
| `-s, --subscription` | Subscription ID |
| `--no-azd` | azd 自動検出を無効化 |
| `--layer` | `azure.yaml` の infra layer |
| `--stack-name` | Stack 名を明示 |
| `--list-layers` | azd layer 一覧を表示して終了 |
| `-p, --parameter` | inline parameter。`KEY VALUE` を指定 |

実行には uv、Python 3.14 以上、Azure CLI の認証が必要。azd 環境値を使う場合は azd CLI も必要。

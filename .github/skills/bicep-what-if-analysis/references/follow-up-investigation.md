# 追加調査ガイド

ユーザーがグレーな差分の原因調査、ID の照合、readOnly の確認などを明示的に依頼した場合だけ、このガイドに従う。調査結果も [SKILL.md](../SKILL.md) の報告形式で示し、確認した事実、Azure の予測、ローカル分類候補、推測、未確定事項を分ける。調査で判断が変わっても、適用可否は判定しない。Bicep やパターンの変更は、ユーザーが別途依頼した場合だけ行う。

## 根拠を確認する順序

1. 選択中の azd 環境、subscription、layer、Stack の設定、parameters file と明示的な parameter override を確認する。機微値は出力、ログ、共有文面に含めない。
2. `potential Delete` は Stack 診断と管理状態を確認し、リソース ID を Bicep の宣言や参照先と照合する。実効値を解決できない場合は未確定として残す。ID が一致しても、適用時に削除されないとは結論づけない。
3. 調査で答えられない点は、対象、差分、確認できない理由と確定に必要な情報を未確定事項に残す。

## ShortCircuitedResourceId と potential Delete

診断、変更確度、管理状態を確認し、実効入力と Bicep のリソース宣言をたどって削除候補との対応を調べる。ID の一致は現在の宣言との対応を示すだけで、適用時に削除されない保証にはならない。照合できない候補と未解決の値は明示し、Azure の予測と診断をそのまま報告する。診断や ID の一致だけで Bicep の ID 生成方法を変更したり、削除の有無や適用可否を断定したりしない。

## potential Delete と Unsupported の照合

同じ what-if 結果の `properties.changes.resourceChanges` と分析器 JSON の `changes` から、それぞれの ID、リソース型、確度と診断を確認する。`Unsupported` の ID が式なら、宣言の条件、scope、parameters、変数、モジュールと参照先をたどり、解決できた値で ID を再計算する。Azure 照会が許可されている場合は参照先の現在値を読み取れるが、現在値と配備時の値が同じとは限らない。role assignment は ID に加えて scope、principal、role definition も照合する。式や条件を解決できない場合は未確定として残す。

文字列引数の `guid()` は、[ARM の仕様](https://learn.microsoft.com/azure/azure-resource-manager/templates/template-functions-string#guid)に従い、引数の順序と文字列を変えずに `-` で連結して UUID v5 を計算する。Python では、解決済み文字列のリストを `args` として `uuid.uuid5(uuid.UUID("11fb06fb-712d-4ddd-98c7-e71bbd588830"), "-".join(args))` を使える。ID の残りの構成も式と照合し、GUID だけの一致をリソース ID 全体の一致と扱わない。

## 同じリソース ID の Modify と Delete

両方を別の予測として残し、それぞれの確度、管理状態、プロパティ差分と診断を確認する。一方が他方を打ち消すと解釈せず、条件と現在の状態を調べても結果が決まらない場合は未確定として報告する。

## readOnly の確認

対象リソースの型、API バージョンとプロパティパスに対応する Bicep 型または公式 REST 仕様を参照する。Bicep の `BCP073` は対象パスが readOnly である根拠になるが、`BCP081` などで対象 API の型がない場合や仕様にパスがない場合は判断できない。親オブジェクトに設定可能な属性がある場合は、子属性の根拠を親全体へ広げない。readOnly と確認できても、それだけでは Azure が差分を返した原因や適用時の影響は確定しない。確認した根拠と未確認の理由を、対象のプロパティと変更前後の値を添えて Azure の予測と分けて報告する。

## Bicep 照合の扱い

`bicepSearch` はソースの文字列検索による参考情報である。実際のリソース宣言や値の出所を確認する場合は、参照、変数、モジュールを介した値の流れをたどる。確認できない場合は未確定と伝える。

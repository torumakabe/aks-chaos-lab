# ADR-015: Azure リソース名への resourceToken サフィックス付与ルール

## Status

Accepted

## Context

Azure リソースの名前は、Cloud Adoption Framework の略称と、アプリケーション名と環境名の組み合わせを基本にしている。グローバルに一意な名前や外部から到達される名前には、サブスクリプション、アプリケーション、環境から決定論的に作るトークン（resourceToken）を付ける。

一部の Azure リソースは、削除後も名前や関連する状態が一定期間保持される。同じ名前を再利用すると、新しいリソースと過去の状態を切り分けにくくなる。

## Decision

次のいずれかを満たす Azure リソースの名前には resourceToken を付ける。

- グローバルな一意性が必要である。
- DNS 名または外部から到達される名前を持つ。
- ソフトデリートなどで名前が保持される。
- 同じ名前の再利用が、復旧や障害の切り分けを難しくする。
- ほかのリソースから参照され、名前の衝突の影響が大きい。

Log Analytics ワークスペースは、名前が保持され、複数のリソースから参照されるため、付与の対象とする。

リソースグループ内で一意で、人が読める名前が運用に役立つ制御用のリソースと、親リソースに従属するリソースには付けない。Application Insights、Azure Monitor Workspace、Data Collection Endpoint、Data Collection Rule、Fleet、User Assigned Managed Identity は、現時点で付ける根拠がないため付けない。

## Consequences

- resourceToken は決定論的なため環境内で安定するが、名前は読みにくくなる。環境の識別にはタグを使う。
- Log Analytics ワークスペースの名前を変えると再作成になり、保存クエリ、アラート、診断設定の付け直しが必要になる。
- 付けていないリソースに将来付ける場合は、この基準を根拠に判断する。

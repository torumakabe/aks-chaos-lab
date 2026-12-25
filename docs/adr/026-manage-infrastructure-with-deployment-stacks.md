# ADR-026: Deployment Stacks でインフラの削除を管理する

## Status

Accepted

## Context

incremental deployment では、opt-in を無効にしてテンプレートから専用のリソースを外しても、作成済みのリソースが残る。[ADR-025](025-azure-sre-agent-diagnostics-and-alert-response.md) の Agent を含め、Service Group と SLI などの専用リソースについて、作成と削除を同じ管理対象から判断できるようにする。

## Decision

- base と sli を別々の subscription の範囲の Deployment Stack で管理する。テンプレートから外れた管理対象のリソースと、環境専用のリソースグループは削除する。既存環境は構成を変えずに取り込み、その後に opt-in を無効にする。
- Service Group と SLI の tenant の範囲のリソースも Stack で管理する。環境の削除は sli、base の順に行い、Stack の管理対象の削除は azd に任せる。参照するだけの外部リソースは取り込まない。Agent を無効にしても、共有の VNet と予約済みの subnet は定義に残す。
- deny assignment は作成しない。ラボの運用を制限せず、Stack の what-if が予測する削除と管理状態の変更を人が確認してから適用する。通常の ARM の what-if は管理対象から外れることによる削除を評価しないため、代わりにしない。

## Consequences

- opt-in を無効にした後の配備で、Stack が管理する専用のリソースを削除できる。取り込み前に定義から外れていたリソースは対象外となる。
- azd の alpha 機能に依存する。機能が無効のまま配備しないよう、配備の前に停止させる。移行、権限の反映待ち、機能の無効化、環境の削除の手順は [デプロイ文書](../deployment.md#deployment-stacks-の有効化と既存環境の移行) に置く。
- Key Vault を定義から外すと soft-delete になる。環境の削除時の purge は azd の標準機能を使う。
- Stack 内部の deployment の記録は履歴のメタデータとして残し、[Azure の標準の削除](https://learn.microsoft.com/azure/azure-resource-manager/templates/deployment-history-deletions) に任せる。

# ADR-025: Azure SRE Agent の診断とレビュー型アラート対応を opt-in で導入する

## Status

Accepted

Agent を無効にしたときの削除の扱いは [ADR-026](026-manage-infrastructure-with-deployment-stacks.md) で変更した。

## Context

AKS Chaos Lab は Application Insights、Log Analytics、Managed Prometheus にテレメトリを保存する。Azure SRE Agent を導入する際は、対象のデータと Azure リソースへの権限を限定し、継続的な費用を利用者が明示的に選べる必要がある。

公式資料では、Azure Monitor metrics、Application Insights、Log Analytics、Resource Graph、AKS の診断は Agent の組み込み機能である。Application Insights と Log Analytics の connector は、特定のデータソースを Agent の継続的なコンテキストに含めるために使う（[connector docs](https://learn.microsoft.com/azure/sre-agent/connectors)）。Azure Monitor の connector は subscription の範囲の alert を読む設定であり、組み込みのメトリクスのクエリとは別の機能である。一方、組み込みの Prometheus クエリが Managed Prometheus の endpoint をどの条件で探索するかは、このプロジェクトの構成では確認できていない。

Azure Monitor の incident platform は、Action Group を使わずに発火した alert を Agent に取り込む。alert の acknowledge と close には、Agent の user-assigned managed identity に subscription の範囲の Monitoring Contributor が必要である（[Agent permissions](https://learn.microsoft.com/azure/sre-agent/permissions)）。このロールは alert rule や workspace の変更も許可するため、通常の読み取りの診断とは分ける必要がある。

## Decision

- Azure SRE Agent は opt-in とし、既定では作成しない。有効にした場合は通常の全体デプロイで Agent も作成する。
- Agent 専用の managed identity と Application Insights を作成し、既存の chaos-app の Application Insights と Log Analytics を connector で接続する。
- Agent の操作設定は低い権限とレビュー型にし、base のリソースグループの範囲で Reader、Monitoring Reader、Log Analytics Reader だけを付与する。権限を超える操作は承認待ちになる。この承認待ちを避けるための権限追加は、操作ごとに別に判断する。
- Azure Monitor metrics と AKS の診断は組み込み機能を使い、専用の connector を作成しない。subscription の範囲の alert を読む connector は初期導入に含めない。
- alert の取り込みは別の opt-in とし、既定では無効にする。有効にした場合は、Azure Monitor を incident platform にし、Agent の user-assigned managed identity にだけ subscription の範囲の Monitoring Contributor を付与する。
- response plan による自動調査は、外形 SLI の Availability と Latency の短窓アラートに限り、レビュー型で行う。Baseline と長窓のアラート、Kubernetes、publisher、Fleet、ノード OS の更新のアラートは、自動調査の対象外とする。対象は重大度とアラートのタイトルで選び、リソースは区別しないため、同じタイトルを持つ別環境のアラートも一致し得る。IaC で表せない response plan は配備後の処理で設定する。
- Action Group は任意とする。
- 組み込みの Prometheus クエリによる Managed Prometheus の endpoint の探索は、初期構成、受け入れ条件、運用手順に含めない。確認できていない機能を、利用可能とも非対応とも断定しない。
- Agent は既存の VNet の専用 subnet に統合する。GitHub App の署名鍵は公開アクセスを無効にした Key Vault に置き、Agent には署名の依頼だけを許可し、秘密鍵の取得を許可しない。ラボを同じ名前で作り直せるよう purge protection は設定しない。
- GitHub の認証と Code Access は配備の完了後に独立して接続する。異なる認証主体の準備待ちで環境の構築を止めないためである。
- 既存の README を配備後に Agent のナレッジに登録し、ナレッジ専用の説明は保守しない。登録は更新時点の複製であり、リポジトリとは同期しない。
- 自動修復、定期実行、外部通知、Issue と Pull Request のための GitHub connector は初期導入に含めない。

## Consequences

- Agent は base のリソースグループ内の Azure リソースと、接続した Application Insights と Log Analytics を診断の対象にする。
- 有効にする前に、利用登録、リージョン、モデルの可用性、料金を確認する必要がある。Agent が存在する間は利用料金が発生する。
- 短窓アラートの調査は、Agent が調査結果と操作案を提示するレビュー型になる。対象外のアラートも Azure Monitor には残るが、この response plan では自動調査しない。
- Managed Prometheus の endpoint の探索は受け入れ条件ではない。範囲外とした判断から、製品機能全体の非対応は導かない。

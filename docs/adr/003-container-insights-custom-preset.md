# ADR-003: Container Insights データ収集プリセットの Custom 化

## Status

Accepted

## Context

Container Insights は既定の全ストリーム収集のまま運用されていた。インジェスト量の約半分は Perf と InsightsMetrics で、同等のメトリクスは Managed Prometheus でも収集しており、Log Analytics への送信は重複コストになっていた。

一方、コンテナとノードの Inventory 系ストリームは、イメージ、OS、kubelet などの構成情報の履歴を残す。Chaos 実験の事後分析では、クラスタの現在の状態からは得られない時系列データとして価値がある。

## Decision

- データ収集プリセットを Custom にし、収集するストリームを個別に選ぶ。
- Perf と InsightsMetrics は収集しない。同等のデータは Managed Prometheus で収集し、監視している。
- Inventory 系ストリームは収集を続ける。ログとイベントだけを集めるプリセットは Inventory 系を除外するため採用しない。

## Consequences

- インジェスト量を約半分に削減できる見込みである。
- Perf と InsightsMetrics の KQL 分析はできなくなる。同等の分析は PromQL で行う。
- Inventory 系テーブルは引き続き利用でき、Chaos 実験時のコンテナとノードの状態を事後に確認できる。

# ADR-009: Azure Monitor SLI と Prometheus operational alerts の役割分担

## Status

Accepted

[ADR-004](004-envoy-gateway-metrics-for-slo.md) を拡張する。当初の、Gateway の Envoy メトリクスと AKS 内の合成トラフィックを SLI の入力にする判断は、[ADR-011](011-external-availability-sli-publisher.md) と [ADR-012](012-functions-direct-external-sli-probe.md) で置き換えた。

## Context

Azure Monitor の Service Level Indicators（SLI）を使うと、Availability と Latency の SLI、SLO、error budget、burn-rate アラートを Azure Monitor で扱える。一方、Managed Prometheus の短期アラートは、Kubernetes 基盤と外形 SLI の publisher の異常検知に使う。両者を同じ SLO アラートとして扱うと、長期の信頼性評価と短期の運用検知が混ざり、読みにくくなる。

## Decision

- 外形の Availability と Latency に基づく SLO と error budget は Azure Monitor SLI で評価する。SLI の入力は [ADR-012](012-functions-direct-external-sli-probe.md) と [ADR-014](014-histogram-bucket-latency-sli.md) に従う。
- SLI のアラートは目的ごとに 3 種類置く。短窓は直近の悪化を、長窓は error budget の消費の速さを、Baseline は観測件数がそろった評価期間での SLO の未達を検知する。判定には publisher が発行する入力の good と total のメトリクスを使い、SLI の出力メトリクスは使わない。出力メトリクスは評価が遅れ、短窓の判定に使えないためである。
- Latency のアラートは、SLI 定義と同じしきい値の bucket を使う。
- Managed Prometheus のアラートは、Kubernetes 基盤と publisher の異常を検知する運用アラートとして維持する。publisher の停止もここで検知する。名前とラベルでも SLO アラートと区別する。
- Gateway の Envoy メトリクスの recording rules は短期診断に限り、Gateway 指標で通知しない。
- SLI の定義とアラートは、基盤とは別の配備単位で作成し、削除も基盤とは別に管理する（[ADR-026](026-manage-infrastructure-with-deployment-stacks.md)）。
- Azure Monitor SLI は作成時に、入力メトリクスと分割に使うディメンションの存在を要求する。そのため、SLI の配備単位は入力がそろってから作成する。この作成時の待機を将来撤去できても、配備単位を統合するかは別に判断する。

採用しない代替案は次のとおりである。

- **SLI の出力メトリクスを Prometheus のルールでアラートにする**: Azure Monitor SLI のアラートの仕組みから外れ、責務が曖昧になる。
- **Prometheus の運用アラートを SLO アラートとして扱う**: 短期のしきい値検知と error budget の評価が混ざる。
- **基盤と publisher の異常検知も Azure Monitor SLI だけで行う**: 外形 SLI の評価と、基盤や publisher 自体の異常検知は、対象と目的が異なる。

## Consequences

- 長期の SLO と error budget の評価と、数分単位の運用アラートを分けて扱える。
- Azure Monitor SLI はプレビュー API と Service Group を対象とするリソースに依存する。必要な権限、削除、入力メトリクスの出現待ちは [デプロイ文書](../deployment.md) と [ワークアラウンド](../workarounds.md) に置く。
- SLI の入力と出力のメトリクス、Gateway の recording rules、publisher の観測方法は [可観測性ガイド](../observability.md) に置く。

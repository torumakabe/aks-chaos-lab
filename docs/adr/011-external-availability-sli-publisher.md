# ADR-011: 外形 availability test を Azure Monitor SLI の正本にする

## Status

Superseded by [ADR-012](012-functions-direct-external-sli-probe.md)

## Context

[ADR-009](009-azure-monitor-sli-and-prometheus-slo.md) の当初の構成では、Gateway の Envoy メトリクスと AKS 内の合成トラフィックを Azure Monitor SLI の入力にしていた。この構成では、AKS クラスタ自体が停止すると合成トラフィックと Envoy メトリクスも止まる。サービスを提供できないのに SLI が悪化しない、silent failure になる。

## Decision

- Application Insights の availability test を AKS の外から実行し、SLI の判定元にする。
- Azure Monitor SLI は availability test の結果を直接入力にできないため、Azure Functions の publisher が結果を Prometheus の good と total のメトリクスに変換して発行する。
- 期待した実行回数を分母にし、欠損した結果は bad として数える。
- publisher の停止を Prometheus のアラートで検知する。
- AKS 内の合成トラフィックと、SLI 専用の Gateway の recording rules を廃止する。

## Consequences

- AKS クラスタの停止がサービスの停止として SLI に記録される。
- availability test は公開エンドポイントを前提とする。
- availability test の結果を変換する中間層が必要になる。この中間層は ADR-012 で不要にした。

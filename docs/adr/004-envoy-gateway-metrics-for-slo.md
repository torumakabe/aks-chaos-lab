# ADR-004: Envoy Gateway メトリクスによる SLO/SLI signal 監視

## Status

Accepted

[ADR-001](001-gateway-api-migration-and-app-level-metrics.md) のアプリ層メトリクスの採用を置き換える。SLO の評価と通知の役割分担は [ADR-009](009-azure-monitor-sli-and-prometheus-slo.md) に従う。

## Context

ADR-001 では、Envoy の統計設定が AKS コントローラーの定期的な調整で失われるとして、アプリ層でメトリクスを計装した。その後、Gateway API の設定パラメータ参照を使って Gateway に統計設定を渡せば、調整後も維持されることが分かった。この方法で、Gateway 層のステータスコード別リクエスト数とレイテンシ histogram を取得でき、HTTPChaos の注入結果も観測できる。meshless 構成では Istio の標準リクエストメトリクスは取得できない。

## Decision

- Envoy Gateway 層のメトリクスを、Gateway のレイテンシとエラー率の短期診断に使う。
- アプリ層の Prometheus 計装と、その依存をアプリから除く。
- Gateway の統計設定はリポジトリの Kubernetes マニフェストで管理し、Gateway から参照する。
- Gateway 指標による短期アラートは作成しない。SLO の評価と通知には外形 SLI を使う。

## Consequences

- アプリはメトリクスの scrape に関する責務を持たなくなる。
- HTTPChaos による注入の結果を Gateway 層で直接観測できる。
- メトリクスの粒度は HTTPRoute ではなくバックエンドの Service 単位であり、同じ Service を指す複数の route は合算される。
- Envoy のメトリクスはラベルに Service の FQDN を含むため、クエリが環境に依存する。
- Gateway を統計設定の参照なしで再適用すると、設定が失われる。AKS アドオンの更新で Gateway の仕様が変わる可能性もある。
- 参考: [AKS Istio Gateway API](https://learn.microsoft.com/azure/aks/istio-gateway-api)

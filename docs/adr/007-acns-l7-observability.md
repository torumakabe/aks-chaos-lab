# ADR-007: ACNS Advanced Network Policies の L7 化と Cilium L7 HTTP 可観測性の導入

## Status

Accepted

[ADR-002](002-container-network-logs.md) の、Istio と併用する構成では L7 ポリシーを使えないという前提を変更する。ADR-002 の、L7 フローログを保存の対象外とする判断は維持する。

## Context

HTTPChaos は Envoy 層で注入されるため、アプリのテレメトリでは観測できない（[ADR-001](001-gateway-api-migration-and-app-level-metrics.md)）。AKS の Grafana ダッシュボードには Hubble の L7 HTTP メトリクスを使う L7 Flows ダッシュボードがある。しかし、ACNS のネットワークポリシーは FQDN モードで動いていたため L7 メトリクスが生成されず、ダッシュボードは空だった。HTTPChaos の観測を補うため、L7 の可観測性を導入する。

## Decision

- ACNS の Advanced Network Policies を L7 モードにする。L7 モードは FQDN による制限も含む。
- chaos-app への受信は Cilium の L7 ポリシーで、送信元ごとに必要な HTTP メソッドとパスだけを許可する。Gateway の Envoy からは外部に公開する API と health だけを、kubelet からは liveness と readiness だけを許可する。この許可から Hubble の L7 HTTP メトリクスを得る。
- 受信の許可は Cilium のポリシーに集約し、より広い L4 の Kubernetes NetworkPolicy を併用しない。L4 の許可が L7 のパス制限を迂回する経路になるためである。
- API はメトリクスの scrape エンドポイントを公開せず、その通信許可も設けない。metrics は [ADR-006](006-otlp-vendor-neutral-otel.md) の OTLP で送信する。
- 送信側の L7 HTTP 化は行わない。chaos-app の外部依存である Redis は HTTP ではなく、OTLP はノードのエージェントへ送るため、L7 HTTP の可視化の対象にならない。

## Consequences

- AKS の L7 Flows ダッシュボードに、HTTP のステータス、メソッド、レイテンシが表示される。
- HTTPChaos 実験中のリクエスト結果を、chaos-app の Pod が受信したトラフィックについてクラスタ側で観測できる。Envoy 層で注入した障害の観測を完全には補えない。
- ポリシーに一致しないリクエストは拒否され、意図しないパスへのアクセスも防ぐ。
- L7 ポリシーの対象となる通信は Cilium の Envoy を経由するため、レイテンシとリソースのコストが増える。パスを追加するたびにポリシーを更新する必要がある。
- FQDN モードは HTTP の L7 ルールを拒否するため、L7 モードの有効化が L7 ポリシーの適用より先に必要になる。適用順序と確認方法は [可観測性ガイド](../observability.md#エンドポイントと-l7-policy) を参照する。

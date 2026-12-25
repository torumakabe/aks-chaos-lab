# ADR-002: コンテナーネットワークログ（ACNS 保存ログ）の導入

## Status

Accepted

ACNS の L7 ポリシーを Istio と併用できないという前提は、[ADR-007](007-acns-l7-observability.md) で変更した。L7 フローログを保存の対象外とする判断は引き続き有効とする。

## Context

AKS のコンテナーネットワークログが 2026 年 3 月に GA した。本プロジェクトは ACNS と Cilium を有効にしており、前提条件を満たす。NetworkChaos や DNSChaos の実験では、ネットワークフローの可視性が不足していた。

## Decision

- ACNS の保存ログモードを採用し、対象 Pod、プロトコル、判定を Kubernetes のカスタムリソースで宣言する。Hubble のオンデマンド観測は、証明書の準備が煩雑で、リアルタイム観測の必要性も低いため採用しない。
- フローログを Log Analytics に送り、長期保存と KQL による分析を可能にする。ノード上のログだけでは、Chaos 実験後の事後分析に不便なためである。
- 記録対象は Chaos 実験の対象となるアプリ Pod に限定し、ログ量とコストを抑える。
- L7 フローログは保存の対象外とする。Istio と併用したときの L7 保存ログの挙動を確認していないためである。

## Consequences

- NetworkChaos と DNSChaos の実験中のネットワークフローを Log Analytics で検索でき、Envoy 層で注入される障害の観測をネットワーク層から補える。
- 保存ログのカスタムリソースはプレビュー表記の API であり、GA 時に変更され得る。
- Log Analytics への収集量に応じてコストが増える。対象 Pod の限定で抑える。

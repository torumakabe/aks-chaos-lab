# ADR-001: マネージド NGINX から Gateway API (App Routing Istio) への移行とアプリ層メトリクスの採用

## Status

Accepted

当初採用したアプリ層メトリクスによる監視は、[ADR-004](004-envoy-gateway-metrics-for-slo.md) で Gateway 層のメトリクスに置き換えた。Gateway API への移行の判断は引き続き有効とする。

## Context

AKS Web Application Routing のマネージド NGINX 実装は 2026 年 11 月にサポートが終了する。後継の Gateway API ベースの App Routing（Istio meshless）へ移行し、イングレス層の構成とネットワーク制御を設計し直す必要があった。

## Decision

- AKS マネージドの App Routing Istio の GatewayClass を使う。AKS が Gateway の HPA と PDB を管理するためである。自前で Istio Gateway を運用する案は、管理コストが大きいため採用しない。
- Gateway の有効化は IaC で管理し、IaC の管理外にある CLI 操作に依存しない。
- Gateway の Envoy Pod は Gateway と同じ namespace に配置されるため、Envoy Pod からの通信許可は同じ namespace 内の Pod 選択で表す。NGINX のときの別 namespace を前提とする許可方式は使わない。

## Consequences

- マネージド NGINX のサポート終了前に後継機能へ移行できる。
- HTTPChaos は Envoy 層で障害を注入するため、障害はアプリに届く前に発生し、アプリ側のテレメトリには現れない。観測には Gateway 層のメトリクス（[ADR-004](004-envoy-gateway-metrics-for-slo.md)）と外部クライアントの結果を使う。

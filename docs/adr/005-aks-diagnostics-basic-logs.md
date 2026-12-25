# ADR-005: AKS 診断ログの Basic テーブル収集

## Status

Accepted

## Context

AKS のコントロールプレーンの診断ログを収集していなかった。Chaos 実験とトラブルシューティングでは、コントロールプレーンの挙動を事後に分析する必要がある。一方、診断ログは量が大きく、Analytics プランで収集するとインジェストコストが高くなる。

Log Analytics のリソース固有テーブル（AKSAuditAdmin、AKSControlPlane）は Basic プランに対応し、Analytics プランよりインジェスト単価が低い。診断ログは主に事後調査で使うため、取り込みコストを抑えられる Basic プランを選ぶ。

## Decision

- AKSAuditAdmin と AKSControlPlane をリソース固有テーブルで収集し、Basic プランにする。Basic プランに対応しない AzureDiagnostics テーブルへの送信は使わない。
- 参照系を含む全操作の監査ログ（AKSAudit）は、データ量が大きいため収集しない。変更操作だけの監査ログで足りると判断した。
- コントロールプレーンのログカテゴリはすべて有効にする。

## Consequences

- インジェストコストを抑えながら、コントロールプレーンの挙動を事後に確認できる。
- [Basic テーブルの通常クエリ](https://learn.microsoft.com/azure/azure-monitor/logs/basic-logs-query#considerations)の対象は直近 30 日間である。長期保持したデータは検索ジョブで調べる。Basic プランのログアラートは [Simple Log Alerts](https://learn.microsoft.com/azure/azure-monitor/logs/data-platform-logs#table-plans) に限られる。
- 全操作の監査ログが必要になった場合は、同じ方式で追加できる。

# ADR-006: Application Insights OTLP 統合とベンダー非依存 OTel 計装への移行

## Status

Accepted

## Context

API のテレメトリは Azure Monitor 固有の OpenTelemetry ディストロを使い、Application Insights の接続文字列で直接送信していた。この構成では、API のテレメトリ送信が Azure Monitor 固有の SDK と接続文字列に依存する。

AKS App Monitoring は、OTLP/HTTP で受け取った traces、metrics、logs を Application Insights に転送する。AKS の注入設定と admission webhook を使えば、Pod に OTLP の送信先を注入できる。アプリケーションは標準の OpenTelemetry SDK と OTLP exporter だけを使えばよい。

## Decision

- Azure Monitor 固有のディストロを使わず、標準の OpenTelemetry SDK と OTLP/HTTP exporter を使う。
- SDK の自動注入は使わず、アプリケーション側の手動計装を維持する。
- Application Insights の接続情報は AKS App Monitoring の注入設定にだけ渡す。API のアプリ設定と API のコードは接続文字列を持たず、参照もしない。admission webhook が Pod の環境に接続文字列を追加することは基盤による注入の範囲であり、違反としない。
- 注入設定は、注入対象のアプリより先に作成する。Pod の admission 時点で注入設定が存在しないと、OTLP の送信先が注入されないためである。
- Application Insights の OTLP の要件に合わせ、metrics は Delta temporality で送信する。
- アプリケーションログは、アプリ専用の logger 配下だけを OTLP で送信する。

## Consequences

- API のテレメトリ送信は Azure Monitor 固有の SDK から切り離され、Azure 以外の OpenTelemetry Collector にも接続しやすくなる。他の Azure サービスを使うための SDK はこの判断の対象外とする。
- API から Application Insights への直接の通信許可は不要になる。
- AKS App Monitoring の OTLP の経路はプレビューであり、破壊的変更の可能性をラボの制約として受け入れる。
- OTLP 対応の Application Insights と Azure Monitor Workspace は Azure が管理するリソースグループを作成し、その名前は指定できない。命名と削除順序の制約は [ワークアラウンド](../workarounds.md) と [デプロイ文書](../deployment.md) に置く。
- request telemetry の診断方法は [可観測性ガイド](../observability.md#アプリケーション-trace-と-request-telemetry)、OTLP logs の対象と Python Logs SDK の成熟度は [OTLP logs](../observability.md#otlp-logs) に置く。

# ADR-012: Azure Functions direct probe を Azure Monitor SLI の正本にする

## Status

Accepted

[ADR-011](011-external-availability-sli-publisher.md) を置き換える。Latency の good の判定は [ADR-014](014-histogram-bucket-latency-sli.md) で変更した。

## Context

ADR-011 では、Application Insights の availability test を外形の判定元とし、Azure Functions の publisher が結果を Prometheus のメトリクスに変換していた。本ラボは availability test の複数リージョンからの実行を主な価値としない。外形の判定元の独立性は、AKS の外で動く Azure Functions のタイマー実行でも満たせる。availability test と Log Analytics のクエリを中間層として維持する必要性は低い。

## Decision

- Azure Monitor SLI の Availability と Latency の判定元を、Azure Functions の publisher が直接実行する HTTP probe にする。availability test と Log Analytics のクエリは使わない。
- probe は公開 Gateway 経由で通常の API を呼び、結果を good と total のメトリクスとして Managed Prometheus に発行する。
- HTTP 2xx を Availability の good とし、HTTP エラー、タイムアウト、名前解決や TLS の失敗を含む、それ以外のすべての結果を bad とする。
- 分母は観測窓ごとに 1 件とする。publisher が停止して probe できなかった窓は、サービス状態を再現できないため、publisher の再開後に bad として計上する。停止中の検知は publisher の heartbeat の監視で行う（[ADR-009](009-azure-monitor-sli-and-prometheus-slo.md)）。
- 既存の SLI 定義との連続性を保つため、メトリクスの名前、ラベル、probe の識別名を ADR-011 から変えない。
- probe の HTTP 呼び出しをトレースし、trace context を伝搬して chaos-app の request と相関させる。SLI の判定元は Managed Prometheus に発行するメトリクスとする。
- publisher のストレージにはマネージド ID で接続し、公開アクセスを無効にする。

採用しない代替案は次のとおりである。

- **ADR-011 の availability test を使い続ける**: 変換用の publisher が結局必要で、複数リージョンからの実行を重視しないなら中間層が多い。
- **Application Insights の dependency telemetry を SLI の入力にする**: Azure Monitor SLI は Managed Prometheus のメトリクスだけを入力にできる。dependency telemetry は診断に使う。
- **AKS 内の合成トラフィックに戻す**: AKS クラスタの停止時に判定元も止まり、silent failure が再発する。

## Consequences

- availability test と Log Analytics への依存がなくなり、外形 SLI の構成要素が減る。
- publisher の HTTP 呼び出しと chaos-app の request を trace で相関できる。診断方法は [可観測性ガイド](../observability.md#アプリケーション-trace-と-request-telemetry) に置く。
- AKS クラスタの停止時も SLI は bad を受け取る。
- 複数リージョンからの実行は使わず、判定元の冗長性は Function App の実行基盤に依存する。
- publisher の停止期間は、再開後にサービスの停止と同じく SLI の低下として表れる。停止中は SLI に反映されないため、heartbeat のアラートで検知する。
- 観測窓あたり 1 件の probe が分母になるため、短時間の失敗の粒度は availability test の複数リージョン方式より粗い。

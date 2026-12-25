# ADR-014: Latency SLI のしきい値を bucket の選択で定義する

## Status

Accepted

[ADR-012](012-functions-direct-external-sli-probe.md) の Latency の good の判定を変更する。

## Context

ADR-012 では、publisher が Latency の good を「HTTP 2xx かつしきい値以下」と判定していた。この方式では、SLO のしきい値を変えるたびに Function App の再デプロイが必要になる。また、しきい値を変えても過去のメトリクスは旧しきい値の意味のまま残るため、評価期間をまたぐ SLO の解釈が難しくなる。

## Decision

Latency SLI は request-based のままとし、しきい値は publisher ではなく SLI の定義で決める。HTTP が成功し、かつレイテンシが選んだ bucket の上限以下の probe だけを good とする。HTTP の失敗と、probe できなかった観測窓は、応答時間にかかわらず bad として分母に含める。

- publisher は、レイテンシの bucket の上限値をラベルに持つ good メトリクスと、total メトリクスを発行する。
- SLI の定義は、しきい値と一致する bucket を等値条件のフィルタで選ぶ。
- このメトリクスは SLI の入力専用とし、汎用の Prometheus histogram としては扱わない。

採用しない代替案は次のとおりである。

- **publisher でしきい値を判定する**: しきい値の変更に Function App の再デプロイが必要になる。
- **bucket ごとに別のメトリクス名にする**: SLI のフィルタは不要になるが、メトリクス名と IaC の分岐が増え、教材として分かりにくい。
- **window-based の SLI でしきい値を表す**: Availability と Latency の構成が非対称になり、request-based の SLI の体系から外れる。

## Consequences

- SLO のしきい値は SLI の定義の変更だけで変えられ、Function App の再デプロイは不要になる。ただし、しきい値には publisher が発行する bucket の境界値しか使えない。
- bucket の追加や削除には publisher の再デプロイが必要になる。
- 分位点や平均の診断には Gateway の Envoy メトリクスを使う。
- SLI の API はプレビューで、フィルタの仕様と実装が一致しない時期があった（[Azure/azure-rest-api-specs#43415](https://github.com/Azure/azure-rest-api-specs/issues/43415)）。API のバージョンを更新するときは、フィルタの形式を確認する。
- メトリクスの意味と確認方法は [可観測性ガイド](../observability.md#アプリ信頼性-signal) に置く。

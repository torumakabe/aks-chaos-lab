# ADR-018: NAPをArm64 workloadの追加capacityに採用する

## Status

Accepted

NAP を既定で有効にする判断は [ADR-020](020-enable-node-auto-provisioning-by-default.md) で定めた。

## Context

Japan East で特定の VM SKU を割り当てられない場合にも、Arm64 の chaos-app を実行できる追加の容量が必要である。ノードは Ephemeral OS Disk を維持する。

AKS Standard では、Node Auto Provisioning（NAP）を有効にしても、従来型の System AgentPool が必要である。NAP は System AgentPool そのものを置き換えられないため、NAP だけでは AKS 全体の割り当ての耐性を確保できない。

一方、NAP は Standard_D4pds_v5 と Standard_D4pds_v6 を別々のノードとして作成できる。両 SKU は Ephemeral OS Disk の配置が異なるため、単一の multi-SKU AgentPool には混在できない。

## Decision

- AKS Standard で NAP を採用し、Arm64 の User workload の追加の容量を作成する。
- Arm64 の System AgentPool は固定の 2 台で維持し、System workload の容量は NAP へ移さない。
- NAP のノードは、Standard_D4pds_v5 または Standard_D4pds_v6、オンデマンド、Ephemeral OS Disk を条件とする。
- NAP と Cluster Autoscaler は併用しない。
- SKU の選択順序や、割り当て失敗時の別 SKU や別 zone への再試行は保証しない。
- NAP の容量の上限は費用の目安として設定する。上限の判定は結果整合のため、厳密な上限としては扱わない。
- ノードの統合は空のノードだけを対象とし、ノードの有効期限は設けない。自発的な中断は同時に 1 台までとする。
- NAP のリソースは、既存の配備順序の中の条件付きの手順で適用し、全体の実行方式を置き換えない。手順に失敗した場合は後続へ進めない。NAP を無効にしても、作成済みの NAP のリソースは自動で削除しない。

採用しない代替案は次のとおりである。

- **v5 と v6 を単一の multi-SKU AgentPool に入れる**: Ephemeral OS Disk の配置が異なるため混在できない。
- **System workload にも NAP を使う**: 必須の System AgentPool を減らせず、管理対象だけが増える。
- **Managed OS Disk に変更する**: Ephemeral OS Disk を維持する要件を満たさない。

## Consequences

- User workload には、v5 と v6 を追加の容量の候補として提供できる。
- 固定の System AgentPool の割り当て失敗には対応できず、別 SKU や別 zone への切り替えも保証されない。
- NAP のノードに独自の taint を設定しないため、条件が合う kube-system の Pod が NAP のノードに配置される可能性がある。
- 稼働中の workload を低い利用率だけを理由に移動しないため、余剰の容量が残る場合がある。
- 容量の上限は、急なスケールアウト時の一時的な超過を防がない。上限を引き上げる場合は、費用と subnet の IP への影響を確認する。
- 新しい NAP のノードでは、ログ収集エージェントの OTLP 受信の準備前に workload が起動し、最初のログが失われる場合がある。監査用途ではない起動時のログに限る制約として受け入れる。
- System AgentPool の固定費と、NAP の監視と障害調査の運用負荷が残る。

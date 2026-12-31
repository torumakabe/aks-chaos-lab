# ADR 一覧

Status 列は基本 Status の要約である。適用範囲は各 ADR 本文の Status 節と、そこから参照する後続 ADR で確認する。表記の扱いは [判断の変更と Status](README.md#判断の変更と-status) を参照する。

| 番号 | タイトル | Status | 作成日 |
|------|---------|--------|--------|
| 001 | [マネージド NGINX から Gateway API (App Routing Istio) への移行とアプリ層メトリクスの採用](001-gateway-api-migration-and-app-level-metrics.md) | Accepted (アプリ層メトリクスは ADR-004 で置換) | 2026-04-01 |
| 002 | [コンテナーネットワークログ（ACNS 保存ログ）の導入](002-container-network-logs.md) | Accepted | 2026-04-02 |
| 003 | [Container Insights データ収集プリセットの Custom 化](003-container-insights-custom-preset.md) | Accepted | 2026-04-03 |
| 004 | [Envoy Gateway メトリクスによる SLO/SLI signal 監視](004-envoy-gateway-metrics-for-slo.md) | Accepted | 2026-04-04 |
| 005 | [AKS 診断ログの Basic テーブル収集](005-aks-diagnostics-basic-logs.md) | Accepted | 2026-04-07 |
| 006 | [Application Insights OTLP 統合とベンダー非依存 OTel 計装への移行](006-otlp-vendor-neutral-otel.md) | Accepted | 2026-04-10 |
| 007 | [ACNS Advanced Network Policies の L7 化と Cilium L7 HTTP 可観測性の導入](007-acns-l7-observability.md) | Accepted | 2026-04-17 |
| 008 | [AKS ノード OS を Ubuntu 24.04 に明示的に固定する](008-node-os-ubuntu2404.md) | Accepted | 2026-04-24 |
| 009 | [Azure Monitor SLI と Prometheus operational alerts の役割分担](009-azure-monitor-sli-and-prometheus-slo.md) | Accepted | 2026-05-01 |
| 010 | [AKS Automatic は本リポジトリで非サポート (Deployment Safeguards が chaos-mesh と非互換)](010-aks-automatic-unsupported-due-to-deployment-safeguards.md) | Accepted | 2026-05-06 |
| 011 | [外形 availability test を Azure Monitor SLI の正本にする](011-external-availability-sli-publisher.md) | Superseded by ADR-012 | 2026-05-19 |
| 012 | [Azure Functions direct probe を Azure Monitor SLI の正本にする](012-functions-direct-external-sli-probe.md) | Accepted (Latency の判定は ADR-014 で変更) | 2026-05-20 |
| 013 | [uv workspace でツーリングを統一しつつデプロイ単位は分離維持](013-uv-workspace-unified-tooling.md) | Accepted | 2026-05-21 |
| 014 | [Latency SLI のしきい値を bucket の選択で定義する](014-histogram-bucket-latency-sli.md) | Accepted | 2026-05-21 |
| 015 | [Azure リソース名への resourceToken サフィックス付与ルール](015-resource-token-suffix-naming.md) | Accepted | 2026-06-28 |
| 016 | [Azure Chaos Studio Workspace の採用](016-azure-chaos-studio-workspace-adoption.md) | Rejected | 2026-07-16 |
| 017 | [管理対象環境向け approved-index 変換フロー (ADR-013 の一部を amend)](017-approved-index-conversion-for-managed-environments.md) | Superseded by ADR-024 | 2026-08-08 |
| 018 | [NAPをArm64 workloadの追加capacityに採用する](018-adopt-aks-node-auto-provisioning-for-arm64-capacity.md) | Accepted | 2026-08-21 |
| 019 | [AKS Local DNS を既定で採用する](019-adopt-aks-local-dns.md) | Accepted | 2026-09-07 |
| 020 | [Node Auto Provisioning を既定で有効にする](020-enable-node-auto-provisioning-by-default.md) | Accepted | 2026-09-09 |
| 023 | [開発端末に新しい版を要求する更新を公開から 7 日経過した版に限る](023-python-release-cooldown.md) | Accepted | 2026-09-22 |
| 024 | [Python 依存の取得元と同期を明示的に管理する](024-explicit-python-registry-sync.md) | Accepted | 2026-10-12 |
| 025 | [Azure SRE Agent の診断とレビュー型アラート対応を opt-in で導入する](025-azure-sre-agent-diagnostics-and-alert-response.md) | Accepted (削除の扱いは ADR-026 で変更) | 2026-10-19 |
| 026 | [Deployment Stacks でインフラの削除を管理する](026-manage-infrastructure-with-deployment-stacks.md) | Accepted | 2026-10-24 |
| 027 | [AKS Standard に Deployment Safeguards を段階的に導入する](027-adopt-aks-deployment-safeguards.md) | Accepted | 2026-11-19 |
| 028 | [eBPF ホストルーティングを既定で有効にする](028-enable-ebpf-host-routing-by-default.md) | Accepted | 2026-12-30 |

021 と 022 は ADR の作成基準を満たさないため削除した。番号は再利用しない。

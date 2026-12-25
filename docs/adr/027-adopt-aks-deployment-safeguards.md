# ADR-027: AKS Standard に Deployment Safeguards を段階的に導入する

## Status

Accepted

## Context

本プロジェクトは AKS Standard 上で Chaos Mesh を使う。Chaos Mesh に必要な特権の設定は Pod Security Standards（PSS）の Baseline と競合する。Deployment Safeguards の適用範囲を定め、既存の workload と Chaos 実験への影響を確認してから拒否モードに移る必要がある。

[ADR-010](010-aks-automatic-unsupported-due-to-deployment-safeguards.md) の、AKS Automatic をサポートしない判断は引き続き有効とする。

## Decision

- AKS Standard に Deployment Safeguards を導入し、既定のレベルを Warn、PSS を Baseline にする。
- Chaos Mesh を配置する namespace を Deployment Safeguards の対象から除外する。実験の対象となるアプリの namespace は適用の対象とする。
- 本 ADR と Deployment Safeguards の導入を含む Pull Request のマージ時刻から 7 日間（168 時間）を、Warn のチェック期間とする。
- チェック期間中の既存 workload の警告と Chaos 実験への影響を確認し、期間の終了後に、その結果を基準として Enforce の有効化を判断する。警告が未解消の場合、警告の収集や確認が不十分な場合、Chaos 実験への影響の確認が不十分な場合は、Warn を維持して調査または修正する。期間の経過だけで Enforce にはしない。
- 導入直後から Enforce にする案は、確認前に既存 workload の作成や更新が拒否され得るため採用しない。

## Consequences

- Warn で既存 workload の警告と Chaos 実験への影響を確認してから、拒否モードへの移行を判断できる。確認手順は [デプロイ文書](../deployment.md#aks-deployment-safeguards) を参照する。
- Chaos Mesh の namespace は Deployment Safeguards の警告と拒否の対象外となる。
- チェック期間中の観測は、すべての操作の安全性を保証しない。

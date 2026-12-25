# ADR-016: Azure Chaos Studio Workspace の採用

## Status

Rejected

## Context

Azure Chaos Studio に Workspace が導入され、従来の実験は classic experiments に分類された。本リポジトリでは、AKS の Chaos Mesh の PodChaos を維持したまま、実験の管理を Workspace の Scenario と Configuration へ移行できるかを検討した。

移行には、Workspace が PodChaos を代替する Action をサポートし、その Action を IaC で定義できる正式な識別子を Microsoft が公開している必要がある。現時点では、どちらも提供されていない。

## Decision

Azure Chaos Studio Workspace を採用せず、AKS の Chaos Mesh の PodChaos には classic experiments を使い続ける。

Microsoft が、PodChaos を代替する Workspace の Action と、その正式な識別子を公開した場合に再検討する。

## Consequences

- Workspace に関する構成を本リポジトリに追加しない。
- PodChaos を含む classic experiments の構成と運用を維持する。

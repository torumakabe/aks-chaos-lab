# ADR-008: AKS ノード OS を Ubuntu 24.04 に明示的に固定する

## Status

Accepted

## Context

AKS のノードは OS SKU を明示しておらず、AKS の既定に従って Ubuntu 22.04 で稼働していた。Microsoft は AKS の Ubuntu 22.04 について、2027 年 6 月 30 日にサポートとセキュリティ更新を終了し、2028 年 4 月 30 日にノードイメージを削除すると発表している（[Upgrade OS versions in AKS](https://learn.microsoft.com/azure/aks/upgrade-os-version)）。

既定の OS SKU のままでは、Kubernetes 1.35 以上へ上げるまで Ubuntu 24.04 に移行しない。Ubuntu 24.04 を指定する OS SKU は Kubernetes 1.32 から 1.38 で使えるため、この範囲では Kubernetes のバージョンと独立して移行できる。このラボでは、OS と Kubernetes の変更のリスクを別々に評価したい。

## Decision

ノードの OS SKU に Ubuntu 24.04 を明示的に指定し、Kubernetes のアップグレードと独立して OS を移行する。

採用しない代替案は次のとおりである。

- **既定の OS SKU のまま待つ**: OS の移行時期が Kubernetes のアップグレードに結びつく。
- **Azure Linux 3 へ移行する**: OS の更新とディストリビューションの変更を同時に行うことになり、範囲が大きすぎる。
- **変更しない**: サポート終了後に強制的な移行が必要になり、計画的に運用できない。

## Consequences

- サポート終了前に、サポート中の OS だけに依存する状態になる。
- 対応する Kubernetes のバージョンの範囲内で、OS と Kubernetes を別々に移行でき、それぞれのリスクと切り戻しの要否を個別に判断できる。
- Kubernetes 1.39 以降へ上げる前に、OS SKU を見直す必要がある。
- 適用時にノードが置き換わる。
- kernel や glibc の更新により、ノードで特権動作するコンポーネントに互換性の影響が出る可能性がある。本リポジトリのノードレベルのコンポーネントは、Microsoft が 24.04 対応を示すマネージドコンポーネントと Chaos Mesh に限られるため、影響は低いと判断した。

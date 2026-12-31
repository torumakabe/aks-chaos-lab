# ADR-028: eBPF ホストルーティングを既定で有効にする

## Status

Accepted

## Context

ACNS の [eBPF ホストルーティング](https://learn.microsoft.com/azure/aks/container-network-performance-ebpf-host-routing)を使うと、Pod 通信がホスト側の netfilter を通らなくなり、別ノード間の Pod 通信の遅延とスループットが改善する。このラボは Azure CNI powered by Cilium、ACNS、Ubuntu 24.04 を使っており、有効化の要件を満たす。

## Decision

- eBPF ホストルーティングを既定で有効にする。明示的に無効にして切り戻せるようにする。
- 環境ごとの opt-in にとどめる案は採用しない。このラボはホスト側の iptables に依存する機能を使っておらず、有効化による負の影響は小さいと判断した。Pod 間通信の改善を既定の構成で得られる。
- 有効化しても、ACNS の可観測性と L7 ポリシーは維持する。
- System ノードプールの更新方式は BlueGreen を既定のまま維持する。ホストルーティングの切り替えに必要な一時的な Rolling への変更は、回避策として扱う。

## Consequences

- 設定はクラスター単位で、ノードプール単位では切り替えられない。
- 有効中はホスト側の iptables ルールが迂回され、新しいルールの追加も AKS に阻止される。ホストの iptables に依存する機能を追加する場合は、この判断を見直す。
- 既存環境が既定値に移行するときや無効化するときは、ノードの再イメージ化を伴う。System ノードプールが BlueGreen の環境では直接切り替えられないため、[D-20](../workarounds.md#d-20-bluegreen-では-ebpf-ホストルーティングを切り替えられない) の手順を使う。
- 設定方法は [デプロイ文書の eBPF ホストルーティング節](../deployment.md#ebpf-ホストルーティング) を参照する。

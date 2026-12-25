# ADR-020: Node Auto Provisioning を既定で有効にする

## Status

Accepted

## Context

ラボの標準構成を Node Auto Provisioning（NAP）の利用とし、NAP の有効化を指定していない環境でも標準構成を再現できるようにする。

NAP が有効な環境で、配備に使う環境設定に有効化の指定がなかったため、既定の無効が適用され、NAP の無効化が要求されて配備の差分確認が止まった。既定を無効のままにすると、標準構成を再現するたびに明示的な有効化が必要になる。

## Decision

- NAP の有効化を指定していない場合は NAP を有効にする。IaC の既定値と配備手順で、指定がない場合の扱いを一致させる。
- 明示的に無効を指定した場合だけ無効にする。不正な値や、対象の環境を特定できない場合は後続へ進めない。
- [ADR-018](018-adopt-aks-node-auto-provisioning-for-arm64-capacity.md) の他の判断は維持する。

## Consequences

- 指定がなくても、NAP を利用する標準構成で構築できる。
- 指定がない既存の非 NAP 環境も、次の配備で NAP が有効になる。従来の構成を保つには、明示的に無効を指定する必要がある。
- 無効にしても既存の NAP のリソースは残り、撤去は別に行う必要がある。手順は [デプロイ文書の NAP 節](../deployment.md#node-auto-provisioning) を参照する。

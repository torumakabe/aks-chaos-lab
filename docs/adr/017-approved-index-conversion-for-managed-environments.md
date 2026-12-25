# ADR-017: 管理対象環境向け approved-index 変換フロー (ADR-013 の一部を amend)

## Status

Superseded by [ADR-024](024-explicit-python-registry-sync.md)

## Context

public PyPI に直接接続できず、組織が承認した package index の使用を必須とする管理対象環境では、public PyPI を取得元とする lock をそのまま使って同期できない。

## Decision

- public PyPI を取得元とする lock を唯一の参照元として維持し、管理対象環境では、その lock と同じ hash の artifact を承認済み index から取得する。
- 取得元を自動で切り替えない。
- コンテナの build と、build した API の成果物のデプロイも、承認済み index を使う環境に対応させる。

## Consequences

- 管理対象環境でも public の lock と同じ依存を再現できる。承認済み index が同じ artifact を提供できない場合は同期に失敗する。
- 同期を task ごとに行う方式は、状態と実行経路を増やした。ADR-024 で同期を明示的な操作にまとめ、有効な判断も ADR-024 に統合した。

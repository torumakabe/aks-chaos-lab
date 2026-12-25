# ADR-013: uv workspace でツーリングを統一しつつデプロイ単位は分離維持

## Status

Accepted

依存の取得元と同期の方法は [ADR-024](024-explicit-python-registry-sync.md) に従う。

## Context

リポジトリには、FastAPI のコンテナ、Azure Functions の publisher、運用スクリプトの 3 つの Python コードがあり、lint、型検査、テストの設定と実行がそれぞれに重複していた。一方、コンテナと Functions のデプロイ単位は独立させる方針である（[ADR-009](009-azure-monitor-sli-and-prometheus-slo.md)、[ADR-012](012-functions-direct-external-sli-probe.md)）。

## Decision

- uv workspace を採用し、lint、型検査、テストのツールと開発用の依存を統一する。設定が異なるテストの設定だけは各パッケージに残す。
- lock はリポジトリで 1 つにする。
- デプロイの成果物は、コンテナと Functions で分けたまま、それぞれ自分の依存だけを含める。
- Functions の配備に使う依存の一覧は workspace とは別に持ち、workspace の依存との一致を検査で保証する。
- 運用スクリプトも workspace の開発環境のツールで検査する。

採用しない代替案は次のとおりである。

- **1 つのパッケージにまとめる**: コンテナと Functions の成果物を最適化できず、コールドスタートに悪影響がある。デプロイ単位の分離とも整合しない。
- **現状を維持する**: 設定の重複と、パッケージをまたいだ設定の流用が残る。

## Consequences

- ツールの設定が 1 か所にまとまり、開発環境の準備が単純になる。
- Functions の配備用の依存一覧と workspace の依存は二重に管理され、検査で一致を保つ必要がある。

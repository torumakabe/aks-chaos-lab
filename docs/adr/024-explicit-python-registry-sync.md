# ADR-024: Python 依存の取得元と同期を明示的に管理する

## Status

Accepted

[ADR-017](017-approved-index-conversion-for-managed-environments.md) を置き換える。

## Context

本リポジトリは public GitHub repository であり、public PyPI を使える利用者を主な対象とする。一方、public PyPI に直接接続できず、組織が承認した private index を使う必要がある利用者も支援する。

uv の lock は取得元の registry と artifact の URL を記録するため、同じ lock をそのまま別の registry に対して使えない。以前は、同期を task ごとに暗黙に行い、private index 用の再構築、プロセス間の排他、lock の限定的な修復を task とレビューの処理に分散させていた。

## Decision

- public PyPI を取得元とする lock を、Python 依存の唯一の参照元とする。管理対象環境専用の lock は持たない。
- 取得元は public PyPI を既定とし、private index は利用者の設定で 1 つだけ明示的に選ぶ。接続の可否から取得元を推測しない。設定が曖昧または不正な場合は同期の前に停止する。public と private のどちらにも自動で切り替えない。
- 依存の同期は、public と private に共通の明示的な操作だけで行う。CI も検査の前に同じ操作を使う。task、レビュー、編集後の hook は同期も lock の修復も行わない。task は同期が完了した環境で実行し、同期は仮想環境を作り直すことがあるため、同じ worktree で同期と task を並行して実行しない。
- public の同期は lock を変更せず、利用者の uv の設定に影響されない。
- private の同期は、public の lock を読み取り専用で検査し、lock と同じ hash の artifact だけを private index から取得する。同期の前後で lock が変わった場合は失敗とする。private index が同じ artifact を提供できない場合も失敗とする。
- private index の認証情報は、private のインストール処理にだけ渡す。生成物、lock、ログに残さず、失敗時の出力にも index の URL と認証情報を含めない。
- lock の検査は読み取り専用とする。不正な lock は自動で修復せずに停止する。lock の更新は、public PyPI を使い、読み取り専用の成果物を返す GitHub Actions のワークフローで生成し、bot に書き込み権限を与えない。
- API のコンテナの build も選択した取得元を使える。管理対象環境の build では、取得元の設定を build の secret として渡し、公開の CI には渡さない。取得元の違いを build のキャッシュの区別に含める。
- 管理対象環境で build した API の成果物は、一意な参照でデプロイに明示的に渡し、デプロイ後に稼働中のコンテナと一致することを確認する。照合の対象は単一の Arm64 の build に限る。
- Functions の publisher の配備用の依存は、remote build を使わず、選択した取得元からローカルで準備する。
- public PyPI を使わない環境では、public PyPI を使う通常の全体デプロイを開始前に止める。この制限は Python package の取得元だけを対象とし、コンテナイメージと Helm chart の取得元は扱わない。

採用しない代替案は次のとおりである。

- **管理対象環境専用の lock を持つ**: 参照元が二重になる。
- **private index を参照元にする、または public へ切り替えて取得する**: 公開利用者に組織固有の設定を課すか、管理対象環境の制約を回避することになる。
- **取得元ごとに利用者が異なる操作を選ぶ**: 操作が重複し、利用者に取得元の判断を求める。
- **接続に失敗したら別の取得元を試す**: 利用方針と異なる取得元への通信が起き得る。
- **task ごとの自動同期を維持する**: 明示的な同期と比べて、状態と実行経路が増える。
- **不正な lock を自動で修復する**: 差分を推測して lock を書き換える複雑さが残る。
- **最新の成果物を暗黙に選んでデプロイする**: デプロイ対象が見えない状態に依存する。
- **成果物の digest 固定や署名**: 将来の不変性や出自の証明は今回の対象外であり、公開と適用の範囲を広げる。

## Consequences

- 利用者は取得元にかかわらず同じ同期の操作を使う。設定がなければ public PyPI を使い、到達できない場合は明示的に失敗する。
- private の同期には、lock を hash 固定の一時的な依存一覧に変換する処理が残る。uv が同じ lock を複数の index で、hash の検証、private だけの通信、切り替えの禁止、認証情報の秘匿を満たして使えるようになれば、この変換処理を削除できる。
- 実際の private registry の認証と artifact の配布状況は、ローカルのテストでは保証できない。
- 成果物の同一性はデプロイ後の確認時点だけを対象とし、その後の外部操作による上書きまでは保証しない。

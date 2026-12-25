# ADR-010: AKS Automatic は本リポジトリで非サポート (Deployment Safeguards が chaos-mesh と非互換)

## Status

Accepted

この判断の時点では、AKS Automatic で namespace を Deployment Safeguards の対象から除外できなかった。現在は [除外できる](https://learn.microsoft.com/azure/aks/deployment-safeguards#excluding-namespaces)。[ADR-027](027-adopt-aks-deployment-safeguards.md) で AKS Standard に Deployment Safeguards を段階的に導入し、その結果をもとに AKS Automatic の適用可否を判断する。それまでは本 ADR の判断を維持する。

## Context

本リポジトリの中核機能は AKS 上の Chaos Engineering である。Azure Chaos Studio の AKS 向け fault は Chaos Mesh のリソースを作成して実験を実行するため、すべての実験が Chaos Mesh に依存する。Chaos Mesh の chaos-daemon は各ノードで特権コンテナとして動作し、Pod Security Standards（PSS）の Baseline が許可しない capability と、ホストのパスのマウントを必要とする。

AKS Automatic は [Deployment Safeguards](https://learn.microsoft.com/azure/aks/deployment-safeguards) と Baseline PSS を強制し、無効にできない。判断の時点では namespace を除外する操作も拒否された。chaos-daemon の capability や特権を外すと fault を注入できず、Helm chart の設定で回避する方法もない。AKS Automatic 上での構築では、Chaos Mesh の導入が admission で拒否されることを確認した。

## Decision

AKS Automatic を本リポジトリでサポートしない。AKS の構成として AKS Standard だけを選べるようにし、AKS Automatic を指定した場合は、クラスタの作成前にテンプレートの検証で失敗させる。

採用しない代替案は次のとおりである。

- **AKS Automatic を選べるまま、警告だけを追加する**: AKS を作成した後の Chaos Mesh の導入で初めて失敗し、時間とコストが無駄になる。選べる構成が動かない矛盾も残る。
- **Chaos Mesh を fork し、Microsoft の認定イメージに置き換える**: ラボの範囲を大きく超え、保守もできない。
- **Azure Chaos Studio の VM Scale Set の fault に切り替える**: AKS Automatic は VM Scale Set を利用者に公開しないため、対象にできない。

## Consequences

- 動く構成だけを選べるようになり、誤った設定は高価なリソースの作成前に失敗する。
- AKS Automatic 専用の構成と分岐が不要になる。
- AKS Automatic の運用簡素化の利点は得られない。
- Chaos Mesh が AKS の信頼済みアドオンになる、または AKS Automatic が第三者の DaemonSet に必要な権限を許可するようになった場合は、本 ADR を見直す。

targetScope = 'subscription'

@description('Deployment location')
param location string = 'japaneast'

@description('Workload/application name (used for resource naming)')
param appName string = 'aks-chaos-lab'

@description('Environment name (e.g., dev, test, prod)')
param environment string = 'dev'

@description('AKS node VM size')
param nodeVmSize string = 'Standard_D4pds_v6'

@description('Enable AKS Node Auto Provisioning for user workload capacity')
param enableNodeAutoProvisioning bool = true

@description('Local DNS mode for System and Node Auto Provisioning nodes')
@allowed([
  'Disabled'
  'Required'
])
param localDnsMode string = 'Required'

@description('ACNS eBPF host routing mode')
@allowed([
  'None'
  'BpfVeth'
])
param ebpfHostRoutingMode string = 'BpfVeth'

@description('Upgrade strategy for the AKS System node pool')
@allowed([
  'BlueGreen'
  'Rolling'
])
param systemNodeUpgradeStrategy string = 'BlueGreen'

@description('Virtual network address prefix')
param vnetAddressPrefix string = '10.10.0.0/16'

@description('AKS subnet address prefix')
param aksSubnetPrefix string = '10.10.1.0/24'

@description('Private Endpoint subnet address prefix')
param peSubnetPrefix string = '10.10.2.0/24'

@description('AKS API Server subnet address prefix')
param aksApiSubnetPrefix string = '10.10.3.0/28'

@description('Function App Flex Consumption subnet address prefix')
param functionSubnetPrefix string = '10.10.4.0/26'

@description('Kubernetes version for AKS (x.y or x.y.z).')
param kubernetesVersion string = '1.36'

@description('AKS SKU mode. Only "Base" is supported in this repository (see ADR-010: AKS Automatic is incompatible with chaos-mesh due to AKS Automatic Deployment Safeguards).')
@allowed([
  'Base'
])
param aksSkuName string = 'Base'

@description('AKS Deployment Safeguards level. Start with Warn and use Enforce after validation.')
@allowed([
  'Warn'
  'Enforce'
])
param aksSafeguardsLevel string = 'Warn'

@description('Create Azure Monitor Workspace for Managed Prometheus (recommended)')
param enablePrometheusWorkspace bool = true

@description('Deploy Prometheus recording rules (Linux/UX) into AMW')
param enablePrometheusRecordingRules bool = true

@description('Deploy Azure Monitor SLI resources for the chaos app. Requires Service Group permissions at the tenant root or specified parent service group.')
param enableAzureMonitorSli bool = false

@description('Deploy external Azure Functions probe based SLI signals')
param enableExternalSliSignals bool = true

@description('External SLI probe scheme')
@allowed([
  'http'
  'https'
])
param externalSliProbeScheme string = 'http'

@description('External SLI probe path')
param externalSliProbePath string = '/'

@description('External SLI probe name. Defaults to the legacy availability test name shape to preserve SLI label continuity.')
param externalSliProbeName string = ''

@description('External SLI probe timeout in seconds')
@minValue(6)
param externalSliProbeTimeoutSeconds int = 10

@description('External SLI publisher aggregation window in seconds')
@minValue(60)
param externalSliPublisherWindowSeconds int = 60

@description('Maximum closed windows published by one external SLI timer invocation')
@minValue(1)
param externalSliMaxCatchupWindows int = 60

@description('Timer schedule for the external SLI publisher')
param externalSliPublisherCronSchedule string = '0 */1 * * * *'

@description('Earliest UTC time for external SLI publisher output. Defaults to deployment start to avoid backfilling pre-test windows.')
param externalSliSignalNotBeforeUtc string = utcNow()

@description('Principal ID allowed to upload the external SLI publisher deployment package. Defaults to the deployment principal.')
param externalSliDeploymentPrincipalId string = deployer().objectId

@description('Parent Service Group resource ID for Azure Monitor SLI. Leave empty to use the tenant root service group.')
param azureMonitorSliParentServiceGroupId string = ''

@description('Existing Service Group resource ID for Azure Monitor SLI. When set, Bicep uses this Service Group directly instead of creating a per-environment child Service Group.')
param azureMonitorSliServiceGroupResourceId string = ''

@description('Deploy Data Collection pipeline (DCR/DCE/DCRA) for Managed Prometheus')
param enablePrometheusPipeline bool = true

@description('Deploy Azure Chaos Studio experiments for AKS (Chaos Mesh)')
param enableChaosExperiments bool = true

@description('Deploy Container Insights Data Collection Rule and Association')
param enableContainerInsights bool = true

@description('Enable container network logs collection in Container Insights (ACNS + Cilium required)')
param enableContainerNetworkLogs bool = true

@description('Deploy AKS control plane diagnostic logs (AKSAuditAdmin, AKSControlPlane) with Basic table plan (ADR-005)')
param enableAksDiagnostics bool = true

@description('Deploy Azure SRE Agent for read-only diagnostics')
param enableSreAgent bool = false

@description('Grant Monitoring Contributor to the SRE Agent user-assigned managed identity for Azure Monitor alert handling.')
param enableSreAgentAzureMonitorIncidentIntegration bool = false

@description('Optional Azure SRE Agent region. Must match the base location for VNet integration.')
param sreAgentLocation string = ''
@description('Dedicated SRE Agent subnet prefix (/27 or larger)')
param sreAgentSubnetPrefix string = '10.10.5.0/27'

@description('Azure Agent Units (AAUs) limit for Azure SRE Agent active-flow usage')
@minValue(500)
@maxValue(1000000)
param sreAgentMonthlyAgentUnitLimit int = 10000

@description('Default model provider for Azure SRE Agent')
param sreAgentModelProvider string = 'MicrosoftFoundry'

@description('Default model name for Azure SRE Agent')
param sreAgentModelName string = 'Automatic'

@description('Container Insights data collection preset (All, LogsAndEvents, Custom)')
@allowed([
  'All'
  'LogsAndEvents'
  'Custom'
])
param containerInsightsPreset string = 'Custom'

@description('Custom streams for Container Insights (used when containerInsightsPreset is Custom). ADR-003: Perf and InsightsMetrics excluded (covered by Managed Prometheus).')
param containerInsightsStreams array = [
  'Microsoft-ContainerLog'
  'Microsoft-ContainerLogV2'
  'Microsoft-KubeEvents'
  'Microsoft-KubePodInventory'
  'Microsoft-ContainerInventory'
  'Microsoft-ContainerNodeInventory'
  'Microsoft-KubeNodeInventory'
]

@description('Action Group resource ID for alerts (optional, leave empty for lab use)')
param actionGroupId string = ''

@description('Chaos experiments namespace (Kubernetes)')
param chaosNamespace string = 'chaos-lab'

@description('Chaos experiments target label (app=)')
param chaosAppLabel string = 'chaos-app'

@description('Chaos experiments default duration - FALLBACK ONLY for discrete experiments')
param chaosDuration string = 'PT5M'

// Common
var abbrs = loadJsonContent('./abbreviations.json')
var resourceToken = toLower(uniqueString(subscription().id, appName, environment))
var tags = {
  'azd-env-name': environment
}
var resourceGroupName = '${abbrs.resourcesResourceGroups}${appName}-${environment}'
resource resourceGroup 'Microsoft.Resources/resourceGroups@2025-04-01' = {
  name: resourceGroupName
  location: location
  tags: tags
}

// Names (abbreviations-assisted following Azure CAF)
var virtualNetworkName = '${abbrs.networkVirtualNetworks}${appName}-${environment}'
var aksClusterName = 'aks-${appName}-${environment}'
var containerRegistryName = '${abbrs.containerRegistryRegistries}${resourceToken}'
var logAnalyticsWorkspaceName = '${abbrs.operationalInsightsWorkspaces}${appName}-${environment}-${resourceToken}'
var applicationInsightsName = '${abbrs.insightsComponents}${appName}-${environment}'
var azureMonitorWorkspaceName = 'amw-${appName}-${environment}'
var appAzureMonitorWorkspaceName = 'amw-app-${appName}-${environment}'
var redisEnterpriseName = '${abbrs.cacheRedis}${resourceToken}'
var chaosAppIdentityName = '${abbrs.managedIdentityUserAssignedIdentities}${appName}-chaos-app-${environment}'
var nodeResourceGroupName = '${resourceGroupName}-node'
var sreAgentName = 'sre-${appName}-${environment}'
var effectiveSreAgentLocation = empty(sreAgentLocation) || sreAgentLocation == 'none' ? location : sreAgentLocation
var serviceAccountNamespace = 'chaos-lab'
var serviceAccountName = 'chaos-app-sa'
var fleetName = 'fleet-${appName}-${environment}'

// Modules
module network './modules/network.bicep' = {
  name: 'network'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    vnetName: virtualNetworkName
    vnetAddressPrefix: vnetAddressPrefix
    aksSubnetPrefix: aksSubnetPrefix
    peSubnetPrefix: peSubnetPrefix
    aksApiSubnetPrefix: aksApiSubnetPrefix
    functionSubnetPrefix: functionSubnetPrefix
    resourceToken: resourceToken
    sreAgentSubnetPrefix: sreAgentSubnetPrefix
  }
}

module azmonitorCore './modules/azmonitor/core.bicep' = {
  name: 'azmonitorCore'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    logAnalyticsName: logAnalyticsWorkspaceName
    applicationInsightsName: applicationInsightsName
    appAzureMonitorWorkspaceName: appAzureMonitorWorkspaceName
  }
}

module sreAgent './modules/sre-agent.bicep' = if (enableSreAgent) {
  name: 'sreAgent'
  scope: resourceGroup
  params: {
    agentName: sreAgentName
    location: effectiveSreAgentLocation
    tags: tags
    logAnalyticsWorkspaceId: azmonitorCore.outputs.logAnalyticsId
    applicationInsightsResourceId: azmonitorCore.outputs.applicationInsightsId
    applicationInsightsAppId: azmonitorCore.outputs.applicationInsightsAppId
    deployerPrincipalId: deployer().objectId
    monthlyAgentUnitLimit: sreAgentMonthlyAgentUnitLimit
    modelProvider: sreAgentModelProvider
    modelName: sreAgentModelName
    enableAzureMonitorIncidentIntegration: enableSreAgentAzureMonitorIncidentIntegration
    subnetId: network.outputs.sreAgentSubnetId
  }
}

module sreAgentVault './modules/sre-agent-vault.bicep' = if (enableSreAgent) {
  name: 'sreAgentVault'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    vaultName: 'kvsregithub${resourceToken}'
    vnetId: network.outputs.vnetId
    privateEndpointSubnetId: network.outputs.peSubnetId
    workspaceId: azmonitorCore.outputs.logAnalyticsId
    agentPrincipalId: sreAgent!.outputs.systemAssignedPrincipalId
  }
}

module sreAgentMonitoringContributorRoleAssignment './modules/sre-agent-monitoring-role-assignment.bicep' = if (enableSreAgent && enableSreAgentAzureMonitorIncidentIntegration) {
  name: 'sreAgentMonitoringContributor-${environment}'
  params: {
    principalId: sreAgent!.outputs.userAssignedPrincipalId
  }
}

module azureMonitorWorkspace './modules/prometheus/workspace.bicep' = if (enablePrometheusWorkspace) {
  name: 'prometheus'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    workspaceName: azureMonitorWorkspaceName
  }
}

var prometheusWorkspaceResourceId = enablePrometheusWorkspace ? azureMonitorWorkspace!.outputs.workspaceId : ''
var enableExternalSliEffective = enableExternalSliSignals && enablePrometheusWorkspace && enablePrometheusPipeline
var enableAzureMonitorSliEffective = enableAzureMonitorSli && enableExternalSliEffective
var normalizedAzureMonitorSliParentServiceGroupId = azureMonitorSliParentServiceGroupId == 'none'
  ? ''
  : azureMonitorSliParentServiceGroupId
var normalizedAzureMonitorSliServiceGroupResourceId = azureMonitorSliServiceGroupResourceId == 'none'
  ? ''
  : azureMonitorSliServiceGroupResourceId
var useExistingAzureMonitorSliServiceGroup = !empty(normalizedAzureMonitorSliServiceGroupResourceId)
var azureMonitorSliServiceGroupNameBase = 'sg-${appName}-${environment}-${resourceToken}'
var azureMonitorSliServiceGroupName = substring(
  azureMonitorSliServiceGroupNameBase,
  0,
  min(90, length(azureMonitorSliServiceGroupNameBase))
)
var azureMonitorSliEffectiveParentServiceGroupId = empty(normalizedAzureMonitorSliParentServiceGroupId)
  ? '/providers/Microsoft.Management/serviceGroups/${tenant().tenantId}'
  : normalizedAzureMonitorSliParentServiceGroupId
var azureMonitorSliEffectiveServiceGroupName = useExistingAzureMonitorSliServiceGroup
  ? last(split(normalizedAzureMonitorSliServiceGroupResourceId, '/'))
  : azureMonitorSliServiceGroupName
var azureMonitorSliEffectiveServiceGroupId = useExistingAzureMonitorSliServiceGroup
  ? normalizedAzureMonitorSliServiceGroupResourceId
  : tenantResourceId('Microsoft.Management/serviceGroups', azureMonitorSliServiceGroupName)
var azureMonitorWorkspaceManagedResourceGroupName = 'MA_${azureMonitorWorkspaceName}_${location}_managed'
var azureMonitorSliIdentityName = '${abbrs.managedIdentityUserAssignedIdentities}${appName}-sli-${environment}'
var azureMonitorAvailabilitySliName = 'availability-${resourceToken}'
var azureMonitorLatencySliName = 'latency-${resourceToken}'
var defaultExternalSliProbeNameBase = 'avail-${appName}-${environment}-${resourceToken}'
var defaultExternalSliProbeName = substring(
  defaultExternalSliProbeNameBase,
  0,
  min(64, length(defaultExternalSliProbeNameBase))
)
var effectiveExternalSliProbeName = empty(externalSliProbeName) ? defaultExternalSliProbeName : externalSliProbeName
var normalizedExternalSliProbePath = startsWith(externalSliProbePath, '/')
  ? externalSliProbePath
  : '/${externalSliProbePath}'
var externalSliProbeUrl = '${externalSliProbeScheme}://${network.outputs.fqdn}${normalizedExternalSliProbePath}'

module prometheusPipeline './modules/prometheus/pipeline.bicep' = if (enablePrometheusWorkspace && enablePrometheusPipeline) {
  name: 'prometheusPipeline'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    prometheusWorkspaceId: prometheusWorkspaceResourceId
    aksId: aksCluster.outputs.aksId
    nameSuffix: '${appName}-${environment}'
  }
}

module prometheusRecordingRules './modules/prometheus/recording-rules.bicep' = if (enablePrometheusWorkspace && enablePrometheusRecordingRules) {
  name: 'prometheusRecordingRules'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    prometheusWorkspaceId: prometheusWorkspaceResourceId
    aksId: aksCluster.outputs.aksId
  }
}

module prometheusAlertRules './modules/prometheus/alert-rules.bicep' = if (enablePrometheusWorkspace) {
  name: 'prometheusAlertRules'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    prometheusWorkspaceId: prometheusWorkspaceResourceId
    aksId: aksCluster.outputs.aksId
    actionGroupId: actionGroupId
  }
}

module externalSliPublisher './modules/functions/external-sli-publisher.bicep' = if (enableExternalSliEffective) {
  name: 'externalSliPublisher'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    appName: appName
    environment: environment
    resourceToken: resourceToken
    vnetId: network.outputs.vnetId
    functionSubnetId: network.outputs.functionSubnetId
    privateEndpointSubnetId: network.outputs.peSubnetId
    deploymentPrincipalId: externalSliDeploymentPrincipalId
    applicationInsightsConnectionString: azmonitorCore.outputs.applicationInsightsConnectionString
    prometheusRemoteWriteUrl: prometheusPipeline!.outputs.prometheusRemoteWriteUrl
    probeUrl: externalSliProbeUrl
    probeName: effectiveExternalSliProbeName
    probeTimeoutSeconds: externalSliProbeTimeoutSeconds
    publisherWindowSeconds: externalSliPublisherWindowSeconds
    maxCatchupWindows: externalSliMaxCatchupWindows
    publisherCronSchedule: externalSliPublisherCronSchedule
    signalNotBeforeUtc: externalSliSignalNotBeforeUtc
  }
}

module externalSliPublisherRbac './modules/azmonitor/external-sli-publisher-rbac.bicep' = if (enableExternalSliEffective) {
  name: 'externalSliPublisherRbac'
  scope: resourceGroup
  params: {
    prometheusWorkspaceResourceId: prometheusWorkspaceResourceId
    prometheusDataCollectionRuleId: prometheusPipeline!.outputs.dataCollectionRuleId
    publisherName: externalSliPublisher!.outputs.functionAppName
    publisherPrincipalId: externalSliPublisher!.outputs.publisherPrincipalId
  }
}

module externalSliPublisherAlerts './modules/prometheus/external-sli-publisher-alerts.bicep' = if (enableExternalSliEffective) {
  name: 'externalSliPublisherAlerts'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    environment: environment
    prometheusWorkspaceResourceId: prometheusWorkspaceResourceId
    probeName: effectiveExternalSliProbeName
    actionGroupId: actionGroupId
  }
}

module azureMonitorSliIdentity './modules/azmonitor/sli-identity.bicep' = if (enableAzureMonitorSliEffective) {
  name: 'azureMonitorSliIdentity'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    identityName: azureMonitorSliIdentityName
  }
}

module azureMonitorSliRbac './modules/azmonitor/sli-rbac.bicep' = if (enableAzureMonitorSliEffective) {
  name: 'azureMonitorSliRbac'
  scope: resourceGroup
  params: {
    sliIdentityPrincipalId: azureMonitorSliIdentity!.outputs.principalId
    prometheusWorkspaceName: azureMonitorWorkspaceName
    prometheusDataCollectionRuleId: prometheusPipeline!.outputs.dataCollectionRuleId
  }
}

module azureMonitorSliManagedDcrRbac './modules/azmonitor/sli-managed-dcr-rbac.bicep' = if (enableAzureMonitorSliEffective) {
  name: 'azureMonitorSliManagedDcrRbac'
  scope: az.resourceGroup(azureMonitorWorkspaceManagedResourceGroupName)
  dependsOn: [
    azureMonitorWorkspace
  ]
  params: {
    sliIdentityPrincipalId: azureMonitorSliIdentity!.outputs.principalId
    prometheusWorkspaceName: azureMonitorWorkspaceName
  }
}

resource azureMonitorSliServiceGroup 'Microsoft.Management/serviceGroups@2024-02-01-preview' = if (enableAzureMonitorSliEffective && !useExistingAzureMonitorSliServiceGroup) {
  scope: tenant()
  name: azureMonitorSliServiceGroupName
  properties: {
    displayName: '${appName} ${environment}'
    parent: {
      resourceId: azureMonitorSliEffectiveParentServiceGroupId
    }
  }
}

module containerRegistry './modules/acr.bicep' = {
  name: 'acr'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    registryName: containerRegistryName
    vnetId: network.outputs.vnetId
    privateEndpointSubnetId: network.outputs.peSubnetId
    principalObjectIds: [aksCluster.outputs.kubeletObjectId]
  }
}

module aksCluster './modules/aks.bicep' = {
  name: 'aks'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    aksName: aksClusterName
    nodeVmSize: nodeVmSize
    enableNodeAutoProvisioning: enableNodeAutoProvisioning
    safeguardsLevel: aksSafeguardsLevel
    localDnsMode: localDnsMode
    ebpfHostRoutingMode: ebpfHostRoutingMode
    systemNodeUpgradeStrategy: systemNodeUpgradeStrategy
    aksSubnetId: network.outputs.aksSubnetId
    aksApiSubnetId: network.outputs.aksApiSubnetId
    kubernetesVersion: kubernetesVersion
    skuName: aksSkuName
    nodeResourceGroupName: nodeResourceGroupName
    logAnalyticsWorkspaceId: azmonitorCore.outputs.logAnalyticsId
    enableContainerNetworkLogs: enableContainerNetworkLogs
    actionGroupId: actionGroupId
  }
}

module inspektorGadget './modules/inspektor-gadget.bicep' = {
  name: 'inspektorGadget'
  scope: resourceGroup
  // Start extensions after the Fleet module completes (docs/workarounds.md D-13).
  dependsOn: [
    fleetManager
  ]
  params: {
    aksClusterName: aksCluster.outputs.aksNameOut
  }
}

// Alert role assignments - subscription scope
// Separated into a module so principalId (a runtime value) can be passed as a parameter,
// which makes it a deploy-time value in the module context and usable in guid() for names.
module alertSubRoleAssignments './modules/alert-sub-role-assignments.bicep' = {
  // Subscription-scoped deployment names are keyed by name+location. Suffix with
  // environment so deployments across regions don't collide.
  name: 'alertSubRoleAssignments-${environment}'
  params: {
    aksAlertPrincipalId: aksCluster.outputs.nodeOsAutoUpgradeAlertPrincipalId
    fleetAlertPrincipalId: fleetManager.outputs.pendingApprovalAlertPrincipalId
    enableFleet: true
  }
}

module fleetManager './modules/fleet.bicep' = {
  name: 'fleet'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    fleetName: fleetName
    aksClusterId: aksCluster.outputs.aksId
    fleetMemberName: 'base-cluster'
    updateStrategyName: 'base-manual-approval'
    updateStageName: 'base-stage'
    approvalDisplayName: 'Base cluster manual approval'
    actionGroupId: actionGroupId
  }
}

// Alert role assignments - resource group scope
module alertRgRoleAssignments './modules/alert-rg-role-assignments.bicep' = {
  name: 'alertRgRoleAssignments'
  scope: resourceGroup
  params: {
    aksAlertPrincipalId: aksCluster.outputs.nodeOsAutoUpgradeAlertPrincipalId
    fleetAlertPrincipalId: fleetManager.outputs.pendingApprovalAlertPrincipalId
    enableFleet: true
  }
}

module containerInsights './modules/azmonitor/container-insights.bicep' = if (enableContainerInsights) {
  name: 'containerInsights'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    aksClusterResourceId: aksCluster.outputs.aksId
    logAnalyticsWorkspaceId: azmonitorCore.outputs.logAnalyticsId
    nameSuffix: '${appName}-${environment}'
    enableContainerNetworkLogs: enableContainerNetworkLogs
    dataCollectionPreset: containerInsightsPreset
    streams: containerInsightsStreams
  }
}

module aksDiagnostics './modules/azmonitor/aks-diagnostics.bicep' = if (enableAksDiagnostics) {
  name: 'aksDiagnostics'
  scope: resourceGroup
  params: {
    aksClusterName: aksCluster.outputs.aksNameOut
    logAnalyticsWorkspaceId: azmonitorCore.outputs.logAnalyticsId
    logAnalyticsWorkspaceName: azmonitorCore.outputs.logAnalyticsNameOut
  }
}

module otlpDcra './modules/azmonitor/otlp-dcra.bicep' = {
  name: 'otlpDcra'
  scope: resourceGroup
  params: {
    aksClusterResourceId: aksCluster.outputs.aksId
    dataCollectionRuleId: azmonitorCore.outputs.applicationInsightsDataCollectionRuleId
  }
}

module redisEnterprise './modules/redis.bicep' = {
  name: 'redis'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    redisName: redisEnterpriseName
    vnetId: network.outputs.vnetId
    privateEndpointSubnetId: network.outputs.peSubnetId
    principalObjectId: chaosAppIdentity.outputs.principalId
  }
}

module azureMonitorSliMembers './modules/azmonitor/service-group-members.bicep' = if (enableAzureMonitorSliEffective) {
  name: 'azureMonitorSliMembers'
  scope: resourceGroup
  dependsOn: [
    aksCluster
    azmonitorCore
    containerRegistry
    redisEnterprise
    azureMonitorSliServiceGroup
  ]
  params: {
    serviceGroupId: azureMonitorSliEffectiveServiceGroupId
    aksName: aksClusterName
    prometheusWorkspaceName: azureMonitorWorkspaceName
    appAzureMonitorWorkspaceName: appAzureMonitorWorkspaceName
    logAnalyticsWorkspaceName: logAnalyticsWorkspaceName
    applicationInsightsName: applicationInsightsName
    redisName: redisEnterpriseName
    containerRegistryName: containerRegistryName
  }
}

module chaosAppIdentity './modules/identity.bicep' = {
  name: 'chaosAppIdentity'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    identityName: chaosAppIdentityName
    oidcIssuerUrl: aksCluster.outputs.oidcIssuerUrl
    serviceAccountNamespace: serviceAccountNamespace
    serviceAccountName: serviceAccountName
  }
}

module chaosExperiments './modules/chaos/experiments.bicep' = if (enableChaosExperiments) {
  name: 'chaosExperiments'
  scope: resourceGroup
  params: {
    location: location
    tags: tags
    aksId: aksCluster.outputs.aksId
    namespace: chaosNamespace
    appLabel: chaosAppLabel
    defaultDuration: chaosDuration
    // Pass as array; when omitted, experiments module falls back to *.*.redis.azure.net
    redisHosts: [redisEnterprise.outputs.redisHost]
  }
}

// Chaos experiment role assignments - separated into a module so principalId
// (a runtime value from SystemAssigned identity) can be passed as a parameter,
// making it a deploy-time value usable in guid() for role assignment names.
module chaosRoleAssignments './modules/chaos/role-assignments.bicep' = if (enableChaosExperiments) {
  name: 'chaosRoleAssignments'
  scope: resourceGroup
  params: {
    aksId: aksCluster.outputs.aksId
    podChaosPrincipalId: chaosExperiments!.outputs.podChaosPrincipalId
    networkChaosPrincipalId: chaosExperiments!.outputs.networkChaosPrincipalId
    networkChaosLossPrincipalId: chaosExperiments!.outputs.networkChaosLossPrincipalId
    stressChaosPrincipalId: chaosExperiments!.outputs.stressChaosPrincipalId
    ioChaosPrincipalId: chaosExperiments!.outputs.ioChaosPrincipalId
    timeChaosPrincipalId: chaosExperiments!.outputs.timeChaosPrincipalId
    kernelChaosPrincipalId: chaosExperiments!.outputs.kernelChaosPrincipalId
    httpChaosPrincipalId: chaosExperiments!.outputs.httpChaosPrincipalId
    dnsChaosPrincipalId: chaosExperiments!.outputs.dnsChaosPrincipalId
  }
}

@description('AKS cluster name')
output AZURE_AKS_CLUSTER_NAME string = aksCluster.outputs.aksNameOut

output AZURE_AKS_NODE_VM_SIZE string = nodeVmSize
output AZURE_AKS_ENABLE_NODE_AUTO_PROVISIONING bool = enableNodeAutoProvisioning
output AKS_SKU_NAME string = aksSkuName
output AZURE_AKS_SAFEGUARDS_LEVEL string = aksSafeguardsLevel

@description('Local DNS mode for System and Node Auto Provisioning nodes')
output AZURE_AKS_LOCAL_DNS_MODE string = localDnsMode

output AZURE_AKS_EBPF_HOST_ROUTING_MODE string = ebpfHostRoutingMode
output AZURE_AKS_SYSTEM_NODE_UPGRADE_STRATEGY string = systemNodeUpgradeStrategy

@description('ACR endpoint for azd to push images')
output AZURE_CONTAINER_REGISTRY_ENDPOINT string = containerRegistry.outputs.loginServer

@description('App Insights connection string')
output APPLICATIONINSIGHTS_CONNECTION_STRING string = azmonitorCore.outputs.applicationInsightsConnectionString

@description('Application Insights resource name')
output AZURE_APPLICATIONINSIGHTS_NAME string = applicationInsightsName

@description('Log Analytics workspace id')
output AZURE_LOG_ANALYTICS_ID string = azmonitorCore.outputs.logAnalyticsId
@description('Log Analytics workspace customer ID for query APIs')
output AZURE_LOG_ANALYTICS_WORKSPACE_ID string = azmonitorCore.outputs.logAnalyticsCustomerId
@description('Log Analytics workspace name')
output AZURE_LOG_ANALYTICS_WORKSPACE_NAME string = azmonitorCore.outputs.logAnalyticsNameOut

@description('Azure SRE Agent resource ID')
output AZURE_SRE_AGENT_ID string = enableSreAgent ? sreAgent!.outputs.agentId : ''

output AZURE_SRE_AGENT_ENABLED bool = enableSreAgent
output AZURE_SRE_AGENT_AZURE_MONITOR_INCIDENTS_ENABLED bool = enableSreAgentAzureMonitorIncidentIntegration
output AZURE_SRE_AGENT_SUBNET_PREFIX string = sreAgentSubnetPrefix
output AZURE_SRE_AGENT_MONTHLY_AAU_LIMIT int = sreAgentMonthlyAgentUnitLimit
output AZURE_SRE_AGENT_MODEL_PROVIDER string = sreAgentModelProvider
output AZURE_SRE_AGENT_MODEL_NAME string = sreAgentModelName

@description('Azure SRE Agent endpoint')
output AZURE_SRE_AGENT_ENDPOINT string = enableSreAgent ? sreAgent!.outputs.agentEndpoint : ''
output AZURE_SRE_AGENT_VAULT_NAME string = enableSreAgent ? sreAgentVault!.outputs.vaultNameOut : ''
output AZURE_SRE_AGENT_VAULT_ID string = enableSreAgent ? sreAgentVault!.outputs.vaultId : ''
output AZURE_SRE_AGENT_VAULT_URI string = enableSreAgent ? sreAgentVault!.outputs.vaultUri : ''

@description('Azure SRE Agent user-assigned managed identity resource ID')
output AZURE_SRE_AGENT_IDENTITY_ID string = enableSreAgent ? sreAgent!.outputs.managedIdentityId : ''

@description('Azure SRE Agent region')
output AZURE_SRE_AGENT_LOCATION string = enableSreAgent ? effectiveSreAgentLocation : ''

@description('Azure Monitor Workspace resource ID for Managed Prometheus')
output AZURE_MONITOR_PROMETHEUS_WORKSPACE_ID string = prometheusWorkspaceResourceId

@description('Managed Prometheus remote-write URL for external SLI publisher')
output AZURE_MONITOR_PROMETHEUS_REMOTE_WRITE_URL string = enableExternalSliEffective
  ? prometheusPipeline!.outputs.prometheusRemoteWriteUrl
  : ''

@description('Azure Managed Redis resource id')
output AZURE_REDIS_ID string = redisEnterprise.outputs.redisId

@description('Azure Managed Redis hostname')
output AZURE_REDIS_HOST string = redisEnterprise.outputs.redisHost

@description('Azure Managed Redis TLS port')
output AZURE_REDIS_PORT int = redisEnterprise.outputs.redisPort
@description('Chaos Lab App Managed Identity client id for Workload Identity')
output AZURE_CHAOS_APP_IDENTITY_CLIENT_ID string = chaosAppIdentity.outputs.clientId

@description('AKS cluster identity principal ID')
output AZURE_AKS_IDENTITY_PRINCIPAL_ID string = aksCluster.outputs.aksIdentityPrincipalId

@description('Static Public IP address for App Routing (Gateway API)')
output AZURE_INGRESS_PUBLIC_IP string = network.outputs.publicIPAddress

@description('Public IP resource ID for App Routing (Gateway API)')
output AZURE_INGRESS_PUBLIC_IP_ID string = network.outputs.publicIPId

@description('FQDN for ingress public IP')
output AZURE_INGRESS_FQDN string = network.outputs.fqdn

output AZURE_LOCATION string = location
output AZURE_RESOURCE_GROUP string = resourceGroup.name
@description('Public IP resource name for App Routing (Gateway API)')
output AZURE_INGRESS_PUBLIC_IP_NAME string = network.outputs.publicIPName

@description('Azure tenant ID')
output AZURE_TENANT_ID string = tenant().tenantId

output AZURE_MONITOR_SLI_PARENT_SERVICE_GROUP_ID string = azureMonitorSliParentServiceGroupId
output AZURE_MONITOR_SLI_SERVICE_GROUP_RESOURCE_ID string = azureMonitorSliServiceGroupResourceId

@description('Azure Service Group resource ID used by Azure Monitor SLI')
output AZURE_MONITOR_SLI_SERVICE_GROUP_ID string = enableAzureMonitorSliEffective
  ? azureMonitorSliEffectiveServiceGroupId
  : ''

@description('Azure Service Group name used by Azure Monitor SLI')
output AZURE_MONITOR_SLI_SERVICE_GROUP_NAME string = enableAzureMonitorSliEffective
  ? azureMonitorSliEffectiveServiceGroupName
  : ''

@description('Azure Monitor Availability SLI resource name')
output AZURE_MONITOR_AVAILABILITY_SLI_NAME string = enableAzureMonitorSliEffective
  ? azureMonitorAvailabilitySliName
  : ''

@description('Azure Monitor Latency SLI resource name')
output AZURE_MONITOR_LATENCY_SLI_NAME string = enableAzureMonitorSliEffective ? azureMonitorLatencySliName : ''

@description('Azure Monitor SLI managed identity resource ID')
output AZURE_MONITOR_SLI_IDENTITY_ID string = enableAzureMonitorSliEffective
  ? azureMonitorSliIdentity!.outputs.identityId
  : ''

@description('Azure Monitor SLI managed identity client ID')
output AZURE_MONITOR_SLI_IDENTITY_CLIENT_ID string = enableAzureMonitorSliEffective
  ? azureMonitorSliIdentity!.outputs.clientId
  : ''

@description('External SLI publisher Function App name')
output AZURE_EXTERNAL_SLI_FUNCTION_APP_NAME string = enableExternalSliEffective
  ? externalSliPublisher!.outputs.functionAppName
  : ''

@description('External SLI probe name used in Prometheus labels')
output AZURE_EXTERNAL_SLI_PROBE_NAME string = enableExternalSliEffective ? effectiveExternalSliProbeName : ''

@description('External SLI probe URL used by the publisher')
output AZURE_EXTERNAL_SLI_PROBE_URL string = enableExternalSliEffective ? externalSliProbeUrl : ''

@description('External SLI publisher state blob URL')
output AZURE_EXTERNAL_SLI_STATE_BLOB_URL string = enableExternalSliEffective
  ? externalSliPublisher!.outputs.stateBlobUrl
  : ''

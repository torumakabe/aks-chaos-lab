targetScope = 'resourceGroup'

import * as roles from '../role-definitions.bicep'

@description('Principal ID of the user-assigned managed identity used by Azure Monitor SLI')
param sliIdentityPrincipalId string

@description('Name of the Managed Prometheus Azure Monitor Workspace')
param prometheusWorkspaceName string

var monitoringMetricsPublisherRoleDefinitionId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  roles.monitoringMetricsPublisher
)
var monitoringReaderRoleDefinitionId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  roles.monitoringReader
)

resource prometheusWorkspaceManagedDataCollectionRule 'Microsoft.Insights/dataCollectionRules@2024-03-11' existing = {
  name: prometheusWorkspaceName
}

resource prometheusWorkspaceManagedDcrMetricsPublisher 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(
    prometheusWorkspaceManagedDataCollectionRule.id,
    sliIdentityPrincipalId,
    monitoringMetricsPublisherRoleDefinitionId
  )
  scope: prometheusWorkspaceManagedDataCollectionRule
  properties: {
    roleDefinitionId: monitoringMetricsPublisherRoleDefinitionId
    principalId: sliIdentityPrincipalId
    principalType: 'ServicePrincipal'
  }
}

resource prometheusWorkspaceManagedDcrMonitoringReader 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(prometheusWorkspaceManagedDataCollectionRule.id, sliIdentityPrincipalId, monitoringReaderRoleDefinitionId)
  scope: prometheusWorkspaceManagedDataCollectionRule
  properties: {
    roleDefinitionId: monitoringReaderRoleDefinitionId
    principalId: sliIdentityPrincipalId
    principalType: 'ServicePrincipal'
  }
}

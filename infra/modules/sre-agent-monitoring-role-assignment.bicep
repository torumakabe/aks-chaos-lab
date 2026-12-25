targetScope = 'subscription'

import * as roles from './role-definitions.bicep'

@description('Principal ID of the Azure SRE Agent user-assigned managed identity')
param principalId string

var monitoringContributorRoleId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  roles.monitoringContributor
)

resource monitoringContributor 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(subscription().id, principalId, monitoringContributorRoleId)
  scope: subscription()
  properties: {
    roleDefinitionId: monitoringContributorRoleId
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}

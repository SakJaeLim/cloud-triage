// 도우미의 저장소와 시크릿. 연결 문자열은 Key Vault에만 두고 앱은 관리 ID로 읽는다
param location string
param tags object
param stage string
param postgresSubnetId string
param postgresZoneId string
param endpointSubnetId string
param vaultZoneId string
@secure()
param targetDsn { probe: string, runner: string }
@secure()
param storePasswords {
  @secure()
  admin: string
  @secure()
  app: string
  @secure()
  stats: string
}

var unique = uniqueString(resourceGroup().id)
var prod = stage == 'prod'

resource postgres 'Microsoft.DBforPostgreSQL/flexibleServers@2025-08-01' = {
  name: 'pg-triage-${unique}'
  location: location
  tags: tags
  sku: prod ? { name: 'Standard_D2ds_v5', tier: 'GeneralPurpose' } : { name: 'Standard_B1ms', tier: 'Burstable' }
  properties: {
    version: '18'
    administratorLogin: 'triage_owner'
    administratorLoginPassword: storePasswords.admin
    authConfig: { activeDirectoryAuth: 'Enabled', passwordAuth: 'Enabled', tenantId: tenant().tenantId }
    storage: { storageSizeGB: 32, autoGrow: 'Enabled' }
    backup: { backupRetentionDays: prod ? 35 : 7, geoRedundantBackup: 'Disabled' }
    highAvailability: { mode: prod ? 'ZoneRedundant' : 'Disabled' }
    network: { delegatedSubnetResourceId: postgresSubnetId, privateDnsZoneArmResourceId: postgresZoneId }
  }

  resource database 'databases' = { name: 'triage' }

  resource extensions 'configurations' = {
    name: 'azure.extensions'
    properties: { value: 'VECTOR', source: 'user-override' }
  }
}

resource vault 'Microsoft.KeyVault/vaults@2024-11-01' = {
  name: 'kv-triage-${take(unique, 10)}'
  location: location
  tags: tags
  properties: {
    tenantId: tenant().tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    enablePurgeProtection: true
    softDeleteRetentionInDays: 90
    publicNetworkAccess: 'Disabled'
    networkAcls: { bypass: 'None', defaultAction: 'Deny' }
  }

  resource app 'secrets' = {
    name: 'dsn-app'
    properties: { value: dsnOf(postgres.properties.fullyQualifiedDomainName, 'triage_app', storePasswords.app) }
  }
  resource stats 'secrets' = {
    name: 'dsn-stats'
    properties: { value: dsnOf(postgres.properties.fullyQualifiedDomainName, 'triage_stats', storePasswords.stats) }
  }
  resource probe 'secrets' = { name: 'dsn-probe', properties: { value: targetDsn.probe } }
  resource runner 'secrets' = { name: 'dsn-runner', properties: { value: targetDsn.runner } }
}

func dsnOf(host string, user string, password string) string =>
  'postgresql://${user}:${uriComponent(password)}@${host}:5432/triage?sslmode=verify-full&sslrootcert=system'

resource endpoint 'Microsoft.Network/privateEndpoints@2024-07-01' = {
  name: 'pe-vault'
  location: location
  tags: tags
  properties: {
    subnet: { id: endpointSubnetId }
    privateLinkServiceConnections: [
      { name: 'vault', properties: { privateLinkServiceId: vault.id, groupIds: ['vault'] } }
    ]
  }

  resource dns 'privateDnsZoneGroups' = {
    name: 'default'
    properties: { privateDnsZoneConfigs: [{ name: 'vault', properties: { privateDnsZoneId: vaultZoneId } }] }
  }
}

output vaultName string = vault.name
@secure()
output adminDsn string = dsnOf(postgres.properties.fullyQualifiedDomainName, 'triage_owner', storePasswords.admin)
output postgresId string = postgres.id

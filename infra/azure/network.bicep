// 서브넷 셋: 앱, 데이터베이스, 프라이빗 엔드포인트. 데이터베이스와 Key Vault는 인터넷에 공개하지 않는다
param location string
param tags object

var zones = {
  postgres: 'triage.private.postgres.database.azure.com'
  vault: 'privatelink.vaultcore.azure.net'
}

resource postgresRules 'Microsoft.Network/networkSecurityGroups@2024-07-01' = {
  name: 'nsg-postgres'
  location: location
  tags: tags
  properties: {
    securityRules: [
      {
        name: 'app-to-postgres'
        properties: {
          priority: 100
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourceAddressPrefix: '10.40.0.0/26'
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRange: '5432'
        }
      }
      {
        name: 'postgres-replication' // 영역 중복 구성에서 주 서버와 대기 서버가 서로 5432로 통신한다
        properties: {
          priority: 110
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourceAddressPrefix: '10.40.0.64/28'
          sourcePortRange: '*'
          destinationAddressPrefix: '10.40.0.64/28'
          destinationPortRange: '5432'
        }
      }
      {
        name: 'deny-rest-of-vnet' // 기본 규칙(65000)은 같은 VNet의 트래픽을 모두 허용한다
        properties: {
          priority: 4000
          direction: 'Inbound'
          access: 'Deny'
          protocol: '*'
          sourceAddressPrefix: 'VirtualNetwork'
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRange: '*'
        }
      }
    ]
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-07-01' = {
  name: 'vnet-triage'
  location: location
  tags: tags
  properties: {
    addressSpace: { addressPrefixes: ['10.40.0.0/24'] }
    subnets: [
      {
        name: 'app'
        properties: {
          addressPrefix: '10.40.0.0/26'
          delegations: [{ name: 'aca', properties: { serviceName: 'Microsoft.App/environments' } }]
        }
      }
      {
        name: 'postgres'
        properties: {
          addressPrefix: '10.40.0.64/28'
          networkSecurityGroup: { id: postgresRules.id }
          delegations: [{ name: 'postgres', properties: { serviceName: 'Microsoft.DBforPostgreSQL/flexibleServers' } }]
        }
      }
      {
        name: 'endpoint'
        properties: { addressPrefix: '10.40.0.80/28', privateEndpointNetworkPolicies: 'Enabled' }
      }
    ]
  }
}

resource zone 'Microsoft.Network/privateDnsZones@2024-06-01' = [
  for z in items(zones): {
    name: z.value
    location: 'global'
    tags: tags
  }
]

resource link 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = [
  for (z, i) in items(zones): {
    parent: zone[i]
    name: 'to-vnet'
    location: 'global'
    properties: { registrationEnabled: false, virtualNetwork: { id: vnet.id } }
  }
]

output appSubnetId string = vnet.properties.subnets[0].id
output postgresSubnetId string = vnet.properties.subnets[1].id
output endpointSubnetId string = vnet.properties.subnets[2].id
output postgresZoneId string = resourceId('Microsoft.Network/privateDnsZones', zones.postgres)
output vaultZoneId string = resourceId('Microsoft.Network/privateDnsZones', zones.vault)

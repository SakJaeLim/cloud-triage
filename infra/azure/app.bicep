// 앱 실행 환경. 관리 ID 하나로 이미지를 받고 시크릿을 읽는다. 레지스트리의 관리자 계정은 쓰지 않는다
param location string
param tags object
param stage string
param image string
param revision string
param stableRevision string
param model string
param allowedCidrs string[]
param subnetId string
param vaultName string
param postgresId string
param alertEmail string
@secure()
param adminDsn string

var ready = !empty(image) // 레지스트리에 이미지가 있어야 앱을 만들 수 있다
var unique = uniqueString(resourceGroup().id)
var secrets = ['dsn-app', 'dsn-stats', 'dsn-probe', 'dsn-runner']
var roles = {
  acrPull: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '7f951dda-4ed3-4680-a7ca-43fe172d538d')
  secretsUser: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '4633458b-17de-408a-874c-0445c86b69e6')
}

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30' = {
  name: 'id-triage'
  location: location
  tags: tags
}

resource registry 'Microsoft.ContainerRegistry/registries@2025-04-01' = {
  name: 'acrtriage${unique}'
  location: location
  tags: tags
  sku: { name: 'Basic' }
  properties: { adminUserEnabled: false }
}

resource pull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: registry
  name: guid(registry.id, identity.id, 'AcrPull')
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: roles.acrPull
  }
}

resource vault 'Microsoft.KeyVault/vaults@2024-11-01' existing = {
  name: vaultName
  resource item 'secrets' existing = [for s in secrets: { name: s }]
}

resource read 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: vault
  name: guid(vault.id, identity.id, 'KeyVaultSecretsUser')
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: roles.secretsUser
  }
}

resource logs 'Microsoft.OperationalInsights/workspaces@2025-02-01' = {
  name: 'log-triage'
  location: location
  tags: tags
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: stage == 'prod' ? 90 : 30
    features: { disableLocalAuth: true }
  }
}

resource environment 'Microsoft.App/managedEnvironments@2025-01-01' = {
  name: 'cae-triage'
  location: location
  tags: tags
  properties: {
    appLogsConfiguration: { destination: 'azure-monitor' }
    vnetConfiguration: { infrastructureSubnetId: subnetId, internal: false }
    zoneRedundant: stage == 'prod'
    workloadProfiles: concat(
      [{ name: 'Consumption', workloadProfileType: 'Consumption' }],
      model == 't4' ? [{ name: 'gpu', workloadProfileType: 'Consumption-GPU-NC8as-T4' }] : []
    )
  }
}

resource send 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  scope: environment
  name: 'to-log-analytics'
  properties: { workspaceId: logs.id, logs: [{ categoryGroup: 'allLogs', enabled: true }] }
}

// 모델 서버는 외부에 공개하지 않는다. 없어도 진단은 끝까지 진행되고(R04) 규칙이 만든 설명을 표시한다
resource llm 'Microsoft.App/containerApps@2025-01-01' = if (ready && model != 'none') {
  name: 'ca-model'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identity.id}': {} } }
  dependsOn: [pull]
  properties: {
    environmentId: environment.id
    workloadProfileName: model == 't4' ? 'gpu' : 'Consumption'
    configuration: {
      ingress: { external: false, targetPort: 11434, transport: 'http', allowInsecure: true }
      registries: [{ server: registry.properties.loginServer, identity: identity.id }]
    }
    template: {
      containers: [
        {
          name: 'ollama'
          image: '${registry.properties.loginServer}/triage-model:qwen3-4b-2507-q4'
          resources: model == 't4'
            ? { cpu: json('8'), memory: '56Gi', gpu: json('1') }
            : { cpu: json('4'), memory: '8Gi' }
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

// 스키마, 역할, 사례 카드를 준비하는 작업. 관리자 연결 문자열은 이 작업에만 있고 앱의 관리 ID로는 읽을 수 없다
resource setup 'Microsoft.App/jobs@2025-01-01' = if (ready) {
  name: 'job-triage-setup'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identity.id}': {} } }
  dependsOn: [pull, read]
  properties: {
    environmentId: environment.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      replicaTimeout: 600
      replicaRetryLimit: 1
      registries: [{ server: registry.properties.loginServer, identity: identity.id }]
      secrets: [
        { name: 'dsn-admin', value: adminDsn }
        { name: secrets[0], keyVaultUrl: vault::item[0].properties.secretUri, identity: identity.id }
        { name: secrets[1], keyVaultUrl: vault::item[1].properties.secretUri, identity: identity.id }
      ]
    }
    template: {
      containers: [
        {
          name: 'setup'
          image: '${registry.properties.loginServer}/${image}'
          command: ['python', 'db/setup.py']
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: [
            { name: 'STORE_DSN_ADMIN', secretRef: 'dsn-admin' }
            { name: 'TRIAGE_DSN_APP', secretRef: 'dsn-app' }
            { name: 'TRIAGE_DSN_STATS', secretRef: 'dsn-stats' }
          ]
        }
      ]
    }
  }
}

resource app 'Microsoft.App/containerApps@2025-01-01' = if (ready) {
  name: 'ca-triage'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identity.id}': {} } }
  dependsOn: [pull, read]
  properties: {
    environmentId: environment.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Multiple' // 새 리비전을 0%로 배포해 확인한 뒤 전환한다. 롤백은 트래픽 비율만 바꾼다
      ingress: {
        external: true
        targetPort: 8090
        transport: 'auto'
        allowInsecure: false
        traffic: empty(stableRevision)
          ? [{ latestRevision: true, weight: 100 }]
          : [
              { revisionName: 'ca-triage--${stableRevision}', label: 'stable', weight: 100 }
              { revisionName: 'ca-triage--${revision}', label: 'next', weight: 0 }
            ]
        ipSecurityRestrictions: [for (c, i) in allowedCidrs: { name: 'allow-${i}', action: 'Allow', ipAddressRange: c }]
      }
      registries: [{ server: registry.properties.loginServer, identity: identity.id }]
      secrets: [
        for (s, i) in secrets: { name: s, keyVaultUrl: vault::item[i].properties.secretUri, identity: identity.id }
      ]
    }
    template: {
      revisionSuffix: revision
      containers: [
        {
          name: 'triage'
          image: '${registry.properties.loginServer}/${image}'
          resources: { cpu: json('1'), memory: '2Gi' }
          env: [
            { name: 'TRIAGE_DSN_APP', secretRef: 'dsn-app' }
            { name: 'TRIAGE_DSN_STATS', secretRef: 'dsn-stats' }
            { name: 'TRIAGE_DSN_PROBE', secretRef: 'dsn-probe' }
            { name: 'TRIAGE_DSN_RUNNER', secretRef: 'dsn-runner' }
            { name: 'TRIAGE_APPROVERS', value: '' } // 승인자를 등록하기 전까지는 조치를 제안만 한다
            { name: 'OLLAMA_URL', value: model == 'none' ? 'http://127.0.0.1:9' : 'http://ca-model' }
          ]
          probes: [
            { type: 'Startup', httpGet: { path: '/healthz', port: 8090 }, periodSeconds: 3, failureThreshold: 30 }
            { type: 'Readiness', httpGet: { path: '/readyz', port: 8090 }, periodSeconds: 5, failureThreshold: 3 }
            { type: 'Liveness', httpGet: { path: '/healthz', port: 8090 }, periodSeconds: 10, failureThreshold: 3 }
          ]
        }
      ]
      scale: {
        minReplicas: stage == 'prod' ? 2 : 1
        maxReplicas: stage == 'prod' ? 5 : 2 // 인스턴스마다 DB 연결을 8개까지 쓴다. 배포 중에는 두 배가 되므로 B1ms의 한도 35개에 맞춘다
        rules: [{ name: 'http', http: { metadata: { concurrentRequests: '10' } } }]
      }
    }
  }
}

resource people 'Microsoft.Insights/actionGroups@2024-10-01-preview' = if (!empty(alertEmail)) {
  name: 'ag-triage'
  location: 'global'
  tags: tags
  properties: {
    groupShortName: 'triage'
    enabled: true
    emailReceivers: [{ name: 'oncall', emailAddress: alertEmail, useCommonAlertSchema: true }]
  }
}

var watched = [
  { name: 'app-5xx', on: app.id, metric: 'Requests', op: 'GreaterThan', limit: 5, how: 'Total', only: '5xx' }
  { name: 'app-restarts', on: app.id, metric: 'RestartCount', op: 'GreaterThan', limit: 2, how: 'Maximum', only: '' }
  {
    name: 'store-connections'
    on: postgresId
    metric: 'active_connections'
    op: 'GreaterThan'
    limit: stage == 'prod' ? 590 : 25 // 사용자 연결 한도는 D2ds_v5가 844개, B1ms가 35개다. 약 70%에서 알린다
    how: 'Maximum'
    only: ''
  }
]

resource alert 'Microsoft.Insights/metricAlerts@2018-03-01' = [
  for w in watched: if (ready && !empty(alertEmail)) {
    name: 'alert-${w.name}'
    location: 'global'
    tags: tags
    properties: {
      severity: 2
      enabled: true
      scopes: [w.on]
      evaluationFrequency: 'PT1M'
      windowSize: 'PT5M'
      criteria: {
        'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
        allOf: [
          {
            name: w.name
            criterionType: 'StaticThresholdCriterion'
            metricName: w.metric
            operator: w.op
            threshold: w.limit
            timeAggregation: w.how
            dimensions: empty(w.only) ? [] : [{ name: 'statusCodeCategory', operator: 'Include', values: [w.only] }]
          }
        ]
      }
      actions: [{ actionGroupId: people.id }]
    }
  }
]

output url string = ready ? 'https://${app!.properties.configuration.ingress.fqdn}' : ''

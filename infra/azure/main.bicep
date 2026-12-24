// 진단 도우미의 Azure 배포 구성. 린트와 what-if까지만 실행했고 실제로 배포하지는 않았다(docs/05_operate.md).
// 도우미 자체의 리소스만 만든다. 점검 대상 서비스는 이미 있다고 보고 주소만 catalog.yaml에 등록한다.
targetScope = 'subscription'

@description('리소스를 배포할 지역')
param location string = 'koreacentral'
@allowed(['dev', 'prod'])
param stage string = 'dev'
@description('레지스트리의 이미지(예: triage:b2c3d4e). 커밋 해시를 태그로 쓴다. 첫 배포에서는 비워 두어 레지스트리부터 만들고, 이미지를 올린 뒤 다시 배포한다')
param image string = ''
@description('이번에 배포할 리비전 이름. 커밋 해시 앞부분을 쓴다')
param revision string = 'first'
@description('현재 운영 중인 리비전 이름. 비우면(첫 배포) 새 리비전이 바로 트래픽을 받는다')
param stableRevision string = ''
@description('화면에 접속할 수 있는 IP 대역. 비어 있으면 배포가 실패한다')
@minLength(1)
param allowedCidrs string[]
@description('모델 서버를 실행할 위치. t4는 서버리스 GPU를 지원하는 지역에서 할당량을 받은 경우에만 쓸 수 있다')
@allowed(['none', 'cpu', 't4'])
param model string = 'none'
@description('점검 대상 데이터베이스의 연결 문자열 둘(점검용, 조치용)')
@secure()
param targetDsn { probe: string, runner: string }
@description('도우미 저장소의 관리자와 역할별 비밀번호')
@secure()
param storePasswords {
  @secure()
  admin: string
  @secure()
  app: string
  @secure()
  stats: string
}
@description('경고를 받을 메일. 비우면 경고 규칙을 만들지 않는다')
param alertEmail string = ''

var tags = { app: 'cloud-triage', stage: stage }

resource group 'Microsoft.Resources/resourceGroups@2024-11-01' = {
  name: 'rg-triage-${stage}'
  location: location
  tags: tags
}

module network 'network.bicep' = {
  scope: group
  params: { location: location, tags: tags }
}

module data 'data.bicep' = {
  scope: group
  params: {
    location: location
    tags: tags
    stage: stage
    postgresSubnetId: network.outputs.postgresSubnetId
    postgresZoneId: network.outputs.postgresZoneId
    endpointSubnetId: network.outputs.endpointSubnetId
    vaultZoneId: network.outputs.vaultZoneId
    targetDsn: targetDsn
    storePasswords: storePasswords
  }
}

module app 'app.bicep' = {
  scope: group
  params: {
    location: location
    tags: tags
    stage: stage
    image: image
    revision: revision
    stableRevision: stableRevision
    model: model
    allowedCidrs: allowedCidrs
    subnetId: network.outputs.appSubnetId
    vaultName: data.outputs.vaultName
    postgresId: data.outputs.postgresId
    adminDsn: data.outputs.adminDsn
    alertEmail: alertEmail
  }
}

output url string = app.outputs.url

-- 진단 도우미의 저장소. 스키마는 셋이다: kb(사례와 문서), ops(사건과 증거), stats(통계 질문용 뷰)
-- 점검 대상 서비스는 다른 데이터베이스에 있다. 대상이 멈춰도 진단 기록은 남아야 한다
create extension if not exists vector;
create schema if not exists kb;
create schema if not exists ops;
create schema if not exists stats;

-- 사례 카드. 검색 대상이면서 원인 설명의 출처다
create table if not exists kb.card (
  id          text primary key,
  layer       text not null check (layer in ('DNS','네트워크','게이트웨이','워크로드','앱','인증','데이터베이스')),
  cause       text not null,                       -- triage/causes.py 의 원인 이름. 판정하지 않는 참고 카드는 'reference'
  title       text not null,
  symptom     text not null,
  why         text not null,
  check_how   text not null,
  fix         text not null,
  url         text not null check (url like 'https://%'),
  sha256      text not null,                       -- 적재할 때 승인 목록과 맞춰 본다
  tokens      text[] not null default '{}',        -- BM25 토큰
  emb         vector(384)
);
create index if not exists card_emb on kb.card using hnsw (emb vector_cosine_ops);
create index if not exists card_cause on kb.card (cause);

create table if not exists ops.incident (
  id          uuid primary key default gen_random_uuid(),
  idem_key    text unique,                         -- 같은 요청을 두 번 받아도 사건은 하나
  opened_at   timestamptz not null default now(),
  closed_at   timestamptz,
  symptom     text not null,                       -- 마스킹한 뒤의 글
  target      text,
  cause       text,
  confidence  text check (confidence in ('확실','유력','모름')),
  status      text not null default 'open' check (status in ('open','asking','diagnosed','fixing','resolved','rolled_back','gave_up')),
  first_event_ms int,
  total_ms    int
);
create index if not exists incident_opened on ops.incident (opened_at desc);

create table if not exists ops.evidence (
  id          bigint generated always as identity primary key,
  incident_id uuid not null references ops.incident(id) on delete cascade,
  round       smallint not null default 1,         -- 1은 진단, 2부터는 조치 후 재점검
  probe       text not null,
  target      text not null,
  ok          boolean not null,                    -- 점검이 끝까지 실행됐는가
  result      jsonb not null,
  took_ms     int not null,
  at          timestamptz not null default now()
);
create index if not exists evidence_incident on ops.evidence (incident_id, round);

create table if not exists ops.approval (
  id          uuid primary key default gen_random_uuid(),
  incident_id uuid not null references ops.incident(id) on delete cascade,
  action      text not null,
  params      jsonb not null default '{}',
  digest      text not null,                       -- 승인한 내용의 해시. 실행할 때 다시 계산해 비교한다
  approver    text not null,
  approved_at timestamptz not null default now(),
  expires_at  timestamptz not null default now() + interval '10 minutes',
  used_at     timestamptz
);

create table if not exists ops.action_run (
  id          bigint generated always as identity primary key,
  approval_id uuid not null unique references ops.approval(id),   -- 승인 하나에 실행 하나
  started_at  timestamptz not null default now(),
  finished_at timestamptz,
  outcome     text check (outcome in ('better','not_better','failed')),
  rolled_back boolean not null default false,
  detail      jsonb not null default '{}'
);

-- 감사 로그: 앞 행의 해시를 포함해 해시 체인을 만든다. 추가만 되고 수정하거나 삭제할 수 없다
create table if not exists ops.audit (
  seq         bigint primary key,                  -- 트리거가 잠금을 얻은 뒤에 매긴다. 시퀀스로 매기면 번호와 체인 순서가 어긋난다
  at          timestamptz not null default now(),
  actor       text not null,
  kind        text not null,
  body        jsonb not null,
  prev_hash   text not null default '',
  hash        text not null default ''
);
create or replace function ops.audit_hash(p_prev text, p_at timestamptz, p_actor text, p_kind text, p_body jsonb) returns text
language sql immutable as $$
  select encode(sha256(convert_to(p_prev || '|' || to_char(p_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US') || '|' || p_actor || '|' || p_kind || '|' || p_body::text, 'UTF8')), 'hex')
$$;
create or replace function ops.audit_link() returns trigger language plpgsql security definer set search_path = ops, pg_temp as $$
declare last ops.audit;
begin
  perform pg_advisory_xact_lock(724501);           -- 두 행이 같은 앞 행을 참조하지 않도록 한 번에 하나씩 처리한다
  select * into last from ops.audit a order by a.seq desc limit 1;
  new.seq := coalesce(last.seq, 0) + 1;            -- 번호는 연속이다. 중간이 비어 있으면 삭제된 것이다
  new.prev_hash := coalesce(last.hash, '');
  new.at := clock_timestamp();
  new.hash := ops.audit_hash(new.prev_hash, new.at, new.actor, new.kind, new.body);
  return new;
end $$;
create or replace function ops.audit_frozen() returns trigger language plpgsql as $$
begin raise exception '감사 로그는 수정하거나 삭제할 수 없습니다' using errcode = '42501'; end $$;
drop trigger if exists audit_link on ops.audit;
create trigger audit_link before insert on ops.audit for each row execute function ops.audit_link();
drop trigger if exists audit_frozen on ops.audit;
create trigger audit_frozen before update or delete or truncate on ops.audit for each statement execute function ops.audit_frozen();

-- 체인이 끊긴 첫 행을 반환한다. 정상이면 0행
create or replace function ops.audit_verify() returns table (seq bigint, reason text) language sql stable as $$
  with c as (select a.*, lag(a.hash, 1, '') over (order by a.seq) as want_prev from ops.audit a)
  select c.seq, case when c.prev_hash <> c.want_prev then '앞 행의 해시와 맞지 않음' else '내용이 변경됨' end
  from c where c.prev_hash <> c.want_prev or c.hash <> ops.audit_hash(c.prev_hash, c.at, c.actor, c.kind, c.body)
  order by c.seq limit 1
$$;

-- 아웃박스: 사건을 저장하는 트랜잭션에서 함께 쓰고, 전송은 별도 작업이 한다
create table if not exists ops.outbox (
  id          uuid primary key default gen_random_uuid(),       -- 받는 쪽이 중복을 제거할 때 쓰는 키
  topic       text not null,
  payload     jsonb not null,
  created_at  timestamptz not null default now(),
  tries       smallint not null default 0,
  next_try_at timestamptz not null default now(),
  sent_at     timestamptz,
  last_error  text
);
create index if not exists outbox_due on ops.outbox (next_try_at) where sent_at is null;

-- 통계 질문은 이 뷰만 조회한다. 증상 원문과 승인자는 포함하지 않는다
create or replace view stats.incidents as
  select id, opened_at, closed_at, target, cause, confidence, status, first_event_ms, total_ms,
         extract(epoch from closed_at - opened_at)::int as seconds_to_close
  from ops.incident;
create or replace view stats.probe_runs as
  select e.incident_id, e.round, e.probe, e.target, e.ok, e.took_ms, e.at from ops.evidence e;
create or replace view stats.actions as
  select a.incident_id, a.action, r.started_at, r.finished_at, r.outcome, r.rolled_back
  from ops.action_run r join ops.approval a on a.id = r.approval_id;
comment on view stats.incidents is '사건 한 건이 한 행. cause는 원인 이름, status는 resolved(해결), rolled_back(롤백), gave_up(원인을 찾지 못함) 등';
comment on view stats.probe_runs is '점검 한 번이 한 행. round 1은 진단, 2부터는 조치 후 재점검';
comment on view stats.actions is '승인받아 실행한 조치 한 번이 한 행. outcome은 better, not_better, failed';

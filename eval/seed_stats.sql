-- 통계 질문 평가용 가상 사건 400건. 난수 시드를 고정해 항상 같은 값이 나온다. 이 데이터에만 '[평가]' 표시가 있다
begin;
delete from ops.action_run where approval_id in (select a.id from ops.approval a join ops.incident i on i.id = a.incident_id where i.symptom like '[평가]%');
delete from ops.approval where incident_id in (select id from ops.incident where symptom like '[평가]%');
delete from ops.evidence where incident_id in (select id from ops.incident where symptom like '[평가]%');
delete from ops.incident where symptom like '[평가]%';
select setseed(0.42);
create temp table s on commit drop as
select gen_random_uuid() as id, g,
       now() - (random() * 60 || ' days')::interval as opened_at,
       (array['name_unresolved','port_filtered','port_mismatch','service_down','gateway_timeout_short','cors_blocked','db_auth','db_down',
              'db_connections_full','db_lock_wait','db_slow_no_index',null])[1 + floor(random() * random() * 12)::int] as cause,
       (array['edge','api','db'])[1 + floor(random() * 3)::int] as target,
       random() as r, 40 + floor(random() * 300)::int as first_ms, 2500 + floor(random() * 9000)::int as total_ms
from generate_series(1, 400) g;
insert into ops.incident(id, opened_at, closed_at, symptom, target, cause, confidence, status, first_event_ms, total_ms)
select id, opened_at,
       case when cause is not null and r < 0.7 then opened_at + ((60 + floor(r * 2000)) || ' seconds')::interval end,
       '[평가] ' || g, target, cause, case when cause is null then '모름' when r < 0.9 then '확실' else '유력' end,
       case when cause is null then 'gave_up' when r < 0.6 then 'resolved' when r < 0.7 then 'rolled_back' else 'diagnosed' end,
       first_ms, total_ms
from s;
insert into ops.evidence(incident_id, round, probe, target, ok, result, took_ms, at)
select s.id, 1, p.probe, t.target, random() > 0.04, '{}'::jsonb, (p.base * (0.5 + random()))::int, s.opened_at + interval '2 seconds'
from s, (values ('name_check', 8), ('port_check', 12), ('http_check', 480), ('db_check', 45)) p(probe, base), (values ('edge'), ('api'), ('db')) t(target)
where (p.probe = 'db_check') = (t.target = 'db') or p.probe in ('name_check', 'port_check');
insert into ops.approval(id, incident_id, action, digest, approver, approved_at, used_at)
select gen_random_uuid(), i.id,
       case i.cause when 'name_unresolved' then 'restore_host' when 'port_filtered' then 'restore_host' when 'port_mismatch' then 'restore_port'
         when 'service_down' then 'start_service' when 'db_down' then 'start_service' when 'gateway_timeout_short' then 'raise_gateway_timeout'
         when 'cors_blocked' then 'allow_origin' when 'db_auth' then 'restore_db_secret' when 'db_connections_full' then 'end_idle_sessions'
         when 'db_lock_wait' then 'end_blocking_session' else 'create_index' end,
       '평가', '평가', i.opened_at + interval '30 seconds', i.opened_at + interval '35 seconds'
from ops.incident i join s on s.id = i.id where i.cause is not null and s.r < 0.75;
insert into ops.action_run(approval_id, started_at, finished_at, outcome, rolled_back)
select a.id, a.used_at, a.used_at + ((2 + floor(random() * 24)) || ' seconds')::interval,
       case i.status when 'resolved' then 'better' when 'rolled_back' then 'not_better' else 'failed' end, i.status = 'rolled_back'
from ops.approval a join ops.incident i on i.id = a.incident_id where a.digest = '평가';
commit;

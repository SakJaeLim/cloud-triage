-- 점검 대상 데이터베이스에 만드는 역할 둘. 조회 역할과 조치 역할을 분리한다
do $$ begin
  if not exists (select from pg_roles where rolname = 'triage_probe')  then create role triage_probe login; end if;    -- 상태 조회만
  if not exists (select from pg_roles where rolname = 'triage_runner') then create role triage_runner login; end if;   -- 승인된 조치만 실행
end $$;
create extension if not exists pg_stat_statements;

grant pg_monitor to triage_probe;                              -- pg_stat_activity, pg_stat_statements를 읽는 데 필요하다
grant pg_use_reserved_connections to triage_probe, triage_runner;   -- 연결 수가 한도에 도달해도 접속할 수 있다(reserved_connections)
alter role triage_probe set default_transaction_read_only = on;
alter role triage_probe set statement_timeout = '3s';
alter role triage_probe connection limit 6;

grant pg_signal_backend to triage_runner;                      -- 세션을 종료하는 조치에 필요하다
grant pg_read_all_stats to triage_runner;                      -- 다른 계정의 세션이 유휴 상태인지 보는 데 필요하다. 없으면 state가 null이다
alter role triage_runner set statement_timeout = '60s';
alter role triage_runner connection limit 2;

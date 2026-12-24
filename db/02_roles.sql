-- 진단 도우미의 저장소에서 쓰는 역할 둘. 비밀번호는 여기에 적지 않고 생성할 때 외부에서 넣는다
do $$ begin
  if not exists (select from pg_roles where rolname = 'triage_app')   then create role triage_app login; end if;      -- 애플리케이션
  if not exists (select from pg_roles where rolname = 'triage_stats') then create role triage_stats login; end if;    -- 통계 질문: 뷰만 조회
end $$;

revoke all on schema public from public;
grant usage on schema kb, ops to triage_app;
grant usage on schema public to triage_app;                     -- public에는 pgvector의 타입과 연산자만 있다
grant select, insert, update on all tables in schema kb to triage_app;
grant select, insert, update on ops.incident, ops.evidence, ops.approval, ops.action_run, ops.outbox to triage_app;
grant select, insert on ops.audit to triage_app;               -- 수정과 삭제는 트리거가 한 번 더 막는다
grant usage on all sequences in schema ops to triage_app;

grant usage on schema stats to triage_stats;
grant select on all tables in schema stats to triage_stats;
alter role triage_stats set default_transaction_read_only = on;
alter role triage_stats set statement_timeout = '5s';
alter role triage_stats set search_path = stats;
alter role triage_stats connection limit 4;

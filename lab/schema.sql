-- 점검 대상 서비스의 테이블. 데이터는 모두 생성한 값이다
do $$ begin
  if not exists (select from pg_roles where rolname = 'shop_owner') then create role shop_owner nologin; end if;   -- 테이블 소유자. 로그인은 할 수 없다
  if not exists (select from pg_roles where rolname = 'shop_api')   then create role shop_api login; end if;       -- 서비스 계정
end $$;
grant usage, create on schema public to shop_owner;
grant usage on schema public to shop_api, triage_probe;
create table if not exists public.orders (
  id          bigint generated always as identity primary key,
  customer_id int not null,
  item        text not null,
  amount      int not null check (amount > 0),
  status      text not null default 'paid',
  note        text not null default '',
  created_at  timestamptz not null default now()
);
insert into public.orders(customer_id, item, amount, status, note, created_at)
select 1 + (random() * 49999)::int, '상품-' || (1 + (random() * 299)::int), 1000 * (1 + (random() * 90)::int), (array['paid','shipped','done'])[1 + (random() * 2)::int],
       repeat('.', 60), now() - random() * interval '90 days'
from generate_series(1, 1500000) where not exists (select 1 from public.orders);
create index if not exists ix_orders_customer_id on public.orders (customer_id);
analyze public.orders;
alter table public.orders owner to shop_owner;
grant shop_owner to triage_runner with inherit false, set true;      -- 평소에는 권한이 없고, SET ROLE을 해야 소유자 권한을 쓴다
grant select, insert, update on public.orders to shop_api;
grant usage on all sequences in schema public to shop_api;
grant select on public.orders to triage_probe;                 -- 실행 계획을 보려면 테이블 SELECT 권한이 필요하다

-- Run from SQL editor as postgres, on a development project. Everything rolls back.
begin;
insert into auth.users(id,email) values ('b0000000-0000-4000-8000-000000000001','finance-smoke-1@example.invalid'),('b0000000-0000-4000-8000-000000000002','finance-smoke-2@example.invalid');
insert into public.finance_profiles(owner_id,activated_at) values ('b0000000-0000-4000-8000-000000000001','2026-12-01T00:00:00-06:00'),('b0000000-0000-4000-8000-000000000002','2026-12-01T00:00:00-06:00');
insert into public.finance_accounts(owner_id,account_id,institution,kind)
select u.id,a.id,'demo',a.kind from (values ('b0000000-0000-4000-8000-000000000001'::uuid),('b0000000-0000-4000-8000-000000000002'::uuid)) u(id) cross join (values ('cash','asset'),('card','liability'),('@equity','equity'),('@expense','expense'),('@income','income')) a(id,kind);
set local role service_role;
select public.finance_post_journal('b0000000-0000-4000-8000-000000000001','@opening:cash','opening','2026-12-01T00:00:00-06:00','cash','@equity',1000);
select public.finance_post_email('b0000000-0000-4000-8000-000000000001','email:demo','expense','2026-12-02T00:00:00-06:00','@expense','card',100,'demo','m1','demo','{}');
select public.finance_post_email('b0000000-0000-4000-8000-000000000001','email:demo','expense','2026-12-02T00:00:00-06:00','@expense','card',100,'demo','m1','demo','{}');
select public.finance_post_journal('b0000000-0000-4000-8000-000000000001','payment','card_payment','2026-12-03T00:00:00-06:00','card','cash',100);
do $$ begin
 if (select balance from public.finance_balances where owner_id='b0000000-0000-4000-8000-000000000001' and account_id='cash')<>900 or (select balance from public.finance_balances where owner_id='b0000000-0000-4000-8000-000000000001' and account_id='card')<>0 or (select count(*) from public.finance_journals where owner_id='b0000000-0000-4000-8000-000000000001')<>3 then raise exception 'balance or replay failed'; end if;
 begin
  perform public.finance_post_journal('b0000000-0000-4000-8000-000000000001','bad','expense','2026-12-02T00:00:00-06:00','@expense','cash',1.001);
  raise exception 'unexpected success';
 exception when raise_exception then if sqlerrm='unexpected success' then raise; end if; end;
 begin
  perform public.finance_post_email('b0000000-0000-4000-8000-000000000001','different','expense','2026-12-02T00:00:00-06:00','@expense','card',100,'demo','m1','demo','{}');
  raise exception 'unexpected success';
 exception when raise_exception then if sqlerrm='unexpected success' then raise; end if; end;
 if exists(select 1 from public.finance_journals where owner_id='b0000000-0000-4000-8000-000000000001' and journal_id in ('bad','different')) then raise exception 'failed write persisted'; end if;
end $$;
reset role;
set local role authenticated;
select set_config('request.jwt.claim.sub','b0000000-0000-4000-8000-000000000002',true);
select set_config('request.jwt.claims','{"sub":"b0000000-0000-4000-8000-000000000002","role":"authenticated"}',true);
do $$ begin
 if exists(select 1 from public.finance_journals) or (select count(*) from public.finance_accounts)<>5 then raise exception 'RLS failed'; end if;
 if has_table_privilege(current_user,'public.finance_entries','INSERT') or has_function_privilege(current_user,'public.finance_post_journal(uuid,text,text,timestamptz,text,text,numeric,text)','EXECUTE') then raise exception 'unexpected client write privilege'; end if;
end $$;
reset role;
set local role anon;
do $$ begin
 if has_table_privilege(current_user,'public.finance_accounts','SELECT') or has_function_privilege(current_user,'public.finance_post_journal(uuid,text,text,timestamptz,text,text,numeric,text)','EXECUTE') then raise exception 'unexpected anonymous access'; end if;
end $$;
reset role;
select 'FOUNDATION SMOKE OK (rollback)' as result;
rollback;

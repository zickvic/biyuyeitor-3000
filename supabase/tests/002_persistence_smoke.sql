begin;
insert into auth.users(id,email) values ('b0000000-0000-4000-8000-000000000003','finance-smoke-3@example.invalid');
set local role service_role;
select public.finance_initialize('b0000000-0000-4000-8000-000000000003','2026-12-01T00:00:00-06:00','[{"id":"cash","institution":"cash","kind":"asset","opening":"1000"}]');
do $$
declare o uuid:='b0000000-0000-4000-8000-000000000003'; s jsonb; e jsonb; current_snapshot jsonb;
begin
 s:=public.finance_snapshot(o);
 e:='[{"message_id":"m1","bank":"demo","status":"posted","evidence":{"id":"m1"},"journal":{"id":"email:m1","kind":"expense","at":"2026-12-02T00:00:00-06:00","debit":"@expense","credit":"cash","amount":"100","description":"demo"}},{"message_id":"m2","bank":"demo","status":"review","reason":"estimated_date","evidence":{"id":"m2"}}]';
 -- A failed batch must roll back even its first, valid posting.
 begin
  perform public.finance_apply_batch(o,s,e || '[{"status":"invalid"}]'::jsonb);
  raise exception 'unexpected success';
 exception when raise_exception then if sqlerrm='unexpected success' then raise; end if; end;
 if public.finance_snapshot(o) is distinct from s then raise exception 'rollback failed'; end if;
 perform public.finance_apply_batch(o,s,e);
 if (select balance from public.finance_balances where owner_id=o and account_id='cash') is distinct from 900::numeric then raise exception 'balance failed'; end if;
 if (select count(*) from public.finance_email_events where owner_id=o)<>2 then raise exception 'evidence failed'; end if;
 current_snapshot:=public.finance_snapshot(o);
 begin
  perform public.finance_apply_batch(o,s,e);
  raise exception 'unexpected success';
 exception when raise_exception then if sqlerrm<>'stale snapshot; reload and retry' then raise; end if; end;
 if public.finance_snapshot(o) is distinct from current_snapshot then raise exception 'stale write changed data'; end if;
end $$;
reset role;
set local role authenticated;
do $$ begin
 if has_function_privilege(current_user,'public.finance_snapshot(uuid)','EXECUTE') or has_function_privilege(current_user,'public.finance_apply_batch(uuid,jsonb,jsonb)','EXECUTE') or has_function_privilege(current_user,'public.finance_initialize(uuid,timestamptz,jsonb)','EXECUTE') then raise exception 'unexpected client privilege'; end if;
end $$;
reset role;
select 'PERSISTENCE SMOKE OK (rollback)' as result;
rollback;

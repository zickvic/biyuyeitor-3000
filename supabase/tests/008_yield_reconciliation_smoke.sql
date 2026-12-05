begin;
do $$
declare u uuid:=gen_random_uuid(); v uuid:=gen_random_uuid(); d date:=(now() at time zone 'America/Mexico_City')::date-1; s jsonb; r jsonb; c jsonb;
begin
 insert into auth.users(id,email) values(u,u::text||'@example.invalid'),(v,v::text||'@example.invalid');
 perform public.finance_initialize(u,((d-3)::timestamp at time zone 'America/Mexico_City'),'[{"id":"debit","institution":"nu","kind":"asset","opening":"25000.00"}]'::jsonb);
 perform public.finance_save_yield_rate(u,'debit',d-3,365,'[{"cap":"25000","annual_percent":"13"}]');
 s:=public.finance_snapshot(u); r:=public.finance_yield_rates_list(u); c:=public.finance_yield_checkpoints(u);
 begin
  perform public.finance_reconcile_yield(u,'debit',d,25035,30,s,r,c);
  raise exception 'invalid difference accepted' using errcode='XX000';
 exception when raise_exception then null; end;
 if public.finance_snapshot(u) is distinct from s then raise exception 'invalid reconciliation changed ledger'; end if;
 perform public.finance_reconcile_yield(u,'debit',d-1,25035,35,s,r,c);
 if (select balance from public.finance_balances where owner_id=u and account_id='debit')<>25035 then raise exception 'incorrect balance'; end if;
 if (select count(*) from public.finance_journals where owner_id=u and kind='yield')<>1 then raise exception 'missing yield journal'; end if;
 begin
  perform public.finance_reconcile_yield(u,'debit',d-1,25035,35,s,r,c);
  raise exception 'stale reconciliation accepted' using errcode='XX000';
 exception when serialization_failure then null; end;
 s:=public.finance_snapshot(u); c:=public.finance_yield_checkpoints(u);
 begin
  perform public.finance_reconcile_yield(u,'debit',d-1,25035,0,s,r,c);
  raise exception 'duplicate reconciliation accepted' using errcode='XX000';
 exception when raise_exception then null; end;
 perform public.finance_reconcile_yield(u,'debit',d,25035,0,s,r,c);
 if (select count(*) from public.finance_journals where owner_id=u and kind='yield')<>1 or jsonb_array_length(public.finance_yield_checkpoints(u))<>2 or public.finance_yield_checkpoints(v)<>'[]'::jsonb then raise exception 'checkpoint or isolation failed'; end if;
 if has_function_privilege('authenticated','public.finance_reconcile_yield(uuid,text,date,numeric,numeric,jsonb,jsonb,jsonb)','EXECUTE') or has_function_privilege('authenticated','public.finance_yield_checkpoints(uuid)','EXECUTE') then raise exception 'unexpected RPC privilege'; end if;
end $$;
select 'YIELD RECONCILIATION SMOKE OK (rollback)' as result;
rollback;

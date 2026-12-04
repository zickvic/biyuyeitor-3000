begin;
do $$
declare u uuid:=gen_random_uuid(); v uuid:=gen_random_uuid(); r jsonb; b numeric;
begin
 insert into auth.users(id,email) values(u,u::text||'@example.invalid'),(v,v::text||'@example.invalid');
 perform public.finance_initialize(u,now()-interval '10 days','[{"id":"debit","institution":"nu","kind":"asset","opening":"40000.00"}]'::jsonb);
 select balance into b from public.finance_balances where owner_id=u and account_id='debit';
 perform public.finance_save_yield_rate(u,'debit',current_date-2,365,'[{"cap":"25000.00","annual_percent":"12"},{"cap":null,"annual_percent":"6"}]');
 perform public.finance_save_yield_rate(u,'debit',current_date-1,365,'[{"cap":null,"annual_percent":"10"}]');
 r:=public.finance_yield_rates_list(u);
 if jsonb_array_length(r)<>2 or public.finance_yield_rates_list(v)<>'[]'::jsonb then raise exception 'history or isolation failed'; end if;
 begin
  perform public.finance_save_yield_rate(u,'debit',current_date,365,'[{"cap":null,"annual_percent":"10"},{"cap":"25000","annual_percent":"6"}]');
  raise exception 'invalid schedule accepted' using errcode='XX000';
 exception when raise_exception then null; end;
 begin
  perform public.finance_save_yield_rate(u,'debit',current_date-1,365,'[{"cap":null,"annual_percent":"5"}]');
  raise exception 'duplicate accepted' using errcode='XX000';
 exception when unique_violation then null; end;
 if (select balance from public.finance_balances where owner_id=u and account_id='debit') is distinct from b then raise exception 'ledger changed'; end if;
 if has_function_privilege('authenticated','public.finance_save_yield_rate(uuid,text,date,integer,jsonb)','EXECUTE') or has_function_privilege('authenticated','public.finance_yield_rates_list(uuid)','EXECUTE') then raise exception 'unexpected RPC access'; end if;
end $$;
select 'YIELD MANAGEMENT SMOKE OK (rollback)' as result;
rollback;

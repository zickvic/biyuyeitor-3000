begin;
do $$
declare u uuid:=gen_random_uuid(); v uuid:=gen_random_uuid(); r jsonb; before_balance numeric;
begin
 insert into auth.users(id,email) values(u,u::text||'@example.invalid'),(v,v::text||'@example.invalid');
 perform public.finance_initialize(u,now()-interval '10 days','[{"id":"debit","institution":"nu","kind":"asset","opening":"40000.00"}]'::jsonb);
 perform public.finance_initialize(v,now()-interval '10 days','[{"id":"debit","institution":"nu","kind":"asset","opening":"100.00"}]'::jsonb);
 select balance into before_balance from public.finance_balances where owner_id=u and account_id='debit';
 perform public.finance_save_yield_rate(u,'debit',current_date-2,365,'[{"cap":null,"annual_percent":"12"}]');
 perform public.finance_save_yield_rate(u,'debit',current_date-1,365,'[{"cap":null,"annual_percent":"10"}]');
 perform public.finance_save_yield_rate(v,'debit',current_date-1,365,'[{"cap":null,"annual_percent":"5"}]');
 perform public.finance_correct_yield_rate(u,'debit',current_date-1,360,'[{"cap":"25000.00","annual_percent":"13"}]');
 r:=public.finance_yield_rates_list(u);
 if jsonb_array_length(r)<>2 or r#>>'{0,tiers,0,annual_percent}' is distinct from '12' or r#>>'{1,tiers,0,annual_percent}' is distinct from '13' or r#>>'{1,basis}' is distinct from '360' then raise exception 'correction/history failed'; end if;
 if public.finance_yield_rates_list(v)#>>'{0,tiers,0,annual_percent}' is distinct from '5' then raise exception 'owner isolation failed'; end if;
 begin
  perform public.finance_correct_yield_rate(u,'debit',current_date,365,'[{"cap":null,"annual_percent":"10"}]');
  raise exception 'missing rate accepted' using errcode='XX000';
 exception when no_data_found then null; end;
 begin
  perform public.finance_correct_yield_rate(u,'debit',current_date-1,365,'[{"cap":null,"annual_percent":"101"}]');
  raise exception 'invalid rate accepted' using errcode='XX000';
 exception when raise_exception then null; end;
 begin
  perform public.finance_save_yield_rate(u,'debit',current_date-1,365,'[{"cap":null,"annual_percent":"7"}]');
  raise exception 'duplicate accepted' using errcode='XX000';
 exception when unique_violation then null; end;
 if public.finance_yield_rates_list(u) is distinct from r then raise exception 'failed operations altered history'; end if;
 if (select balance from public.finance_balances where owner_id=u and account_id='debit') is distinct from before_balance then raise exception 'ledger changed'; end if;
 if has_function_privilege('authenticated','public.finance_correct_yield_rate(uuid,text,date,integer,jsonb)','EXECUTE') or has_function_privilege('anon','public.finance_correct_yield_rate(uuid,text,date,integer,jsonb)','EXECUTE') then raise exception 'unexpected RPC access'; end if;
end $$;
select 'YIELD RATE CORRECTION SMOKE OK (rollback)' as result;
rollback;
